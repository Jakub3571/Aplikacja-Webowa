# -*- coding: utf-8 -*-
"""Bezpieczenstwo (XSS): nazwy zawierajace HTML/JS nie moga wyjsc surowe
ani do HTML strony, ani do JSON osadzonego w <script> (|safe -> json_script)."""
from datetime import datetime

from django.test import TestCase
from django.utils import timezone

from konta.models import Lekcja, Nauczyciel, Pracownik, PrzedmiotNauczyciela, Uczen

XSS_IMIE = '<script>alert(1)</script>'
XSS_NAZWISKO = '<b>Xss</b>'


class XssNazwyTests(TestCase):
    def setUp(self):
        self.szef = Pracownik.objects.create_superuser('szef', 'szef@f.pl', 'Sup3rHaslo!')
        self.zly = Nauczyciel.objects.create(
            imie=XSS_IMIE, nazwisko=XSS_NAZWISKO, email='zly@k.pl', aktywny=True,
        )
        PrzedmiotNauczyciela.objects.create(
            nauczyciel=self.zly, przedmiot='matematyka', poziom='podstawa',
        )
        self.uczen = Uczen.objects.create(
            pierwsza_lekcja=timezone.make_aware(datetime(2026, 12, 7, 16)),
            przedmiot='matematyka', poziom='podstawa', szkola='SP 1',
            imie_ucznia=XSS_IMIE, nazwisko_rodzica='Test', rodzic='Rodzic Test',
            telefon_glowny='600', email_glowny='e@f.pl', telefon_dodatkowy='',
            korepetytor=f'{XSS_IMIE} {XSS_NAZWISKO}', kto_umowil='szef', umowil=self.szef,
        )
        Lekcja.objects.create(uczen=self.uczen, data=timezone.make_aware(datetime(2026, 12, 7, 16)))

    def test_lekcje_strona_nie_zawiera_surowego_script(self):
        self.client.force_login(self.szef)
        r = self.client.get('/lekcje/')
        self.assertEqual(r.status_code, 200)
        # surowy payload nie moze byc w odpowiedzi (nazwy sa escapowane)
        self.assertNotIn(b'<script>alert(1)</script>', r.content)
        self.assertIn(b'&lt;script&gt;', r.content)

    def test_uczniowie_strona_escapuje_nazwy(self):
        self.client.force_login(self.szef)
        r = self.client.get('/uczniowie/')
        self.assertEqual(r.status_code, 200)
        self.assertNotIn(b'<script>alert(1)</script>', r.content)

    def test_korepetytorzy_dane_json_odpowiada_czystym_json(self):
        self.client.force_login(self.szef)
        r = self.client.get('/korepetytorzy/dane/?przedmiot=matematyka&poziom=podstawa')
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r['Content-Type'].startswith('application/json'))
        nazwy = [k['nazwa'] for k in r.json()['korepetytorzy']]
        self.assertIn(f'{XSS_IMIE} {XSS_NAZWISKO}', nazwy)  # dane dochodza, ale jako czysty JSON

    def test_kalendarz_legenda_fioletowa_cykliczna(self):
        self.client.force_login(self.szef)
        r = self.client.get('/kalendarz/')
        self.assertContains(r, 'fioletowy: lekcja cykliczna')
        self.assertNotContains(r, 'jasnoniebieski: lekcja cykliczna')