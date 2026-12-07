# -*- coding: utf-8 -*-
"""Trzy punkty od szefa: (A) próg „Na pewno tyle” dla stawki 500→100 zł,
(B) dubel zgłoszenia ✖️ na tę samą lekcję blokowany do czasu „zrealizowane”,
(C) „Lekcje” u szefa bez N+1 (jedno zapytanie o karty przedmiotów zamiast per uczeń)."""
from datetime import date, datetime, time, timedelta

from django.db import connection
from django.http import QueryDict
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from konta.forms import FormularzUzytkownika
from konta.models import (
    Dostepnosc, Lekcja, Nauczyciel, Pracownik, PrzedmiotUcznia, Uczen, Zgloszenie,
)


def _uczen(umowil=None, korepetytor='Anna Kowalska', **kw):
    bazowe = dict(
        pierwsza_lekcja=timezone.now() + timedelta(days=2),
        przedmiot='matematyka', poziom='podstawa', szkola='SP 1',
        imie_ucznia='Kasia', nazwisko_rodzica='Nowak', rodzic='Ewa Nowak',
        telefon_glowny='600100200', email_glowny='ewa@f.pl', telefon_dodatkowy='',
        korepetytor=korepetytor, kto_umowil='setter', umowil=umowil,
    )
    bazowe.update(kw)
    return Uczen.objects.create(**bazowe)


def _nauczyciel_z_kontem():
    n = Nauczyciel.objects.create(imie='Anna', nazwisko='Kowalska', email='anna@k.pl')
    konto = Pracownik.objects.create_user('anna', 'anna@f.pl', 'Sup3rHaslo!', nauczyciel=n)
    return n, konto


class ProgStawki100Tests(TestCase):
    """(A) Stawka powyżej 100 zł wymaga zaznaczenia „Na pewno tyle” (literówka 400 zamiast 40)."""

    def _form(self, stawka, potwierdzam=False):
        q = QueryDict('', mutable=True)
        q.update({'rola': 'nauczyciel', 'username': 'k1234', 'first_name': 'K', 'last_name': 'L',
                  'email': 'k1@f.pl', 'telefon': '', 'haslo1': 'Sup3rHaslo!', 'haslo2': 'Sup3rHaslo!',
                  'discord_webhook_url': ''})
        q.setlist('w_przedmiot', ['matematyka'])
        q.setlist('w_poziom', ['podstawowka'])
        q.setlist('w_stawka', [stawka])
        if potwierdzam:
            q['potwierdzam_stawka'] = '1'
        return FormularzUzytkownika(q)

    def test_stawka_400_bez_potwierdzenia_odrzucona(self):
        f = self._form('400')
        self.assertFalse(f.is_valid())
        self.assertIn('Na pewno tyle', str(f.errors))

    def test_stawka_400_z_potwierdzeniem_przechodzi(self):
        f = self._form('400', potwierdzam=True)
        self.assertTrue(f.is_valid(), f.errors)

    def test_stawka_100_nie_wymaga_potwierdzenia(self):
        f = self._form('100')
        self.assertTrue(f.is_valid(), f.errors)

    def test_stawka_50_nie_wymaga_potwierdzenia(self):
        f = self._form('50')
        self.assertTrue(f.is_valid(), f.errors)


class DubelZgloszeniaLekcjaTests(TestCase):
    """(B) ✖️ na tę samą lekcję: kolejne identyczne zgłoszenie nie dodaje się,
    dopóki pierwsze nie jest „zrealizowane” (komunikat „już wysłane”)."""

    def setUp(self):
        self.szef = Pracownik.objects.create_superuser('admin', 'a@f.pl', 'Sup3rHaslo!')
        self.n, self.konto = _nauczyciel_z_kontem()
        self.uczen = _uczen(umowil=self.szef)
        self.lekcja = Lekcja.objects.create(uczen=self.uczen, data=timezone.now() + timedelta(days=1))
        Dostepnosc.objects.create(
            nauczyciel=self.n, data_od=date.today(), data_do=date.today() + timedelta(days=7),
            godzina_od=time(16, 0), godzina_do=time(20, 0),
        )
        self.adres = f'/nauczyciele/{self.n.id}/kalendarz/dane/'
        self.dane = {
            'dzien': date.today().isoformat(),
            'akcja': 'odwolaj_lekcje',
            'lekcja_id': str(self.lekcja.id),
        }

    def _aktywne(self):
        return Zgloszenie.objects.filter(autor=self.konto, zrealizowane=False, dane__lekcja_id=self.lekcja.id)

    def test_dubel_po_godzinach_nie_dodaje_drugiego(self):
        self.client.force_login(self.konto)
        r1 = self.client.post(self.adres, self.dane)
        self.assertEqual(r1.status_code, 403)
        self.assertEqual(self._aktywne().count(), 1)
        # „kilka godzin później”: postarzamy pierwsze zgłoszenie poza dawne okno 5 min
        Zgloszenie.objects.update(utworzone=timezone.now() - timedelta(hours=5))
        r2 = self.client.post(self.adres, self.dane)
        self.assertEqual(r2.status_code, 403)
        self.assertIn('już wysłane', r2.json()['blad'])
        self.assertEqual(self._aktywne().count(), 1)

    def test_po_zrealizowaniu_nowe_zgloszenie_przechodzi(self):
        self.client.force_login(self.konto)
        self.client.post(self.adres, self.dane)
        Zgloszenie.objects.update(zrealizowane=True, zrealizowane_kiedy=timezone.now(), zrealizowane_przez=self.szef)
        r2 = self.client.post(self.adres, self.dane)
        self.assertEqual(r2.status_code, 403)
        self.assertNotIn('już wysłane', r2.json()['blad'])
        self.assertEqual(self._aktywne().count(), 1)


class LekcjeBezNPlus1Tests(TestCase):
    """(C) „Lekcje” u szefa: karty przedmiotów uczniów pobierane zbiorczo
    (1 zapytanie), a nie osobnym zapytaniem na każdego ucznia."""

    def test_jedno_zapytanie_o_przedmioty_uczniow(self):
        szef = Pracownik.objects.create_superuser('admin', 'a@f.pl', 'Sup3rHaslo!')
        for i in range(12):
            u = _uczen(umowil=szef, imie_ucznia=f'U{i}', nazwisko_rodzica=f'R{i}',
                       email_glowny=f'u{i}@f.pl')
            PrzedmiotUcznia.objects.create(
                uczen=u, przedmiot='fizyka', poziom='rozszerzenie', korepetytor='Anna Kowalska',
            )
        self.client.force_login(szef)
        with CaptureQueriesContext(connection) as ctx:
            r = self.client.get('/lekcje/')
        self.assertEqual(r.status_code, 200)
        zapytania_przedmioty = [q['sql'] for q in ctx.captured_queries if '"konta_przedmiotucznia"' in q['sql']]
        self.assertEqual(len(zapytania_przedmioty), 1)