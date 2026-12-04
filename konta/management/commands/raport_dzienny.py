# -*- coding: utf-8 -*-
"""Codzienny raport: mail na EMAILE_POWIADOMIEN z zalacznikiem XLSX.

Zalacznik raport_dzienny_<data>.xlsx ma pelne dane z panelu (wszystko,
co zostalo wprowadzone) na arkuszach: Podsumowanie (per korepetytor),
Uczniowie, Lekcje, Korepetytorzy, Wplaty, Konta, Historia, Zgloszenia.
W tresci maila zostaje lista nowych uczniow z dzisiaj.

Wymaga: pip install openpyxl (jest w requirements.txt).

Cron na PythonAnywhere (Tasks), codziennie np. o 20:00:
    cd ~/aplikacja-webowa && python manage.py raport_dzienny
"""
import datetime
import io
from pathlib import Path

from django.conf import settings
from django.core.mail import EmailMessage
from django.core.management.base import BaseCommand
from django.utils import timezone

from konta.models import (
    HistoriaZmian, Lekcja, Nauczyciel, Pracownik, Uczen, Wplata, Zgloszenie,
)

XLSX_TYP = (
    'application/vnd.openxmlformats-'
    'officedocument.spreadsheetml.sheet'
)


def _arkusz(wb, tytul, naglowki, wiersze):
    from openpyxl.styles import Font
    from openpyxl.utils import get_column_letter

    ws = wb.create_sheet(tytul)
    ws.append(naglowki)
    for komorka in ws[1]:
        komorka.font = Font(bold=True)
    for wiersz in wiersze:
        ws.append(wiersz)
    for nr, naglowek in enumerate(naglowki, start=1):
        szer = max([len(str(naglowek))]
                   + [len(str(w[nr - 1])) for w in wiersze[:200]])
        ws.column_dimensions[get_column_letter(nr)].width = max(10, min(50, szer + 3))
    ws.freeze_panes = 'A2'
    return ws


def _nazwa_umowil(u):
    if u.umowil:
        return u.umowil.get_full_name() or u.umowil.username
    return u.kto_umowil or ''


def _buduj_xlsx():
    from openpyxl import Workbook

    wb = Workbook()
    wb.remove(wb.active)

    # Podsumowanie per korepetytor
    wiersze = []
    nauczyciele = Nauczyciel.objects.filter(aktywny=True).order_by('nazwisko', 'imie')
    for n in nauczyciele:
        nazwa = f'{n.imie} {n.nazwisko}'
        ucz = Uczen.objects.filter(zakonczona=False, korepetytor__iexact=nazwa)
        lek = Lekcja.objects.filter(odwolana=False, uczen__korepetytor__iexact=nazwa)
        odb = lek.filter(ocena__odbyla_sie=True)
        wiersze.append([
            nazwa, n.email, ucz.count(), lek.count(), odb.count(),
            n.przedmioty_tekst(), 'TAK' if n.ma_umowe else '',
        ])
    _arkusz(wb, 'Podsumowanie', [
        'Korepetytor', 'E-mail', 'Uczniowie (aktywni)',
        'Lekcje (zaplanowane)', 'Lekcje odbyte (z ocena)', 'Przedmioty', 'Umowa',
    ], wiersze)

    # Uczniowie
    wiersze = []
    for u in Uczen.objects.order_by('-pierwsza_lekcja').select_related('umowil'):
        if u.zakonczona:
            status = 'archiwum'
        elif u.zawieszona:
            status = 'zawieszona'
        else:
            status = 'aktywny'
        if u.pierwsza_lekcja:
            pierwsza = timezone.localtime(u.pierwsza_lekcja).strftime('%Y-%m-%d %H:%M')
        else:
            pierwsza = ''
        wiersze.append([
            u.imie_ucznia, u.nazwisko_rodzica, u.rodzic,
            u.telefon_glowny, u.email_glowny,
            u.telefon_dodatkowy, u.email_dodatkowy,
            u.przedmiot, u.poziom, u.korepetytor, u.przedmioty_tekst(),
            pierwsza,
            'TAK' if u.zajecia_cykliczne else '',
            'TAK' if u.zaplacone else '',
            'TAK' if u.na_fanpage else '',
            status,
            u.dodano.strftime('%Y-%m-%d %H:%M') if u.dodano else '',
            _nazwa_umowil(u),
            u.notatka_od_rodzica, u.link_meet,
        ])
    nag = ['Imie ucznia', 'Nazwisko rodzica', 'Rodzic (kontakt)', 'Telefon glowny',
           'E-mail glowny', 'Telefon dodatkowy', 'E-mail dodatkowy', 'Przedmiot',
           'Poziom', 'Korepetytor', 'Pozostale przedmioty', '1. lekcja',
           'Cykliczne', 'Zaplacone', 'Fanpage', 'Status', 'Dodano', 'Kto umowil',
           'Notatka od rodzica', 'Link Meet']
    _arkusz(wb, 'Uczniowie', nag, wiersze)

    # Lekcje
    wiersze = []
    lekcje = Lekcja.objects.order_by('-data').select_related(
        'uczen', 'przedmiot_karta', 'ocena')
    for l in lekcje:
        u = l.uczen
        if l.przedmiot_karta:
            przedmiot = l.przedmiot_karta.przedmiot
            korep = l.przedmiot_karta.korepetytor
        else:
            przedmiot = u.przedmiot
            korep = u.korepetytor
        oc = getattr(l, 'ocena', None)
        if oc:
            odbyla = {True: 'TAK', False: 'NIE', None: ''}.get(oc.odbyla_sie)
            temat = oc.temat
            powod = oc.powod_nieodbycia
        else:
            odbyla, temat, powod = '', '', ''
        wiersze.append([
            timezone.localtime(l.data).strftime('%Y-%m-%d %H:%M'),
            f'{u.imie_ucznia} {u.nazwisko_rodzica}',
            przedmiot, korep,
            'TAK' if l.odwolana else '',
            odbyla, temat, powod,
        ])
    _arkusz(wb, 'Lekcje', [
        'Data i godzina', 'Uczen', 'Przedmiot', 'Korepetytor', 'Odwolana',
        'Odbyla sie', 'Temat (feedback)', 'Powod nieodbycia',
    ], wiersze)

    # Korepetytorzy
    wiersze = []
    for n in Nauczyciel.objects.order_by('nazwisko', 'imie'):
        wiersze.append([
            n.imie, n.nazwisko, n.email, str(n.stawka), n.przedmioty_tekst(),
            'TAK' if n.aktywny else 'NIE',
            'TAK' if n.ma_umowe else '',
            f'{n.przerwa} min',
            'TAK' if n.dyspozycyjnosc_uzupelniona else '',
            n.link_meet,
            n.dodano.strftime('%Y-%m-%d') if n.dodano else '',
        ])
    nag = ['Imie', 'Nazwisko', 'E-mail', 'Stawka (zl)', 'Przedmioty (poziomy)',
           'Aktywny', 'Umowa', 'Przerwa', 'Dyspozycyjnosc uzupelniona',
           'Link Meet', 'Dodano']
    _arkusz(wb, 'Korepetytorzy', nag, wiersze)

    # Wplaty
    wiersze = []
    wplaty = Wplata.objects.order_by('-data_wplywu', '-id').select_related('uczen')
    for w in wplaty:
        u = w.uczen
        uczen_txt = f'{u.imie_ucznia} {u.nazwisko_rodzica}' if u else '(nieprzypisana)'
        wiersze.append([
            w.data_wplywu.strftime('%Y-%m-%d'),
            uczen_txt, str(w.kwota), w.tytul, w.nadawca,
            w.utworzona.strftime('%Y-%m-%d %H:%M') if w.utworzona else '',
        ])
    nag = ['Data wplywu', 'Uczen', 'Kwota (zl)', 'Tytul przelewu',
           'Nadawca', 'Utworzona']
    _arkusz(wb, 'Wplaty', nag, wiersze)

    # Konta (pracownicy)
    wiersze = []
    for p in Pracownik.objects.order_by('username'):
        if p.is_superuser:
            rola = 'admin'
        elif (p.stanowisko or '').strip().lower() == 'koordynator':
            rola = 'koordynator'
        elif p.nauczyciel_id:
            rola = 'korepetytor'
        else:
            rola = 'osoba umawiajaca'
        karta = ''
        if p.nauczyciel:
            karta = f'{p.nauczyciel.imie} {p.nauczyciel.nazwisko}'
        wiersze.append([
            p.username, p.first_name, p.last_name, p.email, p.telefon,
            rola, 'TAK' if p.is_active else 'NIE', karta,
        ])
    nag = ['Login', 'Imie', 'Nazwisko', 'E-mail', 'Telefon', 'Rola',
           'Aktywne', 'Karta korepetytora']
    _arkusz(wb, 'Konta', nag, wiersze)

    # Historia zmian
    wiersze = []
    for h in HistoriaZmian.objects.order_by('-id')[:5000]:
        wiersze.append([
            h.kiedy.strftime('%Y-%m-%d %H:%M') if h.kiedy else '',
            (h.kto.get_full_name() or h.kto.username) if h.kto else '',
            h.akcja, h.opis,
        ])
    _arkusz(wb, 'Historia', ['Data', 'Kto', 'Akcja', 'Opis'], wiersze)

    # Zgloszenia
    wiersze = []
    for z in Zgloszenie.objects.order_by('-utworzone'):
        autor = (z.autor.get_full_name() or z.autor.username) if z.autor else ''
        wiersze.append([
            z.utworzone.strftime('%Y-%m-%d %H:%M') if z.utworzone else '',
            autor, z.kategoria, z.strona, z.tresc,
            'TAK' if z.zrealizowane else '',
        ])
    nag = ['Data', 'Autor', 'Kategoria', 'Strona', 'Tresc', 'Zrealizowane']
    _arkusz(wb, 'Zgloszenia', nag, wiersze)

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


class Command(BaseCommand):
    help = 'Dzienny raport: mail z XLSX (pelne dane) + lista nowych uczniow.'

    def handle(self, *args, **options):
        dzis = timezone.localdate()
        # dedup dnia: drugi run tego samego dnia (cron + reczny Run) nie wysyla maila ponownie
        plik_stanu = Path(settings.BASE_DIR) / '.ostatni_raport_dzienny.txt'
        if plik_stanu.exists() and plik_stanu.read_text(encoding='utf-8').strip() == str(dzis):
            self.stdout.write(f'Raport dzienny za {dzis} byl juz dzis wyslany — pomijam.')
            return
        nowi = Uczen.objects.filter(
            dodano__date=dzis).select_related('umowil').order_by('dodano')
        odbiorcy = list(getattr(settings, 'EMAILE_POWIADOMIEN', []))
        if not odbiorcy:
            self.stdout.write('Brak odbiorcow (EMAILE_POWIADOMIEN jest puste).')
            return
        if nowi:
            linie = [f'Nowi uczniowie dodani {dzis:%d.%m.%Y} ({len(nowi)}):', '']
            for u in nowi:
                if u.pierwsza_lekcja:
                    loc = timezone.localtime(u.pierwsza_lekcja)
                    pierwsza = f'{loc:%d.%m.%Y %H:%M}'
                else:
                    pierwsza = '-'
                linie.append(
                    f'- {u.imie_ucznia} {u.nazwisko_rodzica} | '
                    f'{u.przedmiot} ({u.poziom}) | '
                    f'korepetytor: {u.korepetytor} | '
                    f'umowil: {_nazwa_umowil(u)} | 1. lekcja: {pierwsza}'
                )
            tresc = chr(10).join(linie)
        else:
            tresc = f'Brak nowych uczniow {dzis:%d.%m.%Y}.'
        tresc += (
            chr(10) + chr(10) + 'W zalaczniku pelny raport XLSX z bazy panelu '
            '(arkusze: Podsumowanie, Uczniowie, Lekcje, Korepetytorzy, Wplaty, '
            'Konta, Historia, Zgloszenia).'
        )
        try:
            xlsx = _buduj_xlsx()
            nazwa_pliku = f'raport_dzienny_{dzis:%Y-%m-%d}.xlsx'
            temat = f'[{dzis:%d.%m.%Y}] Raport dzienny - nowi uczniowie + XLSX'
            mail = EmailMessage(subject=temat, body=tresc, to=odbiorcy)
            mail.attach(nazwa_pliku, xlsx, XLSX_TYP)
            mail.send()
            try:
                plik_stanu.write_text(str(dzis), encoding='utf-8')
            except OSError:
                pass
            self.stdout.write(
                f'Raport dzienny wyslany ({len(nowi)} nowych uczniow, '
                f'zalacznik {nazwa_pliku}, {len(xlsx) // 1024} KB).'
            )
        except Exception as e:
            plik = Path(settings.BASE_DIR) / 'logi_maili.txt'
            with open(plik, 'a', encoding='utf-8') as f:
                stamp = datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')
                f.write(f'{stamp} | raport_dzienny | {e}' + chr(10))
            self.stdout.write(f'BLAD WYSYLKI: {e}')