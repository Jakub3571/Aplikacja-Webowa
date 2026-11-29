# -*- coding: utf-8 -*-
"""Etap 4b: płatności — ustawienia per uczeń, należności (dynamiczne), wpłaty, saldo, przeterminowane.

Naliczanie jest dynamiczne (liczone „w locie” przy wyświetlaniu), więc nie potrzeba cronów:
- po każdej lekcji: należność pojawia się po terminie lekcji (od następnego dnia);
  lekcja odwołana albo oznaczona „nie odbyła się” nie nalicza;
- okresowe (miesięczna / co 2 miesiące / kwartalna): należność na początku okresu, termin z ustawień;
- „do 30 czerwca”: jedna należność z góry za cały rok szkolny;
- zawieszenie współpracy wstrzymuje naliczanie przyszłych okresów i lekcji.
"""
import calendar
from datetime import date, timedelta
from decimal import Decimal

from django.db.models import Sum
from django.utils import timezone

from .models import Lekcja, Naleznosc, OcenaLekcji, Uczen, UstawieniaPlatnosci, Wplata

RODZAJE_OKRESOWE = {'miesieczna': 1, 'dwumiesieczna': 2, 'kwartalna': 3}


def cena_lekcji_dla(poziom):
    """Podpowiedź ceny lekcji: 120 zł rozszerzenie, 90 zł pozostałe poziomy."""
    return Decimal('120') if 'rozszerzenie' in (poziom or '').lower() else Decimal('90')


def ustawienia_platnosci(uczen):
    """Ustawienia płatności ucznia (tworzone leniwie; nowy uczeń zaczyna od „po każdej lekcji”)."""
    u, _ = UstawieniaPlatnosci.objects.get_or_create(
        uczen=uczen,
        defaults={
            'rodzaj': 'po_lekcji',
            'cena_lekcji': cena_lekcji_dla(uczen.poziom),
            'cena_dodatkowej': cena_lekcji_dla(uczen.poziom),
            'termin_dzien': 10,
        },
    )
    return u


def naleznosci_ucznia(uczen, do_dnia=None):
    """Należności ucznia do dnia (domyślnie dziś) — lista słowników
    {'kwota', 'termin', 'opis', 'zrodlo', 'id'} (id=None dla pozycji dynamicznych)."""
    if do_dnia is None:
        do_dnia = timezone.localdate()
    u = ustawienia_platnosci(uczen)
    wynik = []
    for n in Naleznosc.objects.filter(uczen=uczen, aktywna=True, termin__lte=do_dnia):
        wynik.append({
            'kwota': n.kwota, 'termin': n.termin, 'opis': n.opis,
            'zrodlo': n.get_zrodlo_display(), 'id': n.id,
        })
    limit = do_dnia
    if uczen.zawieszona and uczen.zawieszono_kiedy:
        limit = min(limit, uczen.zawieszono_kiedy.date())
    if u.rodzaj == 'po_lekcji':
        # należność pojawia się PO terminie lekcji; odwołana / „nie odbyła się” — znika
        wykluczone = set(
            OcenaLekcji.objects.filter(lekcja__uczen=uczen, odbyla_sie=False)
            .values_list('lekcja_id', flat=True)
        )
        for lekcja in Lekcja.objects.filter(uczen=uczen, odwolana=False, data__date__lte=limit):
            if lekcja.id in wykluczone:
                continue
            wynik.append({
                'kwota': u.cena_lekcji,
                'termin': lekcja.data.date() + timedelta(days=1),  # od następnego dnia po lekcji
                'opis': f'Lekcja {timezone.localtime(lekcja.data):%d.%m.%Y %H:%M}',
                'zrodlo': 'lekcja',
                'id': None,
            })
    elif u.rodzaj in RODZAJE_OKRESOWE:
        krok = RODZAJE_OKRESOWE[u.rodzaj]
        start = u.okresy_start or uczen.pierwsza_lekcja.date().replace(day=1)
        rok, mies = start.year, start.month
        while date(rok, mies, 1) <= limit:
            termin = date(rok, mies, min(u.termin_dzien, calendar.monthrange(rok, mies)[1]))
            wynik.append({
                'kwota': u.kwota_okresu or Decimal('0'),
                'termin': termin,
                'opis': f'Okres {mies:02d}.{rok}',
                'zrodlo': 'okres',
                'id': None,
            })
            mies += krok
            rok += (mies - 1) // 12
            mies = (mies - 1) % 12 + 1
    elif u.rodzaj == 'do_30_czerwca':
        wynik.append({
            'kwota': u.kwota_okresu or Decimal('0'),
            'termin': uczen.pierwsza_lekcja.date(),
            'opis': 'Opłata z góry za rok szkolny (do 30.06)',
            'zrodlo': 'okres',
            'id': None,
        })
    return wynik


def saldo_ucznia(uczen, do_dnia=None):
    """Saldo ucznia = należności − wpłaty (dodatnie = uczeń jest winien)."""
    if do_dnia is None:
        do_dnia = timezone.localdate()
    naleznosci = sum((n['kwota'] for n in naleznosci_ucznia(uczen, do_dnia)), Decimal('0'))
    wplaty = Wplata.objects.filter(uczen=uczen, rozdzielona=False).aggregate(s=Sum('kwota'))['s'] or Decimal('0')
    return naleznosci - wplaty


def przeterminowane(do_dnia=None):
    """Lista przeterminowanych płatności: uczniowie aktywni z saldem na minusie,
    którym minął już termin którejś należności. Kwota = ile jest winien."""
    if do_dnia is None:
        do_dnia = timezone.localdate()
    wynik = []
    for uczen in Uczen.objects.filter(zakonczona=False).select_related('umowil'):
        saldo = saldo_ucznia(uczen, do_dnia)
        if saldo > 0 and any(n['termin'] < do_dnia for n in naleznosci_ucznia(uczen, do_dnia)):
            wynik.append({'uczen': uczen, 'kwota': saldo})
    wynik.sort(key=lambda w: w['kwota'], reverse=True)
    return wynik
