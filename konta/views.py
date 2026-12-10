import calendar
import csv
import io
import json
import re
import sys
from datetime import date, datetime, time, timedelta
from pathlib import Path
from urllib.parse import urlencode
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login, logout
from django.contrib.auth.decorators import login_required, user_passes_test
from django.contrib.auth.views import PasswordResetConfirmView
from django.core.exceptions import PermissionDenied, ValidationError
from django.contrib.auth.password_validation import validate_password
from django.core.cache import cache
from django.db import transaction
from django.utils.html import strip_tags
from django.db.models import Count, Q
from django.core.mail import EmailMessage, send_mail
from django.http import HttpResponse, JsonResponse, request
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone

from .tokens import token_generator_resetu
from .forms import (

    POZIOM_UCZEN_NA_NAUCZYCIELA,
    norm_kwota_txt,
    FormularzLogowania,
    FormularzPrzedmiotuUcznia,
    FormularzUcznia,
    FormularzUstawienPlatnosci,
    FormularzUstawienProwizji,
    FormularzUzytkownika,
    FormularzZmianyHasla,
    FormularzLekcjiCyklicznej,
)

from .models import (
    POZIOMY_NAUCZYCIELA,
    PRZEDMIOTY,
    Dostepnosc,
    HistoriaZmian,
    Nadawca,
    Lekcja,
    Naleznosc,
    Nauczyciel,
    OcenaLekcji,
    Pracownik,
    PrzedmiotNauczyciela,
    PrzedmiotUcznia,
    PrzerwaDnia,
    PrzypomnienieLekcji,
    RaportPlatnosci,
    StawkiProwizjiMiesiaca,
    Uczen,
    UstawieniaPlatnosci,
    UstawieniaProwizji,
    Wplata,
    Zgloszenie,
    DecyzjaUprawnienia,
)
from .uprawnienia import punkt_kontrolny, sprawdz_uprawnienie

from .platnosci import (
    RODZAJE_OKRESOWE,
    naleznosci_bulk,
    naleznosci_ucznia,
    przeterminowane,
    przeterminowane_bulk,
    salda_z_naleznosci,
    saldo_ucznia,
    ustawienia_platnosci,
)
from .import_bankowy import norm_tekst, parsuj_csv, sugestie_uczniow


MIESIACE = [
    'styczeń', 'luty', 'marzec', 'kwiecień', 'maj', 'czerwiec',
    'lipiec', 'sierpień', 'wrzesień', 'październik', 'listopad', 'grudzień',
]

DNI_TYGODNIA = ['Pn', 'Wt', 'Śr', 'Cz', 'Pt', 'So', 'Nd']

GODZINA_LEKCJI = 60


def zl(kwota):
    """Kwota do wyświetlenia z przecinkiem: Decimal('12.50') -> '12,50'."""
    if kwota is None:
        return '—'
    return f'{kwota:.2f}'.replace('.', ',')


def _tel_norm(t):
    """Telefon do porównania: tylko cyfry i + ('511 222 333' == '511222333')."""
    return re.sub(r'[^0-9+]', '', t or '')


PROG_STAWKI = 100      # stawka K powyżej tego (zł) = prośba o potwierdzenie
PROG_KWOTY = 10000     # kwota okresu / reszta miesiąca powyżej tego (zł) = potwierdzenie
PROG_WPLATY = 1000     # wpłata powyżej tego (zł) = potwierdzenie


def _ostrzez_telefon(tel):
    """Ostrzeżenie (NIE blokada) przy podejrzanym telefonie: litery albo za krótki."""
    t = (tel or '').strip()
    if t in ('', '-'):
        return None
    if re.fullmatch(r'[+]?[0-9][0-9 ]{8,14}', t):
        return None
    return f'Telefon „{t}” wygląda podejrzanie (litery albo za krótki) — sprawdź literówkę (np. litera O zamiast zera).'

def _ostrzez_duplikat(imie, nazwisko, tel, mail, wyklucz_id=None):
    """Ostrzeżenia o duplikacie ucznia (tylko ostrzeżenia, nie blokada):
    NAJPIERW dokładne imię+nazwisko (to ten sam uczeń, nie rodzeństwo z tym telefonem),
    potem sam telefon / e-mail (pokazujemy do 3 trafień)."""
    msgs = []
    qs = Uczen.objects.filter(zakonczona=False)
    if wyklucz_id:
        qs = qs.exclude(pk=wyklucz_id)
    imie_n = (imie or '').strip()
    nazw_n = (nazwisko or '').strip()
    if imie_n and nazw_n:
        taki_sam = list(qs.filter(imie_ucznia__iexact=imie_n, nazwisko_rodzica__iexact=nazw_n))
        if taki_sam:
            opis = ', '.join(f'{u.imie_ucznia} {u.nazwisko_rodzica}' for u in taki_sam[:3])
            msgs.append(f'Uwaga: uczeń {opis} już jest w bazie (to samo imię i nazwisko). Sprawdź, czy to nie ten sam uczeń (duplikat).')
            return msgs
    tel = (tel or '').strip()
    if tel not in ('', '-'):
        tel_norm = _tel_norm(tel)
        if tel_norm not in ('', '+'):
            inne = [u for u in qs if _tel_norm(u.telefon_glowny) == tel_norm]
            if inne:
                opis = ', '.join(f'{u.imie_ucznia} {u.nazwisko_rodzica}' for u in inne[:3])
                msgs.append(f'Uwaga: telefon {tel} jest już w bazie — {opis} (może to rodzeństwo). Sprawdź, czy to nie ten sam uczeń (duplikat).')
    mail = (mail or '').strip()
    if mail not in ('', '-'):
        inne_m = list(qs.filter(email_glowny__iexact=mail))
        if inne_m:
            opis = ', '.join(f'{u.imie_ucznia} {u.nazwisko_rodzica}' for u in inne_m[:3])
            msgs.append(f'Uwaga: e-mail {mail} jest już w bazie — {opis}. Sprawdź, czy to nie ten sam uczeń (duplikat).')
    return msgs

def _norm_link_meet(link):
    """Link Meet bez schematu dostaje https:// („meet.google.com/x” staje się „https://meet.google.com/x”)."""
    link = (link or '').strip()
    if link and not link.lower().startswith(('http://', 'https://')):
        link = 'https://' + link
    return link


def _blad_link_meet(link):
    """Pełny link Meet z kodem spotkania (abc-defg-hij); None gdy OK (lub pusty)."""
    link = (link or '').strip()
    if not link:
        return None
    prefix = 'https://meet.google.com/'
    if not link.lower().startswith(prefix):
        return 'To nie jest link Google Meet — adres musi zaczynać się od https://meet.google.com/ (ten link idzie do rodziców).'
    kod = link[len(prefix):].strip().lower()
    if not re.fullmatch(r'[a-z]{3}-[a-z]{4}-[a-z]{3}', kod):
        return 'Podaj PEŁNY link Meet z kodem spotkania (np. https://meet.google.com/abc-defg-hij) — sam adres bez kodu nie zadziała.'
    return None

# Kolory poziomów w zakładce Uczniowie (kalendarz dostępności) — tylko tu, nie globalnie
MAPA_KLAS_POZIOMOW = {
    'podstawowka': 'poziom-podstawowka',          # zielony
    'srednia podstawa': 'poziom-srednia-podstawa',  # niebieski
    'srednia rozszerzenie': 'poziom-srednia-rozszerzenie',  # pomarańczowy
    'studia': 'poziom-studia',                      # czerwony
}


def _klasa_poziomu(poziom):
    """Klasa CSS koloru dla danego poziomu nauczania (zakładka Uczniowie)."""
    return MAPA_KLAS_POZIOMOW.get((poziom or '').strip().lower(), 'poziom-inne')

MAX_PROB_LOGOWANIA = 5
OKNO_PROB_SEK = 10 * 60  # okno czasowe: max 5 prób na 10 minut (a nie do końca sesji)


def moze_edytowac_kalendarz(user, nauczyciel_id):
    """Kalendarz edytuje: szef, koordynator (r19: też cudzy kalendarz — odwołuje/przesuwa
    przy zgłoszeniach) albo nauczyciel-właściciel konta."""
    if czy_szef(user) or czy_koordynator(user):
        return True
    return getattr(user, 'nauczyciel_id', None) == nauczyciel_id


def rola_context(request):
    """Oddaje role zalogowanego uzytkownika do KAZDEGO szablonu (menu itd.)."""
    u = getattr(request, 'user', None)
    if not u or not u.is_authenticated:
        return {
            'czy_szef_ctx': False,
            'czy_koordynator_ctx': False,
            'wersja_statycznych': settings.STATIC_VERSION,
        }
    return {
        'czy_szef_ctx': czy_szef(u),
        'czy_koordynator_ctx': czy_koordynator(u),
        'wersja_statycznych': settings.STATIC_VERSION,
    }


def czy_szef(u):
    """Prawdziwy szef: superuser LUB konto o nazwie 'Admin'."""
    return bool(u.is_authenticated and (u.is_superuser or u.username.strip().lower() == 'admin'))


def czy_koordynator(u):
    """Koordynator: konto z rola 'koordynator' (pole stanowisko) LUB loginem
    zaczynajacym sie od 'koordynator' (starsze konta).
    Widzi wszystkich uczniow, moze edytowac, ale nie moze usuwac."""
    if not u.is_authenticated:
        return False
    if (getattr(u, 'stanowisko', '') or '').strip().lower() == 'koordynator':
        return True
    return u.username.strip().lower().startswith('koordynator')


def tylko_szef(widok):
    """Puszcza dalej tylko superusera (szefa); reszta dostaje stronę „brak dostępu"."""
    def sprawdz(u):
        if czy_szef(u):
            return True
        raise PermissionDenied
    return user_passes_test(sprawdz, login_url='logowanie')(widok)


def zapisz_blad_maila(gdzie, blad):
    """Zapisuje nieudana wysylke maila do pliku logi_maili.txt w katalogu projektu."""
    plik = Path(settings.BASE_DIR) / 'logi_maili.txt'
    with open(plik, 'a', encoding='utf-8') as f:
        f.write(f'{datetime.now():%Y-%m-%d %H:%M:%S} | {gdzie} | {blad}\n')


def nauczyciel_z_korepetytora(korepetytor):
    """Znajduje kartę nauczyciela po polu 'korepetytor' ucznia (np. 'Anna Kowalska')."""
    if not korepetytor or ' ' not in korepetytor:
        return None
    imie, nazwisko = korepetytor.split(' ', 1)
    return Nauczyciel.objects.filter(imie__iexact=imie.strip(), nazwisko__iexact=nazwisko.strip()).first()
def _nauczyciel_lekcji(lekcja, uczen):
    """Nauczyciel prowadzący daną lekcję: z karty przedmiotu dodatkowego
    albo główny korepetytor ucznia."""
    korepetytor_lekcji = (
        lekcja.przedmiot_karta.korepetytor if lekcja.przedmiot_karta_id else uczen.korepetytor
    )
    return nauczyciel_z_korepetytora(korepetytor_lekcji)


def zwolnij_blokady_ucznia(uczen):
    """Zwalnia zablokowane godziny u WSZYSTKICH korepetytorów ucznia —
        głównego przedmiotu i kart przedmiotów dodatkowych.
    Dodatkowo ODWOŁUJE przyszłe lekcje (nie zostają w kalendarzu K).
    Zwraca liczbę odwołanych przyszłych lekcji."""
    odwolane = Lekcja.objects.filter(
        uczen=uczen, odwolana=False, data__gte=timezone.now(), ocena__isnull=True,
    ).update(odwolana=True)
    for lekcja in Lekcja.objects.filter(uczen=uczen).select_related('przedmiot_karta'):
        nauczyciel = _nauczyciel_lekcji(lekcja, uczen)
        if not nauczyciel:
            continue
        start = timezone.localtime(lekcja.data)
        Dostepnosc.objects.filter(
            nauczyciel=nauczyciel,
            data_od=start.date(),
            godzina_od=start.time(),
        ).delete()
    return odwolane


def odtworz_blokady_ucznia(uczen):
    """Odtwarza blokady godzin u wszystkich korepetytorów ucznia dla przyszłych
    lekcji. Zwraca (odtworzone, pominięte_kolizje)."""
    odtworzone = 0
    pominiete_kolizje = 0
    for lekcja in (
        Lekcja.objects.filter(uczen=uczen, data__gte=timezone.now()).select_related('przedmiot_karta')
    ):
        nauczyciel = _nauczyciel_lekcji(lekcja, uczen)
        if not nauczyciel:
            continue
        start = timezone.localtime(lekcja.data)
        if inne_lekcje_nauczyciela(nauczyciel, uczen, start.date(), start.time()):
            pominiete_kolizje += 1
            continue
        Dostepnosc.objects.get_or_create(
            nauczyciel=nauczyciel,
            data_od=start.date(),
            data_do=start.date(),
            godzina_od=start.time(),
            godzina_do=(datetime.combine(date(2000, 1, 1), start.time()) + timedelta(minutes=GODZINA_LEKCJI)).time(),
        )
        odtworzone += 1
    return odtworzone, pominiete_kolizje
def lekcja_jest_u_nauczyciela(lekcja, nazwa_nauczyciela):
    """Czy dana lekcja należy do zajęć podanego nauczyciela?
    Lekcja głównego przedmiotu: wg pola 'korepetytor' ucznia.
    Lekcja dodatkowego przedmiotu: wg korepetytora z karty przedmiotu."""
    if lekcja.przedmiot_karta_id:
        return (lekcja.przedmiot_karta.korepetytor or '').strip().lower() == nazwa_nauczyciela
    return (lekcja.uczen.korepetytor or '').strip().lower() == nazwa_nauczyciela

def _przerwa_dnia(nauczyciel, dzien):
    """Przerwa dnia ustawiona w „Mój tydzień” (PrzerwaDnia); gdy jej nie ma —
    domyślna przerwa nauczyciela (minimum 5 min)."""
    if not nauczyciel:
        return 5
    wpis = PrzerwaDnia.objects.filter(nauczyciel=nauczyciel, data=dzien).first()
    if wpis and wpis.minuty:
        return wpis.minuty
    return nauczyciel.przerwa or 5

def kolizja_lekcji_nauczyciela(nauczyciel, dzien, start_lekcji, przerwa_min=None, pomijaj_uczen_id=None):
    """Czy lekcja (60 min od start_lekcji) koliduje z istniejącą lekcją nauczyciela.
    Lekcja efektywnie zajmuje [start, koniec + przerwa) — dwie lekcje kolidują,
    gdy te przedziały zachodzą na siebie. Uwzględnia wszystkie przedmioty nauczyciela.
    pomijaj_uczen_id: lekcje TEGO ucznia nie blokują (cykliczne — pierwsza lekcja już istnieje)."""
    if not nauczyciel:
        return False
    if przerwa_min is None:
        przerwa_min = _przerwa_dnia(nauczyciel, dzien)
    nazwa_nauczyciela = f'{nauczyciel.imie} {nauczyciel.nazwisko}'.strip().lower()
    moj_koniec = start_lekcji + timedelta(minutes=GODZINA_LEKCJI + przerwa_min)
    for lekcja in Lekcja.objects.select_related('uczen', 'przedmiot_karta').filter(data__date=dzien, odwolana=False):
        if pomijaj_uczen_id and lekcja.uczen_id == pomijaj_uczen_id:
            continue
        if not lekcja_jest_u_nauczyciela(lekcja, nazwa_nauczyciela):
            continue
        l_start = timezone.localtime(lekcja.data).replace(tzinfo=None)
        l_koniec = l_start + timedelta(minutes=GODZINA_LEKCJI + przerwa_min)
        if l_start < moj_koniec and start_lekcji < l_koniec:
            return True
    return False


def inne_lekcje_nauczyciela(nauczyciel, uczen, dzien, godzina_start):
    """Lekcje innych uczniów tego nauczyciela nachodzące na slot (60 min od godzina_start).
    Uwzględnia wszystkie przedmioty nauczyciela (główny i dodatkowe)."""
    if not nauczyciel:
        return []
    start_slotu = datetime.combine(dzien, godzina_start)
    koniec_slotu = start_slotu + timedelta(minutes=GODZINA_LEKCJI)
    nazwa_nauczyciela = f'{nauczyciel.imie} {nauczyciel.nazwisko}'.strip().lower()
    kolidujace = []
    for lekcja in Lekcja.objects.select_related('uczen', 'przedmiot_karta').filter(data__date=dzien, odwolana=False):
        if lekcja.uczen_id == uczen.id:
            continue
        if not lekcja_jest_u_nauczyciela(lekcja, nazwa_nauczyciela):
            continue
        start_lekcji = timezone.localtime(lekcja.data).replace(tzinfo=None)
        koniec_lekcji = start_lekcji + timedelta(minutes=GODZINA_LEKCJI)
        if start_slotu < koniec_lekcji and start_lekcji < koniec_slotu:
            kolidujace.append(lekcja)
    return kolidujace

def _zakresy_dnia(nauczyciel, dzien):
    """Zakresy dostępności nauczyciela w dniu jako lista (start, koniec) datetimeów.
    Skleja sloty, które się stykają LUB nachodzą na siebie (unia przedziałów) —
    dzięki temu pojedynczy „krzywy” slot (np. 11:10–12:10 po umówionej lekcji)
    nie rozbija sąsiednich zakresów i kolejna lekcja dalej mieści się w całości."""
    zakresy = []
    for termin in Dostepnosc.objects.filter(nauczyciel=nauczyciel, data_od__lte=dzien, data_do__gte=dzien).order_by('godzina_od'):
        s = datetime.combine(dzien, termin.godzina_od)
        e = datetime.combine(dzien, termin.godzina_do)
        # r18: praca tylko 6:00-21:00 (lekcja 60 min, ostatni start 20:00) -
        # stare zakresy spoza tego przedzialu (np. 0:00-6:00 po "przekreceniu" polnocny) obcinamy
        s = max(s, datetime.combine(dzien, time(6, 0)))
        e = min(e, datetime.combine(dzien, time(21, 0)))
        if s >= e:
            continue
        if zakresy and s <= zakresy[-1][1]:
            zakresy[-1] = (zakresy[-1][0], max(zakresy[-1][1], e))
        else:
            zakresy.append((s, e))
    return zakresy


def _rytm_zakresu(s, e, krok):
    """Sloty rytmu JEDNEGO zakresu (start, koniec): od startu co krok (60 min + przerwa).
    Lekcja musi KOŃCZYĆ SIĘ najpóźniej o końcu zakresu (ostatni slot startuje
    najpóźniej 60 min przed 'koniec'). Każdy zakres liczy własny rytm."""
    sloty = []
    t = s
    while t + timedelta(minutes=GODZINA_LEKCJI) <= e:
        sloty.append(t)
        t += krok
    return sloty


def _zsynchronizuj_pierwsza_lekcje(uczen, stara=None, nowa=None):
    """„1. lekcja” ma wskazywać faktyczną najwcześniejszą aktywną lekcję — gdy wskazuje
    na termin, którego już nie ma (przesunięcie / usunięcie), poprawiamy na bieżąco."""
    if stara is not None and nowa is not None:
        pl = uczen.pierwsza_lekcja
        if pl and timezone.localtime(pl).replace(second=0, microsecond=0) == timezone.localtime(stara).replace(second=0, microsecond=0):
            uczen.pierwsza_lekcja = nowa
            uczen.save(update_fields=['pierwsza_lekcja'])
            return
    aktywne = list(Lekcja.objects.filter(uczen=uczen, odwolana=False).order_by('data'))
    if not aktywne:
        return
    pl = uczen.pierwsza_lekcja
    if pl is None or not any(
        timezone.localtime(l.data).replace(second=0, microsecond=0)
        == timezone.localtime(pl).replace(second=0, microsecond=0)
        for l in aktywne
    ):
        uczen.pierwsza_lekcja = aktywne[0].data
        uczen.save(update_fields=['pierwsza_lekcja'])


def nauczyciel_wolny_o(nauczyciel, dzien, start_lekcji):
    """Czy nauczyciel może przyjąć lekcję 60 min od start_lekcji — dokładnie te same
    godziny, które zwraca wolne_godziny_nauczyciela (ta sama siatka, kolizje i przerwy).
    Dzięki temu lista rozwijana i walidacja formularza zawsze pokazują to samo."""
    if not nauczyciel:
        return False
    return start_lekcji.strftime('%H:%M') in wolne_godziny_nauczyciela(nauczyciel, dzien)


def _dane_dnia_bulk(nauczyciele, dzien, pomijaj_uczen_id=None):
    """Dane dnia dla WIELU nauczycieli naraz — 4 zapytania zamiast ~3 na nauczyciela.
    Zwraca {nauczyciel_id: (zakresy, przerwa, starty, zajete)} — dokładnie to samo,
    co _zakresy_dnia + _przerwa_dnia + _lekcje_nauczyciela_dnia per nauczyciel."""
    wynik = {}
    ids = [n.id for n in nauczyciele]
    if not ids:
        return wynik
    zakresy_map = {n.id: [] for n in nauczyciele}
    for t in Dostepnosc.objects.filter(nauczyciel_id__in=ids, data_od__lte=dzien, data_do__gte=dzien).order_by('nauczyciel_id', 'godzina_od'):
        z = zakresy_map[t.nauczyciel_id]
        s = datetime.combine(dzien, t.godzina_od)
        e = datetime.combine(dzien, t.godzina_do)
        if z and s <= z[-1][1]:
            z[-1] = (z[-1][0], max(z[-1][1], e))
        else:
            z.append((s, e))
    przerwa_map = {n.id: (n.przerwa or 5) for n in nauczyciele}
    for w in PrzerwaDnia.objects.filter(nauczyciel_id__in=ids, data=dzien):
        if w.minuty:
            przerwa_map[w.nauczyciel_id] = w.minuty
    nazwa_to_n = {f'{n.imie} {n.nazwisko}'.strip().lower(): n for n in nauczyciele}
    starty_map = {n.id: [] for n in nauczyciele}
    zajete_map = {n.id: [] for n in nauczyciele}
    for l in Lekcja.objects.select_related('uczen', 'przedmiot_karta').filter(data__date=dzien, odwolana=False):
        # właściciel lekcji tak samo jak lekcja_jest_u_nauczyciela
        if l.przedmiot_karta_id:
            owner = (l.przedmiot_karta.korepetytor or '').strip().lower()
        else:
            owner = (l.uczen.korepetytor or '').strip().lower()
        n = nazwa_to_n.get(owner)
        if n is None:
            continue
        przerwa = przerwa_map[n.id]
        st = timezone.localtime(l.data).replace(tzinfo=None)
        starty_map[n.id].append(st)
        if not (pomijaj_uczen_id and l.uczen_id == pomijaj_uczen_id):
            zajete_map[n.id].append((st, st + timedelta(minutes=GODZINA_LEKCJI + przerwa)))
    for n in nauczyciele:
        wynik[n.id] = (zakresy_map[n.id], przerwa_map[n.id], starty_map[n.id], zajete_map[n.id])
    return wynik


def wolne_godziny_nauczyciela(nauczyciel, dzien, pomijaj_uczen_id=None):
    """Godziny startu lekcji pokazywane w FORMULARZU dodawania ucznia (i w AJAX) —
    RYTM dnia korepetytora: lekcja 60 min + przerwa TEGO DNIA, liczony od początku
    każdego przedziału dostępności. Przykład: zakres 6:00–15:00, przerwa 10 min
    → 6:00, 7:10, 8:20, 9:30, 10:40, 11:50, 13:00 (kolejny slot 14:10 kończyłby się
    po 15:00, więc nie wchodzi). Dodatkowo sloty PRZYLEGŁE do umówionych lekcji,
    przesunięte o przerwę: po lekcji = koniec + przerwa (lekcja 11:50, przerwa 10 → 13:00),
    przed lekcją = start − 60 min − przerwa. Kolizja zajmuje [start, koniec + przerwa).
    Sztywne pełne godziny są TYLKO w kafelkach „Mój tydzień” u korepetytora."""
    if not nauczyciel:
        return []
    przerwa, starty, zajete = _lekcje_nauczyciela_dnia(nauczyciel, dzien, pomijaj_uczen_id)
    return _wolne_z_danych(dzien, _zakresy_dnia(nauczyciel, dzien), przerwa, starty, zajete)


def _lekcje_nauczyciela_dnia(nauczyciel, dzien, pomijaj_uczen_id=None):
    """Lekcje nauczyciela w dniu - JEDNO zapytanie: (przerwa, starty wszystkich
    lekcji dnia, zajete przedzialy [start, start+60+przerwa) bez pomijanego ucznia)."""
    nazwa = f'{nauczyciel.imie} {nauczyciel.nazwisko}'.strip().lower()
    przerwa = _przerwa_dnia(nauczyciel, dzien)
    starty, zajete = [], []
    for l in Lekcja.objects.select_related('uczen', 'przedmiot_karta').filter(data__date=dzien, odwolana=False):
        if not lekcja_jest_u_nauczyciela(l, nazwa):
            continue
        s = timezone.localtime(l.data).replace(tzinfo=None)
        starty.append(s)
        if not (pomijaj_uczen_id and l.uczen_id == pomijaj_uczen_id):
            zajete.append((s, s + timedelta(minutes=GODZINA_LEKCJI + przerwa)))
    return przerwa, starty, zajete


def _wolne_z_danych(dzien, zakresy_dnia, przerwa, lekcje_starty, zajete):
    """Wolne godziny startu lekcji WYLACZNIE z przekazanych danych (bez zapytan do bazy)."""
    wynik = []
    krok = timedelta(minutes=GODZINA_LEKCJI + przerwa)
    for s, e in zakresy_dnia:
        kandydaci = set()
        kandydaci.update(_rytm_zakresu(s, e, krok))
        for l_start in lekcje_starty:
            po = l_start + timedelta(minutes=GODZINA_LEKCJI + przerwa)
            przed = l_start - timedelta(minutes=GODZINA_LEKCJI + przerwa)
            if s <= po and po + timedelta(minutes=GODZINA_LEKCJI) <= e:
                kandydaci.add(po)
            if s <= przed <= e:
                kandydaci.add(przed)
        for start in sorted(kandydaci):
            koniec = start + timedelta(minutes=GODZINA_LEKCJI + przerwa)
            if any(ls < koniec and start < le for ls, le in zajete):
                continue
            wynik.append(start.strftime('%H:%M'))
    wynik = sorted(set(wynik))
    if dzien == timezone.localdate():
        teraz = timezone.localtime().replace(tzinfo=None)
        wynik = [
            h for h in wynik
            if datetime.combine(dzien, time(int(h[:2]), int(h[3:]))) >= teraz
        ]
    return wynik

def _tekst_liczby_godzin(n):
    """Polska odmiana liczby wolnych godzin: 'wolna 1 godzina', 'wolne 2 godziny',
    'wolnych 5 godzin' (panel dostępności)."""
    if n == 1:
        return 'wolna 1 godzina'
    if n % 10 in (2, 3, 4) and not 12 <= n % 100 <= 14:
        return f'wolne {n} godziny'
    return f'wolnych {n} godzin'


def _zakresy_wolne_dnia(nauczyciel, dzien, wolne, zakresy=None, przerwa=None):
    """Wolne podzakresy każdego zakresu dostępności dnia (panel 'Kalendarz dostępności'):
    rytm zakresu (60 min + przerwa dnia) bez zajętych slotów, wolne sloty sklejane
    w ciągłe grupy 'od–do' (pierwszy i ostatni wolny slot, np. 6:00–10:40 i 13:00–14:10,
    gdy 11:50 jest zajęte). Gdy WSZYSTKIE sloty zakresu są zajęte — 'zajęte'."""
    przerwa = _przerwa_dnia(nauczyciel, dzien)
    krok = timedelta(minutes=GODZINA_LEKCJI + przerwa)
    wolne_set = set(wolne)
    wynik = []
    for s, e in _zakresy_dnia(nauczyciel, dzien):
        sloty = _rytm_zakresu(s, e, krok)
        wolne_sloty = [t for t in sloty if t.strftime('%H:%M') in wolne_set]
        if not wolne_sloty:
            wynik.append('zajęte')
            continue
        grupy = []
        for t in wolne_sloty:
            if grupy and t - grupy[-1][-1] == krok:
                grupy[-1].append(t)
            else:
                grupy.append([t])
        # pojedynczy wolny slot pokazujemy jako pełną lekcję (10:00–11:00, a nie 10:00–10:00)
        wynik.extend(
            (f'{g[0]:%H:%M}–{g[-1] + timedelta(minutes=GODZINA_LEKCJI):%H:%M}' if len(g) == 1
             else f'{g[0]:%H:%M}–{g[-1]:%H:%M}')
            for g in grupy
        )
    return wynik

def _tekst_liczby_godzin(n):
    """Polska odmiana liczby wolnych godzin: 'wolna 1 godzina', 'wolne 2 godziny',
    'wolnych 5 godzin' (panel dostępności)."""
    if n == 1:
        return 'wolna 1 godzina'
    if n % 10 in (2, 3, 4) and not 12 <= n % 100 <= 14:
        return f'wolne {n} godziny'
    return f'wolnych {n} godzin'


def _zakresy_wolne_dnia(nauczyciel, dzien, wolne, zakresy=None, przerwa=None):
    """Wolne podzakresy każdego zakresu dostępności dnia (panel 'Kalendarz dostępności'):
    rytm zakresu (60 min + przerwa dnia) bez zajętych slotów, wolne sloty sklejane
    w ciągłe grupy 'od–do' (pierwszy i ostatni wolny slot, np. 6:00–10:40 i 13:00–14:10,
    gdy 11:50 jest zajęte). Gdy WSZYSTKIE sloty zakresu są zajęte — 'zajęte'."""
    if przerwa is None:
        przerwa = _przerwa_dnia(nauczyciel, dzien)
    krok = timedelta(minutes=GODZINA_LEKCJI + przerwa)
    wolne_set = set(wolne)
    wynik = []
    for s, e in (zakresy if zakresy is not None else _zakresy_dnia(nauczyciel, dzien)):
        sloty = _rytm_zakresu(s, e, krok)
        wolne_sloty = [t for t in sloty if t.strftime('%H:%M') in wolne_set]
        if not wolne_sloty:
            wynik.append('zajęte')
            continue
        grupy = []
        for t in wolne_sloty:
            if grupy and t - grupy[-1][-1] == krok:
                grupy[-1].append(t)
            else:
                grupy.append([t])
        # pojedynczy wolny slot pokazujemy jako pełną lekcję (10:00–11:00, a nie 10:00–10:00)
        wynik.extend(
            (f'{g[0]:%H:%M}–{g[-1] + timedelta(minutes=GODZINA_LEKCJI):%H:%M}' if len(g) == 1
             else f'{g[0]:%H:%M}–{g[-1]:%H:%M}')
            for g in grupy
        )
    return wynik

def _etap_ucznia(uczen):
    """Etap ucznia w panelu settera (wyliczany z lekcji — jeden rekord ucznia):
    'nowy' — umówiona 1. lekcja, która jeszcze się nie odbyła;
    'do_potwierdzenia' — najnowsza lekcja po swoim terminie, korepetytor jeszcze
    nie wypełnił formularza po lekcji;
    'odbyla' / 'nie_odbyla' — wg odpowiedzi korepetytora na pyt. 1."""
    teraz = timezone.now()
    # etap z OSTATNIEJ PRZESZŁEJ lekcji — przyszła „kolejna" nie cofa ucznia do „Nowi"
    # lekcja liczy się jako zakończona dopiero 60 min po starcie (trwająca jeszcze lekcja nie wchodzi)
    ostatnia = Lekcja.objects.filter(uczen=uczen, data__lt=teraz - timedelta(minutes=GODZINA_LEKCJI)).order_by('-data').first()
    # r19: odwołana PRZYSZŁA lekcja też przenosi ucznia od razu (do „Nie odbyła się” / „Nowi”)
    odwolana = Lekcja.objects.filter(uczen=uczen, odwolana=True, data__gte=teraz - timedelta(minutes=GODZINA_LEKCJI)).order_by('-data').first()
    if odwolana and (ostatnia is None or odwolana.data > ostatnia.data):
        ostatnia = odwolana
    if ostatnia is None:
        return 'nowy'
    if ostatnia.odwolana:
        # odwołana lekcja: uczeń wraca do „Nowi”, gdy jest już umówiona kolejna (przyszła),
        # w przeciwnym razie ląduje w „Nie odbyła się” — setter widzi, że trzeba umówić ponownie
        if Lekcja.objects.filter(uczen=uczen, odwolana=False, data__gte=teraz).exists():
            return 'nowy'
        return 'nie_odbyla'
    ocena = OcenaLekcji.objects.filter(lekcja=ostatnia).first()
    if ocena is None or ocena.odbyla_sie is None:
        return 'do_potwierdzenia'
    return 'odbyla' if ocena.odbyla_sie else 'nie_odbyla'

def _moze_zarzadzac_uczniem(user, uczen):
    """Czy user może wykonywać akcje settera dla tego ucznia:
    szef/koordynator — wszyscy, osoba umawiająca — tylko swoi (umowil)."""
    return czy_szef(user) or czy_koordynator(user) or uczen.umowil_id == user.id


MAPA_POZIOMOW_UCZEN_NA_NAUCZYCIEL = {
    'podstawowka': 'podstawowka',
    'podstawówka': 'podstawowka',
    'srednia podstawa': 'srednia podstawa',
    'srednia rozszerzenie': 'srednia rozszerzenie',
    'studia': 'studia',
}


def _korepetytorzy_dla_przedmiotu(przedmiot, poziom, aktualny=None):
    """Lista aktywnych korepetytorów uczących DANY przedmiot na DANYM poziomie
    (plus aktualnie przypisany, nawet gdy nieaktywny) — bez korepetytorów
    od innych przedmiotów."""
    poziom_n = MAPA_POZIOMOW_UCZEN_NA_NAUCZYCIEL.get(poziom, poziom)
    nazwy = []
    if przedmiot:
        wpisane = PrzedmiotNauczyciela.objects.filter(przedmiot=przedmiot, poziom=poziom_n)
        nazwy = [
            f'{n.imie} {n.nazwisko}'.strip()
            for n in Nauczyciel.objects.filter(przedmioty__in=wpisane, aktywny=True)
            .distinct().order_by('nazwisko', 'imie')
        ]
    if aktualny and aktualny not in nazwy:
        nazwy.insert(0, aktualny)
    return nazwy



def godzina_w_przerwie(nauczyciel, dzien, godzina_start, uczen_id=None):
    """Sprawdza, czy slot (60 min) wypada w luce przerwy dnia nauczyciela.
    Przerwa to luka między blokami zajęć wyliczana wg planu dnia."""
    if not nauczyciel:
        return False
    # ta sama przerwa co w rytmie dnia (_przerwa_dnia): wpis dnia albo domyślna nauczyciela
    minuty = _przerwa_dnia(nauczyciel, dzien)
    if not minuty:
        return False
    # przerwy liczone per zakres — tak samo jak rytm w wolne_godziny_nauczyciela:
    # między kolejnymi slotami jednego zakresu; początek kolejnego zakresu NIE jest przerwą
    krok = timedelta(minutes=GODZINA_LEKCJI + minuty)
    for s, e in _zakresy_dnia(nauczyciel, dzien):
        sloty = _rytm_zakresu(s, e, krok)
        for i, t in enumerate(sloty):
            if i + 1 < len(sloty):
                poczatek_przerwy = (t + timedelta(minutes=GODZINA_LEKCJI)).time()
                koniec_przerwy = sloty[i + 1].time()
                if poczatek_przerwy <= godzina_start < koniec_przerwy:
                    return True
    return False


def _bezpieczny_next(request):
    """Parametr ?next= tylko gdy to ścieżka wewnętrzna (ochrona przed otwarciem zewnętrznej strony)."""
    nxt = request.GET.get('next') or request.POST.get('next') or ''
    if nxt.startswith('/') and not nxt.startswith('//') and not nxt.startswith('/\\'):
        return nxt
    return ''


def logowanie(request):
    """Wyświetla formularz logowania i loguje pracownika po poprawnych danych.
    Ochrona przed zgadywaniem haseł: max 5 nieudanych prób w oknie 10 minut —
    potem blokada tylko do końca tego okna (a nie do wygaśnięcia sesji).
    Po zalogowaniu wraca do ?next= (np. /cms/)."""
    if request.user.is_authenticated:
        nxt = _bezpieczny_next(request)
        return redirect(nxt) if nxt else redirect('pulpit')
    if request.method == 'POST':
        teraz = timezone.now().timestamp()
        okno = request.session.get('okno_logowania', 0)
        if not okno or teraz - okno >= OKNO_PROB_SEK:
            # nowe okno 10-minutowe — licznik prób od zera
            okno = teraz
            request.session['okno_logowania'] = okno
            request.session['proby_logowania'] = 0
        if request.session.get('proby_logowania', 0) >= MAX_PROB_LOGOWANIA:
            pozostalo = int((OKNO_PROB_SEK - (teraz - okno)) // 60) + 1
            messages.error(
                request,
                f'Zbyt wiele nieudanych prób logowania — spróbuj ponownie za ok. {pozostalo} min '
                'albo kliknij „Nie pamiętasz hasła?”.',
            )
            return render(request, 'konta/logowanie.html', {'form': FormularzLogowania(request)})
        request.session['proby_logowania'] = request.session.get('proby_logowania', 0) + 1
    form = FormularzLogowania(request, data=request.POST or None)
    if request.method == 'POST' and form.is_valid():
        user = form.get_user()
        login(request, user)
        request.session['proby_logowania'] = 0
        request.session.pop('okno_logowania', None)
        messages.success(request, f'Witaj, {user.get_full_name() or user.username}!')
        nxt = _bezpieczny_next(request)
        return redirect(nxt) if nxt else redirect('pulpit')
    return render(request, 'konta/logowanie.html', {'form': form})


def wyslij_powiadomienie_o_uczniu(request, uczen):
    """Wysyła e-mail z powiadomieniem, że do systemu wpisano nowego ucznia.
    Idzie do biura (EMAILE_POWIADOMIEN) oraz do przypisanego korepetytora."""
    odbiorcy = list(getattr(settings, 'EMAILE_POWIADOMIEN', []))
    nauczyciel = nauczyciel_z_korepetytora(uczen.korepetytor)
    if nauczyciel and nauczyciel.email and nauczyciel.email not in odbiorcy:
        odbiorcy.append(nauczyciel.email)
    if not odbiorcy:
        return
    tresc = (
        f'Nowy uczeń w systemie:\n\n'
        f'Uczeń: {uczen.imie_ucznia} {uczen.nazwisko_rodzica}\n'
        f'Przedmiot: {uczen.przedmiot} — poziom: {uczen.poziom}\n'
        f'Korepetytor: {uczen.korepetytor}\n'
        f'Rodzic: {uczen.rodzic} (tel. {uczen.telefon_glowny}, {uczen.email_glowny})\n'
        f'1. lekcja: {uczen.pierwsza_lekcja:%d.%m.%Y %H:%M}\n'
        f'Wpisał: {uczen.kto_umowil}\n'
    )
    try:
        send_mail(
            'Nowy uczeń Nowoczesne Korepetycje',
            tresc,
            None,
            odbiorcy,
        )
    except Exception as e:
        zapisz_blad_maila('powiadomienie_biuro_o_nowym_uczniu', e)


def wyslij_powiadomienie_nauczycielowi(request, uczen):
    """Wysyła korepetytorowi e-mail z informacją o nowym uczniu i terminie 1. lekcji."""
    nauczyciel = nauczyciel_z_korepetytora(uczen.korepetytor)
    if not nauczyciel or not nauczyciel.email:
        return
    tresc = (
        f'Dzień dobry {nauczyciel.imie},\n\n'
        f'do Twojego kalendarza wpisano nowego ucznia:\n\n'
        f'Uczeń: {uczen.imie_ucznia} {uczen.nazwisko_rodzica}\n'
        f'Przedmiot: {uczen.przedmiot} — poziom: {uczen.poziom}\n'
        f'Rodzic: {uczen.rodzic} (tel. {uczen.telefon_glowny})\n'
        f'1. lekcja: {uczen.pierwsza_lekcja:%d.%m.%Y o godz. %H:%M}\n\n'
        f'Zajęcia pojawią się w Twoim kalendarzu w zakładce „Lekcje”.\n\n'
        f'Wpisał: {uczen.kto_umowil}\n'
    )
    try:
        send_mail(
            f'Nowy uczeń: {uczen.imie_ucznia} — 1. lekcja {uczen.pierwsza_lekcja:%d.%m.%Y %H:%M}',
            tresc,
            None,
            [nauczyciel.email],
        )
    except Exception as e:
        zapisz_blad_maila('powiadomienie_nauczycielowi', e)

def _discord_escape(tekst):
    """Ekranuje znaki markdownu Discorda w danych użytkownika (żeby np. „[x](url)”
    nie robiło się klikalnym linkiem, a „<@id>” fałszywą wzmianką)."""
    if tekst is None:
        return ''
    tekst = str(tekst)
    BS = chr(92)  # backslash bez pisania go w kodzie
    for znak in (BS, '`', '*', '_', '{', '}', '[', ']', '(', ')', '#', '>', '+', '-', '.', '|', '~', '<', '@'):
        tekst = tekst.replace(znak, BS + znak)
    return tekst


def wyslij_discord_pierwsza_lekcja(request, uczen):
    """POST na DISCORD_WEBHOOK_URL: info o nowym uczniu i 1. lekcji ze wzmianką <@discord_id>
    korepetytora (jeśli podał ID na swoim koncie w „Mój tydzień")."""
    import os as _os
    nauczyciel = nauczyciel_z_korepetytora(uczen.korepetytor)
    if not nauczyciel:
        return
    wlasny = (getattr(nauczyciel, 'discord_webhook_url', '') or '').strip()
    webhook = wlasny or _os.environ.get('DISCORD_WEBHOOK_URL', '')
    if not webhook:
        return
    # punkt kontrolny: każde wysłanie powiadomienia NA ZEWNĄTRZ ląduje w logu decyzji
    sprawdz_uprawnienie(
        request.user, 'webhook_discord', request=request,
        szczegoly=f'uczeń {uczen.imie_ucznia} {uczen.nazwisko_rodzica}, korepetytor: {uczen.korepetytor}',
    )
    discord_id = (getattr(nauczyciel, 'discord_id', '') or '').strip()
    wzmianka = f'<@{discord_id}> ' if discord_id else ''
    tresc = (
        f'{wzmianka}**Nowy uczeń u {_discord_escape(nauczyciel.imie)} {_discord_escape(nauczyciel.nazwisko)}** — {_discord_escape(uczen.imie_ucznia)} {_discord_escape(uczen.nazwisko_rodzica)}\n'
        f'Przedmiot: {_discord_escape(uczen.przedmiot)} — poziom: {_discord_escape(uczen.poziom)}\n'
        f'Rodzic: {_discord_escape(uczen.rodzic)} (tel. {_discord_escape(uczen.telefon_glowny)})\n'
        f'1. lekcja: {uczen.pierwsza_lekcja:%d.%m.%Y o godz. %H:%M}\n'
        f'Wpisał: {_discord_escape(uczen.kto_umowil)}'
    )
    try:
        import urllib.request as _urllib
        import time as _time
        zadanie = _urllib.Request(
            webhook,
            data=json.dumps({'content': tresc}).encode('utf-8'),
            headers={'Content-Type': 'application/json', 'User-Agent': 'NowoczesneKorepetycje-Panel/1.0'},
            method='POST',
        )
        # r15: Discord rate-limituje webhooki (HTTP 429) przy kilku powiadomieniach naraz
        # — retry z backoffem (3 próby, odstępy 2 s i 4 s), żeby nic się nie zgubiło
        for proba in range(3):
            try:
                with _urllib.urlopen(zadanie, timeout=10) as odp:
                    odp.read()
                break
            except Exception as e:
                if getattr(e, 'code', None) == 429 and proba < 2:
                    _time.sleep(2 * (proba + 1))
                    continue
                raise
    except Exception as e:
        zapisz_blad_maila('discord_pierwsza_lekcja', e)

@login_required
def wyloguj(request):
    """Wylogowuje pracownika i wraca na stronę logowania."""
    logout(request)
    messages.info(request, 'Zostałeś wylogowany. Do zobaczenia!')
    return redirect('logowanie')


@login_required
def pulpit(request):
    """Strona startowa (etap 4g): szef/koordynator widzą listę „Na dziś”,
    pozostali (setter, korepetytor) — instrukcję korzystania z panelu krok po kroku."""
    if czy_szef(request.user) or czy_koordynator(request.user):
        teraz = timezone.now()
        dzis = timezone.localdate()
        # przeterminowane płatności (saldo dodatnie = uczeń winien, po terminie)
        przeterminowane_lista = przeterminowane_bulk(dzis)
        # aktywne zgłoszenia
        aktywne_zgloszenia = list(
            Zgloszenie.objects.filter(zrealizowane=False).select_related('autor').order_by('-utworzone')
        )
        # lekcje bez feedbacku (termin minął, brak oceny albo brak odpowiedzi „odbyła się”)
        lekcje_bez_feedbacku = list(
            Lekcja.objects.filter(odwolana=False, data__lt=teraz - timedelta(minutes=GODZINA_LEKCJI))
            .filter(Q(ocena__isnull=True) | Q(ocena__odbyla_sie__isnull=True))
            .select_related('uczen')
            .order_by('-data')[:50]
        )
        # uczniowie po odbytej lekcji (z feedbackiem) bez fanpage powyżej 48 h
        aktywni_uczniowie = list(Uczen.objects.filter(zakonczona=False, zawieszona=False))
        # ostatnia odbyta lekcja (z feedbackiem) per uczeń — 1 zapytanie zamiast per uczeń
        ostatnia_odbyta_map = {}
        for pl in _odbyte_z_feedbackiem(Lekcja.objects.filter(uczen_id__in=[u.id for u in aktywni_uczniowie])).order_by('-data'):
            ostatnia_odbyta_map.setdefault(pl.uczen_id, pl)
        bez_fanpage_48h = []
        for u in aktywni_uczniowie:
            pl = ostatnia_odbyta_map.get(u.id)
            if pl and (teraz - pl.data) > timedelta(hours=48) and not u.na_fanpage:
                bez_fanpage_48h.append({'uczen': u, 'lekcja': pl})
        # braki danych (telefon / e-mail puste lub „-”)
        braki_danych = []
        for u in Uczen.objects.filter(zakonczona=False, zawieszona=False).order_by('nazwisko_rodzica', 'imie_ucznia'):
            brak = []
            if (u.telefon_glowny or '').strip() in ('', '-'):
                brak.append('telefon')
            if (u.email_glowny or '').strip() in ('', '-'):
                brak.append('e-mail')
            if brak:
                braki_danych.append({'uczen': u, 'czego_brak': brak})
        return render(request, 'konta/pulpit.html', {
            'na_dzis': True,
            'dzis': dzis,
            'przeterminowane': przeterminowane_lista,
            'aktywne_zgloszenia': aktywne_zgloszenia,
            'lekcje_bez_feedbacku': lekcje_bez_feedbacku,
            'bez_fanpage_48h': bez_fanpage_48h,
            'braki_danych': braki_danych,
            'rok': teraz.year,
            'miesiac': teraz.month,
        })
    jest_nauczycielem = getattr(request.user, 'nauczyciel_id', None) is not None
    moje_rozliczenie = None
    if jest_nauczycielem:
        # „Moje rozliczenie” — odbyte lekcje z feedbackiem × stawka w bieżącym miesiącu
        teraz = timezone.now()
        wszyscy = list(Uczen.objects.prefetch_related('przedmioty_ucznia'))
        rozliczenia, _, _ = _rozliczenia_za_miesiac(teraz.year, teraz.month, wszyscy)
        moje_rozliczenie = next(
            (r for r in rozliczenia if r['nauczyciel'].id == request.user.nauczyciel_id), None,
        )
        return render(request, 'konta/pulpit.html', {
            'na_dzis': False,
            'jest_nauczycielem': True,
            'moje_rozliczenie': moje_rozliczenie,
            'miesiac_nazwa': MIESIACE[teraz.month - 1],
            'rok': teraz.year,
        })
    return render(request, 'konta/pulpit.html', {
        'na_dzis': False,
        'jest_nauczycielem': False,
    })


def dostepnosci_tygodnia(dni):
    """Dostępność aktywnych nauczycieli dzień po dniu (7 dni):
    [{'data', 'nazwa', 'dzisiaj', 'wpisy': [{'nauczyciel', 'zakresy': ['08:00–12:00']}]}].
    Sloty tego samego dnia sklejane w zakresy (tak jak w „Mój tydzień”)."""
    dni_pelne = ['poniedziałek', 'wtorek', 'środa', 'czwartek', 'piątek', 'sobota', 'niedziela']
    nauczyciele = list(
        Nauczyciel.objects.filter(aktywny=True)
        .prefetch_related('przedmioty')
        .order_by('nazwisko', 'imie')
    )
    # przedmioty nauczyciela pogrupowane: przedmiot + lista poziomów + klasa koloru (legenda w zakładce Uczniowie)
    poziomy_txt = dict(POZIOMY_NAUCZYCIELA)
    przedmioty_na_nauczyciela = {}
    for n in nauczyciele:
        grupy = {}
        for p in sorted(n.przedmioty.all(), key=lambda p: p.przedmiot):
            g = grupy.setdefault(p.przedmiot, {'przedmiot': p.przedmiot, 'poziomy': [], 'klasa': _klasa_poziomu(p.poziom)})
            g['poziomy'].append(poziomy_txt.get(p.poziom, p.poziom))
        przedmioty_na_nauczyciela[n.id] = list(grupy.values())
    terminy = (
        Dostepnosc.objects
        .filter(data_od__lte=dni[-1], data_do__gte=dni[0])
        .order_by('nauczyciel_id', 'godzina_od')
    )
    po_nauczycielu = {}
    for t in terminy:
        po_nauczycielu.setdefault(t.nauczyciel_id, []).append(t)
    # zbiorczo: lekcje calego tygodnia i przerwy dni - 2 zapytania zamiast per nauczyciel x dzien
    lekcje_po_dniu = {}
    for l in Lekcja.objects.select_related('uczen', 'przedmiot_karta').filter(
            data__date__range=(dni[0], dni[-1]), odwolana=False):
        lekcje_po_dniu.setdefault(timezone.localtime(l.data).date(), []).append(l)
    przerwy_dni = {p.data: p.minuty for p in PrzerwaDnia.objects.filter(data__range=(dni[0], dni[-1]))}
    wynik = []
    for dzien in dni:
        wpisy = []
        for n in nauczyciele:
            zakresy = []
            for termin in po_nauczycielu.get(n.id, []):
                if not (termin.data_od <= dzien <= termin.data_do):
                    continue
                s = datetime.combine(dzien, termin.godzina_od)
                e = datetime.combine(dzien, termin.godzina_do)
                if zakresy and s <= zakresy[-1][1]:
                    zakresy[-1] = (zakresy[-1][0], max(zakresy[-1][1], e))
                else:
                    zakresy.append((s, e))
            if zakresy:
                przerwa = przerwy_dni.get(dzien) or (n.przerwa or 5)
                nazwa_low = f'{n.imie} {n.nazwisko}'.strip().lower()
                starty, zajete = [], []
                for l in lekcje_po_dniu.get(dzien, []):
                    if not lekcja_jest_u_nauczyciela(l, nazwa_low):
                        continue
                    s = timezone.localtime(l.data).replace(tzinfo=None)
                    starty.append(s)
                    zajete.append((s, s + timedelta(minutes=GODZINA_LEKCJI + przerwa)))
                wolne = _wolne_z_danych(dzien, zakresy, przerwa, starty, zajete)
                wpisy.append({
                    'nauczyciel': n,
                    'przedmioty': przedmioty_na_nauczyciela.get(n.id, ''),
                    'zakresy': [f'{s:%H:%M}–{e:%H:%M}' for s, e in zakresy],
                    'wolne_godziny': wolne,
                    'liczba_wolnych': len(wolne),
                    'liczba_wolnych_tekst': _tekst_liczby_godzin(len(wolne)),
                    'zakresy_wolne': _zakresy_wolne_dnia(n, dzien, wolne, zakresy=zakresy, przerwa=przerwa),
                })
        wynik.append({
            'data': dzien,
            'nazwa': dni_pelne[dzien.weekday()],
            'dzisiaj': dzien == date.today(),
            'przeszly': dzien < date.today(),
            'wpisy': wpisy,
        })
    return wynik


def _uniewaznij_dostepnosc():
    """Podbija wersję cache'u tygodnia dostępności — wywoływane po każdej zmianie
    dostępności / lekcji, żeby panel „Kalendarz dostępności” pokazał świeże dane."""
    cache.set('dost_ver', int(cache.get('dost_ver', 1)) + 1, None)


def _kontekst_dostepnosci(request):
    """Tydzień (pon–nd) do panelu „Kalendarz dostępności” w Uczniowie — wybór przez ?rok=&miesiac=&dzien=."""
    dzis = timezone.localdate()
    try:
        start = date(
            int(request.GET.get('rok') or dzis.year),
            int(request.GET.get('miesiac') or dzis.month),
            int(request.GET.get('dzien') or dzis.day),
        )
    except ValueError:
        start = dzis
    poniedzialek = start - timedelta(days=start.weekday())
    dni = [poniedzialek + timedelta(days=i) for i in range(7)]
    klucz = None if 'test' in sys.argv else f'dostepnosc_tydzien_{cache.get("dost_ver", 1)}_{poniedzialek}'
    wynik = cache.get(klucz) if klucz else None
    if wynik is None:
        wynik = {
            'tydzien_dostepnosci': dostepnosci_tygodnia(dni),
            'zakres_tygodnia': f'{poniedzialek:%d.%m} – {dni[-1]:%d.%m.%Y}',
            'poprzedni_tydzien': poniedzialek - timedelta(days=7),
            'nastepny_tydzien': poniedzialek + timedelta(days=7),
        }
        if klucz:
            cache.set(klucz, wynik, 60)
    return wynik

@login_required
def godziny_zakresu(request):
    """AJAX (r21 pkt 2): godziny wolne we WSZYSTKICH pasujących dniach zakresu od–do
    (przecięcie wolnych godzin ze wszystkich tygodni) — filtr listy godzin w 🔁."""
    if not (czy_szef(request.user) or czy_koordynator(request.user) or getattr(request.user, 'nauczyciel_id', None)):
        return JsonResponse({'blad': 'Brak uprawnień.'}, status=403)
    try:
        nauczyciel = Nauczyciel.objects.get(pk=int(request.GET.get('nauczyciel', '')), aktywny=True)
    except (ValueError, Nauczyciel.DoesNotExist):
        return JsonResponse({'godziny': []})
    try:
        dzien_tyg = int(request.GET.get('dzien', ''))
        od = date.fromisoformat(request.GET.get('od', ''))
        do = date.fromisoformat(request.GET.get('do', ''))
    except ValueError:
        return JsonResponse({'godziny': []})
    if do < od:
        od, do = do, od
    do = min(do, od + timedelta(days=370))
    uczen_txt = request.GET.get('uczen', '')
    pomijaj = int(uczen_txt) if uczen_txt.isdigit() else None
    wspolne = None
    d = od
    while d <= do:
        if d.weekday() == dzien_tyg:
            godz = set(wolne_godziny_nauczyciela(nauczyciel, d, pomijaj_uczen_id=pomijaj))
            wspolne = godz if wspolne is None else (wspolne & godz)
            if not wspolne:
                break
        d += timedelta(days=1)
    dni_cyk = sorted({t.data_od.weekday() for t in Dostepnosc.objects.filter(nauczyciel=nauczyciel, cykliczny=True)})
    return JsonResponse({'godziny': sorted(wspolne or []), 'dzien': dzien_tyg, 'dni_cykliczne': dni_cyk})

@login_required
def korepetytorzy_dane(request):
    """AJAX: zwraca listę aktywnych korepetytorów dla przedmiotu i poziomu.
    Gdy podano datę i godzinę 1. lekcji — tylko tych, którzy zaznaczyli ten termin w kalendarzu."""
    if (
        getattr(request.user, 'nauczyciel_id', None)
        and str(request.user.nauczyciel_id) != request.GET.get('nauczyciel', '')
    ):
        return JsonResponse({'blad': 'Brak uprawnień.'}, status=403)
    przedmiot = request.GET.get('przedmiot', '')
    poziom = request.GET.get('poziom', '')
    data_txt = request.GET.get('data', '')
    godzina_txt = request.GET.get('godzina', '')
    # tryb wolnych godzin JEDNEGO nauczyciela w konkretnym dniu (kreator lekcji cyklicznej)
    nauczyciel_id = request.GET.get('nauczyciel', '')
    uczen_id_txt = request.GET.get('uczen', '')
    pomijaj_uczen_id = int(uczen_id_txt) if uczen_id_txt.isdigit() else None

    if nauczyciel_id and data_txt:
        try:
            dzien_tmp = date.fromisoformat(data_txt)
        except ValueError:
            dzien_tmp = None
        if dzien_tmp:
            nt = Nauczyciel.objects.filter(pk=nauczyciel_id).first()
            if nt:
                # dni tygodnia, w których nauczyciel w ogóle pracuje (kolejne 60 dni)
                dni_pracy = set()
                for termin in Dostepnosc.objects.filter(
                    nauczyciel=nt,
                    data_od__lt=date.today() + timedelta(days=60),
                    data_do__gte=date.today(),
                ):
                    d = max(termin.data_od, date.today())
                    koniec = min(termin.data_do, date.today() + timedelta(days=60))
                    while d <= koniec:
                        dni_pracy.add(d.weekday())
                        d += timedelta(days=1)
                dni_pracy = sorted(dni_pracy)
                dni_cykliczne = sorted({
                    t.data_od.weekday()
                    for t in Dostepnosc.objects.filter(nauczyciel=nt, cykliczny=True, data_od__gte=date.today())
                })
                godziny = wolne_godziny_nauczyciela(nt, dzien_tmp, pomijaj_uczen_id=pomijaj_uczen_id)
                if not godziny:
                    for i in range(1, 9):
                        godziny += wolne_godziny_nauczyciela(
                            nt, dzien_tmp + timedelta(weeks=i), pomijaj_uczen_id=pomijaj_uczen_id,
                        )
                    godziny = sorted(set(godziny))
                return JsonResponse({
                    'godziny': [{'godzina': h} for h in godziny],
                    'data': dzien_tmp.isoformat(),
                    'dzien_nazwa': DNI_TYGODNIA[dzien_tmp.weekday()],
                    'dni_pracy': dni_pracy,
                    'dni_cykliczne': dni_cykliczne,
                })
            return JsonResponse({'godziny': []})
    if not przedmiot or not poziom:
        return JsonResponse({'korepetytorzy': []})
    poziom_nauczyciela = {
        'podstawowka': 'podstawowka',
        'podstawówka': 'podstawowka',
        'srednia podstawa': 'srednia podstawa',
        'srednia rozszerzenie': 'srednia rozszerzenie',
        'studia': 'studia',
    }.get(poziom, poziom)
    szukane_poziomy = (poziom_nauczyciela,)

    dzien = None
    godzina = None
    if data_txt:
        try:
            dzien = date.fromisoformat(data_txt)
        except ValueError:
            dzien = None
    if godzina_txt:
        try:
            godzina = datetime.strptime(godzina_txt, '%H:%M').time()
        except ValueError:
            godzina = None
    korepetytorzy = []
    # tryb GODZINY: dla przedmiotu/poziomu/daty zwracamy dostępne godziny lekcji (z przerwami)
    tryb = request.GET.get('tryb', '')
    nauczyciele_akt = list(Nauczyciel.objects.filter(aktywny=True).prefetch_related('przedmioty').order_by('nazwisko', 'imie'))
    # dane dnia (dostępność, przerwy, lekcje) zbiorczo dla wszystkich K — 4 zapytania zamiast ~3 na K
    bulk = _dane_dnia_bulk(nauczyciele_akt, dzien) if dzien else None
    if tryb == 'godziny' and dzien:
        # te same zasady co walidacja formularza (wolne_godziny_nauczyciela):
        # dostępność + kolizje z lekcjami + przerwy — lista nigdy nie „kłamie”
        godziny_wynik = []
        for n in nauczyciele_akt:
            pasuje_przedmiot = any(
                p.przedmiot == przedmiot and p.poziom in szukane_poziomy
                for p in n.przedmioty.all()
            )
            if not pasuje_przedmiot:
                continue
            zakresy, przerwa, starty, zajete = bulk[n.id]
            for godzina_txt in _wolne_z_danych(dzien, zakresy, przerwa, starty, zajete):
                godziny_wynik.append({'godzina': godzina_txt, 'korepetytor': f'{n.imie} {n.nazwisko}'})
        godziny_wynik = sorted(godziny_wynik, key=lambda g: (g['godzina'], g['korepetytor']))
        return JsonResponse({'godziny': godziny_wynik})
    for n in nauczyciele_akt:
        pasuje_przedmiot = any(
            p.przedmiot == przedmiot and p.poziom in szukane_poziomy
            for p in n.przedmioty.all()
        )
        if not pasuje_przedmiot:
            continue
        if dzien and godzina:
            # lekcja (60 min) musi mieścić się w zakresie dostępności nauczyciela
            # i nie kolidować z lekcjami ani okienkiem przerwy po nich
            zakresy, przerwa, starty, zajete = bulk[n.id]
            wolne = _wolne_z_danych(dzien, zakresy, przerwa, starty, zajete)
            if datetime.combine(dzien, godzina).strftime('%H:%M') not in wolne:
                continue
        elif dzien:
            # sama data (bez godziny): tylko korepetytorzy, którzy tego dnia mają zaznaczone godziny
            if not bulk[n.id][0]:
                continue
        korepetytorzy.append({'nazwa': f'{n.imie} {n.nazwisko}', 'id': n.id})
    return JsonResponse({'korepetytorzy': korepetytorzy})

@login_required
def uczniowie(request):
    """Zakładka uczniowie: lista, formularz dodawania i dostępność nauczycieli.
    Zwykły pracownik widzi tylko uczniów, których sam umówił.
    Konto nauczyciela nie ma tu wstępu (widzi tylko swój kalendarz)."""
    if getattr(request.user, 'nauczyciel_id', None):
        raise PermissionDenied
    dost = _kontekst_dostepnosci(request)
    if czy_szef(request.user) or czy_koordynator(request.user):
        uczniowie_lista = list(Uczen.objects.all())
    else:
        uczniowie_lista = list(Uczen.objects.filter(umowil=request.user))
    wybrany_przedmiot = request.POST.get('przedmiot') if request.method == 'POST' else None
    wybrany_poziom = request.POST.get('poziom') if request.method == 'POST' else None

    if request.method == 'POST' and 'wybierz_przedmiot' in request.POST:
        form = FormularzUcznia(
            initial={'przedmiot': wybrany_przedmiot, 'poziom': wybrany_poziom},
            przedmiot=wybrany_przedmiot,
            poziom=wybrany_poziom,
        )
        return render(request, 'konta/uczniowie.html', {
            'form': form,
            'uczniowie': uczniowie_lista,
            'dost': dost,
        })

    form = FormularzUcznia(request.POST or None, przedmiot=wybrany_przedmiot, poziom=wybrany_poziom)

    if request.method == 'POST':
        # Krok 5 na POST: tylko korepetytorzy faktycznie wolni o wybranej dacie+godzinie
        # (wysłana wartość zostaje na liście, żeby walidacja mogła pokazać dokładny komunikat)
        try:
            dzien_post = date.fromisoformat(request.POST.get('data_pierwszej_lekcji', ''))
            godz_post = datetime.strptime(request.POST.get('godzina_pierwszej_lekcji', ''), '%H:%M').time()
            start_post = datetime.combine(dzien_post, godz_post)
        except (ValueError, TypeError):
            start_post = None
        if start_post:
            wybrany = request.POST.get('korepetytor', '')
            wolni = []
            for wartosc, _etykieta in list(form.fields['korepetytor'].choices):
                if not wartosc:
                    continue
                nn = nauczyciel_z_korepetytora(wartosc)
                if nn and nauczyciel_wolny_o(nn, start_post.date(), start_post):
                    wolni.append((wartosc, wartosc))
                elif wartosc == wybrany:
                    wolni.append((wartosc, wartosc))
            if wolni:
                form.fields['korepetytor'].choices = [('', '— wybierz korepetytora —')] + wolni

    if request.method == 'POST' and form.is_valid():
        uczen = form.save(commit=False)
        uczen.pierwsza_lekcja = form.cleaned_data['pierwsza_lekcja']
        # ochrona przed podwójnym kliknięciem „Dodaj ucznia” (PRZED walidacją terminu —
        # drugi raz ten sam slot kolidowałby już z lekcją zapisaną przez pierwsze kliknięcie):
        # ten sam uczeń (imię + nazwisko + telefon) wysłany drugi raz w ciągu 15 s = duplikat
        tel_guard = _tel_norm(uczen.telefon_glowny)
        klucz_dwuklik = (
            f'dodano_ucznia_{request.session.session_key or request.user.id}_'
            f'{(uczen.imie_ucznia or "").strip().lower()}_'
            f'{(uczen.nazwisko_rodzica or "").strip().lower()}_{tel_guard}'
        )
        ostatnie_dodanie = cache.get(klucz_dwuklik)
        if ostatnie_dodanie and (timezone.now() - ostatnie_dodanie).total_seconds() < 15:
            messages.info(
                request,
                'Ten uczeń został już dodany przed chwilą (podwójne kliknięcie) — nie tworzę duplikatu.',
            )
            return redirect('uczniowie')
        cache.set(klucz_dwuklik, timezone.now(), 30)
        # nauczyciel musi być wolny: zakres + brak kolizji z lekcjami i przerwami
        nauczyciel = nauczyciel_z_korepetytora(uczen.korepetytor)
        start_dt = timezone.localtime(uczen.pierwsza_lekcja).replace(tzinfo=None)
        teraz_lokal = timezone.localtime().replace(tzinfo=None)
        if start_dt.date() == timezone.localdate() and start_dt < teraz_lokal:
            messages.error(
                request,
                f'Nie można umówić lekcji w przeszłości ({start_dt:%d.%m.%Y %H:%M}) '
                '- wybierz godzinę późniejszą niż teraz.',
            )
            return render(request, 'konta/uczniowie.html', {
                'form': form,
                'uczniowie': uczniowie_lista,
                'dost': dost,
            })
        if nauczyciel and not nauczyciel_wolny_o(nauczyciel, start_dt.date(), start_dt):
            # dokładna przyczyna: poza zakresem / kolizja / przerwa dnia
            koniec_lekcji = start_dt + timedelta(minutes=GODZINA_LEKCJI)
            w_zakresie = any(
                s <= start_dt and koniec_lekcji <= e
                for s, e in _zakresy_dnia(nauczyciel, start_dt.date())
            )
            if not w_zakresie:
                powod = ('ta godzina nie mieści się w jego zaznaczonych godzinach tego dnia '
                         '— otwórz jego „Mój tydzień” i sprawdź, czy dzień jest dobry')
            elif kolizja_lekcji_nauczyciela(nauczyciel, start_dt.date(), start_dt):
                powod = 'koliduje z jego inną lekcją (albo przerwą po niej)'
            elif godzina_w_przerwie(nauczyciel, start_dt.date(), start_dt.time()):
                powod = ('wypada w przerwie między jego lekcjami tego dnia '
                         '— sprawdź jego „Mój tydzień” i wybierz godzinę obok przerwy')
            else:
                powod = 'ta godzina wykracza poza jego godziny pracy (poza siatką dostępnych godzin) — sprawdź „Mój tydzień”'
            messages.error(
                request,
                f'{uczen.korepetytor} nie może przyjąć lekcji {start_dt:%d.%m.%Y} o {start_dt:%H:%M} '
                f'— {powod}. Wybierz godzinę z listy dostępnych (Krok 4) i korepetytora z listy (Krok 5).',
            )
            return render(request, 'konta/uczniowie.html', {
                'form': form,
                'uczniowie': uczniowie_lista,
                'dost': dost,
            })
        for _t in (uczen.telefon_glowny, uczen.telefon_dodatkowy):
            _o = _ostrzez_telefon(_t)
            if _o:
                messages.warning(request, _o)
        uczen.kto_umowil = request.user.get_full_name() or request.user.username
        uczen.umowil = request.user
        # ostrzeżenie o duplikacie: najpierw imię+nazwisko, potem telefon / e-mail
        for _m in _ostrzez_duplikat(uczen.imie_ucznia, uczen.nazwisko_rodzica, uczen.telefon_glowny, uczen.email_glowny):
            messages.warning(request, _m)
        tel = (uczen.telefon_glowny or '').strip()
        mail = (uczen.email_glowny or '').strip()
        if tel not in ('', '-'):
            tel_norm = _tel_norm(tel)
            inny_tel = next(
                (u for u in Uczen.objects.filter(zakonczona=False)
                 if tel_norm not in ('', '+') and _tel_norm(u.telefon_glowny) == tel_norm),
                None,
            )
            if inny_tel:
                messages.warning(
                    request,
                    f'Uwaga: telefon {tel} jest już w bazie — uczeń {inny_tel.imie_ucznia} {inny_tel.nazwisko_rodzica}. '
                    'Sprawdź, czy to nie ten sam uczeń (duplikat).',
                )
        if mail not in ('', '-'):
            inny_mail = Uczen.objects.filter(email_glowny__iexact=mail, zakonczona=False).first()
            if inny_mail:
                messages.warning(
                    request,
                    f'Uwaga: e-mail {mail} jest już w bazie — uczeń {inny_mail.imie_ucznia} {inny_mail.nazwisko_rodzica}. '
                    'Sprawdź, czy to nie ten sam uczeń (duplikat).',
                )
        # link Meet nauczyciela zapisujemy przy uczniu (jeśli uczen nie ma własnego)
        if not uczen.link_meet and nauczyciel and nauczyciel.link_meet:
            uczen.link_meet = nauczyciel.link_meet
        blad_wyscigu = False
        with transaction.atomic():  # uczeń + lekcja + blokada godziny w jednej transakcji
            uczen.save()  # zapis NAJPIERW — transakcja łapie blokadę bazy przed ponownym sprawdzeniem slotu
            if nauczyciel:
                # blokada wyścigu dwóch setterów: blokujemy sloty dnia K i ponownie sprawdzamy wolność
                Dostepnosc.objects.select_for_update().filter(nauczyciel=nauczyciel, data_od=start_dt.date()).exists()
                if not nauczyciel_wolny_o(nauczyciel, start_dt.date(), start_dt):
                    blad_wyscigu = True
                    transaction.set_rollback(True)  # cofamy zapis ucznia z tej transakcji
            if not blad_wyscigu:
                # 1. lekcja dostaje rekord i blokade u korepetytora — inaczej kolejny uczeń
                # moglby zostac umowiony na ta sama godzine (karta ucznia sama w sobie nie blokuje terminu)
                Lekcja.objects.get_or_create(uczen=uczen, data=uczen.pierwsza_lekcja, defaults={'stawka': nauczyciel.stawka_dla(uczen.przedmiot, uczen.poziom) if nauczyciel else None})
                if nauczyciel:
                    start_czas = timezone.localtime(uczen.pierwsza_lekcja).time()
                    Dostepnosc.objects.get_or_create(
                        nauczyciel=nauczyciel,
                        data_od=start_dt.date(),
                        data_do=start_dt.date(),
                        godzina_od=start_czas,
                        godzina_do=(datetime.combine(date(2000, 1, 1), start_czas) + timedelta(minutes=GODZINA_LEKCJI)).time(),
                    )
                _uniewaznij_dostepnosc()
        if blad_wyscigu:
            messages.error(
                request,
                f'{uczen.korepetytor} nie może przyjąć lekcji {start_dt:%d.%m.%Y} o {start_dt:%H:%M} '
                '— ten termin został właśnie zajęty przez inną osobę. Wybierz inną godzinę.',
            )
            return render(request, 'konta/uczniowie.html', {
                'form': form,
                'uczniowie': uczniowie_lista,
                'dost': dost,
            })
        messages.success(request, 'Uczeń został dodany do systemu.')
        zaloguj_zmiane(
            request.user, 'dodano_ucznia',
            f'{uczen.imie_ucznia} {uczen.nazwisko_rodzica} — {uczen.przedmiot} ({uczen.poziom}), korepetytor: {uczen.korepetytor}, '
            f'1. lekcja: {timezone.localtime(uczen.pierwsza_lekcja):%d.%m.%Y %H:%M}.',
            uczen,
        )
        def _powiadomienia():
            wyslij_powiadomienie_o_uczniu(request, uczen)
            wyslij_powiadomienie_nauczycielowi(request, uczen)
            wyslij_discord_pierwsza_lekcja(request, uczen)
            wyslij_potwierdzenie_rodzicowi(request, uczen)
        if 'test' in sys.argv:
            _powiadomienia()
        else:
            import threading
            threading.Thread(target=_powiadomienia, daemon=True).start()
        if (uczen.email_glowny or '').strip() not in ('', '-'):
            messages.info(
                request,
                'Do rodzica wysłano potwierdzenie zapisu: termin 1. lekcji'
                + (' i link Meet.' if uczen.link_meet else ' (link Meet poleci osobno, gdy korepetytor go zapisze).'),
            )
        elif (uczen.email_glowny or '').strip() == '-':
            messages.info(
                request,
                'W polu e-mail jest wpisane „-” — nie wysłano potwierdzenia do rodzica. '
                'Jeśli rodzic ma adres e-mail, wpisz go w edycji ucznia.',
            )
        else:
            messages.info(
                request,
                'Nie wysłano potwierdzenia do rodzica — brak adresu e-mail (wpisz adres lub „-” w edycji ucznia).',
            )
        return redirect('uczniowie')

    return render(request, 'konta/uczniowie.html', {
        'form': form,
        'uczniowie': uczniowie_lista,
        'dost': dost,
    })

@login_required
def edytuj_ucznia(request, uczen_id):
    """Edycja danych ucznia: admin może edytować każdego, pracownik — tylko swoich.
    Do tego zarządzanie dodatkowymi przedmiotami ucznia (wielu korepetytorów)."""
    uczen = get_object_or_404(Uczen, pk=uczen_id)
    if not czy_szef(request.user) and not czy_koordynator(request.user) and uczen.umowil_id != request.user.id:
        raise PermissionDenied

    # fanpage może zaznaczać TYLKO szef (prowizja 10 zł liczy się od tego checkboxa)
    if request.method == 'POST' and 'przelacz_fanpage' in request.POST:
        if not czy_szef(request.user):
            raise PermissionDenied
        uczen.na_fanpage = not uczen.na_fanpage
        uczen.save(update_fields=['na_fanpage'])
        zaloguj_zmiane(
            request.user, 'zmiana_fanpage',
            f'{uczen.imie_ucznia} {uczen.nazwisko_rodzica} — przerzucony na fanpage: {"TAK" if uczen.na_fanpage else "NIE"}.',
            uczen,
        )
        messages.success(
            request,
            f'{uczen.imie_ucznia} {uczen.nazwisko_rodzica}: fanpage {"zaznaczony" if uczen.na_fanpage else "odznaczony"}.',
        )
        return redirect('edytuj_ucznia', uczen_id=uczen.id)

    # --- dodatkowe przedmioty ucznia: dodawanie ---
    if request.method == 'POST' and 'dodaj_przedmiot' in request.POST:
        form_przedmiotu = FormularzPrzedmiotuUcznia(request.POST, prefix='przedmiotdod')
        form_przedmiotu.ustaw_korepetytorow(
            request.POST.get('przedmiotdod-przedmiot'),
            request.POST.get('przedmiotdod-poziom'),
            request.POST.get('przedmiotdod-korepetytor'),
        )
        if form_przedmiotu.is_valid():
            przedmiot = form_przedmiotu.cleaned_data['przedmiot']
            poziom = form_przedmiotu.cleaned_data['poziom']
            korepetytor = form_przedmiotu.cleaned_data['korepetytor']
            # nie pozwalamy na duplikat: ten sam przedmiot+poziom już istnieje (główny lub dodatkowy)
            if (uczen.przedmiot == przedmiot and uczen.poziom == poziom) or \
               uczen.przedmioty_ucznia.filter(przedmiot=przedmiot, poziom=poziom).exists():
                messages.error(
                    request,
                    f'{uczen.imie_ucznia} uczy się już {przedmiot} ({poziom}) — nie można dodać drugi raz.',
                )
            else:
                nauczyciel = nauczyciel_z_korepetytora(korepetytor)
                link = ''
                if nauczyciel and nauczyciel.link_meet:
                    link = nauczyciel.link_meet
                # data + godzina 1. lekcji dla tego przedmiotu — od razu zajmuje grafik korepetytora
                try:
                    data_lekcji = form_przedmiotu.cleaned_data['data_pierwszej_lekcji']
                    godzina_txt = form_przedmiotu.cleaned_data['godzina_pierwszej_lekcji']
                    hh, mm = godzina_txt.split(':')
                    czas = time(int(hh), int(mm))
                    start_lekcji = datetime.combine(data_lekcji, czas)
                except (ValueError, TypeError, AttributeError, KeyError):
                    messages.error(request, 'Podaj datę i godzinę 1. lekcji dla tego przedmiotu.')
                    return redirect('edytuj_ucznia', uczen_id=uczen.id)
                if nauczyciel and not nauczyciel_wolny_o(nauczyciel, data_lekcji, start_lekcji):
                    messages.error(
                        request,
                        f'{korepetytor} nie może przyjąć lekcji {data_lekcji:%d.%m.%Y} o {start_lekcji:%H:%M} '
                        '— godzina nie mieści się w jego dostępności albo koliduje z inną lekcją/przerwą. '
                        'Wybierz wolną godzinę z listy.',
                    )
                    return redirect('edytuj_ucznia', uczen_id=uczen.id)
                karta = PrzedmiotUcznia.objects.create(
                    uczen=uczen,
                    przedmiot=przedmiot,
                    poziom=poziom,
                    korepetytor=korepetytor,
                    link_meet=link,
                )
                lekcja = None
                if nauczyciel:
                    data_aware = timezone.make_aware(start_lekcji)
                    lekcja, _ = Lekcja.objects.get_or_create(uczen=uczen, data=data_aware, przedmiot_karta=karta, defaults={'stawka': nauczyciel.stawka_dla(karta.przedmiot, karta.poziom) if nauczyciel else None})
                    Dostepnosc.objects.get_or_create(
                        nauczyciel=nauczyciel,
                        data_od=data_lekcji,
                        data_do=data_lekcji,
                        godzina_od=czas,
                        godzina_do=(datetime.combine(date(2000, 1, 1), czas) + timedelta(minutes=GODZINA_LEKCJI)).time(),
                    )
                # potwierdzenie do rodzica z DANYMI Z KARTY (przedmiot dodatkowy, nie główny)
                wyslij_potwierdzenie_rodzicowi(request, uczen, karta=karta, lekcja=lekcja)
                messages.success(
                    request,
                    f'Dodano przedmiot {przedmiot} ({poziom}) — korepetytor: {korepetytor}, '
                    f'1. lekcja {data_lekcji:%d.%m.%Y} o {start_lekcji:%H:%M} (grafik korepetytora zablokowany).',
                )
                return redirect('edytuj_ucznia', uczen_id=uczen.id)
        # formularz z błędami — pokaż z powrotem
        messages.error(request, 'Popraw dane w formularzu dodawania przedmiotu.')
        return redirect('edytuj_ucznia', uczen_id=uczen.id)

    # --- dodatkowe przedmioty ucznia: usuwanie ---
    if request.method == 'POST' and 'usun_przedmiot' in request.POST:
        # usuwanie przedmiotu = usuwanie zajęć ucznia u korepetytora — TYLKO szef
        if not czy_szef(request.user):
            raise PermissionDenied  
        karta_id = request.POST.get('przedmiot_ucznia_id')
        karta = PrzedmiotUcznia.objects.filter(pk=karta_id, uczen=uczen).first()
        if karta:
            # zwalniamy zablokowane godziny tego przedmiotu u jego korepetytora
            nauczyciel = nauczyciel_z_korepetytora(karta.korepetytor)
            if nauczyciel:
                for lekcja in Lekcja.objects.filter(uczen=uczen, przedmiot_karta=karta):
                    start = timezone.localtime(lekcja.data)
                    Dostepnosc.objects.filter(
                        nauczyciel=nauczyciel,
                        data_od=start.date(),
                        godzina_od=start.time(),
                    ).delete()
            # lekcje tego przedmiotu usuwamy razem z kartą (FK jest SET_NULL)
            Lekcja.objects.filter(uczen=uczen, przedmiot_karta=karta).delete()
            karta.delete()
            messages.success(request, f'Usunięto przedmiot {karta} wraz z jego lekcjami.')
        return redirect('edytuj_ucznia', uczen_id=uczen.id)

    if request.method == 'POST':
        # optimistic locking: dwie otwarte karty ucznia — druga nie nadpisze pierwszej
        wersja_post = request.POST.get('wersja_edycji')
        if wersja_post is not None:
            try:
                if int(wersja_post) != (uczen.wersja_edycji or 0):
                    messages.error(request, 'Ktoś inny edytował tego ucznia w międzyczasie — odśwież stronę (F5), przejrzyj zmiany i zapisz ponownie.')
                    return redirect('edytuj_ucznia', uczen_id=uczen.id)
            except (ValueError, TypeError):
                pass
        # przedmiot musi być taki, którego uczy wybrany korepetytor — takie samo sprawdzenie jak przy dodawaniu
        _k_txt = request.POST.get('korepetytor', '')
        _n = nauczyciel_z_korepetytora(_k_txt)
        _prz = request.POST.get('przedmiot', '')
        _poz = request.POST.get('poziom', '')
        if _n and _prz:
            _poz_n = POZIOM_UCZEN_NA_NAUCZYCIELA.get(_poz, _poz)
            if not PrzedmiotNauczyciela.objects.filter(nauczyciel=_n, przedmiot=_prz, poziom=_poz_n).exists():
                messages.error(
                    request,
                    f'Nie można zapisać: {_k_txt} nie uczy przedmiotu „{_prz}” ({_poz}) — wybierz przedmiot z listy tego korepetytora.',
                )
                return redirect('edytuj_ucznia', uczen_id=uczen.id)
        form = FormularzUcznia(
            request.POST,
            instance=uczen,
            przedmiot=request.POST.get('przedmiot'),
            poziom=request.POST.get('poziom'),
        )
        # obecny korepetytor musi zostać na liście, nawet jeśli nauczyciel jest już nieaktywny
        if uczen.korepetytor and uczen.korepetytor not in [w for w, _ in form.fields['korepetytor'].choices]:
            form.fields['korepetytor'].choices += [(uczen.korepetytor, uczen.korepetytor)]
        stary_korepetytor = uczen.korepetytor
        if form.is_valid():
            zapisany = form.save(commit=False)
            stary_termin = uczen.pierwsza_lekcja
            zapisany.pierwsza_lekcja = form.cleaned_data.get('pierwsza_lekcja') or uczen.pierwsza_lekcja
            zmienione = ', '.join(form.changed_data) or 'brak zmian'
            zaloguj_zmiane(request.user, 'edycja_ucznia', f'{zapisany.imie_ucznia} {zapisany.nazwisko_rodzica} — zmienione pola: {zmienione}.', zapisany)
            zapisany.wersja_edycji = (uczen.wersja_edycji or 0) + 1
            zapisany.save()
                        # ostrzezenie o duplikacie (telefon / e-mail juz w bazie)
            tel = (zapisany.telefon_glowny or '').strip()
            mail = (zapisany.email_glowny or '').strip()
            if tel not in ('', '-'):
                tel_norm = _tel_norm(tel)
                inny_tel = next(
                    (u for u in Uczen.objects.filter(zakonczona=False).exclude(pk=uczen.pk)
                     if tel_norm not in ('', '+') and _tel_norm(u.telefon_glowny) == tel_norm),
                    None,
                )
                if inny_tel:
                    messages.warning(
                        request,
                        f'Uwaga: telefon {tel} jest już w bazie — uczeń '
                        f'{inny_tel.imie_ucznia} {inny_tel.nazwisko_rodzica}. '
                        'Sprawdź, czy to nie ten sam uczeń (duplikat).',
                    )
            if mail not in ('', '-'):
                inny_mail = Uczen.objects.filter(
                    email_glowny__iexact=mail, zakonczona=False,
                ).exclude(pk=uczen.pk).first()
                if inny_mail:
                    messages.warning(
                        request,
                        f'Uwaga: e-mail {mail} jest już w bazie — uczeń '
                        f'{inny_mail.imie_ucznia} {inny_mail.nazwisko_rodzica}. '
                        'Sprawdź, czy to nie ten sam uczeń (duplikat).',
                    )
            # zmiana terminu 1. lekcji: przesuwamy GŁÓWNĄ lekcję ucznia (przedmiot główny)
                        # zmiana korepetytora: nowy K musi mieć wolne wszystkie terminy lekcji ucznia
            blad_terminu = False
            for _t in (zapisany.telefon_glowny, zapisany.telefon_dodatkowy):
                _o = _ostrzez_telefon(_t)
                if _o:
                    messages.warning(request, _o)
            if stary_korepetytor and stary_korepetytor.strip().lower() != (zapisany.korepetytor or '').strip().lower():
                nowy_n = nauczyciel_z_korepetytora(zapisany.korepetytor)
                if nowy_n:
                    kolizje = []
                    for lek in Lekcja.objects.filter(uczen=uczen, odwolana=False):
                        st = timezone.localtime(lek.data).replace(tzinfo=None)
                        if st.strftime('%H:%M') not in wolne_godziny_nauczyciela(nowy_n, st.date(), pomijaj_uczen_id=uczen.id):
                            kolizje.append(st)
                    if kolizje:
                        kolizje.sort()
                        kiedy = ', '.join(f'{k:%d.%m %H:%M}' for k in kolizje[:3])
                        messages.error(
                            request,
                            f'Nie można zmienić korepetytora na {zapisany.korepetytor} — nie ma wolnych terminów lekcji ucznia: {kiedy}. '
                            'Korepetytor zostaje bez zmian.',
                        )
                        zapisany.korepetytor = stary_korepetytor
                        zapisany.save(update_fields=['korepetytor'])
                        blad_terminu = True
            # i blokadę godziny u korepetytora — nowy termin musi być wolny
            nowy_termin = zapisany.pierwsza_lekcja
            if nowy_termin and stary_termin and nowy_termin != stary_termin:
                nauczyciel = nauczyciel_z_korepetytora(zapisany.korepetytor)
                nowy_start = timezone.localtime(nowy_termin).replace(tzinfo=None)
                etykieta = nowy_start.strftime('%H:%M')
                wolne = (
                    wolne_godziny_nauczyciela(nauczyciel, nowy_start.date(), pomijaj_uczen_id=uczen.id)
                    if nauczyciel else []
                )
                if nowy_start.time() < time(6, 0) or nowy_start.time() > time(20, 0):
                    messages.error(
                        request,
                        f'Nie można przesunąć lekcji na {nowy_start:%d.%m.%Y %H:%M} — lekcje zaczynają się 6:00–20:00 (koniec najpóźniej o 21:00). '
                        'Termin 1. lekcji został bez zmian.',
                    )
                    zapisany.pierwsza_lekcja = stary_termin
                    zapisany.save(update_fields=['pierwsza_lekcja'])
                    blad_terminu = True
                elif nauczyciel and etykieta not in wolne:
                    # odrzucamy nowy termin z dokładną przyczyną — stary zostaje bez zmian
                    koniec_lekcji = nowy_start + timedelta(minutes=GODZINA_LEKCJI)
                    w_zakresie = any(
                        s <= nowy_start and koniec_lekcji <= e
                        for s, e in _zakresy_dnia(nauczyciel, nowy_start.date())
                    )
                    if not w_zakresie:
                        powod = 'godzina poza jego zaznaczonymi godzinami tego dnia'
                    elif kolizja_lekcji_nauczyciela(nauczyciel, nowy_start.date(), nowy_start, pomijaj_uczen_id=uczen.id):
                        powod = 'koliduje z jego inną lekcją (albo przerwą po niej)'
                    elif godzina_w_przerwie(nauczyciel, nowy_start.date(), nowy_start.time(), uczen_id=uczen.id):
                        powod = 'wypada w przerwie między jego lekcjami tego dnia'
                    else:
                        powod = 'inna przyczyna — sprawdź jego „Mój tydzień”'
                    messages.error(
                        request,
                        f'Nie można przesunąć lekcji na {nowy_start:%d.%m.%Y %H:%M} — {powod}. '
                        'Termin 1. lekcji został bez zmian.',
                    )
                    zapisany.pierwsza_lekcja = stary_termin
                    zapisany.save(update_fields=['pierwsza_lekcja'])
                    blad_terminu = True
                else:
                    lekcja = (
                        Lekcja.objects.filter(uczen=uczen, przedmiot_karta__isnull=True)
                        .order_by('data').first()
                    )
                    if lekcja:
                        stara = timezone.localtime(lekcja.data)
                        if nauczyciel:
                            Dostepnosc.objects.filter(
                                nauczyciel=nauczyciel,
                                data_od=stara.date(),
                                godzina_od=stara.time(),
                            ).delete()
                        lekcja.data = nowy_termin
                        lekcja.save(update_fields=['data'])
                        if nauczyciel:
                            Dostepnosc.objects.get_or_create(
                                nauczyciel=nauczyciel,
                                data_od=nowy_start.date(),
                                data_do=nowy_start.date(),
                                godzina_od=nowy_start.time(),
                                godzina_do=(datetime.combine(date(2000, 1, 1), nowy_start.time()) + timedelta(minutes=GODZINA_LEKCJI)).time(),
                            )
                        zaloguj_zmiane(
                            request.user, 'przesunieto_lekcje',
                            f'{uczen.imie_ucznia} {uczen.nazwisko_rodzica} — lekcja przesunięta z edycji ucznia: '
                            f'{stara:%d.%m.%Y %H:%M} → {nowy_start:%d.%m.%Y %H:%M}.',
                            uczen,
                        )
                        messages.info(request, f'Przesunięto lekcję na {nowy_start:%d.%m.%Y %H:%M}.')
                        _uniewaznij_dostepnosc()
            # zmiana korepetytora: zwalniamy blokady godzin u poprzedniego
            if stary_korepetytor and stary_korepetytor.strip().lower() != (zapisany.korepetytor or '').strip().lower():
                stary = nauczyciel_z_korepetytora(stary_korepetytor)
                if stary:
                    for lekcja in Lekcja.objects.filter(uczen=uczen):
                        start = timezone.localtime(lekcja.data)
                        Dostepnosc.objects.filter(
                            nauczyciel=stary,
                            data_od=start.date(),
                            godzina_od=start.time(),
                        ).delete()
                nowy_n2 = nauczyciel_z_korepetytora(zapisany.korepetytor)
                if nowy_n2:
                    for lekcja in Lekcja.objects.filter(uczen=uczen, odwolana=False):
                        start = timezone.localtime(lekcja.data)
                        Dostepnosc.objects.get_or_create(
                            nauczyciel=nowy_n2,
                            data_od=start.date(),
                            data_do=start.date(),
                            godzina_od=start.time(),
                            godzina_do=(datetime.combine(date(2000, 1, 1), start.time()) + timedelta(minutes=GODZINA_LEKCJI)).time(),
                        )
                    _uniewaznij_dostepnosc()
                    messages.info(
                        request,
                        f'Zmieniono korepetytora na {zapisany.korepetytor} — zwolniono godziny u {stary_korepetytor} i zablokowano u nowego.',
                    )
                if zapisany.pierwsza_lekcja:
                    wyslij_discord_pierwsza_lekcja(request, zapisany)
            if blad_terminu:
                messages.warning(request, f'Dane ucznia {uczen.imie_ucznia} {uczen.nazwisko_rodzica} zostały zapisane, ALE lekcja/korepetytor NIE zostały zmienione — szczegóły w komunikacie wyżej.')
            else:
                messages.success(request, f'Dane ucznia {uczen.imie_ucznia} {uczen.nazwisko_rodzica} zostały zaktualizowane.')
            return redirect('lekcje')
    else:
        # czas LOKALNY (timezone.localtime) — UTC przesuwało godzinę o -1 przy każdym zapisie
        if uczen.pierwsza_lekcja:
            lok = timezone.localtime(uczen.pierwsza_lekcja)
            godzina = lok.strftime('%H:%M')
            data_pierwsza = lok.date()
        else:
            godzina = ''
            data_pierwsza = None
        form = FormularzUcznia(
            instance=uczen,
            przedmiot=uczen.przedmiot,
            poziom=uczen.poziom,
            initial={
                'data_pierwszej_lekcji': data_pierwsza,
                'godzina_pierwszej_lekcji': godzina,
            },
        )
        if uczen.korepetytor and uczen.korepetytor not in [w for w, _ in form.fields['korepetytor'].choices]:
            form.fields['korepetytor'].choices += [(uczen.korepetytor, uczen.korepetytor)]
        # w edycji lista godzin = wolne godziny korepetytora tego dnia + aktualna godzina ucznia
        if uczen.pierwsza_lekcja and uczen.korepetytor and data_pierwsza:
            nauczyciel = nauczyciel_z_korepetytora(uczen.korepetytor)
            if nauczyciel:
                wolne = wolne_godziny_nauczyciela(nauczyciel, data_pierwsza, pomijaj_uczen_id=uczen.id)
                if godzina and godzina not in wolne:
                    wolne = wolne + [godzina]
                form.fields['godzina_pierwszej_lekcji'].choices = [(h, h) for h in sorted(wolne)]

    return render(request, 'konta/edytuj_ucznia.html', {
        'form': form,
        'form_przedmiotu': FormularzPrzedmiotuUcznia(prefix='przedmiotdod'),
        'uczen': uczen,
        'przedmioty_ucznia': list(uczen.przedmioty_ucznia.all()),
        'moze_usuwac': czy_szef(request.user),
    })


# usun_ucznia
@login_required
@punkt_kontrolny('usun_ucznia_na_stale')
def usun_ucznia(request, uczen_id):
    """Usuwa ucznia wraz z jego lekcjami i zwalnia zablokowane godziny u korepetytora.
    TYLKO szef — koordynatorzy i osoby umawiające mogą edytować, ale nie usuwać."""
    uczen = get_object_or_404(Uczen, pk=uczen_id)
    if not czy_szef(request.user):
        raise PermissionDenied
    ma_historie = uczen.lekcje.exists() or uczen.wplaty.exists() or uczen.naleznosci.exists()
    if request.method == 'POST':
        imie = f'{uczen.imie_ucznia} {uczen.nazwisko_rodzica}'
        if uczen.zakonczona and ma_historie:
            messages.info(request, f'Uczeń {imie} jest już w Archiwum — trwałe usunięcie niemożliwe, bo ma zapisane lekcje/wpłaty (historia rozliczeń jest zachowana).')
            return redirect('archiwum')
        if ma_historie:
            # uczeń z historią (lekcje/wpłaty/należności) — tylko archiwizujemy,
            # kasowanie na zawsze niszczyłoby rozliczenia
            odwolane = zwolnij_blokady_ucznia(uczen)
            uczen.zakonczona = True
            uczen.zakonczona_kiedy = timezone.now()
            uczen.powod_archiwum = 'inne'
            uczen.powod_archiwum_inne = 'Usunięcie z listy przez szefa — dane zachowane w archiwum.'
            uczen.save(update_fields=['zakonczona', 'zakonczona_kiedy', 'powod_archiwum', 'powod_archiwum_inne'])
            zaloguj_zmiane(request.user, 'zakonczono_wspolprace', f'Uczeń {imie} — zarchiwizowany przy „usuwaniu” (ma lekcje/wpłaty; odwołano {odwolane} przyszłych lekcji).', uczen)
            messages.info(request, f'Uczeń {imie} ma lekcje lub wpłaty — trafił do Archiwum (nie został skasowany; odwołano {odwolane} przyszłych lekcji).')
        else:
            zwolnij_blokady_ucznia(uczen)
            zaloguj_zmiane(request.user, 'usunieto_ucznia', f'Uczeń {imie} — usunięty wraz z lekcjami.', uczen)
            uczen.delete()
            messages.success(request, f'Uczeń {imie} został usunięty wraz z lekcjami.')
        return redirect('lekcje')
    return render(request, 'konta/usun_ucznia.html', {'uczen': uczen, 'ma_historie': ma_historie})


@login_required
def archiwum_uczniow(request):
    """Zakładka archiwum: uczniowie ze zakończoną współpracą, z możliwością przywrócenia."""
    if getattr(request.user, 'nauczyciel_id', None):
        raise PermissionDenied
    if czy_szef(request.user) or czy_koordynator(request.user):
        uczniowie_lista = list(Uczen.objects.filter(zakonczona=True))
    else:
        uczniowie_lista = list(Uczen.objects.filter(umowil=request.user, zakonczona=True))
    fraza = (request.GET.get('szukaj') or '').strip().lower()
    if fraza:
        uczniowie_lista = [
            u for u in uczniowie_lista
            if fraza in u.imie_ucznia.lower()
            or fraza in u.nazwisko_rodzica.lower()
            or fraza in (u.korepetytor or '').lower()
            or fraza in u.przedmiot.lower()
        ]
    liczba_lekcji = {}
    for lekcja in Lekcja.objects.filter(uczen__in=uczniowie_lista):
        liczba_lekcji[lekcja.uczen_id] = liczba_lekcji.get(lekcja.uczen_id, 0) + 1
    for u in uczniowie_lista:
        u.liczba_lekcji = liczba_lekcji.get(u.id, 0)
    # zestawienie powodów archiwizacji (4f) — liczone na WSZYSTKICH uczniach z archiwum
    dzis = timezone.localdate()
    zestawienie = []
    for kod, etykieta in Uczen.POWODY_ARCHIWUM:
        qs = Uczen.objects.filter(zakonczona=True, powod_archiwum=kod)
        razem = qs.count()
        if razem:
            w_miesiacu = qs.filter(
                zakonczona_kiedy__year=dzis.year, zakonczona_kiedy__month=dzis.month,
            ).count()
            zestawienie.append({'kod': kod, 'etykieta': etykieta, 'razem': razem, 'w_miesiacu': w_miesiacu})
    starych = Uczen.objects.filter(zakonczona=True).exclude(
        powod_archiwum__in=[k for k, _ in Uczen.POWODY_ARCHIWUM],
    ).count()
    if starych:
        zestawienie.append({'kod': '', 'etykieta': 'bez powodu (stare archiwum)', 'razem': starych, 'w_miesiacu': 0})
    zestawienie_razem = sum(z['razem'] for z in zestawienie)

    """Zakładka archiwum: uczniowie ze zakończoną współpracą, zakończeni korepetytorzy
    i wyłączone konta pracowników — wszystko z możliwością przywrócenia. Aktywni się nie pokazują."""
    korepetytorzy_lista = list(Nauczyciel.objects.filter(aktywny=False).order_by('nazwisko', 'imie'))
    for n in korepetytorzy_lista:
        n.konto_uzytkownika = Pracownik.objects.filter(nauczyciel=n).first()  # powiązane konto (jeśli jest)
    pracownicy_lista = [
        u for u in Pracownik.objects.filter(is_active=False).order_by('username')
        if not u.nauczyciel
        and (u.stanowisko or '').strip().lower() != 'koordynator'
    ]
    koordynatorzy_lista = [
        u for u in Pracownik.objects.filter(is_active=False).order_by('username')
        if not u.nauczyciel
        and (u.stanowisko or '').strip().lower() == 'koordynator'
    ]
    return render(request, 'konta/archiwum.html', {
        'uczniowie': uczniowie_lista,
        'korepetytorzy': korepetytorzy_lista,
        'pracownicy': pracownicy_lista,
        'koordynatorzy': koordynatorzy_lista,
        'fraza': (request.GET.get('szukaj') or '').strip(),
        'czy_szef': czy_szef(request.user),
        'czy_koordynator': czy_koordynator(request.user),
        'zestawienie': zestawienie,
        'zestawienie_razem': zestawienie_razem,
        'miesiac_nazwa': MIESIACE[dzis.month - 1],
        'rok': dzis.year,
    })


# zakoncz_ucznia
@login_required
@punkt_kontrolny('zakoncz_wspolprace')
def zakoncz_ucznia(request, uczen_id):
    """Archiwizuje ucznia: znika z list bieżących, ale zostaje w archiwum (dane i lekcje nietknięte).
    TYLKO szef — koordynator i osoba umawiająca mogą tylko edytować, nie kończą współpracy."""
    uczen = get_object_or_404(Uczen, pk=uczen_id)
    if not czy_szef(request.user):
        raise PermissionDenied
    if request.method == 'POST':
        powod_surowe = request.POST.get('powod_archiwum', '').strip()
        powod = powod_surowe
        if powod not in dict(Uczen.POWODY_ARCHIWUM):
            powod = 'inne'  # zgodność wsteczna: brak powodu = „inne”
        inne = request.POST.get('powod_archiwum_inne', '').strip()
        if powod_surowe == 'inne' and not inne:
            # powód „inne” wymaga dopisku — bez opisu archiwizacja nie przechodzi
            messages.error(request, 'Przy powodzie „inne” wpisz dopisek (o co chodzi).')
            return render(request, 'konta/zakoncz_ucznia.html', {'uczen': uczen, 'powody': Uczen.POWODY_ARCHIWUM})
        odwolane = zwolnij_blokady_ucznia(uczen)
        uczen.zakonczona = True
        uczen.powod_archiwum = powod
        uczen.powod_archiwum_inne = inne
        uczen.zakonczona_kiedy = timezone.now()
        uczen.save(update_fields=['zakonczona', 'powod_archiwum', 'powod_archiwum_inne', 'zakonczona_kiedy'])
        etykieta = dict(Uczen.POWODY_ARCHIWUM).get(powod, powod)
        opis = (f'{uczen.imie_ucznia} {uczen.nazwisko_rodzica} — zakończono współpracę '
                f'(powód: {etykieta}' + (f' — {inne}' if inne else '') + f'), trafił do archiwum; odwołano {odwolane} przyszłych lekcji.')
        zaloguj_zmiane(request.user, 'zakonczono_wspolprace', opis, uczen)
        imie = f'{uczen.imie_ucznia} {uczen.nazwisko_rodzica}'
        messages.success(request, f'Współpraca z uczniem {imie} zakończona (powód: {etykieta}) — trafił do archiwum. Godziny u korepetytora zwolnione, odwołano {odwolane} przyszłych lekcji.')
        return redirect('lekcje')
    return render(request, 'konta/zakoncz_ucznia.html', {'uczen': uczen, 'powody': Uczen.POWODY_ARCHIWUM})


@login_required
def przywroc_ucznia(request, uczen_id):
    """Przywraca ucznia z archiwum na listę aktywnych."""
    uczen = get_object_or_404(Uczen, pk=uczen_id)
    if not czy_szef(request.user) and uczen.umowil_id != request.user.id:
        raise PermissionDenied
    uczen.zakonczona = False
    uczen.powod_archiwum = ''
    uczen.powod_archiwum_inne = ''
    uczen.zakonczona_kiedy = None
    uczen.save(update_fields=['zakonczona', 'powod_archiwum', 'powod_archiwum_inne', 'zakonczona_kiedy'])
    zaloguj_zmiane(request.user, 'przywrocono_ucznia', f'{uczen.imie_ucznia} {uczen.nazwisko_rodzica} — przywrócono z archiwum.', uczen)
    imie = f'{uczen.imie_ucznia} {uczen.nazwisko_rodzica}'
    # czyscimy znaczniki "przypomnienie wyslane" z czasow archiwum — inaczej
    # przypomnienia dla przyszlych lekcji nigdy by nie poszly
    PrzypomnienieLekcji.objects.filter(
        lekcja__uczen=uczen,
        lekcja__data__gte=timezone.now(),
    ).delete()
    odtworzone, pominięte_kolizje = odtworz_blokady_ucznia(uczen)
    komunikat = f'Uczeń {imie} przywrócony z archiwum.'
    if odtworzone:
        komunikat += f' Odtworzono {odtworzone} blokad godzin u korepetytora.'
    if pominięte_kolizje:
        komunikat += (
            f' UWAGA: {pominięte_kolizje} terminów pominięto — korepetytor ma już wtedy '
            'inną lekcję (sprawdź kalendarz ucznia i umów nowe godziny).'
        )
    messages.success(request, komunikat)
    messages.info(request, 'Pamiętaj: odwołane lekcje ucznia trzeba umówić od nowa w „Mój tydzień”.')
    return redirect('archiwum')


@login_required
@tylko_szef
def zakoncz_wspolprace(request, nauczyciel_id):
    """Kończy współpracę z korepetytorem: staje się nieaktywny, znika z list bieżących (dane zostają)."""
    nauczyciel = get_object_or_404(Nauczyciel, pk=nauczyciel_id)
    nazwa_n = f'{nauczyciel.imie} {nauczyciel.nazwisko}'.strip().lower()
    przyszle_lekcje = [
        l for l in Lekcja.objects.filter(data__gte=timezone.now(), odwolana=False).select_related('uczen')
        if lekcja_jest_u_nauczyciela(l, nazwa_n)
    ]
    if request.method == 'POST':
        if not nauczyciel.aktywny:
            messages.info(request, 'Współpraca z tym korepetytorem była już zakończona — nic nie zmieniam.')
            return redirect('archiwum')
        if przyszle_lekcje:
            uczniowie_txt = ', '.join(sorted({
                f'{l.uczen.imie_ucznia} {l.uczen.nazwisko_rodzica} ({timezone.localtime(l.data):%d.%m %H:%M})'
                for l in przyszle_lekcje
            }))
            messages.error(
                request,
                f'Korepetytor ma jeszcze {len(przyszle_lekcje)} przyszłych lekcji: {uczniowie_txt}. '
                'Najpierw przepnij uczniów do innego korepetytora, dopiero potem kończ współpracę.',
            )
            return redirect('archiwum')
        nauczyciel.aktywny = False
        nauczyciel.save(update_fields=['aktywny'])
        imie = f'{nauczyciel.imie} {nauczyciel.nazwisko}'
        messages.success(request, f'Zakończono współpracę z {imie} — korepetytor trafił do archiwum. Dane i godziny pozostają w bazie.')
        return redirect('archiwum')
    return render(request, 'konta/zakoncz_wspolprace.html', {
        'nauczyciel': nauczyciel,
        'przyszle_lekcje': przyszle_lekcje,
    })


@login_required
@tylko_szef
def przywroc_wspolprace(request, nauczyciel_id):
    """Przywraca korepetytora do współpracy."""
    nauczyciel = get_object_or_404(Nauczyciel, pk=nauczyciel_id)
    imie = f'{nauczyciel.imie} {nauczyciel.nazwisko}'
    if nauczyciel.aktywny:
        messages.info(request, f'Współpraca z {imie} nie była zawieszona — nic nie zmieniam.')
        return redirect('archiwum')
    nauczyciel.aktywny = True
    nauczyciel.save(update_fields=['aktywny'])
    nazwa_n = f'{nauczyciel.imie} {nauczyciel.nazwisko}'.strip().lower()
    odwolane = sum(
        1 for l in Lekcja.objects.filter(odwolana=True, data__gte=timezone.now()).select_related('uczen', 'przedmiot_karta')
        if lekcja_jest_u_nauczyciela(l, nazwa_n)
    )
    komunikat = f'Wznowiono współpracę z {imie}.'
    if odwolane:
        komunikat += f' Odwołane lekcje ({odwolane}) trzeba umówić ponownie.'
    messages.success(request, komunikat)
    return redirect('archiwum')


@login_required
def edytuj_uzytkownika(request, user_id):
    """Edycja konta: imię, nazwisko, email, telefon (bez hasła i roli).
    Dla korepetytora dodatkowo zarządzanie przedmiotami (dodaj / usuń / zmień stawkę).
    Szef i koordynator (edycja danych), ale koordynator nie edytuje kont adminów."""
    if not (czy_szef(request.user) or czy_koordynator(request.user)):
        raise PermissionDenied
    # koordynator nie edytuje kont adminów
    uzytkownik = get_object_or_404(Pracownik, pk=user_id)
    if not czy_szef(request.user) and uzytkownik.is_superuser:
        raise PermissionDenied
    nauczyciel = uzytkownik.nauczyciel
    # --- przedmioty korepetytora: dodawanie / aktualizacja stawki ---
    if request.method == 'POST' and nauczyciel and 'dodaj_przedmiot' in request.POST:
        przedmiot = request.POST.get('przedmiot', '')
        poziom = request.POST.get('poziom', '')
        stawka_txt = (request.POST.get('stawka', '') or '0').replace(',', '.')
        if przedmiot not in dict(PRZEDMIOTY) or poziom not in dict(POZIOMY_NAUCZYCIELA):
            messages.error(request, 'Wybierz przedmiot i poziom z listy.')
            return redirect('edytuj_uzytkownika', user_id=uzytkownik.id)
        try:
            stawka = Decimal(stawka_txt)
            if stawka <= 0:
                raise ValueError
        except (InvalidOperation, ValueError):
            messages.error(request, 'Stawka musi być liczbą większą od 0 (np. 100 lub 99,50).')
            return redirect('edytuj_uzytkownika', user_id=uzytkownik.id)
        istniejacy = PrzedmiotNauczyciela.objects.filter(
             nauczyciel=nauczyciel, przedmiot=przedmiot, poziom=poziom,
        ).first()
        _, stworzony = PrzedmiotNauczyciela.objects.update_or_create(
            nauczyciel=nauczyciel,
            przedmiot=przedmiot,
            poziom=poziom,
            defaults={'stawka': stawka},
        )
        if stworzony:
            messages.success(request, f'Dodano przedmiot {przedmiot} ({poziom}) — stawka {zl(stawka)} zł.')
        elif istniejacy is not None and istniejacy.stawka != stawka:
            # ten sam przedmiot+poziom drugi raz inną stawką — ostrzegamy, że nadpisujemy
            messages.warning(request, f'Przedmiot {przedmiot} ({poziom}) był już wpisany ze stawką {zl(istniejacy.stawka)} zł — nadpisano na {zl(stawka)} zł.')
        else:
            messages.success(request, f'Zaktualizowano stawkę: {przedmiot} ({poziom}) — {zl(stawka)} zł.')
        return redirect('edytuj_uzytkownika', user_id=uzytkownik.id)
    # --- przedmioty korepetytora: usuwanie ---
    if request.method == 'POST' and nauczyciel and 'usun_przedmiot' in request.POST:
        wiersz = PrzedmiotNauczyciela.objects.filter(
            pk=request.POST.get('przedmiot_id'), nauczyciel=nauczyciel,
        ).first()
        if wiersz:
            opis = f'{wiersz.przedmiot} ({wiersz.poziom})'
            nazwa_n = f'{nauczyciel.imie} {nauczyciel.nazwisko}'.strip()
            przyszle = Lekcja.objects.filter(
                odwolana=False, data__gte=timezone.now(), uczen__korepetytor__iexact=nazwa_n,
            ).filter(
                Q(przedmiot_karta__przedmiot=wiersz.przedmiot)
                | Q(przedmiot_karta__isnull=True, uczen__przedmiot=wiersz.przedmiot)
            )
            if przyszle.exists():
                uczniowie_txt = ', '.join(sorted({str(l.uczen) for l in przyszle[:10]}))
                messages.error(
                    request,
                    f'Nie usunięto przedmiotu {opis} — korepetytor ma z niego {przyszle.count()} przyszłe lekcje ({uczniowie_txt}). '
                    'Najpierw odwołaj lub przełóż te lekcje.',
                )
            else:
                wiersz.delete()
                messages.success(request, f'Usunięto przedmiot {opis}.')
        return redirect('edytuj_uzytkownika', user_id=uzytkownik.id)
    if request.method == 'POST' and nauczyciel and 'zapisz_discord_webhook' in request.POST:
        webhook = (request.POST.get('discord_webhook_url') or '').strip()
        ok = webhook == ''
        if webhook:
            ok = webhook.startswith('https://discord.com/api/webhooks/')
            ok = ok or webhook.startswith('https://discordapp.com/api/webhooks/')
        if not ok:
            msg = 'Adres webhooka wygląda niepoprawnie - skopiuj go z Discorda: '
            msg += 'Edytuj kanał > Integracje > Webhooki > Kopiuj adres webhooka.'
            messages.error(request, msg)
            return redirect('edytuj_uzytkownika', user_id=uzytkownik.id)
        nauczyciel.discord_webhook_url = webhook
        nauczyciel.save(update_fields=['discord_webhook_url'])
        zaloguj_zmiane(request.user, 'discord_webhook', 'zmiana webhooka Discorda')
        messages.success(request, 'Webhook Discorda zapisany.')
        return redirect('edytuj_uzytkownika', user_id=uzytkownik.id)
    if request.method == 'POST':
        stara_nazwa = ''
        if nauczyciel:
            stara_nazwa = f'{nauczyciel.imie} {nauczyciel.nazwisko}'.strip()
        # login (nazwa użytkownika) — można zmienić, ale musi być wolny; puste pole = bez zmiany
        nowy_login = request.POST.get('username', '').strip() or uzytkownik.username
        if not nowy_login:
            messages.error(request, 'Login (nazwa użytkownika) nie może być pusty.')
            return redirect('edytuj_uzytkownika', user_id=uzytkownik.id)
        if Pracownik.objects.filter(username__iexact=nowy_login).exclude(pk=uzytkownik.pk).exists():
            messages.error(request, f'Login „{nowy_login}” jest już zajęty — wybierz inny.')
            return redirect('edytuj_uzytkownika', user_id=uzytkownik.id)
        uzytkownik.username = nowy_login
        uzytkownik.first_name = request.POST.get('first_name', '').strip()
        uzytkownik.last_name = request.POST.get('last_name', '').strip()
        email = request.POST.get('email', '').strip()
        # e-mail opcjonalny: puste pole = zostaje obecny adres
        if email:
            uzytkownik.email = email
        uzytkownik.telefon = request.POST.get('telefon', '').strip()
        # hasło opcjonalne: puste pola = hasło zostaje bez zmian (przydatne gdy ktoś zapomniał)
        haslo1 = request.POST.get('haslo1', '')
        haslo2 = request.POST.get('haslo2', '')
        if haslo1 or haslo2:
            if haslo1 != haslo2:
                messages.error(request, 'Hasła nie są takie same — wpisz dwa razy identyczne.')
                return redirect('edytuj_uzytkownika', user_id=uzytkownik.id)
            try:
                validate_password(haslo1, uzytkownik)
            except ValidationError as e:
                messages.error(request, ' '.join(e.messages))
                return redirect('edytuj_uzytkownika', user_id=uzytkownik.id)
            uzytkownik.set_password(haslo1)
        uzytkownik.save()
        # korepetytor: synchronizujemy imię, nazwisko i e-mail na karcie nauczyciela;
        # przy zmianie imienia/nazwiska przepisujemy też nazwisko na kartach uczniów
        if nauczyciel:
            nauczyciel.imie = uzytkownik.first_name or uzytkownik.username
            nauczyciel.nazwisko = uzytkownik.last_name or uzytkownik.username
            nauczyciel.email = uzytkownik.email
            nauczyciel.save()
            nowa_nazwa = f'{nauczyciel.imie} {nauczyciel.nazwisko}'.strip()
            if stara_nazwa and stara_nazwa.lower() != nowa_nazwa.lower():
                Uczen.objects.filter(korepetytor__iexact=stara_nazwa).update(korepetytor=nowa_nazwa)
                PrzedmiotUcznia.objects.filter(korepetytor__iexact=stara_nazwa).update(korepetytor=nowa_nazwa)
        messages.success(request, f'Dane konta {uzytkownik.username} zostały zaktualizowane.')
        return redirect('uzytkownicy')
    return render(request, 'konta/edytuj_uzytkownika.html', {
        'uzytkownik': uzytkownik,
        'przedmioty': PRZEDMIOTY,
        'poziomy_nauczyciela': POZIOMY_NAUCZYCIELA,
                'discord_webhook_url': (
            nauczyciel.discord_webhook_url or '' if nauczyciel else ''
        ),
    })


# przelacz_konto
@login_required
@punkt_kontrolny('dezaktywuj_konto')
@tylko_szef
def przelacz_konto(request, user_id):
    """Dezaktywacja konta z potwierdzeniem: GET pokazuje „czy na pewno?”,
    POST wyłącza konto (is_active=False) — trafia do Archiwum, nie można się logować.
    Włączenie z powrotem tylko z Archiwum (przywroc_konto)."""
    uzytkownik = get_object_or_404(Pracownik, pk=user_id)
    if uzytkownik.id == request.user.id:
        messages.error(request, 'Nie możesz wyłączyć konta samemu sobie.')
        return redirect('uzytkownicy')
    # korepetytor z przyszłymi lekcjami — najpierw trzeba przepiąć uczniów do innego K
    przyszle_lekcje = []
    if uzytkownik.nauczyciel:
        nazwa_n = f'{uzytkownik.nauczyciel.imie} {uzytkownik.nauczyciel.nazwisko}'.strip().lower()
        przyszle_lekcje = [
            l for l in Lekcja.objects.filter(data__gte=timezone.now(), odwolana=False).select_related('uczen')
            if lekcja_jest_u_nauczyciela(l, nazwa_n)
        ]
    if request.method == 'POST':
        if przyszle_lekcje:
            uczniowie_txt = ', '.join(sorted({
                f'{l.uczen.imie_ucznia} {l.uczen.nazwisko_rodzica} ({timezone.localtime(l.data):%d.%m %H:%M})'
                for l in przyszle_lekcje
            }))
            messages.error(
                request,
                f'Korepetytor {uzytkownik.nauczyciel.imie} {uzytkownik.nauczyciel.nazwisko} ma jeszcze '
                f'{len(przyszle_lekcje)} przyszłych lekcji: {uczniowie_txt}. '
                'Najpierw przepnij uczniów do innego korepetytora (karta ucznia), dopiero potem dezaktywuj konto.',
            )
            return redirect('uzytkownicy')
        uzytkownik.is_active = False
        uzytkownik.save(update_fields=['is_active'])
        # konto korepetytora wyłączone -> jego karta też nieaktywna (inaczej "znika" bez śladu)
        if uzytkownik.nauczyciel_id:
            uzytkownik.nauczyciel.aktywny = False
            uzytkownik.nauczyciel.save(update_fields=['aktywny'])
        messages.info(
            request,
            f'Konto {uzytkownik.username} zostało dezaktywowane — trafiło do Archiwum '
            'i nie można się na nie zalogować. Przywrócisz je z poziomu Archiwum.',
        )
        return redirect('uzytkownicy')
    return render(request, 'konta/dezaktywuj_konto.html', {
        'uzytkownik': uzytkownik,
        'przyszle_lekcje': przyszle_lekcje,
    })


# przywroc_konto
@login_required
@punkt_kontrolny('przywroc_konto')
@tylko_szef
def przywroc_konto(request, user_id):
    """Przywraca konto z Archiwum: is_active=True — konto wraca do zakładki
    Użytkownicy z wszystkimi wcześniejszymi funkcjami i może się znów logować."""
    uzytkownik = get_object_or_404(Pracownik, pk=user_id)
    uzytkownik.is_active = True
    uzytkownik.save(update_fields=['is_active'])
    # konto korepetytora przywrócone -> karta znowu aktywna
    if uzytkownik.nauczyciel_id:
        uzytkownik.nauczyciel.aktywny = True
        uzytkownik.nauczyciel.save(update_fields=['aktywny'])
    messages.success(
        request,
        f'Konto {uzytkownik.username} zostało przywrócone — wróciło do zakładki Użytkownicy '
        'i można się na nie ponownie zalogować.',
    )
    return redirect('archiwum')

# usun_konto
@login_required
@punkt_kontrolny('usun_konto_na_stale')
@tylko_szef
def usun_konto(request, user_id):
    """Usuwa konto NA ZAWSZE — tylko szef/admin (koordynator nic nie usuwa).
    Nie można usunąć własnego konta."""
    uzytkownik = get_object_or_404(Pracownik, pk=user_id)
    if uzytkownik.id == request.user.id:
        messages.error(request, 'Nie możesz usunąć własnego konta.')
        return redirect('archiwum')
    if not czy_szef(request.user):
        raise PermissionDenied
    if request.method == 'POST':
        login = uzytkownik.username
        nauczyciel = uzytkownik.nauczyciel
        uzytkownik.delete()
        # karta nauczyciela: usuwamy razem z kontem (przedmioty, stawki,
        # zaznaczone godziny znikną w kaskadzie) — żeby nie zostały "duchy"
        if nauczyciel:
            nauczyciel.delete()
        messages.success(request, f'Konto {login} zostało usunięte na stałe.')
        return redirect('archiwum')
    return render(request, 'konta/usun_konto.html', {'uzytkownik': uzytkownik})

@login_required
def pobierz_raport(request):
    """Raport zapłaconych płatności jako plik HTML do pobrania — tabela z kolumnami
    i siatką, jak na stronie Płatności. Szef i koordynator. Pobranie raportu też
    archiwizuje pozycje do historii (nie wracają do nieopłaconych)."""
    if not (czy_szef(request.user) or czy_koordynator(request.user)):
        raise PermissionDenied
    zaplaconi = list(Uczen.objects.filter(zaplacone=True, zakonczona=False))
    teraz = timezone.now()
    tresc = render_to_string('konta/raport_plik.html', {
        'pozycje': zaplaconi,
        'data_raportu': teraz.strftime('%d.%m.%Y %H:%M'),
        'odbiorca': '(pobranie pliku)',
    })
    # archiwizacja jak przy wysyłce mailem: pozycje do historii, nie do nieopłaconych
    for u in zaplaconi:
        u.zaplacone = False
        u.rozliczono_kiedy = teraz
        u.save(update_fields=['zaplacone', 'rozliczono_kiedy'])
    RaportPlatnosci.objects.create(
        zawartosc=tresc,
        email_odbiorcy='(pobranie pliku)',
        wyslal=request.user.get_full_name() or request.user.username,
    )
    odpowiedz = HttpResponse(tresc, content_type='text/html; charset=utf-8')
    odpowiedz['Content-Disposition'] = f'attachment; filename="raport_platnosci_{teraz:%Y-%m-%d_%H-%M}.html"'
    return odpowiedz


@login_required
def pobierz_raport_id(request, raport_id):
    """Pobiera zapisaną treść raportu płatności z historii. Nowe raporty to pliki HTML
    (tabela z siatką), stare (sprzed zmiany formatu) zostają jako zwykły .txt.
    Szef i koordynator."""
    if not (czy_szef(request.user) or czy_koordynator(request.user)):
        raise PermissionDenied
    raport = get_object_or_404(RaportPlatnosci, pk=raport_id)
    if raport.zawartosc.lstrip().startswith('<'):
        odpowiedz = HttpResponse(raport.zawartosc, content_type='text/html; charset=utf-8')
        odpowiedz['Content-Disposition'] = f'attachment; filename="raport_platnosci_{raport.id}.html"'
    else:
        odpowiedz = HttpResponse(raport.zawartosc, content_type='text/plain; charset=utf-8')
        odpowiedz['Content-Disposition'] = f'attachment; filename="raport_platnosci_{raport.id}.txt"'
    return odpowiedz


def reset_hasla(request):
    """Reset hasła z limitem prób: max 5 żądań w oknie 10 minut (ochrona przed
    spamowaniem maili) — potem blokada tylko do końca okna. Link w mailu jest
    robiony naszym generatorem (działa 3 dni nawet po zalogowaniu).
    Celowo bez @login_required — z tego widoku korzystają osoby niezalogowane."""
    from django.contrib.auth.views import PasswordResetView
    if request.method == 'POST':
        teraz = timezone.now().timestamp()
        okno = request.session.get('okno_resetu', 0)
        if not okno or teraz - okno >= OKNO_PROB_SEK:
            okno = teraz
            request.session['okno_resetu'] = okno
            request.session['proby_resetu'] = 0
        if request.session.get('proby_resetu', 0) >= 5:
            pozostalo = int((OKNO_PROB_SEK - (teraz - okno)) // 60) + 1
            messages.error(
                request,
                f'Zbyt wiele prób resetu hasła — spróbuj ponownie za ok. {pozostalo} min.',
            )
            return redirect('logowanie')
        request.session['proby_resetu'] = request.session.get('proby_resetu', 0) + 1
    return PasswordResetView.as_view(
        template_name='konta/reset_hasla.html',
        subject_template_name='konta/mail_reset_temat.txt',
        email_template_name='konta/mail_reset_tresc.txt',
        success_url='/reset-hasla/wyslane/',
        token_generator=token_generator_resetu,
    )(request)

def _link_przeterminowany(uidb64, token):
    """True, gdy link był prawidłowy, ale minęły 3 dni (PASSWORD_RESET_TIMEOUT).
    Fałszywy link zwraca False — wtedy pokazuje się zwykła strona błędu."""
    from django.conf import settings as ustawienia
    from django.utils.crypto import constant_time_compare
    from django.utils.http import base36_to_int, urlsafe_base64_decode
    try:
        uid = urlsafe_base64_decode(uidb64).decode()
        uzytkownik = Pracownik.objects.get(pk=uid)
        gen = token_generator_resetu
        if gen.check_token(uzytkownik, token):
            return False  # link wciąż ważny
        czesci = token.split('-')
        if len(czesci) != 2:
            return False
        try:
            ts = base36_to_int(czesci[0])
        except ValueError:
            return False
        # skrót musi się zgadzać — inaczej to fałszywy link, a nie przeterminowany
        for secret in [gen.secret, *gen.secret_fallbacks]:
            if constant_time_compare(
                gen._make_token_with_timestamp(uzytkownik, ts, secret), token
            ):
                break
        else:
            return False
        # dokładnie ten sam warunek czasowy co w check_token, tylko odwrócony
        return (gen._num_seconds(gen._now()) - ts) > ustawienia.PASSWORD_RESET_TIMEOUT
    except Exception:
        return False


class ResetHaslaPotwierdzWidok(PasswordResetConfirmView):
    """Jak wbudowany widok Django, ale gdy link minął (3 dni) —
    przekierowuje na osobną stronę „czas minął” zamiast pustego formularza.
    Nasz generator tokenów (bez last_login), więc link działa 3 dni mimo logowania."""

    token_generator = token_generator_resetu

    def dispatch(self, request, *args, **kwargs):
        uidb64 = kwargs.get('uidb64')
        token = kwargs.get('token')
        if uidb64 and token and _link_przeterminowany(uidb64, token):
            return redirect('reset_hasla_wygasl')
        return super().dispatch(request, *args, **kwargs)


def reset_hasla_wygasl(request):
    """Strona „czas minął” — link do ustawienia hasła był ważny 3 dni i wygasł."""
    return render(request, 'konta/reset_wygasl.html')

def _wielkanoc(rok):
    """Niedziela Wielkanocna (algorytm Meeusa)."""
    a = rok % 19
    b, c = divmod(rok, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    miesiac = (h + l - 7 * m + 114) // 31
    dzien = ((h + l - 7 * m + 114) % 31) + 1
    return date(rok, miesiac, dzien)


def _czy_swieto(d):
    """Czy dzień to święto (cykliczne zakresy takich dni nie obejmują)."""
    if (d.month, d.day) in {(1, 1), (1, 6), (5, 1), (5, 3), (8, 15), (11, 1), (11, 11), (12, 25), (12, 26)}:
        return True
    w = _wielkanoc(d.year)
    return d == w or d == w + timedelta(days=1)


def _koniec_wakacji(dzien):
    """Koniec wakacji 31.08 — bieżący rok, a jeśli już minął, następny."""
    rok = dzien.year if dzien <= date(dzien.year, 8, 31) else dzien.year + 1
    return date(rok, 8, 31)


def _rozszerz_cyklicznie(nauczyciel, dzien_data, start, koniec, okres=1):
    """Kopiuje cykliczne sloty zakresu [start, koniec) z dnia dzien_data co okres tygodni
    aż do końca wakacji (31.08). Zwraca liczbę nowo utworzonych terminów."""
    ostatni = _koniec_wakacji(dzien_data)
    krok = timedelta(days=7 * okres)
    zrodlo = list(Dostepnosc.objects.filter(
        nauczyciel=nauczyciel, data_od=dzien_data, cykliczny=True,
        godzina_od__gte=start, godzina_do__lte=koniec,
    ))
    if not zrodlo:
        return 0
    docelowe = []
    d = dzien_data + krok
    while d <= ostatni:
        if not _czy_swieto(d):  # cykliczne zakresy nie obejmują świąt (np. 1 stycznia)
            docelowe.append(d)
        d += krok
    if not docelowe:
        return 0
    istniejace = set(Dostepnosc.objects.filter(
        nauczyciel=nauczyciel, data_od__in=docelowe,
    ).values_list('data_od', 'godzina_od'))
    nowe = [
        Dostepnosc(
            nauczyciel=nauczyciel, data_od=d, data_do=d,
            godzina_od=s.godzina_od, godzina_do=s.godzina_do,
            cykliczny=True, cykliczny_okres=okres,
        )
        for d in docelowe for s in zrodlo
        if (d, s.godzina_od) not in istniejace
    ]
    if nowe:
        Dostepnosc.objects.bulk_create(nowe, ignore_conflicts=True)
    return len(nowe)

def _prosi_o_koordynatora(request, nauczyciel, dzien_data, akcja_txt, lekcje_txt='', dane=None, blad_txt=None):
    """Korepetytor (nie-szef) próbował ruszyć zajęcia — blokuje akcję (403)
    i zapisuje zgłoszenie dla koordynatora/szefa w zakładce Zgłoszenia.
    dane: opcjonalny słownik strukturalny akcji (podaje go kalendarz_dane),
    żeby koordynator mógł później ZATWIERDZIĆ zgłoszenie automatycznie."""
    kto = (request.user.get_full_name() or request.user.username).strip() or request.user.username
    tresc = (f'{kto} chce: {akcja_txt} — korepetytor {nauczyciel.imie} {nauczyciel.nazwisko}, '
             f'dzień {dzien_data:%d.%m.%Y}.')
    if lekcje_txt:
        tresc += f' Zajęcia w zakresie: {lekcje_txt}.'
    dane = dane or {}
    # blokada dubla: identyczne zgłoszenie (akcja + lekcja + treść) od tego samego
    # korepetytora, nadal aktywne (niezrealizowane) = dubel → nie zapisujemy drugi raz,
    # bez limitu czasu (do „zrealizowane” przez koordynatora)
    if dane.get('lekcja_id'):
        dubel = Zgloszenie.objects.filter(
            autor=request.user, zrealizowane=False,
            dane__akcja=dane.get('akcja'), dane__lekcja_id=dane.get('lekcja_id'),
            tresc=tresc,
        ).exists()
        if dubel:
            return JsonResponse({
                'blad': 'To zgłoszenie zostało już wysłane — poczekaj na zatwierdzenie przez koordynatora.',
            }, status=403)
    if dane.get('lekcja_id'):
        # nowe zgłoszenie dla tej samej lekcji ZASTĘPUJE sprzeczne poprzednie (identyczne = dubel wyżej)
        Zgloszenie.objects.filter(
            autor=request.user, zrealizowane=False,
            dane__akcja=dane.get('akcja'), dane__lekcja_id=dane.get('lekcja_id'),
        ).exclude(tresc=tresc).delete()
    Zgloszenie.objects.create(
        autor=request.user,
        kategoria='zajęcia',
        tresc=tresc,
        strona=f'/moj-tydzien/{nauczyciel.id}/?dzien={dzien_data.isoformat()}',
        dane=dane or {},
    )
    return JsonResponse({
        'blad': (blad_txt or 'Nie możesz tego zrobić samodzielnie — zgłoszenie wysłane do koordynatora.'),
    }, status=403)

@login_required
def kalendarz_dane(request, nauczyciel_id):
    """AJAX: przełącza godzinę lub zapisuje przerwę dnia i zwraca odświeżoną siatkę godzin."""
    nauczyciel = get_object_or_404(Nauczyciel, pk=nauczyciel_id)
    edycja = moze_edytowac_kalendarz(request.user, nauczyciel_id)
    if not edycja:
        return JsonResponse({'blad': 'Brak uprawnień do edycji.'}, status=403)
    if request.method != 'POST':
        return JsonResponse({'blad': 'Tylko POST.'}, status=405)

    try:
        dzien_data = date.fromisoformat(request.POST.get('dzien', ''))
    except ValueError:
        return JsonResponse({'blad': 'Nieprawidłowa data.'}, status=400)

    akcja = request.POST.get('akcja')
    komunikat = ''

    if akcja == 'przelacz_godzine':
        etykieta = request.POST.get('godzina', '')
        start = datetime.strptime(etykieta, '%H:%M').time()
        if start.minute != 0 or start < time(6, 0) or start > time(21, 0):
            return JsonResponse({'blad': 'Godziny pracy zaznaczasz tylko pelne: 6:00-21:00 (bez :30, nic przed 6:00).'}, status=400)
        koniec = (datetime.combine(date.today(), start) + timedelta(minutes=30)).time()
        slot = Dostepnosc.objects.filter(
            nauczyciel=nauczyciel,
            data_od=dzien_data,
            godzina_od=start,
            godzina_do=koniec,
        ).first()
        if slot:
            slot.delete()
            komunikat = f'Godzina {etykieta} — odznaczona tylko w tym dniu (cykl co tydzień zostaje).'
        else:
            # każda godzina od razu jako cykliczna: co tydzień do końca wakacji (31.08)
            Dostepnosc.objects.create(
                nauczyciel=nauczyciel,
                data_od=dzien_data,
                data_do=dzien_data,
                godzina_od=start,
                godzina_do=koniec,
                cykliczny=True,
                cykliczny_okres=1,
            )
            _rozszerz_cyklicznie(nauczyciel, dzien_data, start, koniec, okres=1)
            komunikat = (f'Godzina {etykieta} — dostępna co tydzień '
                         f'do {_koniec_wakacji(dzien_data):%d.%m.%Y}.')
    elif akcja == 'zapisz_przerwe':
        try:
            nowa_przerwa = int(request.POST.get('przerwa', 0))
        except (TypeError, ValueError):
            return JsonResponse({'blad': 'Nieprawidłowa wartość przerwy — podaj liczbę minut: 5, 10, 15 lub 30.'}, status=400)
        if nowa_przerwa not in (5, 10, 15, 30):
            return JsonResponse({'blad': f'Przerwa może wynosić tylko 5, 10, 15 lub 30 min (wpisano: {nowa_przerwa}).'}, status=400)
        # ostrzeżenie tylko względem lekcji TEGO korepetytora; odstęp = od KOŃCA jednej lekcji do POCZĄTKU następnej
        nazwa_n = f'{nauczyciel.imie} {nauczyciel.nazwisko}'.strip().lower()
        starty = sorted(
            timezone.localtime(l.data)
            for l in Lekcja.objects.filter(data__date=dzien_data, odwolana=False).select_related('uczen', 'przedmiot_karta')
            if lekcja_jest_u_nauczyciela(l, nazwa_n)
        )
        for a, b in zip(starty, starty[1:]):
            koniec_a = a + timedelta(minutes=GODZINA_LEKCJI)
            odstep = int((b - koniec_a).total_seconds() // 60)
            if nowa_przerwa > odstep:
                return JsonResponse({'blad': f'Przerwa {nowa_przerwa} min byłaby dłuższa niż odstęp między lekcjami tego korepetytora tego dnia ({a:%H:%M} kończy się {koniec_a:%H:%M}, następna {b:%H:%M} — odstęp {odstep} min). Wybierz krótszą przerwę.'}, status=400)
        PrzerwaDnia.objects.update_or_create(
            nauczyciel=nauczyciel,
            data=dzien_data,
            defaults={'minuty': nowa_przerwa},
        )
        komunikat = f'Przerwa {dzien_data:%d.%m.%Y}: {nowa_przerwa} min.'
    elif akcja == 'zaznacz_zakres':
        try:
            start = datetime.strptime(request.POST.get('od', ''), '%H:%M').time()
            koniec_zakresu = datetime.strptime(request.POST.get('do', ''), '%H:%M').time()
        except ValueError:
            return JsonResponse({'blad': 'Nieprawidłowy zakres godzin.'}, status=400)
        if start >= koniec_zakresu:
            return JsonResponse({'blad': '„Od” musi być wcześniejsze niż „do”.'}, status=400)
        if (datetime.combine(date(2000, 1, 1), koniec_zakresu)
                - datetime.combine(date(2000, 1, 1), start)) < timedelta(minutes=GODZINA_LEKCJI):
            return JsonResponse({'blad': f'Zakres krótszy niż jedna lekcja ({GODZINA_LEKCJI} min): {start:%H:%M}–{koniec_zakresu:%H:%M} — nic by się w nim nie zmieściło.'}, status=400)
        odznaczyc = request.POST.get('tryb') == 'odznacz'
        if not odznaczyc and dzien_data < timezone.localdate():
            return JsonResponse({'blad': 'Nie można dodawać godzin w przeszłości — wybierz dzień od dzisiaj w przód.'}, status=400)
        if not odznaczyc and (start.minute != 0 or koniec_zakresu.minute != 0
                               or start < time(6, 0) or koniec_zakresu > time(21, 0)):
            return JsonResponse({'blad': 'Zakres „od–do”: tylko pełne godziny, od 6:00 do 21:00 (bez :30, nic przed 6:00).'}, status=400)
        # zawsze co tydzień (bez opcji „nie” i „co 2 tygodnie”) — decyzja szefa
        cykliczny = not odznaczyc
        okres = 1
        kursor = datetime.combine(date(2000, 1, 1), start)
        koniec_dt = datetime.combine(date(2000, 1, 1), koniec_zakresu)
        sloty_zakresu = []
        while kursor < koniec_dt:
            koniec_slotu = min(kursor + timedelta(minutes=30), koniec_dt)
            sloty_zakresu.append((kursor.time(), koniec_slotu.time()))
            kursor = koniec_slotu
        # masowo: 1 zapytanie o sloty dnia zamiast pętli update_or_create/delete po każdym slocie
        sloty_set = set(sloty_zakresu)
        istniejace_dnia = {
            (t.godzina_od, t.godzina_do): t
            for t in Dostepnosc.objects.filter(nauczyciel=nauczyciel, data_od=dzien_data)
        }
        if odznaczyc:
            pks = [t.pk for klucz, t in istniejace_dnia.items() if klucz in sloty_set]
            if pks:
                Dostepnosc.objects.filter(pk__in=pks).delete()
        else:
            # flaga 🔁 dotyczy TYLKO tego zakresu — pozostałe zakresy dnia mogą mieć inną
            do_zapisu = []
            brakujace = []
            for s, e in sloty_zakresu:
                t = istniejace_dnia.get((s, e))
                if t is not None:
                    if t.data_do != dzien_data or t.cykliczny != cykliczny or t.cykliczny_okres != okres:
                        t.data_do = dzien_data
                        t.cykliczny = cykliczny
                        t.cykliczny_okres = okres
                        do_zapisu.append(t)
                else:
                    brakujace.append(Dostepnosc(
                        nauczyciel=nauczyciel,
                        data_od=dzien_data,
                        data_do=dzien_data,
                        godzina_od=s,
                        godzina_do=e,
                        cykliczny=cykliczny,
                        cykliczny_okres=okres,
                    ))
            for t in do_zapisu:
                t.save(update_fields=['data_do', 'cykliczny', 'cykliczny_okres'])
            if brakujace:
                Dostepnosc.objects.bulk_create(brakujace, ignore_conflicts=True)
        komunikat = (
            f'Godziny {start:%H:%M}–{koniec_zakresu:%H:%M} — odznaczono.'
            if odznaczyc else
            f'Godziny {start:%H:%M}–{koniec_zakresu:%H:%M} — oznaczono jako dostępne.'
        )
        if not odznaczyc:
            # pokaż, o której skończą się zajęcia w tym zakresie (rytm 60+przerwa od startu zakresu)
            krok_z = timedelta(minutes=GODZINA_LEKCJI + _przerwa_dnia(nauczyciel, dzien_data))
            sloty_r = _rytm_zakresu(
                datetime.combine(date(2000, 1, 1), start),
                datetime.combine(date(2000, 1, 1), koniec_zakresu),
                krok_z,
            )
            if sloty_r:
                ost = sloty_r[-1]
                koniec_zajec = ost + timedelta(minutes=GODZINA_LEKCJI)
                komunikat += (f' Ostatnia lekcja w tym zakresie: {ost:%H:%M}–{koniec_zajec:%H:%M}'
                              f' (zajęcia kończą się o {koniec_zajec:%H:%M}).')
        if cykliczny and not odznaczyc:
            # cykliczność od razu co tydzień aż do końca wakacji (31.08)
            _rozszerz_cyklicznie(nauczyciel, dzien_data, start, koniec_zakresu, okres=1)
            ostatni_dzien = _koniec_wakacji(dzien_data)
            liczba_tygodni = (ostatni_dzien - dzien_data).days // 7 + 1
            komunikat += (f' Zakres powtórzony co tydzień do {ostatni_dzien:%d.%m.%Y} '
                          f'({liczba_tygodni} tygodni z tym zakresem).')
    elif akcja == 'wklej_plan':
        try:
            zrodlo = date.fromisoformat(request.POST.get('zrodlo', ''))
        except ValueError:
            return JsonResponse({'blad': 'Nieprawidłowa data źródłowa.'}, status=400)
        if zrodlo == dzien_data:
            return JsonResponse({'blad': 'Dzień źródłowy i docelowy są takie same.'}, status=400)
        zrodlo_sloty = list(
            Dostepnosc.objects.filter(nauczyciel=nauczyciel, data_od=zrodlo)
        )
        if not zrodlo_sloty:
            return JsonResponse({'blad': 'Dzień źródłowy nie ma żadnych godzin.'}, status=400)
        Dostepnosc.objects.filter(nauczyciel=nauczyciel, data_od=dzien_data).delete()
        Dostepnosc.objects.bulk_create([
            Dostepnosc(
                nauczyciel=nauczyciel,
                data_od=dzien_data,
                data_do=dzien_data,
                godzina_od=slot.godzina_od,
                godzina_do=slot.godzina_do,
            )
            for slot in zrodlo_sloty
        ], ignore_conflicts=True)
        zrodlo_przerwa = PrzerwaDnia.objects.filter(nauczyciel=nauczyciel, data=zrodlo).first()
        if zrodlo_przerwa:
            PrzerwaDnia.objects.update_or_create(
                nauczyciel=nauczyciel,
                data=dzien_data,
                defaults={'minuty': zrodlo_przerwa.minuty},
            )
        else:
            PrzerwaDnia.objects.filter(nauczyciel=nauczyciel, data=dzien_data).delete()
        komunikat = f'Plan dnia {zrodlo:%d.%m.%Y} wklejono na {dzien_data:%d.%m.%Y}.'
    elif akcja == 'zapisz_link':
        link = _norm_link_meet(request.POST.get('link_meet'))
        blad = _blad_link_meet(link)
        if blad:
            return JsonResponse({'blad': blad}, status=400)
        nauczyciel.link_meet = link
        nauczyciel.save()
        komunikat = 'Link Google Meet zapisany.' if link else 'Link Google Meet usunięty.'
    elif akcja == 'zapisz_discord_id':
        discord_id = (request.POST.get('discord_id') or '').strip()
        if discord_id and not re.fullmatch(r'\d{5,32}', discord_id):
            return JsonResponse({'blad': 'ID Discorda to same cyfry (Discord → ustawienia → tryb deweloperski → PPM na sobie → „Kopiuj ID użytkownika”).'}, status=400)
        nauczyciel.discord_id = discord_id
        nauczyciel.save()
        komunikat = 'ID Discorda zapisane — będziesz dostawać powiadomienia o pierwszych lekcjach.' if discord_id else 'ID Discorda usunięte.'
    elif akcja == 'usun_zakres':
        # TYLKO ten dzień staje się wolny — cykl co tydzień zostaje na kolejne tygodnie
        try:
            start = datetime.strptime(request.POST.get('od', ''), '%H:%M').time()
            koniec_zakresu = datetime.strptime(request.POST.get('do', ''), '%H:%M').time()
        except ValueError:
            return JsonResponse({'blad': 'Nieprawidłowy zakres godzin.'}, status=400)
        nazwa_n = f'{nauczyciel.imie} {nauczyciel.nazwisko}'.strip().lower()
        lekcje_dnia = [
            timezone.localtime(l.data).strftime('%H:%M')
            for l in Lekcja.objects.filter(data__date=dzien_data, odwolana=False)
            if lekcja_jest_u_nauczyciela(l, nazwa_n)
        ]
        z_lekcjami = [g for g in lekcje_dnia if start <= datetime.strptime(g, '%H:%M').time() < koniec_zakresu]
        if z_lekcjami and not (czy_szef(request.user) or czy_koordynator(request.user)):
            return _prosi_o_koordynatora(
                request, nauczyciel, dzien_data,
                f'usunąć zakres {start:%H:%M}–{koniec_zakresu:%H:%M} (tylko ten dzień)',
                ', '.join(z_lekcjami),
                dane={'akcja': 'usun_zakres', 'nauczyciel_id': nauczyciel.id,
                      'dzien': dzien_data.isoformat(), 'od': f'{start:%H:%M}', 'do': f'{koniec_zakresu:%H:%M}'},
            )
        usuniete = Dostepnosc.objects.filter(
            nauczyciel=nauczyciel,
            data_od=dzien_data,
            godzina_od__gte=start,
            godzina_do__lte=koniec_zakresu,
        ).delete()[0]
        komunikat = (f'Godziny {start:%H:%M}–{koniec_zakresu:%H:%M} usunięte tylko w dniu {dzien_data:%d.%m.%Y} '
                     f'({usuniete} terminów) — cykl co tydzień zostaje na kolejne tygodnie.')
        if z_lekcjami:
            lekcje_txt = ', '.join(z_lekcjami)
            komunikat += f' UWAGA: tego dnia w tym zakresie są lekcje ({lekcje_txt}) — odwołaj je osobno (✖ na lekcji).'
    elif akcja == 'usun_caly_zakres':
        # CAŁY cykl od tego dnia w przód: ten dzień + wszystkie kolejne tygodnie (do 31.08)
        try:
            start = datetime.strptime(request.POST.get('od', ''), '%H:%M').time()
            koniec_zakresu = datetime.strptime(request.POST.get('do', ''), '%H:%M').time()
        except ValueError:
            return JsonResponse({'blad': 'Nieprawidłowy zakres godzin.'}, status=400)
        nazwa_n = f'{nauczyciel.imie} {nauczyciel.nazwisko}'.strip().lower()
        z_lekcjami = [
            timezone.localtime(l.data).strftime('%d.%m %H:%M')
            for l in Lekcja.objects.filter(data__date__gte=dzien_data, odwolana=False)
            if lekcja_jest_u_nauczyciela(l, nazwa_n)
            and start <= timezone.localtime(l.data).time() < koniec_zakresu
        ]
        if z_lekcjami and not (czy_szef(request.user) or czy_koordynator(request.user)):
            return _prosi_o_koordynatora(
                request, nauczyciel, dzien_data,
                f'usunąć CAŁY cykl {start:%H:%M}–{koniec_zakresu:%H:%M} od {dzien_data:%d.%m.%Y} w przód',
                ', '.join(z_lekcjami),
                dane={'akcja': 'usun_caly_zakres', 'nauczyciel_id': nauczyciel.id,
                      'dzien': dzien_data.isoformat(), 'od': f'{start:%H:%M}', 'do': f'{koniec_zakresu:%H:%M}'},
            )
        usuniete = Dostepnosc.objects.filter(
            nauczyciel=nauczyciel,
            data_od__gte=dzien_data,
            # TYLKO ten dzień tygodnia (week_day: 1=niedziela..7=sobota) — pozostałe dni tygodnia zostają
            data_od__week_day=dzien_data.isoweekday() % 7 + 1,
            godzina_od__gte=start,
            godzina_do__lte=koniec_zakresu,
        ).delete()[0]
        komunikat = (f'Usunięto cały zakres {start:%H:%M}–{koniec_zakresu:%H:%M} od {dzien_data:%d.%m.%Y} w przód '
                     f'({usuniete} terminów) — tylko ten dzień tygodnia i jego kolejne tygodnie.')
        if z_lekcjami:
            lekcje_txt = ', '.join(z_lekcjami)
            komunikat += f' UWAGA: w tym zakresie są zajęcia ({lekcje_txt}).'
    elif akcja == 'wyczysc_dzien':
        nazwa_n = f'{nauczyciel.imie} {nauczyciel.nazwisko}'.strip().lower()
        z_lekcjami = [
            timezone.localtime(l.data).strftime('%H:%M')
            for l in Lekcja.objects.filter(data__date=dzien_data, odwolana=False)
            if lekcja_jest_u_nauczyciela(l, nazwa_n)
        ]
        if z_lekcjami and not (czy_szef(request.user) or czy_koordynator(request.user)):
            return _prosi_o_koordynatora(
                request, nauczyciel, dzien_data,
                'wyczyścić cały dzień (usunąć wszystkie godziny)',
                ', '.join(z_lekcjami),
                dane={'akcja': 'wyczysc_dzien', 'nauczyciel_id': nauczyciel.id, 'dzien': dzien_data.isoformat()},
            )
        usuniete = Dostepnosc.objects.filter(nauczyciel=nauczyciel, data_od=dzien_data).count()
        Dostepnosc.objects.filter(nauczyciel=nauczyciel, data_od=dzien_data).delete()
        komunikat = f'Wyczyszczono cały dzień {dzien_data:%d.%m.%Y} — usunięto {usuniete} terminów.'
    elif akcja in ('odwolaj_lekcje', 'przywroc_lekcje'):
        # odwołanie/przywrócenie JEDNEJ lekcji — cykl zajęć zostaje bez zmian
        lekcja = get_object_or_404(Lekcja, pk=request.POST.get('lekcja_id'))
        nazwa_n = f'{nauczyciel.imie} {nauczyciel.nazwisko}'.strip().lower()
        if not lekcja_jest_u_nauczyciela(lekcja, nazwa_n):
            return JsonResponse({'blad': 'To nie jest lekcja tego korepetytora.'}, status=403)
        if akcja == 'odwolaj_lekcje' and not lekcja.odwolana:
            start_l = timezone.localtime(lekcja.data)
            koniec_l = start_l + timedelta(minutes=GODZINA_LEKCJI)
            if start_l <= timezone.now() < koniec_l:
                return JsonResponse({'blad': f'Ta lekcja właśnie trwa ({start_l:%H:%M}–{koniec_l:%H:%M}) — nie można jej teraz odwołać. Poczekaj do końca i wypełnij formularz po lekcji (✎).'}, status=400)
        if akcja == 'odwolaj_lekcje' and not lekcja.odwolana and not (czy_szef(request.user) or czy_koordynator(request.user)):
            if timezone.localtime(lekcja.data) < timezone.now():
                return JsonResponse({'blad': 'Ta lekcja już minęła — nie odwołuj jej przez ✖. Wypełnij formularz po lekcji (✎) i zaznacz „nie odbyła się”.'}, status=400)
            return _prosi_o_koordynatora(
                request, nauczyciel, timezone.localtime(lekcja.data).date(),
                f'odwołać zajęcia {timezone.localtime(lekcja.data):%d.%m.%Y %H:%M} (uczeń: {lekcja.uczen})',
                dane={'akcja': 'odwolaj_lekcje', 'nauczyciel_id': nauczyciel.id,
                      'dzien': timezone.localtime(lekcja.data).date().isoformat(),
                      'lekcja_id': lekcja.id, 'uczen_id': lekcja.uczen_id, 'uczen': str(lekcja.uczen)},
            )
        if akcja == 'przywroc_lekcje' and lekcja.odwolana and not (czy_szef(request.user) or czy_koordynator(request.user)):
            # przywracanie odwołanej lekcji przez K też jako zgłoszenie — inaczej uczeń miałby dwie lekcje
            return _prosi_o_koordynatora(
                request, nauczyciel, timezone.localtime(lekcja.data).date(),
                f'przywrócić odwołane zajęcia {timezone.localtime(lekcja.data):%d.%m.%Y %H:%M} (uczeń: {lekcja.uczen})',
                dane={'akcja': 'przywroc_lekcje', 'nauczyciel_id': nauczyciel.id,
                      'dzien': timezone.localtime(lekcja.data).date().isoformat(),
                      'lekcja_id': lekcja.id, 'uczen_id': lekcja.uczen_id, 'uczen': str(lekcja.uczen)},
            )
        lekcja.odwolana = (akcja == 'odwolaj_lekcje')
        lekcja.save(update_fields=['odwolana'])
        zaloguj_zmiane(
            request.user,
            'odwolano_lekcje' if lekcja.odwolana else 'przywrocono_lekcje',
            f'{lekcja.uczen.imie_ucznia} {lekcja.uczen.nazwisko_rodzica} — lekcja '
            f'{timezone.localtime(lekcja.data):%d.%m.%Y %H:%M} '
            + ('odwołana' if lekcja.odwolana else 'przywrócona') + f' w kalendarzu {nauczyciel.imie} {nauczyciel.nazwisko}.',
            lekcja.uczen,
        )
        komunikat = (f'Lekcja {timezone.localtime(lekcja.data):%d.%m.%Y %H:%M} odwołana — tylko ten termin, cykl zostaje.'
                     if lekcja.odwolana else
                     f'Lekcja {timezone.localtime(lekcja.data):%d.%m.%Y %H:%M} przywrócona.')
    elif akcja == 'przesun_lekcje':
        # przesunięcie JEDNEJ lekcji na inny dzień TEGO SAMEGO tygodnia — cykl zostaje
        lekcja = get_object_or_404(Lekcja, pk=request.POST.get('lekcja_id'))
        nazwa_n = f'{nauczyciel.imie} {nauczyciel.nazwisko}'.strip().lower()
        if not lekcja_jest_u_nauczyciela(lekcja, nazwa_n):
            return JsonResponse({'blad': 'To nie jest lekcja tego korepetytora.'}, status=403)
        # walidacja nowego terminu PRZED zgłoszeniem — błędna godzina (np. 25:00) nie tworzy zgłoszenia
        try:
            nowy_dzien = date.fromisoformat(request.POST.get('nowy_dzien', ''))
            nowa_godzina = datetime.strptime(request.POST.get('nowa_godzina', ''), '%H:%M').time()
        except ValueError:
            return JsonResponse({'blad': 'Nieprawidłowy nowy termin (dzień RRRR-MM-DD, godzina GG:MM, np. 14:30).'}, status=400)
        if nowa_godzina < time(6, 0) or nowa_godzina > time(20, 0):
            return JsonResponse({'blad': f'Godzina {nowa_godzina:%H:%M} jest poza godzinami pracy — lekcje zaczynają się 6:00-20:00 (koniec najpóźniej 21:00).'}, status=400)
        if timezone.make_aware(datetime.combine(nowy_dzien, nowa_godzina)) < timezone.now():
            return JsonResponse({'blad': f'Ten termin ({nowy_dzien:%d.%m.%Y} o {nowa_godzina:%H:%M}) już minął — wybierz przyszły termin.'}, status=400)
        stara = timezone.localtime(lekcja.data)
        pon = stara.date() - timedelta(days=stara.date().weekday())
        if not (pon <= nowy_dzien <= pon + timedelta(days=6)):
            return JsonResponse({'blad': 'Nowy termin musi być w tym samym tygodniu co lekcja.'}, status=400)
        if nowy_dzien == stara.date() and nowa_godzina == stara.time():
            return JsonResponse({'blad': 'To już jest ten termin.'}, status=400)
        if not (czy_szef(request.user) or czy_koordynator(request.user)):
            # korepetytor: ZAJĘTY termin (koliduje z inną jego lekcją) = od razu ostrzeżenie 400,
            # wolny/poza godzinami = zgłoszenie do koordynatora (403)
            if kolizja_lekcji_nauczyciela(nauczyciel, nowy_dzien, datetime.combine(nowy_dzien, nowa_godzina), pomijaj_uczen_id=lekcja.uczen_id):
                return JsonResponse({'blad': f'Ten termin jest już zajęty ({nowy_dzien:%d.%m.%Y} o {nowa_godzina:%H:%M}) — wybierz inny termin.'}, status=400)
            if f'{nowa_godzina:%H:%M}' not in wolne_godziny_nauczyciela(nauczyciel, nowy_dzien, pomijaj_uczen_id=lekcja.uczen_id):
                powod = f'nowy termin {nowy_dzien:%d.%m.%Y} o {nowa_godzina:%H:%M} jest poza godzinami pracy korepetytora'
            else:
                powod = f'nowy termin {nowy_dzien:%d.%m.%Y} o {nowa_godzina:%H:%M} wymaga zgody koordynatora'
            return _prosi_o_koordynatora(
                request, nauczyciel, stara.date(),
                f'przesunąć zajęcia {stara:%d.%m.%Y %H:%M} (uczeń: {lekcja.uczen}) na {nowy_dzien:%d.%m.%Y} o {nowa_godzina:%H:%M}',
                dane={'akcja': 'przesun_lekcje', 'nauczyciel_id': nauczyciel.id,
                      'dzien': stara.date().isoformat(),
                      'lekcja_id': lekcja.id, 'uczen_id': lekcja.uczen_id, 'uczen': str(lekcja.uczen),
                       'nowy_dzien': nowy_dzien.isoformat(), 'nowa_godzina': f'{nowa_godzina:%H:%M}'},
                blad_txt=f'Nie możesz przesunąć zajęć samodzielnie — {powod}. Zgłoszenie wysłane do koordynatora.',
            )
        if nowa_godzina.strftime('%H:%M') not in wolne_godziny_nauczyciela(nauczyciel, nowy_dzien, pomijaj_uczen_id=lekcja.uczen_id):
            return JsonResponse({'blad': f'Korepetytor nie ma wolnej godziny {nowy_dzien:%d.%m} o {nowa_godzina:%H:%M}.'}, status=400)
        lekcja.data = timezone.make_aware(datetime.combine(nowy_dzien, nowa_godzina))
        lekcja.save(update_fields=['data'])
        # „1. lekcja" w Płatnościach podąża za przesunięciem, gdy przesuwana była właśnie ona
        _zsynchronizuj_pierwsza_lekcje(lekcja.uczen, stara=stara, nowa=lekcja.data)
        zaloguj_zmiane(
            request.user, 'przesunieto_lekcje',
            f'{lekcja.uczen.imie_ucznia} {lekcja.uczen.nazwisko_rodzica} — lekcja przesunięta: '
            f'{stara:%d.%m.%Y %H:%M} → {nowy_dzien:%d.%m.%Y} {nowa_godzina:%H:%M}.',
            lekcja.uczen,
        )
        komunikat = (f'Lekcja przesunięta: {stara:%d.%m.%Y %H:%M} → {nowy_dzien:%d.%m.%Y} {nowa_godzina:%H:%M} '
                     f'(tylko ten jeden termin; cykl bez zmian).')
    else:
        return JsonResponse({'blad': 'Nieznana akcja.'}, status=400)
    # każda udana akcja zmienia dostępność/lekcje — unieważniamy cache tygodnia
    _uniewaznij_dostepnosc()
    zaznaczone = set()
    for termin in Dostepnosc.objects.filter(nauczyciel=nauczyciel, data_od=dzien_data):
        start = datetime.combine(dzien_data, termin.godzina_od)
        koniec = datetime.combine(dzien_data, termin.godzina_do)
        while start < koniec:
            zaznaczone.add(start.strftime('%H:%M'))
            start += timedelta(minutes=30)

    wpis = PrzerwaDnia.objects.filter(nauczyciel=nauczyciel, data=dzien_data).first()
    przerwa_min = wpis.minuty if wpis else (nauczyciel.przerwa or 5)
    # plan dnia = rytm KAŻDEGO zakresu osobno (taki sam jak w formularzu ucznia)
    plan_dnia, sloty_przerwy = [], set()
    krok = timedelta(minutes=GODZINA_LEKCJI + przerwa_min)
    for s, e in _zakresy_dnia(nauczyciel, dzien_data):
        sloty_zakresu = _rytm_zakresu(s, e, krok)
        for i, t in enumerate(sloty_zakresu):
            plan_dnia.append({
                'typ': 'lekcja',
                'numer': len(plan_dnia) + 1,
                'start': t.strftime('%H:%M'),
                'koniec': (t + timedelta(minutes=GODZINA_LEKCJI)).strftime('%H:%M'),
            })
            if i + 1 < len(sloty_zakresu):
                nastepny = sloty_zakresu[i + 1]
                koniec_lekcji = t + timedelta(minutes=GODZINA_LEKCJI)
                plan_dnia.append({
                    'typ': 'przerwa',
                    'start': koniec_lekcji.strftime('%H:%M'),
                    'koniec': nastepny.strftime('%H:%M'),
                })
                kursor = koniec_lekcji.replace(minute=(koniec_lekcji.minute // 30) * 30)
                while kursor < nastepny:
                    sloty_przerwy.add(kursor.strftime('%H:%M'))
                    kursor += timedelta(minutes=30)
    plan_dnia.sort(key=lambda w: (w['start'], w['typ'] == 'przerwa'))
    zajete = set()
    nazwa_nauczyciela_dane = f'{nauczyciel.imie} {nauczyciel.nazwisko}'.strip().lower()
    for lekcja in Lekcja.objects.select_related('uczen', 'przedmiot_karta').filter(data__date=dzien_data, odwolana=False):
        if not lekcja_jest_u_nauczyciela(lekcja, nazwa_nauczyciela_dane):
            continue
        start = timezone.localtime(lekcja.data).replace(tzinfo=None)
        koniec = start + timedelta(minutes=GODZINA_LEKCJI)
        # kafelki PELNYCH GODZIN nachodzące na lekcję są zajęte (lekcja 11:50-12:50 -> kafelki 11:00 i 12:00)
        kursor = start.replace(minute=0)
        while kursor < koniec:
            zajete.add(kursor.strftime('%H:%M'))
            kursor += timedelta(hours=1)
        # przerwa po lekcji też zajmuje kafelki pełnych godzin (jeśli nie są zaznaczone jako dostępne)
        koniec_przerwy = koniec + timedelta(minutes=przerwa_min)
        kursor = koniec.replace(minute=0)
        while kursor < koniec_przerwy:
            etykieta_przerwy = kursor.strftime('%H:%M')
            if etykieta_przerwy not in zaznaczone and etykieta_przerwy not in zajete:
                sloty_przerwy.add(etykieta_przerwy)
            kursor += timedelta(hours=1)
    kafelki = []
    for h in range(6, 22):
        for m in (0,):
            etykieta = f'{h:02d}:{m:02d}'
            kafelki.append({
                'etykieta': etykieta,
                'zaznaczony': etykieta in zaznaczone,
                'przerwa': etykieta in sloty_przerwy and etykieta not in zaznaczone,
                'zajety': etykieta in zajete,
            })
    return JsonResponse({
        'komunikat': komunikat,
        'przerwa': przerwa_min,
        'kafelki': kafelki,
        'plan_dnia': plan_dnia,
    })

@login_required
def lekcje(request):
    """Zakładka lekcje: lista uczniów z liczbą lekcji i wejściem do kalendarza lekcji.
    Admin i koordynator widzą wszystkich, pracownik — swoich,
    korepetytor — uczniów przypisanych do niego (wg pola korepetytor)."""
    nauczyciel_id = getattr(request.user, 'nauczyciel_id', None)
    nauczyciel = get_object_or_404(Nauczyciel, pk=nauczyciel_id) if nauczyciel_id else None
    nazwa_nauczyciela = f'{nauczyciel.imie} {nauczyciel.nazwisko}'.strip().lower() if nauczyciel else ''
    if request.method == 'POST' and 'szybka_lekcja' in request.POST:
        if not nauczyciel:
            raise PermissionDenied
        if not request.POST.get('uczen_id'):
            messages.error(request, 'Najpierw wybierz ucznia z listy (pole „Uczeń” w formularzu „＋ Dodaj lekcję”).')
            return redirect('lekcje')
        try:
            uczen = Uczen.objects.get(pk=request.POST.get('uczen_id'))
        except (Uczen.DoesNotExist, ValueError, TypeError):
            messages.error(request, 'Wybierz ucznia z listy.')
            return redirect('lekcje')
        if uczen.zakonczona:
            messages.error(request, f'Uczeń {uczen.imie_ucznia} {uczen.nazwisko_rodzica} jest w Archiwum — nie można mu dodawać lekcji.')
            return redirect('lekcje')
        if uczen.zawieszona:
            messages.error(request, 'Uczeń ma zawieszoną współpracę — najpierw wznów współpracę w Płatnościach ucznia, potem dodawaj lekcje.')
            return redirect('lekcje')
        moj_uczen = (uczen.korepetytor or '').strip().lower() == nazwa_nauczyciela or any(
            (k.korepetytor or '').strip().lower() == nazwa_nauczyciela
            for k in uczen.przedmioty_ucznia.all()
        )
        if not moj_uczen:
            messages.error(request, 'Możesz dodawać lekcje tylko swoim uczniom.')
            return redirect('lekcje')
        try:
            dzien = date.fromisoformat(request.POST.get('data', ''))
            godzina = datetime.strptime(request.POST.get('godzina', ''), '%H:%M').time()
        except (ValueError, TypeError):
            messages.error(request, 'Wybierz ucznia, datę i godzinę.')
            return redirect('lekcje')
        etykieta = f'{godzina.hour:02d}:{godzina.minute:02d}'
        start_dt = datetime.combine(dzien, godzina)
        if timezone.make_aware(start_dt) < timezone.now():
            messages.error(request, f'Ten termin ({dzien:%d.%m.%Y} o {etykieta}) już minął — wybierz przyszły termin.')
            return redirect('lekcje')
        if etykieta not in wolne_godziny_nauczyciela(nauczyciel, dzien, pomijaj_uczen_id=uczen.id):
            if kolizja_lekcji_nauczyciela(nauczyciel, dzien, start_dt, pomijaj_uczen_id=uczen.id):
                messages.error(request, f'Godzina {etykieta} jest już zajęta inną lekcją.')
            else:
                messages.error(request, f'Godzina {etykieta} jest poza Twoimi godzinami pracy — zaznacz ją w „Mój tydzień”.')
            return redirect('lekcje')
        data_lekcji = timezone.make_aware(start_dt)
        with transaction.atomic():
            # blokada wyścigu przy „＋ Dodaj lekcję”: blokujemy sloty dnia K i sprawdzamy ponownie
            Dostepnosc.objects.select_for_update().filter(nauczyciel=nauczyciel, data_od=dzien).exists()
            if etykieta not in wolne_godziny_nauczyciela(nauczyciel, dzien, pomijaj_uczen_id=uczen.id):
                messages.error(request, f'Godzina {etykieta} jest już zajęta — termin mógł zostać właśnie zajęty.')
                return redirect('lekcje')
        _, stworzona = Lekcja.objects.get_or_create(uczen=uczen, data=data_lekcji, przedmiot_karta__isnull=True, defaults={'stawka': nauczyciel.stawka_dla(uczen.przedmiot, uczen.poziom) if nauczyciel else None})
        if stworzona:
            zaloguj_zmiane(
                request.user, 'dodano_lekcje_korepetytor',
                f'{uczen.imie_ucznia} {uczen.nazwisko_rodzica} — korepetytor {nauczyciel.imie} {nauczyciel.nazwisko} dodał lekcję: '
                f'{dzien:%d.%m.%Y} o {etykieta}.',
                uczen,
            )
            Zgloszenie.objects.create(
                autor=request.user,
                kategoria='zajęcia',
                tresc=(f'Korepetytor {request.user.get_full_name() or request.user.username} dodał lekcję '
                       f'(„＋ Dodaj lekcję”): uczeń {uczen.imie_ucznia} {uczen.nazwisko_rodzica}, '
                       f'{dzien:%d.%m.%Y} o {etykieta}.'),
                strona='/lekcje/',
                dane={'akcja': 'szybka_lekcja', 'uczen_id': uczen.id, 'lekcja_data': data_lekcji.isoformat()},
            )
        Dostepnosc.objects.get_or_create(
            nauczyciel=nauczyciel, data_od=dzien, data_do=dzien,
            godzina_od=godzina,
            godzina_do=(datetime.combine(date(2000, 1, 1), godzina) + timedelta(minutes=GODZINA_LEKCJI)).time(),
        )
        _uniewaznij_dostepnosc()
        if stworzona:
            messages.success(
                request,
                f'Zapisano lekcję: {uczen.imie_ucznia} {uczen.nazwisko_rodzica} — {dzien:%d.%m.%Y} o {etykieta} (godzina zablokowana).',
            )
        else:
            messages.info(request, f'Lekcja {uczen.imie_ucznia} {uczen.nazwisko_rodzica} {dzien:%d.%m.%Y} o {etykieta} już istnieje — nic nowego nie dodano.')
        return redirect('lekcje')
    jest_nauczycielem = bool(nauczyciel_id)
    # --- POST: akcje settera (panel „Umówieni uczniowie”) ---
    if request.method == 'POST' and request.POST.get('akcja') and not jest_nauczycielem:
        akcja = request.POST.get('akcja')
        if akcja == 'setter_odbyla':
            lekcja = get_object_or_404(Lekcja, pk=request.POST.get('lekcja_id'))
            if not _moze_zarzadzac_uczniem(request.user, lekcja.uczen):
                raise PermissionDenied
            # jeśli korepetytor już odpowiedział — przycisk settera nic nie zmienia
                        # lekcja jeszcze trwa — setter nie może jej potwierdzić przed końcem
            if timezone.localtime(lekcja.data) + timedelta(minutes=GODZINA_LEKCJI) > timezone.now():
                start_l = timezone.localtime(lekcja.data)
                koniec_lekcji = start_l + timedelta(minutes=GODZINA_LEKCJI)
                if start_l > timezone.now():
                    messages.error(request, f'Lekcja jeszcze się nie odbyła (start: {start_l:%d.%m.%Y %H:%M}) — można ją potwierdzić dopiero po zakończeniu.')
                else:
                    messages.error(request, f'Lekcja {start_l:%d.%m.%Y %H:%M} jeszcze trwa — można ją potwierdzić dopiero po zakończeniu (ok. {koniec_lekcji:%H:%M}).')
                return redirect('lekcje')
            istniejaca = OcenaLekcji.objects.filter(lekcja=lekcja).first()
            if (istniejaca and istniejaca.odbyla_sie is not None
                    and istniejaca.wypelnil_id and getattr(istniejaca.wypelnil, 'nauczyciel_id', None)):
                odp = ('odbyła się' if istniejaca.odbyla_sie
                       else f'nie odbyła się ({istniejaca.get_powod_nieodbycia_display()})')
                messages.error(request, f'Korepetytor już zaznaczył: {odp}.')
                return redirect('lekcje')

            ocena, _ = OcenaLekcji.objects.get_or_create(
                lekcja=lekcja, defaults={'odbyla_sie': True, 'wypelnil': request.user},
            )
            if ocena.odbyla_sie is not True:
                ocena.odbyla_sie = True
                ocena.wypelnil = request.user
                ocena.save(update_fields=['odbyla_sie', 'wypelnil'])
            zaloguj_zmiane(
                request.user, 'lekcja_odbyla_setter',
                f'{lekcja.uczen.imie_ucznia} {lekcja.uczen.nazwisko_rodzica} — lekcja '
                f'{timezone.localtime(lekcja.data):%d.%m.%Y %H:%M} potwierdzona przyciskiem settera (bez feedbacku korepetytora).',
                lekcja.uczen,
            )
            messages.success(request, f'Lekcja {timezone.localtime(lekcja.data):%d.%m.%Y %H:%M} oznaczona jako odbyta.')
            return redirect('lekcje')
        if akcja == 'checkbox':
            ocena = get_object_or_404(OcenaLekcji, pk=request.POST.get('ocena_id'))
            pole = request.POST.get('pole', '')
            if pole not in ('wrazenia_zebrane', 'oplacona', 'kolejna_umowiona', 'na_fanpage'):
                return redirect('lekcje')
            if pole == 'na_fanpage' and not czy_szef(request.user):
                raise PermissionDenied  # fanpage tylko szef
            if not _moze_zarzadzac_uczniem(request.user, ocena.lekcja.uczen):
                raise PermissionDenied
            setattr(ocena, pole, request.POST.get('wartosc') == '1')
            ocena.save(update_fields=[pole])
            zaloguj_zmiane(
                request.user, 'checkbox_lekcji',
                f'{ocena.lekcja.uczen.imie_ucznia} {ocena.lekcja.uczen.nazwisko_rodzica} — lekcja '
                f'{timezone.localtime(ocena.lekcja.data):%d.%m.%Y %H:%M}: {pole} = {"tak" if request.POST.get("wartosc") == "1" else "nie"}.',
                ocena.lekcja.uczen,
            )
            if pole == 'na_fanpage':
                # prowizja liczy fanpage z karty ucznia — trzymamy jedno źródło prawdy
                u = ocena.lekcja.uczen
                if u.na_fanpage != ocena.na_fanpage:
                    u.na_fanpage = ocena.na_fanpage
                    u.save(update_fields=['na_fanpage'])
            return redirect('lekcje')
        if akcja in ('umow_kolejna', 'umow_ponownie'):
            if akcja == 'umow_kolejna':
                try:
                    uczen = Uczen.objects.get(pk=request.POST.get('uczen_id'))
                except (Uczen.DoesNotExist, ValueError, TypeError):
                    messages.error(request, 'Wybierz ucznia z listy.')
                    return redirect('lekcje')
                lekcja_stara = None
            else:
                lekcja_stara = get_object_or_404(Lekcja, pk=request.POST.get('lekcja_id'))
                uczen = lekcja_stara.uczen
            if uczen.zakonczona:
                messages.error(request, f'Uczeń {uczen.imie_ucznia} {uczen.nazwisko_rodzica} jest w Archiwum — nie można umawiać mu lekcji ze starej, zamkniętej karty.')
                return redirect('lekcje')
            if uczen.zawieszona:
                messages.error(request, 'Uczeń ma zawieszoną współpracę — najpierw wznów współpracę, potem umawiaj lekcje.')
                return redirect('lekcje')
            if akcja == 'umow_ponownie' and lekcja_stara:
                ocena_stara = OcenaLekcji.objects.filter(lekcja=lekcja_stara).first()
                if ocena_stara and ocena_stara.odbyla_sie:
                    messages.error(request, 'Ta lekcja już się odbyła — odśwież stronę.')
                    return redirect('lekcje')
            if not _moze_zarzadzac_uczniem(request.user, uczen):
                raise PermissionDenied
            try:
                dzien = date.fromisoformat(request.POST.get('data', ''))
                godzina = datetime.strptime(request.POST.get('godzina', ''), '%H:%M').time()
            except (ValueError, TypeError):
                messages.error(request, 'Wybierz datę i godzinę.')
                return redirect('lekcje')
            korepetytor_txt = (request.POST.get('korepetytor') or uczen.korepetytor or '').strip()
            wybrany_nauczyciel = nauczyciel_z_korepetytora(korepetytor_txt)
            if not wybrany_nauczyciel:
                messages.error(request, 'Wybierz korepetytora z listy.')
                return redirect('lekcje')
            # K musi uczyć przedmiotu ucznia — komunikat „nie uczy tego przedmiotu”, nie „nie ma wolnej godziny”
            dostepni_k = _korepetytorzy_dla_przedmiotu(uczen.przedmiot, uczen.poziom, uczen.korepetytor)
            if korepetytor_txt.lower() not in [k.lower() for k in dostepni_k]:
                messages.error(request, f'{korepetytor_txt} nie uczy przedmiotu „{uczen.przedmiot}” ({uczen.poziom}) — wybierz korepetytora z listy.')
                return redirect('lekcje')

            start_dt = datetime.combine(dzien, godzina)
            etykieta = f'{godzina.hour:02d}:{godzina.minute:02d}'
            if etykieta not in wolne_godziny_nauczyciela(wybrany_nauczyciel, dzien, pomijaj_uczen_id=uczen.id):
                messages.error(request, f'{korepetytor_txt} nie ma wolnej godziny {dzien:%d.%m.%Y} o {etykieta} — wybierz inną.')
                return redirect('lekcje')
            with transaction.atomic():
                # blokada wyścigu: blokujemy sloty dnia K i sprawdzamy wolność ponownie w transakcji
                Dostepnosc.objects.select_for_update().filter(nauczyciel=wybrany_nauczyciel, data_od=dzien).exists()
                if etykieta not in wolne_godziny_nauczyciela(wybrany_nauczyciel, dzien, pomijaj_uczen_id=uczen.id):
                    messages.error(request, f'{korepetytor_txt} nie ma wolnej godziny {dzien:%d.%m.%Y} o {etykieta} — termin mógł zostać właśnie zajęty. Wybierz inną godzinę.')
                    return redirect('lekcje')
            nazwa_wybranego = f'{wybrany_nauczyciel.imie} {wybrany_nauczyciel.nazwisko}'.strip()
            if nazwa_wybranego.lower() != (uczen.korepetytor or '').strip().lower():
                uczen.korepetytor = nazwa_wybranego
                uczen.save(update_fields=['korepetytor'])
            data_lekcji = timezone.make_aware(start_dt)
            if akcja == 'umow_ponownie' and lekcja_stara:
                # „Umów ponownie” PRZESUWA tę samą lekcję (bez zostawiania odwołanej kopii
                # i bez dokładania kolejnej — także przy drugim kliknięciu)
                stary_termin = timezone.localtime(lekcja_stara.data)
                lekcja_stara.data = data_lekcji
                lekcja_stara.odwolana = False
                lekcja_stara.save(update_fields=['data', 'odwolana'])
                OcenaLekcji.objects.filter(lekcja=lekcja_stara).delete()
                _zsynchronizuj_pierwsza_lekcje(uczen, stara=stary_termin, nowa=data_lekcji)
                zaloguj_zmiane(
                    request.user, 'przesunieto_lekcje',
                       f'{uczen.imie_ucznia} {uczen.nazwisko_rodzica} — lekcja przesunięta (umówiono ponownie): '
                    f'{stary_termin:%d.%m.%Y %H:%M} → {dzien:%d.%m.%Y} {etykieta}.', uczen,
                )
            else:
                _, stworzona = Lekcja.objects.get_or_create(uczen=uczen, data=data_lekcji, przedmiot_karta__isnull=True, defaults={'stawka': wybrany_nauczyciel.stawka_dla(uczen.przedmiot, uczen.poziom)})
            Dostepnosc.objects.get_or_create(
                nauczyciel=wybrany_nauczyciel, data_od=dzien, data_do=dzien,
                godzina_od=godzina,
                godzina_do=(datetime.combine(date(2000, 1, 1), godzina) + timedelta(minutes=GODZINA_LEKCJI)).time(),
            )
            _uniewaznij_dostepnosc()
            if akcja == 'umow_kolejna':
                    # lekcja liczy się jako zakończona dopiero 60 min po starcie (trwająca jeszcze lekcja nie wchodzi)
                ostatnia = Lekcja.objects.filter(uczen=uczen, odwolana=False, data__lt=timezone.now() - timedelta(minutes=GODZINA_LEKCJI)).order_by('-data').first()
                if ostatnia:
                    ocena = OcenaLekcji.objects.filter(lekcja=ostatnia).first()
                    if ocena and not ocena.kolejna_umowiona:
                        ocena.kolejna_umowiona = True
                        ocena.save(update_fields=['kolejna_umowiona'])
                if stworzona:
                    messages.success(request, f'Umówiono kolejną lekcję: {uczen.imie_ucznia} {uczen.nazwisko_rodzica} — {dzien:%d.%m.%Y} o {etykieta} u {nazwa_wybranego}.')
                else:
                    messages.info(request, f'Ta lekcja ({dzien:%d.%m.%Y} o {etykieta} u {nazwa_wybranego}) była już umówiona — nic nowego nie dodano.')
            else:
                messages.success(request, f'Przełożono na {dzien:%d.%m.%Y} o {etykieta} — ten sam uczeń ({uczen.imie_ucznia} {uczen.nazwisko_rodzica}), bez nowego rekordu.')
            return redirect('lekcje')
    # --- GET: sekcje etapów + wybór miesiąca (poprzedni / bieżący / następny) ---
    if nauczyciel:
        uczniowie_lista = [
            u for u in Uczen.objects.filter(zakonczona=False, zawieszona=False).prefetch_related('przedmioty_ucznia')
            if (u.korepetytor or '').strip().lower() == nazwa_nauczyciela
            or any(
                (k.korepetytor or '').strip().lower() == nazwa_nauczyciela
                for k in u.przedmioty_ucznia.all()
            )
        ]
    elif czy_szef(request.user) or czy_koordynator(request.user):
        uczniowie_lista = list(Uczen.objects.filter(zakonczona=False, zawieszona=False).prefetch_related('przedmioty_ucznia'))
    else:
        uczniowie_lista = list(Uczen.objects.filter(umowil=request.user, zakonczona=False, zawieszona=False).prefetch_related('przedmioty_ucznia'))
    fraza = (request.GET.get('szukaj') or '').strip().lower()
    if fraza:
        uczniowie_lista = [
            u for u in uczniowie_lista
            if fraza in u.imie_ucznia.lower()
            or fraza in u.nazwisko_rodzica.lower()
            or fraza in (u.korepetytor or '').lower()
            or fraza in u.przedmiot.lower()
        ]
    dzis = date.today()
    try:
        rok = int(request.GET.get('rok') or dzis.year)
        miesiac = int(request.GET.get('miesiac') or dzis.month)
        if not 1 <= miesiac <= 12:
            miesiac = dzis.month
    except ValueError:
        rok, miesiac = dzis.year, dzis.month
    # wybór miesiąca ograniczony do TRZECH miesięcy względem DNIA DZISIEJSZEGO:
    # poprzedni / bieżący / następny (inny miesiąc wraca do bieżącego)
    biezacy = (dzis.year, dzis.month)
    if dzis.month == 12:
        nast_m = (dzis.year + 1, 1)
    else:
        nast_m = (dzis.year, dzis.month + 1)
    if dzis.month == 1:
        poprz_m = (dzis.year - 1, 12)
    else:
        poprz_m = (dzis.year, dzis.month - 1)
    if (rok, miesiac) not in (poprz_m, biezacy, nast_m):
        rok, miesiac = biezacy
    if miesiac == 12:
        nastepny_rok, nastepny_miesiac = rok + 1, 1
    else:
        nastepny_rok, nastepny_miesiac = rok, miesiac + 1
    if miesiac == 1:
        poprzedni_rok, poprzedni_miesiac = rok - 1, 12
    else:
        poprzedni_rok, poprzedni_miesiac = rok, miesiac - 1
    teraz = timezone.now()
    prog_24h = teraz - timedelta(hours=24)
    # --- dane zbiorcze dla calej listy (stala liczba zapytan, bez N+1 per uczen) ---
    ids_uczniow = [u.id for u in uczniowie_lista]
    ostatnie_map = {}
    for l in Lekcja.objects.filter(uczen_id__in=ids_uczniow, data__lt=teraz - timedelta(minutes=GODZINA_LEKCJI)).order_by('-data'):
        ostatnie_map.setdefault(l.uczen_id, l)
    # r21 pkt 6: odwołana PRZYSZŁA lekcja też liczy się jako „ostatnia” — uczeń od razu
    # ląduje w „Nie odbyła się” z dopiskiem „lekcja odwołana”, a nie w „Nowi”
    for l in Lekcja.objects.filter(uczen_id__in=ids_uczniow, odwolana=True, data__gte=teraz - timedelta(minutes=GODZINA_LEKCJI)).order_by('-data'):
        if l.uczen_id not in ostatnie_map or l.data > ostatnie_map[l.uczen_id].data:
            ostatnie_map[l.uczen_id] = l
    przyszle_map = {}
    for l in Lekcja.objects.filter(uczen_id__in=ids_uczniow, odwolana=False, data__gte=teraz).order_by('data'):
        przyszle_map.setdefault(l.uczen_id, l)
    oceny_map = {o.lekcja_id: o for o in OcenaLekcji.objects.filter(lekcja_id__in=[l.id for l in ostatnie_map.values()])}
    naleznosci_map_l = naleznosci_bulk(uczniowie_lista, date.today())
    salda_map_l = salda_z_naleznosci(uczniowie_lista, naleznosci_map_l)
    # mapa korepetytorow (przedmiot, poziom) -> nazwy — 1 zestaw zapytan zamiast 2 na ucznia
    aktywni_n = list(Nauczyciel.objects.filter(aktywny=True).prefetch_related('przedmioty'))
    mapa_kn = {}
    for n in aktywni_n:
        for pk in n.przedmioty.all():
            mapa_kn.setdefault((pk.przedmiot, pk.poziom), []).append(n)
    for klucz_kn in mapa_kn:
        mapa_kn[klucz_kn] = [
            f'{n.imie} {n.nazwisko}'.strip()
            for n in sorted(mapa_kn[klucz_kn], key=lambda n: (n.nazwisko, n.imie))
        ]

    def _etap_z_map(u):
        ostatnia = ostatnie_map.get(u.id)
        if ostatnia is None:
            return 'nowy'
        if ostatnia.odwolana:
            return 'nowy' if u.id in przyszle_map else 'nie_odbyla'
        ocena = oceny_map.get(ostatnia.id)
        if ocena is None or ocena.odbyla_sie is None:
            return 'do_potwierdzenia'
        return 'odbyla' if ocena.odbyla_sie else 'nie_odbyla'

    def _korep_z_mapy(przedmiot, poziom, aktualny=None):
        poziom_n = MAPA_POZIOMOW_UCZEN_NA_NAUCZYCIEL.get(poziom, poziom)
        nazwy = list(mapa_kn.get((przedmiot, poziom_n), [])) if przedmiot else []
        if aktualny and aktualny not in nazwy:
            nazwy.insert(0, aktualny)
        return nazwy

    sekcje = {'nowi': [], 'do_potwierdzenia': [], 'odbyla': [], 'nie_odbyla': []}
    for u in uczniowie_lista:
        etap = _etap_z_map(u)
        if etap == 'nowy':
            # „1. lekcja” = najwcześniejszy termin z: pierwsza_lekcja ucznia i jego przyszłe lekcje (też 2. przedmiot)
            ref = timezone.localtime(u.pierwsza_lekcja) if u.pierwsza_lekcja else None
            przyszla = przyszle_map.get(u.id)
            if przyszla is not None:
                d_przyszla = timezone.localtime(przyszla.data)
                if ref is None or d_przyszla < ref:
                    ref = d_przyszla
            wiersz = {'uczen': u, 'lekcja': None, 'lekcja_data': ref, 'ocena': None, 'czerwony': False, 'odwolana': False}
        else:
            # najnowsza lekcja ogółem (ta sama, z której liczy etap)
            lekcja = ostatnie_map.get(u.id)
            ocena = oceny_map.get(lekcja.id) if lekcja else None
            ref = timezone.localtime(lekcja.data) if lekcja else None
            czerwony = bool(
                etap == 'odbyla' and ocena and ref and ref < prog_24h
                and not (ocena.wrazenia_zebrane and ocena.oplacona and ocena.kolejna_umowiona and ocena.na_fanpage)
            )
            wiersz = {
                'uczen': u, 'lekcja': lekcja, 'lekcja_data': ref, 'ocena': ocena, 'czerwony': czerwony,
                'odwolana': bool(lekcja and lekcja.odwolana),
            }
            # „opłacona” zaznacza się sama, gdy saldo ucznia = 0 (jedno źródło prawdy: saldo)
            saldo_u = salda_map_l[u.id]
            wiersz['checkboxy'] = [
                ('wrazenia_zebrane', 'zebrane wrażenia od rodzica', ocena.wrazenia_zebrane if ocena else False),
                ('oplacona', 'opłacona (auto, gdy saldo = 0)', (ocena.oplacona or saldo_u <= 0) if ocena else False),
                ('kolejna_umowiona', 'umówiona kolejna lekcja / stały termin', ocena.kolejna_umowiona if ocena else False),
                ('na_fanpage', 'przerzucony na fanpage (tylko szef)', bool((ocena.na_fanpage if ocena else False) or u.na_fanpage)),
            ] if ocena else []
        wiersz['korepetytorzy'] = _korep_z_mapy(u.przedmiot, u.poziom, u.korepetytor)
        if ref and (ref.year, ref.month) == (rok, miesiac):
            sekcje[{'nowy': 'nowi'}.get(etap, etap)].append(wiersz)
    for klucz in sekcje:
        sekcje[klucz].sort(key=lambda w: (w['lekcja_data'] or teraz))
    liczba_lekcji = {}
    for lekcja in Lekcja.objects.filter(uczen__in=uczniowie_lista, data__year=rok, data__month=miesiac):
        liczba_lekcji[lekcja.uczen_id] = liczba_lekcji.get(lekcja.uczen_id, 0) + 1
    for u in uczniowie_lista:
        u.liczba_lekcji = liczba_lekcji.get(u.id, 0)
    korepetytorzy_aktywni = [
        f'{n.imie} {n.nazwisko}'.strip()
        for n in sorted(aktywni_n, key=lambda n: (n.nazwisko, n.imie))
    ]
    nauczyciele_map = {f'{n.imie} {n.nazwisko}'.strip(): n.id for n in aktywni_n}
    return render(request, 'konta/lekcje.html', {
        'uczniowie': uczniowie_lista,
        'fraza': (request.GET.get('szukaj') or '').strip(),
        'nauczyciel_id': nauczyciel_id,
        'dzisiaj': date.today().isoformat(),
        'czy_szef': czy_szef(request.user),
        'jest_nauczycielem': jest_nauczycielem,
        'sekcje': sekcje,
        'rok': rok,
        'miesiac': miesiac,
        'nazwa_miesiaca': MIESIACE[miesiac - 1],
        'poprzedni_rok': poprzedni_rok,
        'poprzedni_miesiac': poprzedni_miesiac,
        'nastepny_rok': nastepny_rok,
        'nastepny_miesiac': nastepny_miesiac,
        'strzalka_poprz_aktywna': (
            (poprzedni_rok, poprzedni_miesiac) in (poprz_m, biezacy, nast_m)),
        'strzalka_nast_aktywna': (nastepny_rok, nastepny_miesiac) in (poprz_m, biezacy, nast_m),
        'korepetytorzy_aktywni': korepetytorzy_aktywni,
        'nauczyciele_map': nauczyciele_map,
        'moze_akcje': not jest_nauczycielem,
    })


def _lekcje_dane_z_listy(lekcje):
    """Lista slownikow {y, m, d, g} z gotowej listy lekcji (bez zapytania do bazy)."""
    wynik = []
    for l in lekcje:
        lok = timezone.localtime(l.data)
        wynik.append({'y': lok.year, 'm': lok.month, 'd': f'{lok.day:02d}.{lok.month:02d}', 'g': f'{lok:%H:%M}'})
    return wynik


def _lekcje_tekst_z_listy(lekcje, limit_miesiecy=2):
    """Tekst lekcji pogrupowany po miesiacu z gotowej listy (bez zapytania do bazy)."""
    grupy = {}
    for l in lekcje:
        lok = timezone.localtime(l.data)
        grupy.setdefault((lok.year, lok.month), []).append(f'{lok.day:02d}.{lok.month:02d} {lok:%H:%M}')
    if not grupy:
        return '-'
    return '; '.join(
        f'{MIESIACE[m - 1][:3]} {r}: ' + ', '.join(terminy)
        for (r, m), terminy in sorted(grupy.items())[:limit_miesiecy]
    )


def _lekcje_cykliczne_tekst(uczen, limit_miesiecy=2):
    """Przyszłe lekcje ucznia (od teraz, bez odwołanych) pogrupowane po miesiącu,
    np. 'lis 2026: 26.11 17:00, 30.11 17:00; gru 2026: 07.12 17:00'.
    Pokazujemy max `limit_miesiecy` najbliższych miesięcy — zajęcia cykliczne są
    odnawiane co miesiąc komendą odnow_cykliczne (CRON)."""
    lekcje = Lekcja.objects.filter(uczen=uczen, odwolana=False, data__gte=timezone.now()).order_by('data')
    grupy = {}
    for l in lekcje:
        lok = timezone.localtime(l.data)
        grupy.setdefault((lok.year, lok.month), []).append(f'{lok.day:02d}.{lok.month:02d} {lok:%H:%M}')
    if not grupy:
        return '—'
    return '; '.join(
        f'{MIESIACE[m - 1][:3]} {r}: ' + ', '.join(terminy)
        for (r, m), terminy in sorted(grupy.items())[:limit_miesiecy]
    )


def _lekcje_cykliczne_dane(uczen):
    """Przyszłe lekcje ucznia (od teraz, bez odwołanych) jako lista słowników
    {y, m, d, g} — dane do mini-kalendarza miesięcznego w Płatnościach (JS grupuje
    je po miesiącu i można strzałkami ‹ › przesuwać miesiące jak w kalendarzu)."""
    lekcje = Lekcja.objects.filter(uczen=uczen, odwolana=False, data__gte=timezone.now()).order_by('data')
    wynik = []
    for l in lekcje:
        lok = timezone.localtime(l.data)
        wynik.append({'y': lok.year, 'm': lok.month, 'd': f'{lok.day:02d}.{lok.month:02d}', 'g': f'{lok:%H:%M}'})
    return wynik


def _lekcje_cykliczne_dane(uczen):
    """Przyszłe lekcje ucznia (od teraz, bez odwołanych) jako lista słowników
    {y, m, d, g} — dane do mini-kalendarza miesięcznego w Płatnościach (JS grupuje
    je po miesiącu i można strzałkami ‹ › przesuwać miesiące jak w kalendarzu)."""
    lekcje = Lekcja.objects.filter(uczen=uczen, odwolana=False, data__gte=timezone.now()).order_by('data')
    wynik = []
    for l in lekcje:
        lok = timezone.localtime(l.data)
        wynik.append({'y': lok.year, 'm': lok.month, 'd': f'{lok.day:02d}.{lok.month:02d}', 'g': f'{lok:%H:%M}'})
    return wynik



def _ustawienia_prowizji():
    """Ustawienia prowizji (singleton) — domyślnie 50 zł / 10 zł."""
    ust, _ = UstawieniaProwizji.objects.get_or_create(defaults={})
    return ust


def _zamknij_miesiac_prowizje(rok, miesiac):
    """„Zamyka” miesiąc: zapisuje bieżące stawki prowizji jako obowiązujące dla (rok, miesiac) —
    późniejsza zmiana stawek w Ustawieniach nie zmienia już raportu za ten miesiąc."""
    ust = _ustawienia_prowizji()
    StawkiProwizjiMiesiaca.objects.get_or_create(
        rok=rok, miesiac=miesiac,
        defaults={
            'prowizja_pierwsza_lekcja': ust.prowizja_pierwsza_lekcja,
            'prowizja_fanpage': ust.prowizja_fanpage,
        },
    )


def _odbyte_z_feedbackiem(qs):
    """Lekcje odbyte (nieodwołane) Z pełnym feedbackiem korepetytora — formularz musi mieć
    wpisany temat (sam przycisk „odbyła się” u settera NIE liczy się jako feedback)."""
    return qs.filter(odwolana=False, ocena__isnull=False, ocena__odbyla_sie=True, ocena__temat__gt='')


def _pierwsza_odbyta_lekcja(uczen):
    """Pierwsza odbyta (z feedbackiem) lekcja ucznia — miesiąc, do którego liczy się prowizja."""
    return _odbyte_z_feedbackiem(Lekcja.objects.filter(uczen=uczen)).order_by('data').first()


def _rozliczenia_za_miesiac(rok, miesiac, wszyscy_uczniowie=None):
    """Rozliczenia za miesiąc (etap 4d).
    Korepetytor: lekcje ODBYTE Z FEEDBACKIEM korepetytora w tym miesiącu — niezależnie
    od tego, czy rodzic zapłacił (korepetytor dostaje za odbytą lekcję);
    kwota = stawka (przedmiot+poziom) × liczba takich lekcji.
    Setter: prowizja = (uczniowie z odbytą 1. lekcją Z FEEDBACKIEM w tym miesiącu) × stawka_1lekcja
            + (ci z nich na fanpage) × stawka_fanpage. Stawki z Ustawień."""
    # stawki prowizji dla miesiąca: jeśli miesiąc został zamknięty (snapshot), liczymy
    # ze stawki obowiązującej wtedy; inaczej z obecnych ustawień
    stawki = StawkiProwizjiMiesiaca.objects.filter(rok=rok, miesiac=miesiac).first() or _ustawienia_prowizji()
    if wszyscy_uczniowie is None:
        wszyscy_uczniowie = list(Uczen.objects.prefetch_related('przedmioty_ucznia'))
    else:
        # karty przedmiotów zbiorczo (bez N+1 przy .przedmioty_ucznia.all())
        id_do_ucznia = {
            u.id: u
            for u in Uczen.objects.filter(pk__in=[u.id for u in wszyscy_uczniowie]).prefetch_related('przedmioty_ucznia')
        }
        wszyscy_uczniowie = [id_do_ucznia.get(u.id, u) for u in wszyscy_uczniowie]
    # odbyte z feedbackiem lekcje miesiąca — 1 zapytanie, grupowane po uczniu
    odbyte_po_uczniu = {}
    for l in _odbyte_z_feedbackiem(Lekcja.objects.filter(data__year=rok, data__month=miesiac)):
        odbyte_po_uczniu.setdefault(l.uczen_id, []).append(l)
    # pierwsza odbyta lekcja (all-time) per uczeń — 1 zapytanie
    pierwsza_po_uczniu = {}
    for l in _odbyte_z_feedbackiem(Lekcja.objects.all()).order_by('data').only('id', 'uczen_id', 'data'):
        if l.uczen_id not in pierwsza_po_uczniu:
            pierwsza_po_uczniu[l.uczen_id] = l
    nauczyciele = list(Nauczyciel.objects.all().order_by('nazwisko', 'imie').prefetch_related('przedmioty'))
    rozliczenia = []
    for nauczyciel in nauczyciele:
        nazwa = f'{nauczyciel.imie} {nauczyciel.nazwisko}'
        nazwa_low = nazwa.strip().lower()
        jego_uczniowie = [
            u for u in wszyscy_uczniowie
            if (u.korepetytor or '').strip().lower() == nazwa_low
            or any((k.korepetytor or '').strip().lower() == nazwa_low for k in u.przedmioty_ucznia.all())
        ]
        if not jego_uczniowie:
            continue
        kwota = Decimal('0')
        liczba_odbytych = 0
        for u in jego_uczniowie:
            odbyte_u = odbyte_po_uczniu.get(u.id, [])
            if (u.korepetytor or '').strip().lower() == nazwa_low:
                liczba_odbytych += len(odbyte_u)
                for l in odbyte_u:
                    # stawka z dnia lekcji (snapshot przy utworzeniu); brak → bieżąca stawka K
                    kwota += l.stawka if l.stawka is not None else nauczyciel.stawka_dla(u.przedmiot, u.poziom)
            for karta in u.przedmioty_ucznia.all():
                if (karta.korepetytor or '').strip().lower() == nazwa_low:
                    odbyte_karty = [l for l in odbyte_u if l.przedmiot_karta_id == karta.id]
                    liczba_odbytych += len(odbyte_karty)
                    for l in odbyte_karty:
                        kwota += l.stawka if l.stawka is not None else nauczyciel.stawka_dla(karta.przedmiot, karta.poziom)
        rozliczenia.append({
            'nauczyciel': nauczyciel,
            'liczba_uczniow': len(jego_uczniowie),
            'liczba_zaplaconych': len([u for u in jego_uczniowie if u.zaplacone]),
            'liczba_odbytych': liczba_odbytych,
            'kwota': kwota,
        })
    # prowizje osób umawiających (setterów) za miesiąc — 1 zapytanie o pracowników zamiast per ID
    pracownicy_z_uczniami = {}
    for u in wszyscy_uczniowie:
        if u.umowil_id:
            pracownicy_z_uczniami.setdefault(u.umowil_id, []).append(u)
    prac_map = {p.pk: p for p in Pracownik.objects.filter(pk__in=list(pracownicy_z_uczniami))}
    rozliczenia_pracownikow = []
    for pracownik_id, uczniowie_prac in pracownicy_z_uczniami.items():
        pracownik = prac_map.get(pracownik_id)
        if not pracownik:
            continue
        liczba_odbytych_prac = sum(len(odbyte_po_uczniu.get(u.id, [])) for u in uczniowie_prac)
        nauczyciele_set = set()
        nowi_lekcja = 0
        nowi_fanpage = 0
        for u in uczniowie_prac:
            pl = pierwsza_po_uczniu.get(u.id)
            if pl and pl.data.year == rok and pl.data.month == miesiac:
                nowi_lekcja += 1
                if u.na_fanpage:
                    nowi_fanpage += 1
            if u.korepetytor:
                nauczyciele_set.add(u.korepetytor.strip())
            for k in u.przedmioty_ucznia.all():
                if k.korepetytor:
                    nauczyciele_set.add(k.korepetytor.strip())
        prowizja = nowi_lekcja * stawki.prowizja_pierwsza_lekcja + nowi_fanpage * stawki.prowizja_fanpage
        rozliczenia_pracownikow.append({
            'pracownik': pracownik,
            'liczba_uczniow': len(uczniowie_prac),
            'liczba_zaplaconych': len([u for u in uczniowie_prac if u.zaplacone]),
            'liczba_odbytych': liczba_odbytych_prac,
            'nauczyciele': sorted(nauczyciele_set),
            'nowi_lekcja': nowi_lekcja,
            'nowi_fanpage': nowi_fanpage,
            'prowizja': prowizja,
            'prowizja_txt': (
                f'{nowi_lekcja}×{zl(stawki.prowizja_pierwsza_lekcja)} zł'
                + (f' + {nowi_fanpage}×{zl(stawki.prowizja_fanpage)} zł fanpage' if nowi_fanpage else '')
            ),
        })
    rozliczenia_pracownikow.sort(key=lambda p: p['pracownik'].username)
    return rozliczenia, rozliczenia_pracownikow, stawki


# platnosci
@login_required
@tylko_szef
def decyzje_uprawnien(request):
    """Punkt kontrolny — log decyzji uprawnień (tylko szef, tylko odczyt):
    kto próbował, jaka akcja, decyzja, powód, IP, user-agent, kiedy."""
    decyzje = DecyzjaUprawnienia.objects.select_related('uzytkownik')[:200]
    return render(request, 'konta/decyzje_uprawnien.html', {'decyzje': decyzje})


@login_required
@punkt_kontrolny('zakladka_platnosci')
def platnosci(request):
    """Zakładka płatności: lista uczniów, statusy zapłacone i wysyłka raportu.
    Szef i koordynator (edycja i raporty, bez usuwania uczniów)."""
    if not (czy_szef(request.user) or czy_koordynator(request.user)):
        raise PermissionDenied
    uczniowie_lista = Uczen.objects.filter(zaplacone=False, zakonczona=False, zawieszona=False, rozliczono_kiedy__isnull=True)
    uczniowie_cykliczni = uczniowie_lista.filter(zajecia_cykliczne=True)
    uczniowie_pojedynczy = uczniowie_lista.filter(zajecia_cykliczne=False)
    zaplaconi = Uczen.objects.filter(zaplacone=True, zakonczona=False, zawieszona=False)
    zaplaconi_cykliczni = zaplaconi.filter(zajecia_cykliczne=True)
    zaplaconi_pojedynczy = zaplaconi.filter(zajecia_cykliczne=False)
    historia = Uczen.objects.filter(zakonczona=False, rozliczono_kiedy__isnull=False).order_by('-rozliczono_kiedy')
    raporty = list(RaportPlatnosci.objects.all()[:20])
    wszyscy_uczniowie = list(Uczen.objects.filter(zakonczona=False).prefetch_related('przedmioty_ucznia'))
    wszyscy_rozliczenia = list(Uczen.objects.prefetch_related('przedmioty_ucznia'))
    email_odbiorcy = request.POST.get('email_raportu', '').strip()

    if request.method == 'POST' and 'oznacz_zaplacone' in request.POST:
        uczen = get_object_or_404(Uczen, pk=request.POST['uczen_id'])
        uczen.zaplacone = True
        uczen.save()
        messages.success(request, f'{uczen.imie_ucznia} {uczen.nazwisko_rodzica} — oznaczono jako opłacone.')
        zaloguj_zmiane(request.user, 'zaplacono', f'{uczen.imie_ucznia} {uczen.nazwisko_rodzica} — oznaczono jako opłacone (zakładka Płatności).', uczen)
        return redirect('platnosci')

    if request.method == 'POST' and 'odznacz_zaplacone' in request.POST:
        uczen = get_object_or_404(Uczen, pk=request.POST['uczen_id'])
        uczen.zaplacone = False
        uczen.save()
        messages.info(request, f'{uczen.imie_ucznia} {uczen.nazwisko_rodzica} — cofnięto status opłacone.')
        zaloguj_zmiane(request.user, 'odznaczono_zaplacone', f'{uczen.imie_ucznia} {uczen.nazwisko_rodzica} — cofnięto status opłacone (zakładka Płatności).', uczen)
        return redirect('platnosci')

    if request.method == 'POST' and 'usun_ucznia' in request.POST:
        # usuwanie uczniów — tylko szef; uczeń z lekcjami/wpłatami tylko ARCHIWIZUJEMY
        # (kasowanie na zawsze niszczyłoby rozliczenia), bez danych kasujemy
        if not czy_szef(request.user):
            raise PermissionDenied
        uczen = get_object_or_404(Uczen, pk=request.POST['uczen_id'])
        imie = f'{uczen.imie_ucznia} {uczen.nazwisko_rodzica}'
        if uczen.lekcje.exists() or uczen.wplaty.exists() or uczen.naleznosci.exists():
            odwolane = zwolnij_blokady_ucznia(uczen)
            uczen.zakonczona = True
            uczen.zakonczona_kiedy = timezone.now()
            uczen.powod_archiwum = 'inne'
            uczen.powod_archiwum_inne = 'Usunięcie z listy przez szefa — dane zachowane w archiwum.'
            uczen.save(update_fields=['zakonczona', 'zakonczona_kiedy', 'powod_archiwum', 'powod_archiwum_inne'])
            zaloguj_zmiane(request.user, 'zakonczono_wspolprace', f'{imie} — zarchiwizowany przy „usuwaniu” (ma lekcje/wpłaty; odwołano {odwolane} przyszłych lekcji), zakładka Płatności.', uczen)
            messages.info(request, f'{imie} ma lekcje lub wpłaty — zarchiwizowany (zakładka Archiwum), nie skasowany; odwołano {odwolane} przyszłych lekcji.')
        else:
            zaloguj_zmiane(request.user, 'usunieto_ucznia', f'{imie} — usunięto z listy (zakładka Płatności).', uczen)
            uczen.delete()
            messages.success(request, f'{imie} — usunięto z listy.')
        return redirect('platnosci')

    if request.method == 'POST' and 'wyslij_raport' in request.POST:
        if not zaplaconi:
            messages.error(request, 'Brak zapłaconych płatności w kafelku „Zapłacone" — nie ma czego wysyłać.')
            return redirect('platnosci')
        if not email_odbiorcy:
            messages.error(request, 'Wpisz adres e-mail, na który ma pójść raport.')
            return redirect('platnosci')
        linie = []
        for u in zaplaconi:
            linie.append(
                f'{u.imie_ucznia} {u.nazwisko_rodzica} — nauczyciel: {u.korepetytor} '
                f'— wpisał: {u.kto_umowil} — 1. lekcja: {u.pierwsza_lekcja:%d.%m.%Y %H:%M}'
            )
        podsumowanie = f'\n\nRazem zapłaconych płatności: {len(zaplaconi)}.'
        tresc = 'Raport zapłaconych płatności:\n\n' + '\n'.join(linie) + podsumowanie
        try:
            send_mail(
                'Raport zapłaconych płatności Nowoczesne Korepetycje',
                tresc,
                None,
                [email_odbiorcy],
            )
        except Exception:
            messages.warning(
                request,
                f'E-mail nie został wysłany (serwer pocztowy niedostępny) — '
                'pobierz raport przyciskiem „Pobierz raport jako plik” i zapisz go ręcznie.',
            )
            return redirect('platnosci')
        RaportPlatnosci.objects.create(
            zawartosc=tresc,
            email_odbiorcy=email_odbiorcy,
            wyslal=request.user.get_full_name() or request.user.username,
        )
        # rozliczone pozycje: znikają z kafelka „Zapłacone”, ale NIE wracają do nieopłaconych —
        # trafiają do „Historii płatności” na dole zakładki (pole rozliczono_kiedy)
        teraz = timezone.now()
        for u in zaplaconi:
            u.zaplacone = False
            u.rozliczono_kiedy = teraz
            u.save(update_fields=['zaplacone', 'rozliczono_kiedy'])
        messages.success(
            request,
            f'Raport wysłano na {email_odbiorcy}. Rozliczone pozycje trafiły do „Historii płatności” '
            'na dole zakładki — nie wrócą do nieopłaconych.',
        )
        return redirect('platnosci')
    teraz = timezone.now()
    try:
        roz_rok = int(request.GET.get('rok', teraz.year))
        roz_miesiac = int(request.GET.get('miesiac', teraz.month))
    except (TypeError, ValueError):
        roz_rok, roz_miesiac = teraz.year, teraz.month
    if not 1 <= roz_miesiac <= 12:
        roz_rok, roz_miesiac = teraz.year, teraz.month
    roz_poprz = (roz_rok - 1, 12) if roz_miesiac == 1 else (roz_rok, roz_miesiac - 1)
    roz_nast = (roz_rok + 1, 1) if roz_miesiac == 12 else (roz_rok, roz_miesiac + 1)
    rozliczenia, rozliczenia_pracownikow, stawki_prowizji = _rozliczenia_za_miesiac(
        roz_rok, roz_miesiac, wszyscy_rozliczenia,
    )
    dzis_plat = timezone.localdate()
    zawieszeni = list(Uczen.objects.filter(zakonczona=False, zawieszona=True))
    przeterm = przeterminowane_bulk(dzis_plat)
    # zbiorczo: przyszle lekcje wszystkich uczniow z listy - 1 zapytanie zamiast per uczen
    wszyscy_na_liscie = (list(uczniowie_cykliczni) + list(uczniowie_pojedynczy)
                         + list(zaplaconi_cykliczni) + list(zaplaconi_pojedynczy) + list(historia)
                         + list(zawieszeni) + wszyscy_uczniowie)
    lekcje_po_uczniu = {}
    for l in Lekcja.objects.filter(
            uczen_id__in=[u.id for u in wszyscy_na_liscie],
            odwolana=False, data__gte=timezone.now()).order_by('data'):
        lekcje_po_uczniu.setdefault(l.uczen_id, []).append(l)
    naleznosci_map = naleznosci_bulk(wszyscy_na_liscie, dzis_plat)
    salda_map = salda_z_naleznosci(wszyscy_na_liscie, naleznosci_map)
    for u in wszyscy_na_liscie:
        u.saldo = salda_map[u.id]
        u.lekcje_dane = _lekcje_dane_z_listy(lekcje_po_uczniu.get(u.id, []))
        u.lekcje_json = json.dumps(u.lekcje_dane, ensure_ascii=False)
        u.lekcje_cykliczne_tekst = _lekcje_tekst_z_listy(lekcje_po_uczniu.get(u.id, []))
    return render(request, 'konta/platnosci.html', {
        'czy_szef': czy_szef(request.user),
        'uczniowie_cykliczni': uczniowie_cykliczni,
        'uczniowie_pojedynczy': uczniowie_pojedynczy,
        'zaplaconi_cykliczni': zaplaconi_cykliczni,
        'zaplaconi_pojedynczy': zaplaconi_pojedynczy,
        'zaplaconi': zaplaconi,
        'historia': historia,
        'raporty': raporty,
        'email_raportu': email_odbiorcy,
        'rozliczenia': rozliczenia,
        'rozliczenia_pracownikow': rozliczenia_pracownikow,
        'roz_rok': roz_rok,
        'roz_miesiac': roz_miesiac,
        'roz_miesiac_nazwa': MIESIACE[roz_miesiac - 1],
        'roz_poprz': roz_poprz,
        'roz_nast': roz_nast,
        'stawki_prowizji': stawki_prowizji,
        'zawieszeni': zawieszeni,
        'przeterminowane': przeterm,
        'wszyscy_uczniowie': wszyscy_uczniowie,
    })


# uzytkownicy
@login_required
@punkt_kontrolny('zarzadzaj_uzytkownikami')
def uzytkownicy(request):
    """Zakładka użytkownicy: dodawanie kont i nadawanie uprawnień.
    Admin (szef) widzi wszystko i może zarządzać kontami.
    Koordynator może dodawać konta — ale bez roli admina i bez zarządzania kontami.
    Konta podzielone na kategorie: admini, koordynatorzy, osoby umawiające, korepetytorzy."""
    if not (czy_szef(request.user) or czy_koordynator(request.user)):
        raise PermissionDenied
        # w zakładce Użytkownicy tylko aktywne konta — wyłączone są w Archiwum
    lista = Pracownik.objects.filter(is_active=True).order_by('username')
    form = FormularzUzytkownika(request.POST or None, bez_admina=not czy_szef(request.user))
    if request.method == 'POST' and not form.is_valid():
        messages.error(request, 'Nie udało się dodać użytkownika — popraw błędy w formularzu (czerwona ramka u góry).')
    if request.method == 'POST' and form.is_valid():
        # koordynator nie może tworzyć konta admina
        if not czy_szef(request.user) and form.cleaned_data.get('rola') == 'admin':
            messages.error(request, 'Koordynator nie może tworzyć kont administratorów.')
            return render(request, 'konta/uzytkownicy.html', {
                'form': form,
                'uzytkownicy': lista,
                'admini': [],
                'koordynatorzy': [],
                'umawiajacy': [],
                'nauczyciele': [],
                'czy_szef': False,
                'czy_koordynator': czy_koordynator(request.user),
            })
        _o = _ostrzez_telefon(form.cleaned_data.get('telefon'))
        if _o:
            messages.warning(request, _o)
        try:
            nowy_uzytkownik = form.zapisz()
        except Exception as e:
            zapisz_blad_maila('utworzenie_konta', e)
            messages.error(request, 'Nie udało się utworzyć konta — konto nie zostało zapisane. Spróbuj ponownie; jeśli problem wróci, zgłoś to w zakładce Zgłoszenia.')
            return redirect('uzytkownicy')
        nowy_uzytkownik.utworzyl = request.user
        nowy_uzytkownik.save(update_fields=['utworzyl'])
        messages.success(request, 'Użytkownik został dodany.')

        # mail powitalny do nowego użytkownika — z Reply-To do twórcy konta
        # + jednorazowy link do ustawienia własnego hasła (jak reset hasła)
        email_nowego = (nowy_uzytkownik.email or '').lower()
        if email_nowego.endswith('@konta.local'):
            messages.warning(
                request,
                f'Nie wysłano powitalnego e-maila - adres {nowy_uzytkownik.email} '
                'nie istnieje (automatyczny login@konta.local). '
                'Uzupełnij prawdziwy e-mail w edycji konta użytkownika.'
            )
        elif nowy_uzytkownik.email:
            link_logowania = request.build_absolute_uri(reverse('logowanie'))
            # link do ustawienia hasla DOKLADNIE dla tego nowego konta
            from django.utils.encoding import force_bytes
            from django.utils.http import urlsafe_base64_encode
            uid = urlsafe_base64_encode(force_bytes(nowy_uzytkownik.pk))
            token = token_generator_resetu.make_token(nowy_uzytkownik)
            link_hasla = request.build_absolute_uri(
                reverse('reset_hasla_potwierdz', kwargs={'uidb64': uid, 'token': token})
            )
            if nowy_uzytkownik.is_superuser:
                role_tekst = 'administrator (pełny dostęp)'
            elif nowy_uzytkownik.stanowisko == 'koordynator':
                role_tekst = 'koordynator'
            elif nowy_uzytkownik.nauczyciel:
                role_tekst = 'korepetytor'
            else:
                role_tekst = 'osoba umawiająca'
            tworca = request.user
            tworca_email = tworca.email or ''
            tworca_nazwa = tworca.get_full_name() or tworca.username
            try:
                from django.core.mail import EmailMessage
                mail = EmailMessage(
                    subject=f'Witamy w zespole, {nowy_uzytkownik.first_name or nowy_uzytkownik.username}!',
                    body=(
                        f'Dzień dobry {nowy_uzytkownik.first_name or nowy_uzytkownik.username},\n\n'
                        'dziękujemy za dołączenie do naszego zespołu!\n\n'
                        f'Twoje konto w Panelu pracowniczym zostało utworzone.\n'
                        f'Login: {nowy_uzytkownik.username}\n'
                        f'Rola: {role_tekst}\n\n'
                        f'Zaloguj się tutaj:\n{link_logowania}\n\n'
                        f'USTAW SWOJE HASŁO (kliknij — link ważny 3 dni):\n{link_hasla}\n\n'
                        'Po 3 dniach link wygasa i przestaje działać — wtedy na stronie\n'
                        'logowania użyj opcji „Nie pamiętasz hasła?”, aby dostać nowy link.\n\n'
                        'Jeśli hasło podał Ci administrator, możesz go użyć przy pierwszym logowaniu\n'
                        'i zmienić w zakładce „Zmień hasło" — albo po prostu ustaw własne hasło linkiem powyżej.\n\n'
                        f'W razie pytań odpisz na tego maila — trafi do {tworca_nazwa}.\n\n'
                        'Pozdrawiamy,\nZespół'
                    ),
                    to=[nowy_uzytkownik.email],
                )
                if tworca_email:
                    mail.reply_to = [tworca_email]
                mail.send()
                messages.info(request, f'Powitalny e-mail wysłany na adres {nowy_uzytkownik.email} (odpowiedź trafi do {tworca_nazwa}).')
            except Exception as e:
                zapisz_blad_maila('mail_powitalny_pracownik', e)
        odbiorcy_szefa = list(getattr(settings, 'EMAILE_POWIADOMIEN', []))
        if odbiorcy_szefa:
            if nowy_uzytkownik.is_superuser:
                rola_szefa_tekst = 'administrator (pełny dostęp)'
            elif nowy_uzytkownik.stanowisko == 'koordynator':
                rola_szefa_tekst = 'koordynator'
            elif nowy_uzytkownik.nauczyciel:
                rola_szefa_tekst = 'korepetytor'
            else:
                rola_szefa_tekst = 'osoba umawiająca'
            tresc_szefa = (
                f'Nowe konto w Panelu pracowniczym:\n\n'
                f'Login: {nowy_uzytkownik.username}\n'
                f'Imię i nazwisko: {nowy_uzytkownik.first_name} {nowy_uzytkownik.last_name}\n'
                f'E-mail: {nowy_uzytkownik.email}\n'
                f'Rola: {rola_szefa_tekst}\n'
                f'Konto utworzył: {request.user.get_full_name() or request.user.username}\n'
            )
            try:
                send_mail(
                    'Nowe konto użytkownika Nowoczesne Korepetycje',
                    tresc_szefa,
                    None,
                    odbiorcy_szefa,
                )
            except Exception as e:
                zapisz_blad_maila('powiadomienie_szefa_o_nowym_koncie', e)
        return redirect('uzytkownicy')
    admini = [u for u in lista if u.is_superuser]
    koordynatorzy = [u for u in lista if not u.is_superuser and not u.nauczyciel and (u.stanowisko or '').strip().lower() == 'koordynator']
    umawiajacy = [u for u in lista if not u.is_superuser and not u.nauczyciel and (u.stanowisko or '').strip().lower() != 'koordynator']
    nauczyciele_konta = [u for u in lista if u.nauczyciel]
    DNI_SKROT = ['pon', 'wt', 'śr', 'czw', 'pt', 'sob', 'nied']
    for u in nauczyciele_konta:
        n = u.nauczyciel
        # przedmioty z klasą koloru poziomu (jak legenda w Uczniowie)
        u.przedmioty_kolor = [
            {'przedmiot': p.przedmiot, 'poziom': p.poziom, 'stawka': p.stawka, 'klasa': _klasa_poziomu(p.poziom)}
            for p in n.przedmioty.all()
        ]
        # zakresy pracy wg dnia tygodnia, np. "pon 6:00–15:00, śr 8:00–12:00"
        per_dzien = {}
        for d in Dostepnosc.objects.filter(nauczyciel=n):
            klucz = d.data_od.weekday()
            od, do = per_dzien.get(klucz, (d.godzina_od, d.godzina_do))
            per_dzien[klucz] = (min(od, d.godzina_od), max(do, d.godzina_do))
        u.zakresy_tekst = ', '.join(
            f'{DNI_SKROT[k]} {od:%H:%M}–{do:%H:%M}' for k, (od, do) in sorted(per_dzien.items())
        ) or '—'
    return render(request, 'konta/uzytkownicy.html', {
        'form': form,
        'uzytkownicy': lista,
        'admini': admini,
        'koordynatorzy': koordynatorzy,
        'umawiajacy': umawiajacy,
        'nauczyciele': nauczyciele_konta,
        'czy_szef': czy_szef(request.user),
        'czy_koordynator': czy_koordynator(request.user),
    })


@login_required
@tylko_szef
def przelacz_szefa(request, user_id):
    """Włącza/wyłącza uprawnienia szefa dla użytkownika."""
    uzytkownik = get_object_or_404(Pracownik, pk=user_id)
    if uzytkownik.id == request.user.id:
        messages.error(request, 'Nie możesz odebrać uprawnień samemu sobie.')
        return redirect('uzytkownicy')
    uzytkownik.is_superuser = not uzytkownik.is_superuser
    uzytkownik.is_staff = uzytkownik.is_superuser
    uzytkownik.save()
    if uzytkownik.is_superuser:
        messages.success(request, f'{uzytkownik.username} — nadano uprawnienia admina.')
    else:
        messages.info(request, f'{uzytkownik.username} — odebrano uprawnienia admina.')
    return redirect('uzytkownicy')


@login_required
def moj_tydzien(request, nauczyciel_id=None):
    """Widok tygodnia nauczyciela w stylu Calendly: 7 dni obok siebie,
    godziny dodaje się pojedynczym kliknięciem, przerwa 5/10/15/30 min pigułkami.
    Kalendarz cudzy (z id w adresie) może otworzyć TYLKO szef — osoba umawiająca
    i koordynator dostają 403 (w Uczniowie widać tylko imię + godziny pracy)."""
    if nauczyciel_id is None:
        nauczyciel_id = getattr(request.user, 'nauczyciel_id', None)
    if not nauczyciel_id:
        raise PermissionDenied
    if (not czy_szef(request.user) and not czy_koordynator(request.user)
            and getattr(request.user, 'nauczyciel_id', None) != nauczyciel_id):
        raise PermissionDenied
    nauczyciel = get_object_or_404(Nauczyciel, pk=nauczyciel_id)

    dzis = date.today()
    try:
        start = date(
            int(request.GET.get('rok') or dzis.year),
            int(request.GET.get('miesiac') or dzis.month),
            int(request.GET.get('dzien') or dzis.day),
        )
    except ValueError:
        start = dzis
    # tydzień zaczyna się w poniedziałek (jak w Calendly)
    poniedzialek = start - timedelta(days=start.weekday())
    dni_tygodnia = [poniedzialek + timedelta(days=i) for i in range(7)]

    poprzedni = poniedzialek - timedelta(days=7)
    nastepny = poniedzialek + timedelta(days=7)

    dzisiaj = date.today()
    przerwy_dni = {}
    for wpis in PrzerwaDnia.objects.filter(nauczyciel=nauczyciel, data__in=dni_tygodnia):
        przerwy_dni[wpis.data] = wpis.minuty
    nazwa_nauczyciela = f'{nauczyciel.imie} {nauczyciel.nazwisko}'.strip().lower()
    lekcje_dni = {}
    for lekcja in Lekcja.objects.select_related('uczen', 'przedmiot_karta', 'ocena').filter(data__gte=poniedzialek, data__lt=nastepny):
        if not lekcja_jest_u_nauczyciela(lekcja, nazwa_nauczyciela):
            continue
        dzien_lekcji = timezone.localtime(lekcja.data).date()
        lekcje_dni.setdefault(dzien_lekcji, []).append(lekcja)
    dni = []
    for dzien in dni_tygodnia:
        zakresy = []
        przerwa_dnia = przerwy_dni.get(dzien, nauczyciel.przerwa or 5)
        # r19: „ostatnia lekcja” pokazuje FAKTYCZNIE dostępny ostatni slot (jak w formularzu)
        wolne_dnia = [
            datetime.combine(dzien, datetime.strptime(h, '%H:%M').time())
            for h in wolne_godziny_nauczyciela(nauczyciel, dzien)
        ]
        for s, e in _zakresy_dnia(nauczyciel, dzien):
            cyk_sloty = list(Dostepnosc.objects.filter(
                nauczyciel=nauczyciel, data_od=dzien, cykliczny=True,
                godzina_od__gte=s.time(), godzina_do__lte=e.time(),
            ))
            sloty_z = _rytm_zakresu(s, e, timedelta(minutes=GODZINA_LEKCJI + przerwa_dnia))
            wolne_w_zakresie = [t for t in wolne_dnia if s <= t < e]
            ostatnia = wolne_w_zakresie[-1] if wolne_w_zakresie else (sloty_z[-1] if sloty_z else s)
            zakresy.append({
                'od': s.strftime('%H:%M'), 'do': e.strftime('%H:%M'),
                'ostatnia': ostatnia.strftime('%H:%M'),
                'koniec': (ostatnia + timedelta(minutes=GODZINA_LEKCJI)).strftime('%H:%M'),
                'sloty': [t.strftime('%H:%M') for t in (wolne_w_zakresie or sloty_z)],
                'cykliczny': bool(cyk_sloty),
                'okres': cyk_sloty[0].cykliczny_okres if cyk_sloty else 1,
            })
        lekcje_listy = []
        for lekcja in sorted(lekcje_dni.get(dzien, []), key=lambda l: l.data):
            lekcje_listy.append({
                'id': lekcja.id,
                'uczen': f'{lekcja.uczen.imie_ucznia} {lekcja.uczen.nazwisko_rodzica}',
                'uczen_obj': lekcja.uczen,
                'przedmiot': (lekcja.przedmiot_karta.przedmiot if lekcja.przedmiot_karta_id else lekcja.uczen.przedmiot),
                'godzina': timezone.localtime(lekcja.data).strftime('%H:%M'),
                'koniec': (timezone.localtime(lekcja.data) + timedelta(minutes=GODZINA_LEKCJI)).strftime('%H:%M'),
                'odwolana': lekcja.odwolana,
                'ma_ocene': hasattr(lekcja, 'ocena'),
                'bez_feedbacku': bool(
                    not lekcja.odwolana
                    and timezone.localtime(lekcja.data) < timezone.now()
                    and (not hasattr(lekcja, 'ocena') or lekcja.ocena.odbyla_sie is None)
                ),
            })
        dni.append({
            'data': dzien,
            'zakresy': zakresy,
            'lekcje': lekcje_listy,
            'przerwa': przerwy_dni.get(dzien, nauczyciel.przerwa or 5),
            'dzisiaj': dzien == dzisiaj,
        })

    # r18: tylko pelne godziny 6:00-21:00 (ostatnia lekcja konczy sie najpozniej o 21:00)
    godziny = [f'{h:02d}:00' for h in range(6, 22)]

    return render(request, 'konta/moj_tydzien.html', {
        'czy_szef': czy_szef(request.user),
        'nauczyciel': nauczyciel,
        'link_meet': nauczyciel.link_meet or '',
        'discord_id': nauczyciel.discord_id or '',
        'dni': dni,
        'godziny': godziny,
        'poprzedni_tydzien': poprzedni,
        'nastepny_tydzien': nastepny,
        'tydzien_od': poniedzialek,
        'tydzien_do': nastepny - timedelta(days=1),
    })
@login_required
def kalendarz_zbiorczy(request):
    """Zbiorczy kalendarz MIESIĘCZNY wszystkich aktywnych nauczycieli — tylko do odczytu.
    Siatka jak zwykły kalendarz (7 kolumn, dni miesiąca); w każdym kafelku dnia
    chipy z nauczycielami: szary = wolny (godziny pracy), zielony = zajęta lekcja
    (godzina, nauczyciel, uczeń, przedmiot). Kafelki mają własny suwak (nie rozciągają się).
    Strzałki ‹ › zmieniają miesiąc; klik w numer dnia rozwija pełną listę zajęć tego dnia
    (pogrupowane po korepetytorach: godzina, uczeń, przedmiot, poziom).
    Kolory: zielony = lekcja nowa/jednorazowa, jasnoniebieski = cykliczna, szary = wolny.
    Dostęp: TYLKO szef i koordynator (nauczyciel i zwykły pracownik → 403)."""
    if not (czy_szef(request.user) or czy_koordynator(request.user)):
        raise PermissionDenied
    dzis = date.today()
    try:
        rok = int(request.GET.get('rok') or dzis.year)
        miesiac = int(request.GET.get('miesiac') or dzis.month)
        if not (1 <= miesiac <= 12):
            miesiac = dzis.month
        if not (1 <= rok <= 9998):  # date() zna tylko lata 1..9999 — bez tego ?rok=99999 daje 500
            rok = dzis.year
    except ValueError:
        rok, miesiac = dzis.year, dzis.month
    pierwszy = date(rok, miesiac, 1)
    if miesiac == 12:
        pierwszy_nastepnego = date(rok + 1, 1, 1)
    else:
        pierwszy_nastepnego = date(rok, miesiac + 1, 1)
    poprzedni_rok, poprzedni_miesiac = (rok - 1, 12) if miesiac == 1 else (rok, miesiac - 1)
    nastepny_rok, nastepny_miesiac = (rok + 1, 1) if miesiac == 12 else (rok, miesiac + 1)

    nauczyciele = list(
        Nauczyciel.objects.filter(aktywny=True).prefetch_related('przedmioty').order_by('nazwisko', 'imie')
    )
    nazwy = {n.id: f'{n.imie} {n.nazwisko}'.strip().lower() for n in nauczyciele}

    zakresy_dni = {}
    pierwszy_zakres_id = {}
    for termin in Dostepnosc.objects.filter(
        data_od__gte=pierwszy, data_od__lt=pierwszy_nastepnego
    ).select_related('nauczyciel').order_by('nauczyciel_id', 'data_od', 'godzina_od'):
        klucz = (termin.nauczyciel_id, termin.data_od)
        pierwszy_zakres_id[klucz] = min(pierwszy_zakres_id.get(klucz, termin.id), termin.id)
        s = datetime.combine(termin.data_od, termin.godzina_od)
        e = datetime.combine(termin.data_od, termin.godzina_do)
        lista = zakresy_dni.setdefault(klucz, [])
        if lista and s <= lista[-1][1]:
            lista[-1] = (lista[-1][0], max(lista[-1][1], e))
        else:
            lista.append((s, e))

    lekcje_dni = {}
    for lekcja in Lekcja.objects.select_related('uczen', 'przedmiot_karta').filter(
        data__gte=pierwszy, data__lt=pierwszy_nastepnego, odwolana=False
    ):
        for n in nauczyciele:
            if lekcja_jest_u_nauczyciela(lekcja, nazwy[n.id]):
                dzien = timezone.localtime(lekcja.data).date()
                lekcje_dni.setdefault((n.id, dzien), []).append(lekcja)
                break

    tygodnie = []
    for tydzien in calendar.Calendar(firstweekday=0).monthdatescalendar(rok, miesiac):
        dni = []
        for dzien in tydzien:
            wpisy = []
            for n in nauczyciele:
                lekcje = sorted(lekcje_dni.get((n.id, dzien), []), key=lambda l: l.data)
                if lekcje:
                    for lekcja in lekcje:
                        start = timezone.localtime(lekcja.data)
                        wpisy.append({
                            'typ': 'lekcja',
                            'cykliczna': lekcja.uczen.zajecia_cykliczne,
                            'godzina': start.strftime('%H:%M'),
                            'tekst': (
                                f"{start.strftime('%H:%M')}–{(start + timedelta(minutes=GODZINA_LEKCJI)).strftime('%H:%M')} "
                                f"{n.imie} {n.nazwisko} · {lekcja.uczen.imie_ucznia} {lekcja.uczen.nazwisko_rodzica} · "
                                f"{lekcja.przedmiot_karta.przedmiot if lekcja.przedmiot_karta_id else lekcja.uczen.przedmiot}"
                                f" · umówił: {lekcja.uczen.kto_umowil}"
                            ),
                        })
                else:
                    zakresy = zakresy_dni.get((n.id, dzien), [])
                    if zakresy:
                        wpisy.append({
                            'typ': 'wolny',
                            'godzina': zakresy[0][0].strftime('%H:%M'),
                            'tekst': (
                                f"{n.imie} {n.nazwisko} wolny: "
                                + ", ".join(f"{s.strftime('%H:%M')}–{e.strftime('%H:%M')}" for s, e in zakresy)
                            ),
                        })
            wpisy.sort(key=lambda w: (w['godzina'], w['tekst']))
            dni.append({
                'data': dzien,
                'w_miesiacu': dzien.month == miesiac,
                'dzisiaj': dzien == dzis,
                'wpisy': wpisy,
            })
        tygodnie.append(dni)
    # kliknięty dzień — pełna lista zajęć tego dnia pogrupowana po korepetytorach
    wybrany_dzien = None
    dzien_param = request.GET.get('dzien')
    if dzien_param:
        try:
            wybrany_dzien = date(rok, miesiac, int(dzien_param))
        except ValueError:
            wybrany_dzien = None
    szczegoly = []
    if wybrany_dzien:
        for n in nauczyciele:
            nazwa = f'{n.imie} {n.nazwisko}'.strip().lower()
            lekcje_d = sorted(lekcje_dni.get((n.id, wybrany_dzien), []), key=lambda l: l.data)
            zakresy = zakresy_dni.get((n.id, wybrany_dzien), [])
            if not lekcje_d and not zakresy:
                continue
            lekcje_listy = []
            for lekcja in lekcje_d:
                start = timezone.localtime(lekcja.data)
                karta_l = lekcja.przedmiot_karta
                lekcje_listy.append({
                    'godzina': start.strftime('%H:%M'),
                    'koniec': (start + timedelta(minutes=GODZINA_LEKCJI)).strftime('%H:%M'),
                    'uczen': f'{lekcja.uczen.imie_ucznia} {lekcja.uczen.nazwisko_rodzica}',
                    'przedmiot': karta_l.przedmiot if karta_l else lekcja.uczen.przedmiot,
                    'poziom': karta_l.poziom if karta_l else lekcja.uczen.poziom,
                    'cykliczna': lekcja.uczen.zajecia_cykliczne,
                    'umowil': lekcja.uczen.kto_umowil,
                })
            szczegoly.append({
                'nauczyciel': n,
                'lekcje': lekcje_listy,
                'zakresy': [f'{s.strftime("%H:%M")}–{e.strftime("%H:%M")}' for s, e in zakresy],
            })

    # widok dnia: KOLUMNY = korepetytorzy tego dnia obok siebie, w kolejności w jakiej pierwsi
    # zaznaczyli zakres (po id Dostepnosc; sama lekcja bez zakresu na końcu);
    # WIERSZE = godziny 6:00-21:00 (pionowa linia czasu); komórka = szara (zakres godzin),
    # zielona/niebieska (lekcja w komórce swojej godziny rozpoczęcia, z uczniem i przedmiotem)
    kolumny_siatki = []
    siatka_dnia = []
    if wybrany_dzien:
        aktywni = [
            n for n in nauczyciele
            if zakresy_dni.get((n.id, wybrany_dzien)) or lekcje_dni.get((n.id, wybrany_dzien))
        ]
        aktywni.sort(key=lambda n: (pierwszy_zakres_id.get((n.id, wybrany_dzien), 10**9), n.nazwisko, n.imie))
        for n in aktywni:
            przedmioty = [
                {'przedmiot': p.przedmiot, 'klasa': _klasa_poziomu(p.poziom)}
                for p in sorted(n.przedmioty.all(), key=lambda p: p.przedmiot)
            ]
            kolumny_siatki.append({'n': n, 'nazwa': f'{n.imie} {n.nazwisko}'.strip(), 'przedmioty': przedmioty})
        for h in range(6, 22):
            wiersz = {'etykieta': f'{h:02d}:00', 'kolumny': []}
            for kol in kolumny_siatki:
                n = kol['n']
                kom = {'typ': '', 'tekst': '', 'cykliczna': False}
                lekcje_h = [
                    l for l in lekcje_dni.get((n.id, wybrany_dzien), [])
                    if timezone.localtime(l.data).hour == h
                ]
                if lekcje_h:
                    l = lekcje_h[0]
                    start_l = timezone.localtime(l.data)
                    karta = l.przedmiot_karta
                    kom = {
                        'typ': 'lekcja',
                        'cykliczna': l.uczen.zajecia_cykliczne,
                        'tekst': (
                            f'{start_l:%H:%M}–{(start_l + timedelta(minutes=GODZINA_LEKCJI)):%H:%M} · z {l.uczen.imie_ucznia} {l.uczen.nazwisko_rodzica}'
                            f' — {karta.przedmiot if karta else l.uczen.przedmiot} ({karta.poziom if karta else l.uczen.poziom})'
                            f' · umówił: {l.uczen.kto_umowil}'
                        ),
                    }
                else:
                    h_dt = datetime.combine(wybrany_dzien, time(h, 0))
                    if any(st <= h_dt < e for st, e in zakresy_dni.get((n.id, wybrany_dzien), [])):
                        kom = {'typ': 'wolny', 'tekst': '', 'cykliczna': False}  # szara komórka zakresu, bez napisu
                wiersz['kolumny'].append(kom)
            siatka_dnia.append(wiersz)
    poprzedni_dzien = nastepny_dzien = None
    if wybrany_dzien:
        poprzedni_dzien = wybrany_dzien - timedelta(days=1)
        nastepny_dzien = wybrany_dzien + timedelta(days=1)
    return render(request, 'konta/kalendarz_zbiorczy.html', {
        'tygodnie': tygodnie,
        'wybrany_dzien': wybrany_dzien,
        'szczegoly': szczegoly,
        'kolumny_siatki': kolumny_siatki,
        'siatka_dnia': siatka_dnia,
        'poprzedni_dzien': poprzedni_dzien,
        'nastepny_dzien': nastepny_dzien,
        'dni_nazwy': ['poniedziałek', 'wtorek', 'środa', 'czwartek', 'piątek', 'sobota', 'niedziela'],
        'nazwa_miesiaca': MIESIACE[miesiac - 1],
        'rok': rok,
        'miesiac': miesiac,
        'poprzedni_rok': poprzedni_rok,
        'poprzedni_miesiac': poprzedni_miesiac,
        'nastepny_rok': nastepny_rok,
        'nastepny_miesiac': nastepny_miesiac,
    })





def odbiorcy_meet(uczen, adresat='oba'):
    """Zwraca adresy e-mail rodzica — ZAWSZE oba (główny i dodatkowy),
    pomija puste adresy i duplikaty. Adresat z formularza nie jest już wybierany."""
    adresy = []
    for adres in (uczen.email_glowny, uczen.email_dodatkowy):
        # "-" i inne placeholdery (bez "@") nie są adresami — pomijamy
        if adres and '@' in adres and adres not in adresy:
            adresy.append(adres)
    return adresy



def wyslij_potwierdzenie_rodzicowi(request, uczen, karta=None, lekcja=None):
    """Wysyła rodzicowi potwierdzenie umówienia: przedmiot, poziom, korepetytor,
    1. lekcja i link Meet. Dla przedmiotu DODATKOWEGO (karta) bierze dane z karty —
    w mailu jest wtedy faktycznie umówiony przedmiot (np. angielski), nie główny.
    Odpowiedź na maila trafia do osoby, która umówiła ucznia."""
    odbiorcy = odbiorcy_meet(uczen)
    if not odbiorcy:
        return
    if karta:
        przedmiot = karta.przedmiot
        poziom = karta.poziom
        korepetytor = karta.korepetytor
        link_meet = karta.link_meet or uczen.link_meet
        pierwsza = timezone.localtime(lekcja.data) if lekcja else timezone.localtime(uczen.pierwsza_lekcja)
    else:
        przedmiot = uczen.przedmiot
        poziom = uczen.poziom
        korepetytor = uczen.korepetytor
        link_meet = uczen.link_meet
        pierwsza = timezone.localtime(uczen.pierwsza_lekcja)
    # UWAGA (polecenie szefa): w mailu do rodzica NIE podajemy korepetytora ani osoby
    # umawiającej — zajęcia często prowadzi kto inny niż ten, kto umawia
    tresc = (
        'Dzień dobry,\n\n'
        'Dziękuję za umówienie się na korepetycje 😊\n\n'
        f'Przedmiot: {przedmiot}\n'
        f'Poziom: {poziom}\n'
        f'Pierwsza lekcja: {pierwsza:%d.%m.%Y o godz. %H:%M}\n'
    )
    if link_meet:
        tresc += f'\nLink do zajęć online:\n{link_meet}\n'
    else:
        tresc += '\nLink do zajęć online otrzymacie osobno, gdy będzie dostępny.\n'
    tresc += (
        '\nW razie pytań proszę o wiadomość na messengerze.\n\n'
        'Pozdrawiamy,\n'
    )
    from django.utils.html import escape
    if link_meet:
        link_html = f'<p>Link do zajęć online:<br><a href="{escape(link_meet)}">{escape(link_meet)}</a></p>'
    else:
        link_html = '<p>Link do zajęć online otrzymacie osobno, gdy będzie dostępny.</p>'
    tresc_html = (
        '<p>Dzień dobry,</p>'
        '<p>Dziękuję za umówienie się na korepetycje 😊</p>'
        f'<p><strong>Przedmiot: {escape(przedmiot)}</strong><br>'
        f'<strong>Poziom: {escape(poziom)}</strong><br>'
        f'<strong>Pierwsza lekcja: {pierwsza:%d.%m.%Y o godz. %H:%M}</strong></p>'
        + link_html
        + '<p>W razie pytań proszę o wiadomość na messengerze.</p>'
        + '<p>Pozdrawiamy</p>'
    )
    tworca_email = getattr(uczen.umowil, 'email', '') or ''
    try:
        from django.core.mail import EmailMultiAlternatives
        mail = EmailMultiAlternatives(
            subject=f'Umówienie na korepetycje — {uczen.imie_ucznia} ({przedmiot})',
            body=tresc,
            to=odbiorcy,
        )
        mail.attach_alternative(tresc_html, 'text/html')
        if tworca_email:
            mail.reply_to = [tworca_email]
        mail.send()
    except Exception as e:
        zapisz_blad_maila('potwierdzenie_rodzica', e)

@login_required
def umow_lekcje_cykliczna(request, uczen_id):
    """Umawia stałe lekcje ucznia: wiele slotów w tygodniu, presety okresu,
    blokada terminów u korepetytora i e-mail z linkiem Meet do rodzica.
    Przełącznik przedmiotu: główny (bez karta) lub dodatkowy (?karta=ID)."""
    uczen = get_object_or_404(Uczen, pk=uczen_id)
    # r21 pkt 5: dostęp ma też koordynator (tak jak przy odwoływaniu/przesuwaniu lekcji)
    if not (czy_szef(request.user) or czy_koordynator(request.user)) and uczen.umowil_id != request.user.id:
        raise PermissionDenied

    # aktywny przedmiot: główny lub dodatkowy (karta); przy POST bierzemy wybór
    # z formularza (radio name="karta"), a nie ze starego ?karta= w adresie
    karta = None
    if request.method == 'POST' and 'karta' in request.POST:
        karta_id = request.POST.get('karta', '')
    else:
        karta_id = request.GET.get('karta', '')
    if karta_id:
        karta = uczen.przedmioty_ucznia.filter(pk=karta_id).first()
        if not karta:
            raise PermissionDenied

    # nauczyciel i link Meet bieżącego przedmiotu
    nauczyciel = nauczyciel_z_korepetytora(karta.korepetytor if karta else uczen.korepetytor)

    def okres_dat(okres, od_dnia):
        """Zwraca (od, do) wg wybranego presetu.
        'zawsze' celowo usunięte — lekcje cykliczne zawsze mają koniec
        (miesiąc / do końca roku szkolnego)."""

        if okres == 'miesiac':
            if od_dnia.month == 12:
                do = date(od_dnia.year, 12, 31)
            else:
                nast = date(od_dnia.year, od_dnia.month + 1, 1)
                do = nast - timedelta(days=1)
            return od_dnia, do
        if od_dnia.month >= 7:
            rok = od_dnia.year + 1
        else:
            rok = od_dnia.year
        return od_dnia, date(rok, 6, 30)

    if request.method == 'POST':
        okres = request.POST.get('okres', 'miesiac')
        co_2_tygodnie = False # opcja „co 2 tygodnie” usunięta całkowicie — lekcje cykliczne zawsze co tydzień
        link_meet = _norm_link_meet(request.POST.get('link_meet'))
        blad_meet = _blad_link_meet(link_meet)
        if blad_meet:
            messages.error(request, blad_meet)
            return redirect('lekcja_cykliczna', uczen_id=uczen.id)
        try:
            data_poczatkowa = date.fromisoformat(request.POST.get('data_od', '') or request.POST.get('data_poczatkowa', ''))
        except ValueError:
            data_poczatkowa = date.today()
        try:
            data_koncowa = date.fromisoformat(request.POST.get('data_do', ''))
        except ValueError:
            data_koncowa = None
        # r21 pkt 4: „od” najwcześniej dziś, „do” najpóźniej 30.06 bieżącego roku szkolnego
        dzis = date.today()
        if data_poczatkowa < dzis:
            messages.error(request, f'Data „od” nie może być z przeszłości — najwcześniej dziś ({dzis:%d.%m.%Y}).')
            return redirect('lekcja_cykliczna', uczen_id=uczen.id)
        rok_szkolny = data_poczatkowa.year + 1 if data_poczatkowa.month >= 7 else data_poczatkowa.year
        max_do = date(rok_szkolny, 6, 30)
        if data_koncowa and data_koncowa < data_poczatkowa:
            messages.error(request, 'Data „do” nie może być wcześniejsza niż data „od”.')
            return redirect('lekcja_cykliczna', uczen_id=uczen.id)
        if data_koncowa:
            od_dnia, do_dnia = data_poczatkowa, data_koncowa
        else:
            od_dnia, do_dnia = okres_dat(okres, data_poczatkowa)
        if do_dnia > max_do:
            messages.error(request, f'Data „do” najpóźniej {max_do:%d.%m.%Y} (koniec roku szkolnego).')
            return redirect('lekcja_cykliczna', uczen_id=uczen.id)
        sloty_raw = request.POST.getlist('slot_dzien')
        godziny_raw = request.POST.getlist('slot_godzina')
        sloty = []
        for idx, dzien_txt in enumerate(sloty_raw):
            if not dzien_txt:
                continue
            godzina_txt = godziny_raw[idx] if idx < len(godziny_raw) else ''
            if not godzina_txt:
                continue
            sloty.append((int(dzien_txt), godzina_txt))
        if not sloty:
            messages.error(request, 'Dodaj min. jeden termin (dzień tygodnia i godzina).')
            return redirect('lekcja_cykliczna', uczen_id=uczen.id)
        # r21 pkt 3: duplikat tego samego terminu (dzień + godzina) odrzucamy od razu
        if len({(d, g) for d, g in sloty}) != len(sloty):
            messages.error(request, 'Powtórzony termin — ten sam dzień tygodnia i godzina występuje dwa razy. Usuń duplikat.')
            return redirect('lekcja_cykliczna', uczen_id=uczen.id)

        # EDYCJA: formularz pokazuje wszystkie obecne sloty ucznia — każda przyszła
        # lekcja tego przedmiotu, której slot (dzień tygodnia + godzina) NIE jest
        # w nowej liście, zostaje ODWOŁANA (nie kasowana — zostaje w historii)
        nowe_sloty = {(dzien_tygodnia, godzina_txt) for dzien_tygodnia, godzina_txt in sloty}
        utworzone = 0
        pominiete_konflikt = 0

        pominiete_poza_grafikiem = 0
        for dzien_tygodnia, godzina_txt in sloty:
            try:
                godzina = datetime.strptime(godzina_txt, '%H:%M').time()
            except ValueError:
                continue
            if godzina < time(6, 0) or godzina > time(20, 0):
                pominiete_poza_grafikiem += 1
                continue
            dzien = od_dnia
            while dzien <= do_dnia:
                if dzien.weekday() == dzien_tygodnia:
                    data_lekcji = timezone.make_aware(datetime.combine(dzien, godzina))
                    start_dt = datetime.combine(dzien, godzina)
                    if nauczyciel and godzina_txt not in wolne_godziny_nauczyciela(nauczyciel, dzien, pomijaj_uczen_id=uczen.id):
                        if kolizja_lekcji_nauczyciela(nauczyciel, dzien, start_dt, pomijaj_uczen_id=uczen.id):
                            pominiete_konflikt += 1

                        else:
                            pominiete_poza_grafikiem += 1
                    else:
                        if karta:
                            _, stworzona = Lekcja.objects.get_or_create(uczen=uczen, data=data_lekcji, przedmiot_karta=karta, defaults={'stawka': nauczyciel.stawka_dla(karta.przedmiot, karta.poziom) if nauczyciel else None})
                        else:
                            _, stworzona = Lekcja.objects.get_or_create(uczen=uczen, data=data_lekcji, przedmiot_karta__isnull=True, defaults={'stawka': nauczyciel.stawka_dla(uczen.przedmiot, uczen.poziom) if nauczyciel else None})
                        if stworzona:
                            utworzone += 1
                        if nauczyciel:
                            Dostepnosc.objects.get_or_create(
                                nauczyciel=nauczyciel,
                                data_od=dzien,
                                data_do=dzien,
                                godzina_od=godzina,
                                godzina_do=(datetime.combine(date(2000, 1, 1), godzina) + timedelta(minutes=GODZINA_LEKCJI)).time(),
                            )

                dzien += timedelta(days=1)
# r21 pkt 1: stare terminy odwołujemy tylko gdy utworzono co najmniej jeden nowy
        odwolane = 0
        if utworzone:
            qs_stare = Lekcja.objects.filter(uczen=uczen, odwolana=False, data__gte=timezone.now())
            if karta:
                qs_stare = qs_stare.filter(przedmiot_karta=karta)
            else:
                qs_stare = qs_stare.filter(przedmiot_karta__isnull=True)
            for stara in qs_stare:
                lok = timezone.localtime(stara.data)
                if (lok.weekday(), lok.strftime('%H:%M')) not in nowe_sloty:
                    stara.odwolana = True
                    stara.save(update_fields=['odwolana'])
                    odwolane += 1
                    zaloguj_zmiane(request.user, 'odwolano_lekcje', f'{uczen.imie_ucznia} {uczen.nazwisko_rodzica} — odwołano {odwolane} starych terminów (edycja zajęć cyklicznych).', uczen)
        # r21 pkt 2: ile terminów MIAŁO się zmieścić (wszystkie pasujące dni zakresu)
        razem = 0
        d = od_dnia
        while d <= do_dnia:
            if d.weekday() in {sl[0] for sl in sloty}:
                razem += sum(1 for sl in sloty if sl[0] == d.weekday())
            d += timedelta(days=1)
        if pominiete_konflikt or pominiete_poza_grafikiem:
            komunikaty = []
            if pominiete_konflikt:
                komunikaty.append(f'{pominiete_konflikt} terminów z konfliktem (nauczyciel ma już wtedy lekcję)')
            if pominiete_poza_grafikiem: komunikaty.append(f'{pominiete_poza_grafikiem} terminów, których nie ma w grafiku korepetytora (tej godziny nie ma w „Mój tydzień”)')

            if utworzone == 0:
                messages.error(
                    request,
                    'Nie wpisałem żadnego terminu — ' + ' oraz '.join(komunikaty)
                    + '. Sprawdź dostępność korepetytora w „Mój tydzień” (dni, w których pracuje).'
                )
            else:
                messages.warning(
                    request,
                    f'Pominięto: ' + ' oraz '.join(komunikaty) + '. '
                                        f'Wpisano {utworzone} terminów do {do_dnia:%d.%m.%Y}.'
                    + (f' Odwołano {odwolane} starych terminów.' if odwolane else '')
                    + (f' UWAGA: zmieściło się tylko {utworzone} z {razem} terminów — w pozostałych tygodniach korepetytor ma inną dostępność (np. inną przerwę).' if utworzone < razem else ''),
                )
        else:
            messages.success(
                request,
                f'Stałe lekcje umówione — wpisano {utworzone} terminów do {do_dnia:%d.%m.%Y}. '
                'Korepetytor ma zablokowane godziny w kalendarzu.'
                + (f' Odwołano {odwolane} starych terminów.' if odwolane else ''),
            )
        # flaga "zajęcia cykliczne" dotyczy ucznia (niezależnie od przedmiotu)
        if utworzone and not uczen.zajecia_cykliczne:
            uczen.zajecia_cykliczne = True
            uczen.save(update_fields=['zajecia_cykliczne'])
        # link Meet: dla dodatkowego przedmiotu zapisujemy na jego karcie,
        # dla głównego — na karcie ucznia (jak dotychczas)
        if karta:
            if link_meet:
                karta.link_meet = link_meet
                karta.save()
        elif link_meet:
            uczen.link_meet = link_meet
            uczen.save()
        else:
            if not uczen.pk or uczen.zajecia_cykliczne:
                uczen.save(update_fields=['zajecia_cykliczne'])
        biezacy_link = karta.link_meet if karta else uczen.link_meet
        if biezacy_link:
            messages.info(
                request,
                'Link Meet zapisany — rodzic dostanie go automatycznie w przypomnieniu '
                '60 minut przed każdą lekcją.',
            )
        return redirect('lekcje')

    # EDYCJA: formularz podstawia obecne przyszłe sloty ucznia na tym przedmiocie
    # (dzień tygodnia + godzina), żeby można było zmienić godzinę zamiast dokładać
    qs_sloty = Lekcja.objects.filter(uczen=uczen, odwolana=False, data__gte=timezone.now())
    if karta:
        qs_sloty = qs_sloty.filter(przedmiot_karta=karta)
    else:
        qs_sloty = qs_sloty.filter(przedmiot_karta__isnull=True)
    seen_sloty = set()
    istniejace_sloty = []
    for l in qs_sloty.order_by('data'):
        lok = timezone.localtime(l.data)
        klucz = (lok.weekday(), lok.strftime('%H:%M'))
        if klucz not in seen_sloty:
            seen_sloty.add(klucz)
            istniejace_sloty.append({'dzien': lok.weekday(), 'godzina': lok.strftime('%H:%M')})
    istniejace_sloty.sort(key=lambda sl: (sl['dzien'], sl['godzina']))    
    return render(request, 'konta/lekcja_cykliczna.html', {
        'uczen': uczen,
        'karta': karta,
        'przedmioty_ucznia': list(uczen.przedmioty_ucznia.all()),
        'biezacy_link_meet': (karta.link_meet if karta else uczen.link_meet) or '',
        'godziny': [f'{h:02d}:00' for h in range(6, 22)],
        'dzisiaj': date.today().isoformat(),
        'domyslny_koniec': (date.today() + timedelta(days=92)).isoformat(),
        'nauczyciel_id': nauczyciel.id if nauczyciel else '',      
        'dni_tygodnia': [
            (0, 'poniedziałek'), (1, 'wtorek'), (2, 'środa'), (3, 'czwartek'),
            (4, 'piątek'), (5, 'sobota'), (6, 'niedziela'),
        ],
        'wiersze_slotow': istniejace_sloty or [None],
    })

KATEGORIE_ZAZALEN = ['aplikacja', 'zajęcia', 'pracownik', 'pomysły']

import json as _json
from django.http import JsonResponse as _JsonResponse
from django.views.decorators.csrf import csrf_exempt as _csrf_exempt


@login_required
def ocena_lekcji(request, lekcja_id):
    """Formularz korepetytora PO lekcji (6 pytań). Dostęp: korepetytor prowadzący
    tę lekcję albo szef. Odpowiedź na pyt. 1 (tak/nie) przenosi ucznia u settera
    między etapami — status wylicza _etap_ucznia automatycznie po zapisie."""
    lekcja = get_object_or_404(
        Lekcja.objects.select_related('uczen', 'przedmiot_karta'), pk=lekcja_id,
    )
    nauczyciel = _nauczyciel_lekcji(lekcja, lekcja.uczen)
    wlasny = nauczyciel and getattr(request.user, 'nauczyciel_id', None) == nauczyciel.id
    if not czy_szef(request.user) and not wlasny:
        raise PermissionDenied
    # odwołana lekcja: formularza po lekcji NIE da się wypełnić (dla nikogo — też dla szefa)
    if lekcja.odwolana:
        messages.error(
            request,
            f'Lekcja {timezone.localtime(lekcja.data):%d.%m.%Y %H:%M} jest odwołana — formularza po lekcji nie można wypełnić.',
        )
        if getattr(request.user, 'nauczyciel_id', None):
            return redirect('moj_tydzien')
        return redirect('kalendarz_zbiorczy')
    # formularz dostępny dopiero PO zakończeniu lekcji — inaczej K mógłby „nabić” sobie lekcje z góry
    start_lekcji = timezone.localtime(lekcja.data)
    koniec_lekcji = start_lekcji + timedelta(minutes=GODZINA_LEKCJI)
    if koniec_lekcji > timezone.now() and not czy_szef(request.user):
        if start_lekcji > timezone.now():
            tekst = f'Ta lekcja jeszcze się nie zaczęła (start: {start_lekcji:%d.%m.%Y %H:%M}) — formularz po lekcji otworzy się po jej zakończeniu.'
        else:
            tekst = f'Lekcja jeszcze trwa — formularz po lekcji będzie dostępny po jej zakończeniu ({koniec_lekcji:%d.%m.%Y %H:%M}).'
        messages.error(request, tekst)
        if getattr(request.user, 'nauczyciel_id', None):
            return redirect('moj_tydzien')
        return redirect('kalendarz_zbiorczy')
    ocena = OcenaLekcji.objects.filter(lekcja=lekcja).first()
    dane_post = None
    nie_wybrane = bool(ocena and ocena.odbyla_sie is False)
    skupienie_wybrane = ocena.skupienie if ocena else None

    if request.method == 'POST':
        odbyla_txt = (request.POST.get('odbyla_sie') or '').strip()
        powod = (request.POST.get('powod_nieodbycia') or '').strip()
        temat = (request.POST.get('temat') or '').strip()
        skupienie_txt = (request.POST.get('skupienie') or '').strip()
        skupienie_wyjasnienie = (request.POST.get('skupienie_wyjasnienie') or '').strip()
        dobrze = (request.POST.get('dobrze_poszlo') or '').strip()
        zle = (request.POST.get('nie_poszlo') or '').strip()
        zadanie = (request.POST.get('zadanie_domowe') or '').strip()
        bledy = []
        dane = None
        if odbyla_txt == 'nie':
            if powod not in dict(OcenaLekcji.POWODY_NIEODBYCIA):
                bledy.append('Wybierz powód, dlaczego lekcja się nie odbyła.')
            else:
                # przy „nie” dalszych pytań nie ma — pola zostają puste
                dane = {
                    'odbyla_sie': False, 'powod_nieodbycia': powod,
                    'temat': '', 'skupienie': None, 'skupienie_wyjasnienie': '',
                    'dobrze_poszlo': '', 'nie_poszlo': '', 'zadanie_domowe': '',
                }
        elif odbyla_txt == 'tak':
            if not temat:
                bledy.append('Wpisz temat — co dokładnie dzisiaj przerobiliście.')
            skupienie = None
            if skupienie_txt:
                try:
                    skupienie = int(skupienie_txt)
                except ValueError:
                    skupienie = None
            if skupienie is None or not 1 <= skupienie <= 5:
                bledy.append('Wybierz skupienie od 1 do 5.')
            elif skupienie < 4 and not skupienie_wyjasnienie:
                bledy.append('Przy skupieniu poniżej 4 wpisz, co dokładnie się działo.')
            if not dobrze:
                bledy.append('Wpisz, co dobrze poszło (lub „-”, jeśli nic).')
            if not zle:
                bledy.append('Wpisz, co poszło nie tak (lub „-”, jeśli nic).')
            if not zadanie:
                bledy.append('Wpisz zadanie domowe (lub „-”, jeśli nie było).')
            if not bledy:
                dane = {
                    'odbyla_sie': True, 'powod_nieodbycia': '',
                    'temat': temat, 'skupienie': skupienie,
                    'skupienie_wyjasnienie': skupienie_wyjasnienie if skupienie and skupienie < 4 else '',
                    'dobrze_poszlo': dobrze, 'nie_poszlo': zle, 'zadanie_domowe': zadanie,
                }
        else:
            bledy.append('Odpowiedz, czy lekcja się odbyła (tak / nie).')
        if bledy:
            for b in bledy:
                messages.error(request, b)
            # odpowiedzi z formularza zostają widoczne po błędzie (nie trzeba pisać od nowa)
            dane_post = request.POST
            nie_wybrane = (odbyla_txt == 'nie')
            skupienie_wybrane = None
            if skupienie_txt:
                try:
                    skupienie_wybrane = int(skupienie_txt)
                except ValueError:
                    skupienie_wybrane = None
        else:
            dane_post = None
            if ocena is None:
                ocena = OcenaLekcji(lekcja=lekcja)
            for klucz, wartosc in dane.items():
                setattr(ocena, klucz, wartosc)
            ocena.wypelnil = request.user
            ocena.save()
            zaloguj_zmiane(
                request.user, 'feedback_lekcji',
                f'{lekcja.uczen.imie_ucznia} {lekcja.uczen.nazwisko_rodzica} — feedback po lekcji '
                f'{timezone.localtime(lekcja.data):%d.%m.%Y %H:%M}: odbyła się = '
                f'{"tak" if ocena.odbyla_sie else "nie"}' + (f' ({ocena.get_powod_nieodbycia_display()})' if ocena.odbyla_sie is False else '.'),
                lekcja.uczen,
            )
            messages.success(
                request,
                'Formularz po lekcji zapisany — uczeń przeszedł do kolejnego etapu u settera.',
            )
            if getattr(request.user, 'nauczyciel_id', None):
                return redirect('moj_tydzien')
            return redirect('kalendarz_zbiorczy')

    return render(request, 'konta/ocena_lekcji.html', {
        'lekcja': lekcja,
        'uczen': lekcja.uczen,
        'karta': lekcja.przedmiot_karta,
        'ocena': ocena,
        'powody': OcenaLekcji.POWODY_NIEODBYCIA,
        'nauczyciel': nauczyciel,
        'dane_post': dane_post,
        'nie_wybrane': nie_wybrane,
        'skupienie_wybrane': skupienie_wybrane,
    })


def _ip_z_zadania(request):
    """IP klienta (pierwszy z X-Forwarded-For, gdy PA podstawia proxy)."""
    xff = request.META.get('HTTP_X_FORWARDED_FOR', '')
    if xff:
        return xff.split(',')[0].strip()
    return request.META.get('REMOTE_ADDR', '')


@_csrf_exempt
def api_contact(request):
    """Formularz ze strony publicznej (strona POSTuje JSON na /api/contact).
    Wysyła maila na biuro (EMAILE_POWIADOMIEN) i/lub powiadomienie na DISCORD_WEBHOOK_URL.
    Zabezpieczenia antyspamowe: limit 10 KB body, rate-limit 5 zgłoszeń/godz. na IP,
    honeypot (pole „website”), walidacja pól. Boty dostają udawany sukces {'ok': true}."""
    import os as _os
    if request.method != 'POST':
        return _JsonResponse({'ok': False, 'error': 'Tylko POST.'}, status=405)
    if int(request.headers.get('Content-Length') or 0) > 10_240:
        return _JsonResponse({'ok': False, 'error': 'Za duże zapytanie.'}, status=413)
    try:
        dane = _json.loads(request.body.decode('utf-8') or '{}')
        if not isinstance(dane, dict):
            dane = {}
    except ValueError:
        dane = request.POST.dict()

    def _pole(nazwa, maks):
        return str(dane.get(nazwa, '') or '')[:maks].replace('\r', ' ').replace('\n', ' ').strip()

    # honeypot: wypełnione „website” = bot -> udajemy sukces, nic nie wysyłamy
    if dane.get('website'):
        return _JsonResponse({'ok': True})
    # rate-limit per IP: max 5 zgłoszeń na godzinę
    klucz = f'api_contact:{_ip_z_zadania(request)}'
    if not cache.add(klucz, 1, timeout=3600):
        try:
            cache.incr(klucz)
        except ValueError:
            cache.set(klucz, 1, timeout=3600)
    if (cache.get(klucz) or 0) > 5:
        return _JsonResponse({'ok': True})  # udajemy sukces, żeby bot nie wiedział

    name = _pole('name', 100)
    subject = _pole('subject', 200)
    level = _pole('level', 100)
    goal = _pole('goal', 500)
    phone = _pole('phone', 20)
    email = _pole('email', 254)
    slowa_imienia = name.split()
    litery_slowa = [len(re.sub(r'[^A-Za-ząćęłńóśźżĄĆĘŁŃÓŚŹŻ]', '', s)) for s in slowa_imienia]
    if len(slowa_imienia) < 2 or any(l < 2 for l in litery_slowa):
        return _JsonResponse({'ok': False, 'error': 'Podaj imię i nazwisko.'}, status=400)
    if phone and not re.fullmatch(r'[0-9+\- ]{5,20}', phone):
        return _JsonResponse({'ok': False, 'error': 'Nieprawidłowy numer telefonu.'}, status=400)
    if email:
        from django.core.validators import validate_email
        try:
            validate_email(email)
        except Exception:
            return _JsonResponse({'ok': False, 'error': 'Nieprawidłowy adres e-mail.'}, status=400)
    tresc = (
        f"Imię i nazwisko: {name}\n"
        f"Przedmiot: {subject}\n"
        f"Poziom/klasa: {level}\n"
        f"Cel nauki: {goal}\n"
        f"Telefon: {phone}\n"
        f"E-mail: {email}\n"
    )
    ok = False
    odbiorcy = list(getattr(settings, 'EMAILE_POWIADOMIEN', []))
    if odbiorcy:
        try:
            send_mail('Nowe zgłoszenie ze strony www', tresc, None, odbiorcy)
            ok = True
        except Exception as e:
            zapisz_blad_maila('api_contact', e)
    webhook = _os.environ.get('DISCORD_WEBHOOK_URL', '')
    if webhook:
        try:
            import urllib.request as _urllib
            zadanie = _urllib.Request(
                webhook,
                data=_json.dumps({'content': '**Nowe zgłoszenie ze strony www**\n' + tresc}).encode('utf-8'),
                headers={'Content-Type': 'application/json', 'User-Agent': 'NowoczesneKorepetycje-Zgloszenia/1.0'},
                method='POST',
            )
            with _urllib.urlopen(zadanie, timeout=10) as odp:
                if odp.status in (200, 204):
                    ok = True
        except Exception as e:
            zapisz_blad_maila('api_contact_webhook', e)
    if ok:
        return _JsonResponse({'ok': True})
    return _JsonResponse({'ok': False, 'error': 'Nie udało się wysłać zgłoszenia.'}, status=500)


@_csrf_exempt
def api_opinia(request):
    """Formularz opinii ze strony publicznej (strona POSTuje JSON na /api/opinia).
    Wysyła maila na biuro (EMAILE_POWIADOMIEN = biuro.nowoczesne.korepetycje@gmail.com).
    Antyspam jak w api_contact: limit 10 KB body, rate-limit 5 opinii/godz. na IP,
    honeypot (pole „website”). Boty dostają udawany sukces {'ok': true}."""
    if request.method != 'POST':
        return _JsonResponse({'ok': False, 'error': 'Tylko POST.'}, status=405)
    if int(request.headers.get('Content-Length') or 0) > 10_240:
        return _JsonResponse({'ok': False, 'error': 'Za duże zapytanie.'}, status=413)
    try:
        dane = _json.loads(request.body.decode('utf-8') or '{}')
        if not isinstance(dane, dict):
            dane = {}
    except ValueError:
        dane = request.POST.dict()

    # honeypot: wypełnione „website” = bot -> udajemy sukces, nic nie wysyłamy
    if dane.get('website'):
        return _JsonResponse({'ok': True})
    # rate-limit per IP: max 5 opinii na godzinę
    klucz = f'api_opinia:{_ip_z_zadania(request)}'
    if not cache.add(klucz, 1, timeout=3600):
        try:
            cache.incr(klucz)
        except ValueError:
            cache.set(klucz, 1, timeout=3600)
    if (cache.get(klucz) or 0) > 5:
        return _JsonResponse({'ok': True})  # udajemy sukces, żeby bot nie wiedział

    def _pole(nazwa, maks):
        return str(dane.get(nazwa, '') or '')[:maks].strip()

    autor = _pole('name', 100)
    tekst = re.sub(r'\s+', ' ', str(dane.get('text', '') or '')[:1000]).strip()
    strona = _pole('page', 200)
    if len(autor) < 2:
        return _JsonResponse({'ok': False, 'error': 'Podaj imię.'}, status=400)
    if len(tekst) < 10:
        return _JsonResponse({'ok': False, 'error': 'Opinia jest za krótka (min. 10 znaków).'}, status=400)
    tresc = (
        f"Autor: {autor}\n"
        f"Strona: {strona or '/'}\n"
        f"Opinia:\n{tekst}\n"
    )
    odbiorcy = list(getattr(settings, 'EMAILE_POWIADOMIEN', []))
    if not odbiorcy:
        return _JsonResponse({'ok': False, 'error': 'Brak skonfigurowanych odbiorców.'}, status=500)
    try:
        send_mail('Nowa opinia ze strony www', tresc, None, odbiorcy)
    except Exception as e:
        zapisz_blad_maila('api_opinia', e)
        return _JsonResponse({'ok': False, 'error': 'Nie udało się wysłać — spróbuj później.'}, status=500)
    return _JsonResponse({'ok': True})


STRONY_CMS = [
    ('home', 'Strona główna'), ('cennik', 'Cennik'), ('o-nas', 'O nas'), ('kontakt', 'Kontakt'),
    ('jak-uczymy', 'Jak uczymy'), ('zajecia', 'Zajęcia'), ('start', 'Start'),
    ('dziekujemy', 'Dziękujemy'), ('regulamin', 'Regulamin'),
    ('polityka-prywatnosci', 'Polityka prywatności'), ('polityka-cookies', 'Polityka cookies'),
    ('matematyka', 'Przedmiot: Matematyka'), ('angielski', 'Przedmiot: Angielski'),
    ('hiszpanski', 'Przedmiot: Hiszpański'), ('biologia', 'Przedmiot: Biologia'),
    ('chemia', 'Przedmiot: Chemia'), ('fizyka', 'Przedmiot: Fizyka'),
    ('polski', 'Przedmiot: Polski'), ('geografia', 'Przedmiot: Geography'),
    ('niemiecki', 'Przedmiot: Język niemiecki'), ('informatyka', 'Przedmiot: Informatyka'),
    ('filozofia', 'Przedmiot: Filozofia'),
]


def _domyslny_content():
    return {
        'copy': {'home-headline': '', 'home-intro': ''},
        'stats': {'tutors': 50, 'students': 550, 'retention': 93},
        'images': {},
        'prices': {
            'matematyka': [90, 120, 170], 'angielski': [90, 120, 170, 200], 'hiszpanski': [90, 120],
            'biologia': [90, 120], 'chemia': [90, 120], 'fizyka': [90], 'polski': [90, 120, 170],
            'geografia': [90, 120], 'niemiecki': [90, 120], 'informatyka': [90, 120],
            'filozofia': [90, 120, 170],
        },
        'subjects': [], 'pages': [], 'reviews': [],
    }


def _sloty_dostepne(slug):
    """Sloty data-nk-slot z HTML podstrony: {klucz: {text, section}} — section = najbliższy nagłówek („gdzie to jest”)."""
    import re as _re
    katalog = getattr(settings, 'NK_STRONA_DIR', '/home/NowoczesneKorepetycje/strona')
    pliki = [katalog + '/index.html'] if slug == 'home' else [f'{katalog}/{slug}/index.html']
    sloty = {}
    for p in pliki:
        try:
            html = open(p, encoding='utf-8').read()
        except Exception:
            continue
        section = ''
        for m in _re.finditer(r'<(h[1-6])[^>]*>([^<]{1,120})</h[1-6]>|data-nk-slot="([^"]+)"[^>]*>([^<]{1,300})', html):
            if m.group(1):
                section = m.group(2).strip()
            else:
                sloty[m.group(3)] = {'text': m.group(4).strip(), 'section': section}
    return sloty


def _content_ze_salda():
    import os as _os
    plik = getattr(settings, 'NK_CONTENT_JSON', '/home/NowoczesneKorepetycje/strona/content.json')
    try:
        with open(plik, encoding='utf-8') as f:
            dane = _json.load(f)
        if isinstance(dane, dict):
            return dane
    except Exception:
        pass
    return _domyslny_content()


def api_content(request):
    """Kontent CMS dla strony (cms.js woła /api/content)."""
    return _JsonResponse(_content_ze_salda())


@login_required
def cms_strony(request):
    """Stary CMS wyłączony — treścią strony zarządza się teraz w nowym panelu /cms/ (SSO)."""
    return redirect('/cms/')
def _link_do_dnia(zg):
    """URL /moj-tydzien/<nauczyciel_id>/?rok=..&miesiac=..&dzien=.. dla zgłoszeń z danymi
    (nauczyciel_id + dzien) — np. „usuń zakres”. Zwraca None, gdy brak danych."""
    dane = zg.dane or {}
    nid = dane.get('nauczyciel_id')
    dzien_txt = dane.get('dzien')
    if not nid or not dzien_txt:
        return None
    try:
        d = date.fromisoformat(dzien_txt)
    except ValueError:
        return None
    return f'/moj-tydzien/{nid}/?rok={d.year}&miesiac={d.month}&dzien={d.day}'

def _link_do_lekcji(zg):
    """URL /lekcje/?rok=..&miesiac=..#uczen-.. dla zgłoszenia z danymi (lekcja_id / uczen_id / dzien).
    Zwraca None, gdy zgłoszenie nie dotyczy konkretnego ucznia/lekcji."""
    dane = zg.dane or {}
    uczen_id = dane.get('uczen_id')
    lok = None
    lekcja_id = dane.get('lekcja_id')
    if lekcja_id:
        lekcja = Lekcja.objects.filter(pk=lekcja_id).select_related('uczen').first()
        if lekcja:
            uczen_id = uczen_id or lekcja.uczen_id
            lok = timezone.localtime(lekcja.data)
    if not uczen_id:
        return None
    if lok is None and dane.get('dzien'):
        try:
            lok = timezone.make_aware(datetime.combine(date.fromisoformat(dane['dzien']), time(12, 0)))
        except ValueError:
            lok = None
    if lok is None:
        lok = timezone.now()
    return f'/lekcje/?rok={lok.year}&miesiac={lok.month}#uczen-{uczen_id}'


@login_required
def zazalenie(request):
    if request.method == 'POST':
        kategoria = request.POST.get('kategoria', '')
        notatka = strip_tags(request.POST.get('notatka', '')).strip()
        strona = request.POST.get('strona', '')
        if kategoria in KATEGORIE_ZAZALEN and notatka:
            # blokada podwójnego wysłania (dwuklik „Wyślij”): identyczne zgłoszenie
            # od tego samego użytkownika w ciągu 10 s = dubel → ignorujemy
            dubel = Zgloszenie.objects.filter(
                autor=request.user, kategoria=kategoria, tresc=notatka, strona=strona,
                utworzone__gte=timezone.now() - timedelta(seconds=10),
            ).exists()
            if dubel:
                messages.info(request, 'To zgłoszenie zostało już wysłane — ignoruję powtórzenie.')
            else:
                Zgloszenie.objects.create(
                    autor=request.user,
                    kategoria=kategoria,
                    tresc=notatka,
                    strona=strona,
                )
                messages.success(request, 'Zgłoszenie zapisane.')
                zaloguj_zmiane(request.user, 'zgloszenie', f'Zgłoszenie ({kategoria}) ze strony {strona}: {notatka[:200]}')
        else:
            messages.error(request, 'Wybierz kategorię i napisz treść zgłoszenia.')
            # przy błędzie tekst zostaje — wraca na tę samą stronę i jest nadal wpisany
            request.session['zazalenie_draft'] = {'kategoria': kategoria, 'notatka': notatka}
        # zostajemy na tej samej stronie (ukryte pole „strona” z formularza), a nie na Start
        cel = strona if strona.startswith('/') and not strona.startswith('//') else ''
        if not cel:
            ref = request.META.get('HTTP_REFERER') or ''
            wlasna = f'{request.scheme}://{request.get_host()}'
            cel = ref[len(wlasna):] if ref.startswith(wlasna) else ''
        return redirect(cel or 'pulpit')
    return redirect('pulpit')

@login_required
def zgloszenia(request):
    """Zakładka Zgłoszenia — TYLKO szef/koordynator. Aktywne / zrealizowane (do końca miesiąca)."""
    if not (czy_szef(request.user) or czy_koordynator(request.user)):
        raise PermissionDenied
    if request.method == 'POST':
        zg = get_object_or_404(Zgloszenie, pk=request.POST.get('zgloszenie_id'))
        if 'zrealizuj' in request.POST:
            zg.zrealizowane = True
            zg.zrealizowane_kiedy = timezone.now()
            zg.zrealizowane_przez = request.user
            zg.save(update_fields=['zrealizowane', 'zrealizowane_kiedy', 'zrealizowane_przez'])
            messages.success(request, 'Zgłoszenie oznaczone jako zrealizowane.')
        elif 'przywroc' in request.POST:
            zg.zrealizowane = False
            zg.zrealizowane_kiedy = None
            zg.zrealizowane_przez = None
            zg.save(update_fields=['zrealizowane', 'zrealizowane_kiedy', 'zrealizowane_przez'])
            messages.success(request, 'Zgłoszenie wróciło do aktywnych.')
        return redirect('zgloszenia')
    dzis = timezone.localdate()
    granica = date(dzis.year, dzis.month, 1)
    aktywne = list(Zgloszenie.objects.filter(zrealizowane=False).select_related('autor'))
    zrealizowane = list(Zgloszenie.objects.filter(zrealizowane=True, zrealizowane_kiedy__date__gte=granica).select_related('autor', 'zrealizowane_przez'))
    # przycisk „Przejdź do lekcji” — miesiąc lekcji + kotwica wiersza ucznia na /lekcje/
    for z in aktywne + zrealizowane:
        z.link_do_lekcji = _link_do_lekcji(z)
        z.link_do_dnia = _link_do_dnia(z)
    return render(request, 'konta/zgloszenia.html', {
        'aktywne': aktywne,
        'zrealizowane': zrealizowane,
    })

def _zastosuj_zgloszenie(zg, post=None, kto=None):
    """Stosuje do kalendarzy akcję zapisaną w zgłoszeniu kategorii 'zajęcia'
    (ta sama logika co akcje szefa w kalendarz_dane). Zwraca (ok, komunikat)."""
    dane = zg.dane or {}
    akcja = dane.get('akcja')
    nauczyciel = Nauczyciel.objects.filter(pk=dane.get('nauczyciel_id')).first()
    if not nauczyciel:
        return False, 'Brak karty korepetytora powiązanego ze zgłoszeniem.'
    nazwa_n = f'{nauczyciel.imie} {nauczyciel.nazwisko}'.strip().lower()
    try:
        dzien_data = date.fromisoformat(dane.get('dzien', ''))
    except ValueError:
        return False, 'Nieprawidłowa data w zgłoszeniu.'
    if akcja in ('odwolaj_lekcje', 'przywroc_lekcje'):
        lekcja = Lekcja.objects.filter(pk=dane.get('lekcja_id')).first()
        if not lekcja or not lekcja_jest_u_nauczyciela(lekcja, nazwa_n):
            return False, 'Nie znaleziono lekcji do odwołania.'
        if akcja == 'odwolaj_lekcje' and not lekcja.odwolana:
            start_l = timezone.localtime(lekcja.data)
            koniec_l = start_l + timedelta(minutes=GODZINA_LEKCJI)
            if start_l <= timezone.now() < koniec_l:
                return False, f'Ta lekcja właśnie trwa ({start_l:%H:%M}–{koniec_l:%H:%M}) — nie można jej teraz odwołać.'
        lekcja.odwolana = (akcja == 'odwolaj_lekcje')
        lekcja.save(update_fields=['odwolana'])
        if kto is not None:
            zaloguj_zmiane(
                kto, 'odwolano_lekcje' if lekcja.odwolana else 'przywrocono_lekcje',
                f'{lekcja.uczen.imie_ucznia} {lekcja.uczen.nazwisko_rodzica} — '
                + ('odwołano' if lekcja.odwolana else 'przywrócono') + ' zajęcia '
                f'{timezone.localtime(lekcja.data):%d.%m.%Y %H:%M} (zatwierdzenie zgłoszenia #{zg.id}).',
                lekcja.uczen,
            )
        return True, ((f'Odwołano zajęcia {timezone.localtime(lekcja.data):%d.%m.%Y %H:%M} '
                       f'(uczeń: {lekcja.uczen}) — widoczne we wszystkich kalendarzach.')
                      if lekcja.odwolana else
                      (f'Przywrócono zajęcia {timezone.localtime(lekcja.data):%d.%m.%Y %H:%M} '
                       f'(uczeń: {lekcja.uczen}) — widoczne we wszystkich kalendarzach.'))
    if akcja == 'przesun_lekcje':
        lekcja = Lekcja.objects.filter(pk=dane.get('lekcja_id')).first()
        if not lekcja or not lekcja_jest_u_nauczyciela(lekcja, nazwa_n):
            return False, 'Nie znaleziono lekcji do przesunięcia.'
        post = post or {}
        # gdy koordynator nie wybierze ręcznie — bierzemy dzień/godzinę wybrane przez korepetytora w zgłoszeniu
        src_dzien = post.get('nowy_dzien') or dane.get('nowy_dzien', '')
        src_godzina = post.get('nowa_godzina') or dane.get('nowa_godzina', '')
        try:
            nowy_dzien = date.fromisoformat(src_dzien)
            nowa_godzina = datetime.strptime(src_godzina, '%H:%M').time()
        except ValueError:
            return False, 'Wybierz nowy dzień i godzinę (zgłoszenie nie zawiera poprawnego terminu).'
        if nowa_godzina < time(6, 0) or nowa_godzina > time(20, 0):
            return False, f'Godzina {nowa_godzina:%H:%M} jest poza godzinami pracy — lekcje zaczynają się 6:00-20:00 (koniec najpóźniej 21:00).'
        if timezone.make_aware(datetime.combine(nowy_dzien, nowa_godzina)) < timezone.now():
            return False, f'Ten termin ({nowy_dzien:%d.%m.%Y} o {nowa_godzina:%H:%M}) już minął — wybierz przyszły termin.'
        stara = timezone.localtime(lekcja.data)
        pon = stara.date() - timedelta(days=stara.date().weekday())
        if not (pon <= nowy_dzien <= pon + timedelta(days=6)):
            return False, 'Nowy termin musi być w tym samym tygodniu co lekcja.'
        if nowy_dzien == stara.date() and nowa_godzina == stara.time():
            return False, 'To już jest ten termin.'
        if nowa_godzina.strftime('%H:%M') not in wolne_godziny_nauczyciela(nauczyciel, nowy_dzien, pomijaj_uczen_id=lekcja.uczen_id):
            return False, f'Korepetytor nie ma wolnej godziny {nowy_dzien:%d.%m} o {nowa_godzina:%H:%M}.'
        lekcja.data = timezone.make_aware(datetime.combine(nowy_dzien, nowa_godzina))
        lekcja.save(update_fields=['data'])
        # „1. lekcja" w Płatnościach podąża za przesunięciem, gdy przesuwana była właśnie ona
        _zsynchronizuj_pierwsza_lekcje(lekcja.uczen, stara=stara, nowa=lekcja.data)
        if kto is not None:
            zaloguj_zmiane(
                kto, 'przesunieto_lekcje',
                f'{lekcja.uczen.imie_ucznia} {lekcja.uczen.nazwisko_rodzica} — przesunięto zajęcia: '
                f'{stara:%d.%m.%Y %H:%M} → {nowy_dzien:%d.%m.%Y} {nowa_godzina:%H:%M} (zatwierdzenie zgłoszenia #{zg.id}).',
                lekcja.uczen,
            )
        return True, (f'Przesunięto zajęcia: {stara:%d.%m.%Y %H:%M} → {nowy_dzien:%d.%m.%Y} {nowa_godzina:%H:%M} '
                      '— weszło do wszystkich kalendarzy.')
    if akcja in ('usun_zakres', 'usun_caly_zakres', 'wyczysc_dzien'):
        try:
            start = datetime.strptime(dane.get('od') or '00:00', '%H:%M').time()
            koniec = datetime.strptime(dane.get('do') or '23:59', '%H:%M').time()
        except ValueError:
            return False, 'Nieprawidłowy zakres godzin w zgłoszeniu.'
        q = Lekcja.objects.filter(odwolana=False)
        if akcja == 'usun_caly_zakres':
            q = q.filter(data__date__gte=dzien_data)
        else:
            q = q.filter(data__date=dzien_data)
        lekcje = [
            l for l in q.select_related('uczen', 'przedmiot_karta')
            if lekcja_jest_u_nauczyciela(l, nazwa_n)
            and (akcja == 'wyczysc_dzien' or start <= timezone.localtime(l.data).time() < koniec)
        ]
        # zajęcia w zakresie odwołujemy, żeby zniknęły ze wszystkich kalendarzy
        for l in lekcje:
            l.odwolana = True
            l.save(update_fields=['odwolana'])
        dostep_q = Dostepnosc.objects.filter(nauczyciel=nauczyciel)
        if akcja == 'usun_caly_zakres':
            # tylko ten dzień tygodnia (week_day: 1=niedziela..7=sobota)
            dostep_q = dostep_q.filter(
                data_od__gte=dzien_data,
                data_od__week_day=dzien_data.isoweekday() % 7 + 1,
                godzina_od__gte=start, godzina_do__lte=koniec,
            )
        elif akcja == 'usun_zakres':
            dostep_q = dostep_q.filter(data_od=dzien_data, godzina_od__gte=start, godzina_do__lte=koniec)
        else:
            dostep_q = dostep_q.filter(data_od=dzien_data)
        usuniete = dostep_q.delete()[0]
        teksty = {
            'usun_zakres': f'usunięto zakres {start:%H:%M}–{koniec:%H:%M} tylko dnia {dzien_data:%d.%m.%Y}',
            'usun_caly_zakres': f'usunięto CAŁY zakres {start:%H:%M}–{koniec:%H:%M} od {dzien_data:%d.%m.%Y} w przód',
            'wyczysc_dzien': f'wyczyszczono cały dzień {dzien_data:%d.%m.%Y}',
        }
        return True, (f'{teksty[akcja]} ({usuniete} terminów); odwołano {len(lekcje)} zajęć w tym zakresie '
                      '— weszło do wszystkich kalendarzy.')
    return False, f'Nieznana akcja zgłoszenia: {akcja}'


@login_required
def rozpatrz_zgloszenie(request, zgloszenie_id):
    """Rozpatrywanie zgłoszenia kategorii 'zajęcia' — TYLKO szef/koordynator.
    GET: szczegóły zgłoszenia + formularz (dla przesunięcia: wybór nowego dnia/godziny).
    POST 'zatwierdz': stosuje akcję do wszystkich kalendarzy i zamyka zgłoszenie.
    POST 'odrzuc': zamyka zgłoszenie bez wprowadzania zmian."""
    if not (czy_szef(request.user) or czy_koordynator(request.user)):
        raise PermissionDenied
    zg = get_object_or_404(Zgloszenie.objects.select_related('autor'), pk=zgloszenie_id)
    dane = zg.dane or {}
    nauczyciel = Nauczyciel.objects.filter(pk=dane.get('nauczyciel_id')).first()
    lekcja = None
    if dane.get('lekcja_id'):
        lekcja = Lekcja.objects.filter(pk=dane['lekcja_id']).select_related('uczen', 'przedmiot_karta').first()
    dni_tygodnia = []
    wolne_per_dzien = {}
    if lekcja and nauczyciel and dane.get('akcja') == 'przesun_lekcje':
        stara = timezone.localtime(lekcja.data)
        pon = stara.date() - timedelta(days=stara.date().weekday())
        for i in range(7):
            d = pon + timedelta(days=i)
            dni_tygodnia.append(d)
            wolne_per_dzien[d.isoformat()] = wolne_godziny_nauczyciela(nauczyciel, d, pomijaj_uczen_id=lekcja.uczen_id)
    if request.method == 'POST' and not zg.zrealizowane:
        if 'zatwierdz' in request.POST:
            ok, komunikat = _zastosuj_zgloszenie(zg, request.POST, kto=request.user)
            if not ok:
                messages.error(request, komunikat)
                return redirect('rozpatrz_zgloszenie', zgloszenie_id=zg.id)
            zg.zrealizowane = True
            zg.zrealizowane_kiedy = timezone.now()
            zg.zrealizowane_przez = request.user
            zg.save(update_fields=['zrealizowane', 'zrealizowane_kiedy', 'zrealizowane_przez'])
            messages.success(request, f'Zatwierdzono zgłoszenie. {komunikat}')
            return redirect('zgloszenia')
        if 'odrzuc' in request.POST:
            kto = request.user.get_full_name() or request.user.username
            zg.tresc += f' [ODRZUCONE {timezone.now():%d.%m.%Y %H:%M} przez {kto}]'
            zg.zrealizowane = True
            zg.zrealizowane_kiedy = timezone.now()
            zg.zrealizowane_przez = request.user
            zg.save(update_fields=['tresc', 'zrealizowane', 'zrealizowane_kiedy', 'zrealizowane_przez'])
            messages.info(request, 'Zgłoszenie odrzucone — zmiany NIE weszły do kalendarzy.')
            return redirect('zgloszenia')
        return redirect('rozpatrz_zgloszenie', zgloszenie_id=zg.id)
    return render(request, 'konta/rozpatrz_zgloszenia.html', {
        'zg': zg,
        'dane': dane,
        'nauczyciel': nauczyciel,
        'lekcja': lekcja,
        'dni_tygodnia': dni_tygodnia,
        'wolne_json': json.dumps(wolne_per_dzien),
        'czy_szef': czy_szef(request.user),
    })

@login_required
def zmiana_hasla(request):
    """Pozwola zalogowanemu pracownikowi zmienić własne hasło."""
    form = FormularzZmianyHasla(request.user, data=request.POST or None)
    if request.method == 'POST' and form.is_valid():
        form.save()
        messages.success(request, 'Hasło zostało zmienione — zaloguj się ponownie nowym hasłem.')
        return redirect('pulpit')
    return render(request, 'konta/zmiana_hasla.html', {'form': form})

KOLUMNY_BAZY = [
    ('uczen', 'Uczeń'),
    ('rodzic', 'Rodzic'),
    ('telefon', 'Telefon'),
    ('email', 'E-mail'),
    ('korepetytor', 'Korepetytor'),
    ('umowil', 'Kto umówił'),
    ('przedmiot', 'Przedmiot'),
    ('poziom', 'Poziom'),
    ('szkola', 'Szkoła'),
    ('pierwsza', 'Data 1. lekcji'),
]

SORTOWANIE_BAZY = {
    'uczen': ['nazwisko_rodzica', 'imie_ucznia'],
    'rodzic': ['rodzic'],
    'telefon': ['telefon_glowny'],
    'email': ['email_glowny'],
    'korepetytor': ['korepetytor'],
    'umowil': ['kto_umowil'],
    'przedmiot': ['przedmiot'],
    'poziom': ['poziom'],
    'szkola': ['szkola'],
    'pierwsza': ['pierwsza_lekcja'],
}


def _podejrzane_kontakt(wartosc, czy_email=False):
    """Puste lub podejrzane dane kontaktowe („-”, „0”, „@”, za mało cyfr w telefonie,
    e-mail bez „@” lub bez kropki w domenie) — w bazie uczniów podświetlane na żółto."""
    w = (wartosc or '').strip()
    if w in ('', '-'):
        return True
    if czy_email:
        if '@' not in w:
            return True
        lokalna, _, domena = w.partition('@')
        return not lokalna or not domena or '.' not in domena
    return sum(c.isdigit() for c in w) < 7


@tylko_szef
def baza_uczniow(request):
    """Baza uczniów (tylko szef): tabelka wszystkich aktywnych uczniów —
    sortowanie kolumnami, szukanie, grupowanie wg „kto umówił”
    i statystyki miesięczne na osobę umawiającą."""
    dzis = date.today()
    try:
        rok = int(request.GET.get('rok') or dzis.year)
        miesiac = int(request.GET.get('miesiac') or dzis.month)
        if not 1 <= miesiac <= 12:
            miesiac = dzis.month
    except (ValueError, TypeError):
        rok, miesiac = dzis.year, dzis.month
    if miesiac == 12:
        nastepny_rok, nastepny_miesiac = rok + 1, 1
    else:
        nastepny_rok, nastepny_miesiac = rok, miesiac + 1
    if miesiac == 1:
        poprzedni_rok, poprzedni_miesiac = rok - 1, 12
    else:
        poprzedni_rok, poprzedni_miesiac = rok, miesiac - 1

    szukaj = (request.GET.get('szukaj') or '').strip()
    sort = request.GET.get('sort') or 'pierwsza'
    if sort not in SORTOWANIE_BAZY:
        sort = 'pierwsza'
    kierunek = request.GET.get('kierunek') or 'desc'
    if kierunek not in ('asc', 'desc'):
        kierunek = 'desc'
    grupuj = request.GET.get('grupuj') == 'umowil'

    def _query(**zmiany):
        p = {
            'szukaj': szukaj,
            'sort': sort,
            'kierunek': kierunek,
            'grupuj': 'umowil' if grupuj else '',
            'rok': rok,
            'miesiac': miesiac,
        }
        p.update(zmiany)
        return '?' + urlencode({k: v for k, v in p.items() if v != ''})

    uczniowie_lista = list(Uczen.objects.filter(zakonczona=False).select_related('umowil').prefetch_related('przedmioty_ucznia'))
    if szukaj:
        fraza = szukaj.lower()
        uczniowie_lista = [
            u for u in uczniowie_lista
            if fraza in (u.imie_ucznia or '').lower()
            or fraza in (u.nazwisko_rodzica or '').lower()
            or fraza in (u.rodzic or '').lower()
            or fraza in (u.telefon_glowny or '').lower()
            or fraza in (u.email_glowny or '').lower()
            or fraza in (u.korepetytor or '').lower()
            or fraza in (u.kto_umowil or '').lower()
            or fraza in (u.przedmiot or '').lower()
            or fraza in (u.poziom or '').lower()
            or fraza in (u.szkola or '').lower()
        ]
    atrybuty = SORTOWANIE_BAZY[sort]
    uczniowie_lista.sort(
        key=lambda u: tuple((getattr(u, a) or '') for a in atrybuty),
        reverse=(kierunek == 'desc'),
    )
    wiersze = [
        {
            'uczen': u,
            'telefon_podejrzany': _podejrzane_kontakt(u.telefon_glowny),
            'email_podejrzany': _podejrzane_kontakt(u.email_glowny, czy_email=True),
        }
        for u in uczniowie_lista
    ]
    grupy = None
    if grupuj:
        grupy = {}
        for w in wiersze:
            u = w['uczen']
            nazwa = (u.kto_umowil or '').strip() or (
                (u.umowil.get_full_name() or u.umowil.username) if u.umowil else ''
            ) or '— brak —'
            grupy.setdefault(nazwa, []).append(w)
        grupy = sorted(grupy.items(), key=lambda kv: kv[0].lower())

    kolumny = []
    for klucz, etykieta in KOLUMNY_BAZY:
        nowy_kierunek = 'asc' if (sort == klucz and kierunek == 'desc') else 'desc'
        kolumny.append({
            'klucz': klucz,
            'etykieta': etykieta,
            'aktywna': sort == klucz,
            'kierunek': kierunek,
            'link': _query(sort=klucz, kierunek=nowy_kierunek),
        })

    setterzy = Pracownik.objects.filter(umowieni_uczniowie__isnull=False).distinct().order_by(
        'last_name', 'first_name', 'username'
    )
    setterzy = list(setterzy)
    ids_setterow = [p.id for p in setterzy]
    umowieni_map = {
        w['umowil_id']: w['c']
        for w in Uczen.objects.filter(umowil_id__in=ids_setterow, dodano__year=rok, dodano__month=miesiac)
        .values('umowil_id').annotate(c=Count('id'))
    }
    # „odbyte” liczymy tak samo jak w rozliczeniach — tylko z feedbackiem korepetytora
    odbyte_map = {
        w['uczen__umowil_id']: w['c']
        for w in _odbyte_z_feedbackiem(Lekcja.objects.filter(
            uczen__umowil_id__in=ids_setterow, data__year=rok, data__month=miesiac
        )).values('uczen__umowil_id').annotate(c=Count('id'))
    }
    statystyki = []
    for p in setterzy:
        statystyki.append({
            'nazwa': (p.get_full_name() or p.username).strip(),
            'umowieni': umowieni_map.get(p.id, 0),
            'odbyte': odbyte_map.get(p.id, 0),
        })

    return render(request, 'konta/baza_uczniow.html', {
        'wiersze': wiersze,
        'grupy': grupy,
        'kolumny': kolumny,
        'liczba': len(wiersze),
        'szukaj': szukaj,
        'sort': sort,
        'kierunek': kierunek,
        'grupuj': grupuj,
        'rok': rok,
        'miesiac': miesiac,
        'nazwa_miesiaca': MIESIACE[miesiac - 1],
        'link_poprzedni': _query(rok=poprzedni_rok, miesiac=poprzedni_miesiac),
        'link_nastepny': _query(rok=nastepny_rok, miesiac=nastepny_miesiac),
        'statystyki': statystyki,
    })

def zaloguj_zmiane(user, akcja, opis, uczen=None):
    """Zapisuje wpis w historii zmian. Logowanie nigdy nie może zepsuć akcji."""
    try:
        HistoriaZmian.objects.create(
            kto=user if (user and getattr(user, 'is_authenticated', False)) else None,
            akcja=akcja,
            opis=opis,
            uczen=uczen,
        )
    except Exception:
        pass


@login_required
def historia_zmian(request):
    """Historia zmian — kto, kiedy i co zmienił. TYLKO szef/koordynator."""
    if not (czy_szef(request.user) or czy_koordynator(request.user)):
        raise PermissionDenied
    szukaj = (request.GET.get('szukaj') or '').strip()
    wpisy = HistoriaZmian.objects.select_related('kto', 'uczen').all()
    if szukaj:
        wpisy = wpisy.filter(
            Q(opis__icontains=szukaj)
            | Q(kto__username__icontains=szukaj)
            | Q(kto__first_name__icontains=szukaj)
            | Q(kto__last_name__icontains=szukaj)
            | Q(uczen__imie_ucznia__icontains=szukaj)
            | Q(uczen__nazwisko_rodzica__icontains=szukaj)
        )
    return render(request, 'konta/historia.html', {
        'wpisy': wpisy[:300],
        'szukaj': szukaj,
    })

@login_required
def platnosci_ucznia(request, uczen_id):
    """Karta płatności ucznia (szef/koordynator): ustawienia, saldo, należności, wpłaty
    i akcje — Zapłacono (całość / częściowo), Dodatkowa lekcja, Zawieś / Wznów współpracę."""
    if not (czy_szef(request.user) or czy_koordynator(request.user)):
        raise PermissionDenied
    uczen = get_object_or_404(Uczen, pk=uczen_id)
    u = ustawienia_platnosci(uczen)
    if request.method == 'POST':
        if 'zapisz_ustawienia' in request.POST:
            # UWAGA: stary rodzaj trzeba przechwycić PRZED is_valid() — ModelForm
            # podczas walidacji nadpisuje atrybuty instancji (u.rodzaj) nowymi wartościami
            stary_rodzaj = u.rodzaj
            form = FormularzUstawienPlatnosci(request.POST, instance=u)
            if form.is_valid():
                _duze = [etykieta for etykieta, w in (
                    ('kwota za okres', form.cleaned_data.get('kwota_okresu')),
                    ('kwota za resztę miesiąca', form.cleaned_data.get('reszta_miesiaca')),
                    ('cena lekcji', form.cleaned_data.get('cena_lekcji')),
                    ('cena dodatkowej lekcji', form.cleaned_data.get('cena_dodatkowej')),
                ) if w is not None and w > PROG_KWOTY]
                if _duze and 'potwierdzam' not in request.POST:
                    messages.warning(request, f'Kwota powyżej {PROG_KWOTY} zł ({", ".join(_duze)}) wygląda na pomyłkę — zaznacz „Na pewno tyle” i zapisz ponownie.')
                    return redirect('platnosci_ucznia', uczen_id=uczen.id)
                nowe = form.save(commit=False)
                teraz = timezone.now()
                if stary_rodzaj != nowe.rodzaj and nowe.rodzaj in RODZAJE_OKRESOWE:
                    # przejście na płatność okresową: okresy liczone od następnego miesiąca;
                    # aplikacja NICZEGO nie dolicza automatycznie — „resztę miesiąca” wpisujemy ręcznie
                    miesiac_start = date(teraz.year, teraz.month, 1)
                    if miesiac_start.month == 12:
                        nastepny = date(miesiac_start.year + 1, 1, 1)
                    else:
                        nastepny = date(miesiac_start.year, miesiac_start.month + 1, 1)
                    nowe.okresy_start = nastepny
                    reszta = form.cleaned_data.get('reszta_miesiaca')
                    if reszta and reszta > 0:
                        Naleznosc.objects.create(
                            uczen=uczen,
                            kwota=reszta,
                            termin=teraz.date(),
                            opis='Przejście na płatność okresową — reszta miesiąca (kwota wpisana ręcznie)',
                            zrodlo='przejscie',
                        )
                nowe.save()
                zaloguj_zmiane(
                    request.user, 'zmiana_platnosci',
                    f'{uczen.imie_ucznia} {uczen.nazwisko_rodzica} — ustawienia płatności: {stary_rodzaj} → {nowe.rodzaj}, '
                    f'kwota okresu {zl(nowe.kwota_okresu)} zł, termin {nowe.termin_dzien}., '
                    f'cena lekcji {zl(nowe.cena_lekcji)} zł, dodatkowa {zl(nowe.cena_dodatkowej)} zł.',
                    uczen,
                )
                messages.success(request, 'Zapisano ustawienia płatności.')
                return redirect('platnosci_ucznia', uczen_id=uczen.id)
            # komunikat z nazwą konkretnego pola, które jest złe
            for nazwa_pola, bledy in form.errors.items():
                etykieta = form.fields[nazwa_pola].label if nazwa_pola in form.fields else 'formularz'
                for b in bledy:
                    messages.error(request, f'{etykieta}: {b}')
        elif 'zaplacono' in request.POST:
            saldo = saldo_ucznia(uczen)
            if saldo > 0:
                Wplata.objects.create(
                    uczen=uczen, kwota=saldo, data_wplywu=timezone.localdate(),
                    tytul='Zapłacono — pełna kwota', nadawca='',
                )
                zaloguj_zmiane(
                    request.user, 'zaplacono',
                    f'{uczen.imie_ucznia} {uczen.nazwisko_rodzica} — zapłacono pełną kwotę {zl(saldo)} zł '
                    f'(schodzi z listy przeterminowanych).', uczen,
                )
                messages.success(request, f'Zapisano wpłatę {zl(saldo)} zł — uczeń schodzi z listy przeterminowanych.')
            else:
                messages.info(request, 'Saldo ucznia nie jest dodatnie — nie ma czego spłacać.')
        elif 'zaplacono_czesciowo' in request.POST:
            surowa = norm_kwota_txt(request.POST.get('kwota'))
            # tylko cyfry (max 7 przed przecinkiem, 2 po) — „1e3”, „12345678” czy „abc” odrzucamy
            if not re.fullmatch(r'\d{1,7}(\.\d{1,2})?', surowa):
                kwota = None
            else:
                kwota = Decimal(surowa)
            if kwota is None or kwota <= 0:
                messages.error(request, 'Podaj dodatnią kwotę wpłaty — same cyfry, maksymalnie 7 cyfr (np. 70 lub 99,50).')
            elif kwota > PROG_WPLATY and 'potwierdzam' not in request.POST:
                messages.warning(request, f'Wpłata {zl(kwota)} zł wygląda na dużą — zaznacz „Na pewno tyle” i zapisz ponownie.')
            else:
                Wplata.objects.create(
                    uczen=uczen, kwota=kwota, data_wplywu=timezone.localdate(),
                    tytul=(request.POST.get('tytul') or '').strip() or 'Zapłata częściowa',
                    nadawca='',
                )
                zaloguj_zmiane(
                    request.user, 'zaplacono_czesciowo',
                    f'{uczen.imie_ucznia} {uczen.nazwisko_rodzica} — wpłata częściowa {zl(kwota)} zł.', uczen,
                )
                messages.success(request, f'Zapisano wpłatę {zl(kwota)} zł.')
        elif 'dodatkowa_lekcja' in request.POST:
            if uczen.zawieszona:
                messages.error(request, 'Uczeń jest zawieszony — nie można doliczać dodatkowej lekcji.')
            elif Naleznosc.objects.filter(
                uczen=uczen, zrodlo='dodatkowa', aktywna=True,
                utworzona__gte=timezone.now() - timedelta(seconds=10),
            ).exists():
                # blokada podwójnego kliknięcia (dwuklik = jedna lekcja, nie dwie)
                messages.info(request, 'Dodatkowa lekcja została już doliczona przed chwilą — ignoruję powtórzenie.')
            else:
                Naleznosc.objects.create(
                    uczen=uczen, kwota=u.cena_dodatkowej, termin=timezone.localdate(),
                    opis='Dodatkowa lekcja', zrodlo='dodatkowa',
                )
                zaloguj_zmiane(
                    request.user, 'dodatkowa_lekcja',
                    f'{uczen.imie_ucznia} {uczen.nazwisko_rodzica} — dodatkowa lekcja (+{zl(u.cena_dodatkowej)} zł).', uczen,
                )
                messages.success(request, f'Doliczono dodatkową lekcję (+{zl(u.cena_dodatkowej)} zł).')
        elif 'zawies' in request.POST:
            if uczen.zawieszona:
                messages.info(request, 'Współpraca z tym uczniem była już zawieszona — nic nie zmieniam.')
                return redirect('platnosci_ucznia', uczen_id=uczen.id)
            uczen.zawieszona = True
            uczen.zawieszono_kiedy = timezone.now()
            uczen.save(update_fields=['zawieszona', 'zawieszono_kiedy'])
            # przyszłe lekcje odwołujemy — inaczej blokowałyby grafik korepetytora
            liczba_odwolanych = Lekcja.objects.filter(
                uczen=uczen, odwolana=False, data__gte=timezone.now(),
            ).update(odwolana=True)
            zaloguj_zmiane(
                request.user, 'zawieszono',
                f'{uczen.imie_ucznia} {uczen.nazwisko_rodzica} — zawieszono współpracę '
                f'(naliczanie płatności wstrzymane, odwołano {liczba_odwolanych} przyszłych lekcji).', uczen,
            )
            messages.success(
                request,
                f'Zawieszono współpracę — naliczanie płatności wstrzymane, odwołano {liczba_odwolanych} przyszłych lekcji '
                '(grafik korepetytora zwolniony).',
            )
        elif 'wznow' in request.POST:
            if not uczen.zawieszona:
                messages.info(request, 'Współpraca z tym uczniem nie była zawieszona — nic nie zmieniam.')
                return redirect('platnosci_ucznia', uczen_id=uczen.id)
            uczen.zawieszona = False
            uczen.zawieszono_kiedy = None
            uczen.save(update_fields=['zawieszona', 'zawieszono_kiedy'])
            odwolane = Lekcja.objects.filter(uczen=uczen, odwolana=True, data__gte=timezone.now()).count()
            zaloguj_zmiane(
                request.user, 'wznowiono',
                f'{uczen.imie_ucznia} {uczen.nazwisko_rodzica} — wznowiono współpracę (odwołanych lekcji do umówienia: {odwolane}).', uczen,
            )
            komunikat_wznow = 'Wznowiono współpracę.'
            if odwolane:
                komunikat_wznow += f' Odwołane lekcje ({odwolane}) trzeba umówić ponownie.'
            messages.success(request, komunikat_wznow)
        elif 'cofnij_wplate' in request.POST:
            # cofnięcie wpłaty klikniętej przez pomyłkę
            w = get_object_or_404(Wplata, pk=request.POST.get('wplata_id'), uczen=uczen)
            kwota = w.kwota
            tytul = w.tytul
            w.delete()
            zaloguj_zmiane(
                request.user, 'cofnieto_wplate',
                f'{uczen.imie_ucznia} {uczen.nazwisko_rodzica} — cofnięto wpłatę {zl(kwota)} zł ({w.data_wplywu}, „{tytul}").',
                uczen,
            )
            messages.success(request, f'Cofnięto wpłatę {zl(kwota)} zł — saldo ucznia wzrosło.')
        return redirect('platnosci_ucznia', uczen_id=uczen.id)
    form = FormularzUstawienPlatnosci(instance=u)
    dzis = timezone.localdate()
    return render(request, 'konta/platnosci_ucznia.html', {
        'uczen': uczen,
        'u': u,
        'form': form,
        'saldo': saldo_ucznia(uczen, dzis),
        'naleznosci': sorted(naleznosci_ucznia(uczen, dzis), key=lambda n: n['termin']),
        'wplaty': list(Wplata.objects.filter(uczen=uczen)),
        'dzis': dzis,
    })



@login_required
def import_bankowy(request):
    """Etap 4c: import historii wpłat z CSV banku (Nest Bank) + przypisywanie
    nieprzypisanych wpłat ręcznie (z opcją „zapamiętaj nadawcę”); jedna wpłata
    może być podzielona między kilku uczniów (np. rodzeństwo)."""
    if not (czy_szef(request.user) or czy_koordynator(request.user)):
        raise PermissionDenied
    if request.method == 'POST' and 'upload' in request.POST:
        plik = request.FILES.get('plik')
        if not plik:
            messages.error(request, 'Wybierz plik CSV z historią konta z banku.')
            return redirect('import_bankowy')
        try:
            wiersze, naglowki = parsuj_csv(plik)
        except Exception as e:
            messages.error(request, f'Nie udało się odczytać pliku CSV: {e}')
            return redirect('import_bankowy')
        if not wiersze:
            wykryte = ', '.join(naglowki[:12]) if naglowki else '(brak nagłówka)'
            messages.error(request, f'Nie znaleziono wpływów (dodatnich kwot) w pliku. Wykryte kolumny: {wykryte}')
            return redirect('import_bankowy')
        nowe = auto = duplikaty = 0
        for w in wiersze:
            if Wplata.objects.filter(import_hash=w['hash']).exists():
                duplikaty += 1
                continue
            uczen = None
            nd = Nadawca.objects.filter(nazwa_norm=norm_tekst(w['nadawca'])).first()
            if nd:
                uczen = nd.uczen
                auto += 1
            Wplata.objects.create(
                uczen=uczen, kwota=w['kwota'], data_wplywu=w['data'],
                tytul=w['tytul'][:300], nadawca=w['nadawca'][:200],
                import_hash=w['hash'],
            )
            nowe += 1
        zaloguj_zmiane(
            request.user, 'import_bankowy',
            f'Import CSV z banku: nowych wpłat {nowe}, dopasowanych automatycznie (pamięć nadawców) {auto}, '
            f'duplikatów pominiętych {duplikaty}.',
        )
        msg = f'Zaimportowano {nowe} nowych wpłat (automatycznie: {auto}, duplikaty: {duplikaty}).'
        if nowe > auto:
            msg += ' Nieprzypisane wpłaty są na tej stronie niżej — przypisz je ręcznie.'
        messages.success(request, msg)
        return redirect('import_bankowy')
    if request.method == 'POST' and 'przypisz' in request.POST:
        w = get_object_or_404(Wplata, pk=request.POST.get('wp'), uczen__isnull=True, rozdzielona=False)
        ids = [int(i) for i in request.POST.getlist('uczniowie') if str(i).isdigit()]
        zapamietaj = bool(request.POST.get('zapamietaj'))
        if not ids:
            messages.error(request, 'Wybierz ucznia (albo kilku — wtedy podzielisz wpłatę).')
            return redirect('import_bankowy')
        uczniowie = list(Uczen.objects.filter(id__in=ids, zakonczona=False))
        if len(uczniowie) != len(ids):
            messages.error(request, 'Wybrano ucznia, który jest już w archiwum.')
            return redirect('import_bankowy')
        if len(uczniowie) == 1:
            u = uczniowie[0]
            w.uczen = u
            w.save(update_fields=['uczen'])
            if zapamietaj and w.nadawca:
                Nadawca.objects.update_or_create(
                    nazwa_norm=norm_tekst(w.nadawca),
                    defaults={'nazwa': w.nadawca[:200], 'uczen': u},
                )
            zaloguj_zmiane(
                request.user, 'przypisano_wplate',
                f'Wpłata {zl(w.kwota)} zł ({w.data_wplywu}, „{w.tytul}”, nadawca: {w.nadawca or "—"}) '
                f'→ {u.imie_ucznia} {u.nazwisko_rodzica}' + (' — zapamiętano nadawcę.' if zapamietaj else '.'),
                u,
            )
            messages.success(request, f'Przypisano wpłatę {zl(w.kwota)} zł uczniowi {u.imie_ucznia} {u.nazwisko_rodzica}.')
            return redirect('import_bankowy')
        # podział jednej wpłaty między kilku uczniów (np. „za Tomka i Janka Kowalskich”)
        czesci = []
        for u in uczniowie:
            raw = (request.POST.get(f'kwota_{u.id}') or '').strip().replace(',', '.')
            if not re.fullmatch(r'\d{1,7}(\.\d{1,2})?', raw):
                kw = None
            else:
                kw = Decimal(raw)
            if kw is None or kw <= 0:
                messages.error(request, f'Podaj dodatnią część kwoty (same cyfry, max 7) dla: {u.imie_ucznia} {u.nazwisko_rodzica}.')
                return redirect('import_bankowy')
            czesci.append((u, kw))
        suma = sum(k for _, k in czesci)
        if suma != w.kwota:
            messages.error(request, f'Części ({zl(suma)} zł) nie sumują się do kwoty wpłaty ({zl(w.kwota)} zł). Popraw podział.')
            return redirect('import_bankowy')
        w.rozdzielona = True
        w.save(update_fields=['rozdzielona'])
        for u, kw in czesci:
            Wplata.objects.create(
                uczen=u, kwota=kw, data_wplywu=w.data_wplywu, tytul=w.tytul[:300],
                nadawca=w.nadawca[:200], import_hash=(w.import_hash or '') + f'#{u.id}',
            )
        # UWAGA: przy podziale między kilku uczniów nadawcy NIE zapamiętujemy (nazwa_norm jest unikalna
        # i mapuje na jednego ucznia) — kolejne wpłaty tego nadawcy znów trafią do podziału z podpowiedzią ★
        zaloguj_zmiane(
            request.user, 'podzielono_wplate',
            f'Wpłata {zl(w.kwota)} zł ({w.data_wplywu}, „{w.tytul}”, nadawca: {w.nadawca or "—"}) podzielona: '
            + ', '.join(f'{u.imie_ucznia} {u.nazwisko_rodzica} = {zl(kw)} zł' for u, kw in czesci) + '.',
        )
        messages.success(request, f'Podzielono wpłatę {zl(w.kwota)} zł między {len(czesci)} uczniów.')
        if zapamietaj:
            messages.info(request, 'Nadawcy nie zapamiętano (podział między kilku uczniów) — kolejne wpłaty od tego nadawcy znów będą do podziału, z podpowiedzią ★.')
        return redirect('import_bankowy')
    nieprzypisane = list(Wplata.objects.filter(uczen__isnull=True, rozdzielona=False).order_by('-data_wplywu', '-id')[:100])
    uczniowie = list(Uczen.objects.filter(zakonczona=False).order_by('nazwisko_rodzica', 'imie_ucznia'))
    wiersze = [{'w': w, 'sug': [u.id for u in sugestie_uczniow(w.tytul, w.nadawca)]} for w in nieprzypisane]
    return render(request, 'konta/import_bankowy.html', {
        'wiersze': wiersze,
        'uczniowie': uczniowie,
        'nadawcy': list(Nadawca.objects.select_related('uczen').order_by('nazwa')[:200]),
    })


@login_required
def ustawienia(request):
    """Ustawienia panelu — TYLKO szef. Na razie: stawki prowizji dla osób umawiających."""
    if not czy_szef(request.user):
        raise PermissionDenied
    ust, _ = UstawieniaProwizji.objects.get_or_create(defaults={})
    stare = (ust.prowizja_pierwsza_lekcja, ust.prowizja_fanpage) # PRZED formularzem — is_valid() podmienia instance
    if request.method == 'POST' and 'zapisz_prowizje' in request.POST:
        form = FormularzUstawienProwizji(request.POST, instance=ust)
        if form.is_valid():
            nowe = form.save()
            if stare != (nowe.prowizja_pierwsza_lekcja, nowe.prowizja_fanpage):
                zaloguj_zmiane(
                    request.user, 'zmiana_ustawien',
                    f'Stawki prowizji: 1. lekcja {zl(stare[0])} zł → {zl(nowe.prowizja_pierwsza_lekcja)} zł, '
                    f'fanpage {zl(stare[1])} zł → {zl(nowe.prowizja_fanpage)} zł.',
                )
            messages.success(request, 'Zapisano stawki prowizji.')
            return redirect('ustawienia')
        messages.error(request, 'Popraw błędy w formularzu (kwoty dodatnie, cyfry).')
    else:
        form = FormularzUstawienProwizji(instance=ust)
    return render(request, 'konta/ustawienia.html', {'form': form, 'ust': ust})


@login_required
def raport_rozliczen(request):
    """Raport rozliczeń za miesiąc (etap 4d): korepetytorzy (odbyte lekcje z feedbackiem,
    kwoty) + prowizje setterów. GET ?pobierz=1 → plik CSV; POST wyslij → e-mail do księgowej."""
    if not (czy_szef(request.user) or czy_koordynator(request.user)):
        raise PermissionDenied
    teraz = timezone.now()
    zrodlo = request.POST if request.method == 'POST' else request.GET
    try:
        rok = int(zrodlo.get('rok', teraz.year))
        miesiac = int(zrodlo.get('miesiac', teraz.month))
    except (TypeError, ValueError):
        rok, miesiac = teraz.year, teraz.month
    if not 1 <= miesiac <= 12:
        rok, miesiac = teraz.year, teraz.month
    # miesiąc przeszły przy pierwszym raporcie zostaje „zamknięty” (snapshot stawek prowizji);
    # przy wysyłce raportu miesiąc zamykamy zawsze
    if (rok, miesiac) < (teraz.year, teraz.month) or (request.method == 'POST' and 'wyslij' in request.POST):
        _zamknij_miesiac_prowizje(rok, miesiac)
        # też uczniowie zarchiwizowani
    wszyscy = list(Uczen.objects.prefetch_related('przedmioty_ucznia'))
    rozliczenia, prowizje, stawki = _rozliczenia_za_miesiac(rok, miesiac, wszyscy)

    def buduj_csv():
        buf = io.StringIO()
        w = csv.writer(buf, delimiter=';')
        w.writerow(['Raport rozliczeń', f'{miesiac:02d}.{rok}'])
        w.writerow([])
        w.writerow(['Korepetytor', 'przedmioty (poziom): stawka', 'odbyte lekcje z feedbackiem', 'do wyplaty (zł)'])
        for r in rozliczenia:
            n = r['nauczyciel']
            prz = ', '.join(f'{p.przedmiot} ({p.poziom}): {zl(p.stawka)} zł' for p in n.przedmioty.all()) or f'{zl(n.stawka)} zł'
            w.writerow([f'{n.imie} {n.nazwisko}', prz, r['liczba_odbytych'], str(r['kwota']).replace('.', ',')])
        w.writerow([])
        w.writerow(['Osoba umawiająca (setter)', 'nowi z 1. lekcją w miesiącu', 'w tym na fanpage', 'prowizja (zł)'])
        for p in prowizje:
            w.writerow([
                p['pracownik'].get_full_name() or p['pracownik'].username,
                p['nowi_lekcja'], p['nowi_fanpage'], str(p['prowizja']).replace('.', ','),
            ])
        w.writerow([])
        w.writerow([f'Stawki prowizji: 1. lekcja {zl(stawki.prowizja_pierwsza_lekcja)} zł, fanpage {zl(stawki.prowizja_fanpage)} zł'])
        return buf.getvalue()

    if request.method == 'POST' and 'wyslij' in request.POST:
        email = (request.POST.get('email_ksiegowej') or '').strip()
        if not email:
            messages.error(request, 'Podaj adres e-mail księgowej.')
            return redirect(f'/platnosci/raport-rozliczen/?rok={rok}&miesiac={miesiac}')
        tresc = buduj_csv()
        nazwa_pliku = f'raport_rozliczen_{rok}-{miesiac:02d}.csv'
        try:
            mail = EmailMessage(
                subject=f'[{miesiac:02d}.{rok}] Raport rozliczeń Nowoczesne Korepetycje',
                body=f'W załączniku raport rozliczeń za {miesiac:02d}.{rok} (CSV: osoba, liczba godzin, kwoty).',
                to=[email],
            )
            mail.attach(nazwa_pliku, tresc.encode('utf-8-sig'), 'text/csv')
            mail.send()
        except Exception as e:
            from pathlib import Path as _P
            import datetime as _dt
            with open(_P(settings.BASE_DIR) / 'logi_maili.txt', 'a', encoding='utf-8') as f:
                f.write(f'{_dt.datetime.now():%Y-%m-%d %H:%M:%S} | raport_rozliczen | {e}\n')
            messages.error(request, f'Nie udało się wysłać maila: {e}')
            return redirect(f'/platnosci/raport-rozliczen/?rok={rok}&miesiac={miesiac}')
        RaportPlatnosci.objects.create(
            zawartosc=tresc, email_odbiorcy=email,
            wyslal=request.user.get_full_name() or request.user.username,
        )
        zaloguj_zmiane(
            request.user, 'wyslano_raport_rozliczen',
            f'Raport rozliczeń {miesiac:02d}.{rok} wysłany e-mailem do {email} (załącznik CSV).',
        )
        messages.success(request, f'Raport rozliczeń za {miesiac:02d}.{rok} wysłany na adres {email}.')
        return redirect(f'/platnosci/raport-rozliczen/?rok={rok}&miesiac={miesiac}')
    if request.GET.get('pobierz') == '1':
        tresc = buduj_csv()
        odp = HttpResponse(tresc.encode('utf-8-sig'), content_type='text/csv; charset=utf-8')
        odp['Content-Disposition'] = f'attachment; filename="raport_rozliczen_{rok}-{miesiac:02d}.csv"'
        return odp
    return redirect('platnosci')

def brak_dostepu(request, exception=None):
    """Strona 403 — brak uprawnień."""
    return render(request, 'konta/brak_dostepu.html', status=403)