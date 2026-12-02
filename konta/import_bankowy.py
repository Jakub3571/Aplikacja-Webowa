# -*- coding: utf-8 -*-
"""Etap 4c: import historii wpłat z pliku CSV banku (Nest Bank).

- parsowanie elastyczne: kodowanie UTF-8 (z BOM) albo Windows-1250, separator
  wykrywany z pierwszej linii (;, , tabulator, |), kolumny rozpoznawane po nagłówkach;
- brane pod uwagę tylko WPŁYWY (kwota dodatnia); wychodzące (ujemna kwota) pomijane;
                        f'Stawka dla {w["przedmiot"]} ({w["poziom"]}) musi być liczbą większą od 0.'
- sugestie ucznia po tytule/nadawcy: „imię i nazwisko dziecka + miesiąc/dzień lekcji”
  (działa też na nazwiskach odmienionych przez przypadki, np. „Kowalskich”).
"""
import csv
import hashlib
import re
import unicodedata
from datetime import datetime
from decimal import Decimal, InvalidOperation

from .models import Uczen


def norm_tekst(s):
    """Normalizacja do porównań: małe litery, bez polskich znaków, pojedyncze spacje."""
    if not s:
        return ''
    s = unicodedata.normalize('NFKD', str(s))
    s = ''.join(c for c in s if not unicodedata.combining(c))
    s = s.lower().replace('ł', 'l')  # ł nie rozbija się w NFKD
    s = re.sub(r'\s+', ' ', s).strip()
    return s


def _dekoduj(bajty):
    for enc in ('utf-8-sig', 'utf-8', 'cp1250'):
        try:
            return bajty.decode(enc)
        except UnicodeDecodeError:
            continue
    return bajty.decode('utf-8', errors='replace')


def _separator(linia):
    liczby = {d: linia.count(d) for d in (';', ',', '\t', '|')}
    naj = max(liczby.values())
    return max(liczby, key=liczby.get) if naj > 0 else ';'


def parsuj_kwota(tekst):
    """„1 234,56 zł” / „1.234,56” / „90,00” → Decimal; ujemne i śmieci → None."""
    t = (tekst or '').replace('\xa0', '').replace(' ', '').replace('zł', '').replace('PLN', '').strip()
    if not t:
        return None
    ujemna = t.startswith('-') or t.endswith('-')
    t = t.strip('-+')
    if ',' in t and '.' in t:
        t = t.replace('.', '').replace(',', '.')
    else:
        t = t.replace(',', '.')
    try:
        kw = Decimal(t)
    except InvalidOperation:
        return None
    return -kw if ujemna else kw


def parsuj_date(tekst):
    t = (tekst or '').strip()
    for fmt in ('%d.%m.%Y', '%Y-%m-%d', '%d-%m-%Y', '%d/%m/%Y', '%Y.%m.%d', '%d.%m.%y'):
        try:
            return datetime.strptime(t, fmt).date()
        except ValueError:
            continue
    return None


def _mapa_kolumn(naglowki):
    """Fuzzy mapowanie nagłówków CSV na pola: data / kwota / tytul / nadawca / opis / kierunek."""
    mapa = {}
    for h in naglowki:
        n = norm_tekst(h).replace(' ', '')
        if not n:
            continue
        if any(x in n for x in ('numeroperacji', 'numertransakcji', 'nroperacji', 'nrtransakcji',
                                'idoperacji', 'idtransakcji', 'numerreferencyjny')) and 'numer' not in mapa:
            mapa['numer'] = h  # unikalny numer operacji z banku — do wykrywania duplikatów
        elif 'saldo' in n or 'balance' in n:
            if 'saldo' not in mapa:
                mapa['saldo'] = h  # saldo po operacji — też unikalne per wiersz
            continue
        if ('kwota' in n or 'wartosc' in n or 'amount' in n or 'suma' in n) and 'kwota' not in mapa:
            mapa['kwota'] = h
        elif 'tytul' in n and 'tytul' not in mapa:
            mapa['tytul'] = h
        elif ('nadawca' in n or 'zleceniodawca' in n or 'kontrahent' in n) and 'nadawca' not in mapa:
            mapa['nadawca'] = h
        elif 'odbiorca' in n and 'nadawca' not in mapa:
            mapa['nadawca'] = h  # kolumna wspólna — dla wpływów tam jest nadawca
        elif ('opis' in n or 'description' in n) and 'opis' not in mapa:
            mapa['opis'] = h
        elif ('kierunek' in n or 'typransakcji' in n or 'typoperacji' in n) and 'kierunek' not in mapa:
            mapa['kierunek'] = h
        elif 'data' in n and 'data' not in mapa:
            mapa['data'] = h
        elif 'data' in n and 'data' in mapa and any(x in n for x in ('transakcji', 'operacji', 'waluty')):
            mapa['data'] = h  # preferuj datę transakcji/operacji nad księgowaniem
    return mapa


def parsuj_csv(plik):
    """plik: obiekt plikowy (request.FILES[...] albo BytesIO) — zwraca (wiersze, naglowki).
    Wiersz = {'data': date, 'kwota': Decimal, 'tytul': str, 'nadawca': str, 'opis': str, 'hash': str}."""
    raw = plik.read()
    tekst = raw if isinstance(raw, str) else _dekoduj(raw)
    if '\x00' in tekst:
        raise ValueError('Plik nie wygląda na CSV (zawiera niedozwolone znaki) — wyeksportuj historię konta z banku ponownie i spróbuj jeszcze raz.')
    linie = [l for l in tekst.splitlines() if l.strip()]
    if not linie:
        return [], []
    reader = csv.reader(linie, delimiter=_separator(linie[0]))
    naglowki = [h.strip().lstrip('\ufeff') for h in next(reader)]
    mapa = _mapa_kolumn(naglowki)
    wiersze = []
    for row in reader:
        if not row or all(not c.strip() for c in row):
            continue

        def get(klucz):
            h = mapa.get(klucz)
            if not h:
                return ''
            try:
                i = naglowki.index(h)
            except ValueError:
                return ''
            return row[i].strip() if i < len(row) else ''

        kierunek = norm_tekst(get('kierunek'))
        if kierunek and ('obciaz' in kierunek or 'wychodz' in kierunek):
            continue  # przelew wychodzący
        kwota = parsuj_kwota(get('kwota'))
        if kwota is None or kwota <= 0:
            continue  # tylko wpływy
        data = parsuj_date(get('data'))
        if data is None:
            continue
        tytul = get('tytul') or get('opis')
        nadawca = get('nadawca') or get('opis')
        opis = get('opis')
        numer = get('numer')
        saldo = get('saldo')
        if numer:
            # unikalny numer operacji z banku — dwie identyczne wpłaty mają różne numery
            hash_w = hashlib.sha1(f'op:{norm_tekst(numer)}'.encode('utf-8')).hexdigest()
        elif saldo:
            hash_w = hashlib.sha1(
                f"{data}|{kwota}|{norm_tekst(saldo)}|{norm_tekst(nadawca)}|{norm_tekst(tytul)}".encode('utf-8')
            ).hexdigest()
        else:
            hash_w = hashlib.sha1(
                f"{data}|{kwota}|{norm_tekst(nadawca)}|{norm_tekst(tytul)}".encode('utf-8')
            ).hexdigest()
        wiersze.append({
            'data': data, 'kwota': kwota, 'tytul': tytul, 'nadawca': nadawca,
            'opis': opis, 'numer': numer, 'saldo': saldo, 'hash': hash_w,
        })
    return wiersze, naglowki


def _stem(token):
    """Rdzeń słowa do dopasowania (odporne na odmianę przez przypadki: Kowalskich → kowal)."""
    return token[:4] if len(token) > 4 else token


def _pasuje(nazwa, tekst):
    """Czy wszystkie słowa nazwy (po rdzeniu) występują w tekście?
    Każdy token o długości >= 2 musi być w tekście ORA* przynajmniej jeden
    token o długości >= 3 — inaczej nazwy typu „R2 U3” pasowałyby do wszystkiego."""
    dopasowane = 0
    for token in norm_tekst(nazwa).split():
        if len(token) < 2:
            continue
        rdzen = _stem(token) if len(token) > 4 else token
        if rdzen not in tekst:
            return False
        if len(token) >= 3:
            dopasowane += 1
    return dopasowane >= 1


def sugestie_uczniow(tytul, nadawca):
    """Podpowiedzi uczniów po tytule/nadawcy (imię i nazwisko dziecka albo rodzica w treści)."""
    tekst = norm_tekst(f'{tytul or ""} {nadawca or ""}')
    if len(tekst) < 4:
        return []
    wynik = []
    for u in Uczen.objects.filter(zakonczona=False):
        if _pasuje(f'{u.imie_ucznia} {u.nazwisko_rodzica}', tekst) or (u.rodzic and _pasuje(u.rodzic, tekst)):
            wynik.append(u)
    return wynik
