# -*- coding: utf-8 -*-
"""Etap r12: (1) na mobile pasek menu jest sticky (zawsze widoczny u góry),
(2) formularze (np. Użytkownicy) mieszczą się w ekranie w pionie — inputy
i wiersze przedmiotów nie wychodzą prawą krawędzią poza ekran."""
import os

from django.conf import settings
from django.test import TestCase


def _css():
    sciezka = os.path.join(settings.BASE_DIR, 'static', 'css', 'style.css')
    with open(sciezka, encoding='utf-8') as plik:
        return plik.read()


class MenuStickyMobileTests(TestCase):
    def test_przycisk_menu_fixed_lewy_gora(self):
        css = _css()
        self.assertIn('position: fixed; left: 0.6rem; top: 0.5rem; z-index: 1000; margin: 0;', css)

    def test_przycisk_hamburger_ukryty_w_mobile(self):
        css = _css()
        self.assertIn('.przycisk-menu-mobilne { display: none; }', css)

    def test_zakladki_poziomo_przewijane_w_mobile(self):
        css = _css()
        self.assertIn('.bok-lewy .zakladki { flex-direction: row; flex: 1 1 auto; overflow-x: auto; margin: 0; }', css)


class FormularzeMobileTests(TestCase):
    def test_inputy_pelna_szerokosc_w_mobile(self):
        css = _css()
        self.assertIn('.formularz input, .formularz select, .formularz textarea { width: 100%; max-width: 100%; }', css)

    def test_wiersz_przedmiotu_zawija_sie(self):
        css = _css()
        self.assertIn('.wiersz-przedmiotu { display: flex; flex-wrap: wrap; gap: 0.4rem; }', css)

    def test_strona_nie_przewija_sie_w_bok_w_mobile(self):
        css = _css()
        self.assertIn('html, body { max-width: 100vw; overflow-x: hidden; }', css)