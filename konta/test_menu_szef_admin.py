# -*- coding: utf-8 -*-
"""Menu boczne dla szefa: konto 'admin' (bez is_superuser) widzi pelne menu szefa,
a nie menu settera — bo widoki rzadza dostepem przez czy_szef() (superuser LUB login 'admin').
Szablon musi uzywac tego samego czy_szef_ctx, a nie surowego request.user.is_superuser."""
from django.test import TestCase

from .models import Pracownik


WSPOLNE_TABY = ['Zadania', 'Uczniowie', 'Umówieni', 'Archiwum']
SZEF_TABY = ['Baza uczniów', 'Kalendarz', 'Płatności', 'Użytkownicy', 'Historia', 'Ustawienia']


class MenuSzefAdminTests(TestCase):
    def setUp(self):
        # szef jak na produkcji: login 'admin', is_superuser=False
        self.admin = Pracownik.objects.create_user('admin', 'a@f.pl', 'Sup3rHaslo!')
        self.admin.is_superuser = False
        self.admin.save()
        self.setter = Pracownik.objects.create_user('setter', 's@f.pl', 'Sup3rHaslo!')
        self.client = Client()

    def test_admin_bez_superuser_widzi_pelne_menu_szefa(self):
        self.client.force_login(self.admin)
        html = self.client.get('/pulpit/').content.decode('utf-8')
        for tab in SZEF_TABY:
            self.assertIn(f'>{tab}</a>', html, f'brak zakladki szefa: {tab}')

    def test_setter_widzi_tylko_cztery_zakladki(self):
        self.client.force_login(self.setter)
        html = self.client.get('/pulpit/').content.decode('utf-8')
        for tab in WSPOLNE_TABY:
            self.assertIn(f'>{tab}</a>', html, f'brak zakladki: {tab}')
        for tab in SZEF_TABY:
            self.assertNotIn(f'>{tab}</a>', html, f'setter nie powinien widziec: {tab}')

    def test_superuser_widzi_pelne_menu_szefa(self):
        self.admin.is_superuser = True
        self.admin.save()
        self.client.force_login(self.admin)
        html = self.client.get('/pulpit/').content.decode('utf-8')
        for tab in SZEF_TABY:
            self.assertIn(f'>{tab}</a>', html, f'brak zakladki szefa: {tab}')