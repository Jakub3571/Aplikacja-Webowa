# -*- coding: utf-8 -*-
"""Etap r12: (1) na mobile przycisk ☰ Menu jest pływający (position: fixed, podąża
za przewijaniem jak przycisk „Zażalenia/pomysły”), a samo menu zostaje w szufladzie;
(2) formularze (np. Użytkownicy) mieszczą się w ekranie w pionie — inputy
i wiersze przedmiotów nie wychodzą prawą krawędzią poza ekran."""
import os

from django.conf import settings
from django.test import TestCase


def _css():
    sciezka = os.path.join(settings.BASE_DIR, 'static', 'css', 'style.css')
    with open(sciezka, encoding='utf-8') as plik:
        return plik.read()


class MenuPlywajaceMobileTests(TestCase):
    def test_przycisk_menu_fixed_lewy_gora(self):
        css = _css()
        self.assertIn('position: fixed; left: 0.6rem; top: 0.5rem; z-index: 1000; margin: 0;', css)

    def test_menu_zostaje_w_szufladzie(self):
        css = _css()
        self.assertIn('transform: translateX(-105%);', css)
        self.assertIn('.bok-lewy.otwarty { transform: translateX(0); }', css)
        
    def test_przycisk_menu_znika_gdy_szuflada_otwarta(self):
        css = _css()
        self.assertIn('.cialo-aplikacji:has(.bok-lewy.otwarty) .przycisk-menu-mobilne { display: none; }', css)

    def test_przycisk_zazalenia_też_fixed(self):
        css = _css()
        self.assertIn('#przycisk-zazalenia { position: fixed; right: 1rem; bottom: 1rem; z-index: 1000; }', css)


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