# -*- coding: utf-8 -*-
"""Etap 4a: historia zmian — log audytowy (kto/kiedy/co) + widok /historia/ (szef/koordynator)."""
from datetime import date, timedelta

from django.test import TestCase
from django.utils import timezone

from konta.models import Dostepnosc, HistoriaZmian, Nauczyciel, Pracownik, PrzedmiotNauczyciela, Uczen
from konta.test_logowanie import TestCaseZamrozonaData
from konta.views import zaloguj_zmiane


class HistoriaZmianTests(TestCase):
    def setUp(self):
        self.admin = Pracownik.objects.create_superuser('admin', 'a@f.pl', 'Sup3rHaslo!')
        self.setter = Pracownik.objects.create_user('setter', 's@f.pl', 'Sup3rHaslo!')
        self.uczen = Uczen.objects.create(
            pierwsza_lekcja=timezone.now() + timedelta(days=2),
            przedmiot='matematyka', poziom='podstawówka', szkola='SP 1',
            imie_ucznia='Kasia', nazwisko_rodzica='Nowak', rodzic='Ewa Nowak',
            telefon_glowny='600100200', email_glowny='ewa@f.pl',
            korepetytor='Jan Kowalski', kto_umowil='setter', umowil=self.setter,
        )

    def test_helper_zapisuje_wpis(self):
        zaloguj_zmiane(self.admin, 'zaplacono', 'Test opis', self.uczen)
        w = HistoriaZmian.objects.get()
        self.assertEqual(w.akcja, 'zaplacono')
        self.assertEqual(w.kto, self.admin)
        self.assertEqual(w.uczen, self.uczen)
        self.assertIn('Test opis', w.opis)

    def test_oznacz_zaplacone_loguje(self):
        self.client.force_login(self.admin)
        r = self.client.post('/platnosci/', {'oznacz_zaplacone': '1', 'uczen_id': self.uczen.id}, follow=True)
        self.assertEqual(r.status_code, 200)
        self.assertTrue(HistoriaZmian.objects.filter(akcja='zaplacono', uczen=self.uczen).exists())

    def test_zakoncz_ucznia_loguje(self):
        self.client.force_login(self.admin)
        self.client.post(f'/uczniowie/{self.uczen.id}/zakoncz/', follow=True)
        self.assertTrue(HistoriaZmian.objects.filter(akcja='zakonczono_wspolprace').exists())

    def test_usun_ucznia_loguje(self):
        self.client.force_login(self.admin)
        self.client.post(f'/uczniowie/{self.uczen.id}/usun/')
        w = HistoriaZmian.objects.filter(akcja='usunieto_ucznia').get()
        self.assertIn('Kasia Nowak', w.opis)

    def test_zazalenie_loguje(self):
        self.client.force_login(self.setter)
        self.client.post('/zazalenia/', {'kategoria': 'aplikacja', 'notatka': 'nie dziala cos', 'strona': '/lekcje/'})
        self.assertTrue(HistoriaZmian.objects.filter(akcja='zgloszenie').exists())

    def test_widok_dostep_i_szukanie(self):
        self.client.force_login(self.setter)
        r = self.client.get('/historia/')
        self.assertEqual(r.status_code, 403)
        self.client.force_login(self.admin)
        zaloguj_zmiane(self.admin, 'zaplacono', 'Kasia Nowak — opłacone', self.uczen)
        r = self.client.get('/historia/')
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'Kasia Nowak')
        self.assertContains(r, 'opłacone')
        r = self.client.get('/historia/?szukaj=kasia')
        self.assertContains(r, 'Kasia Nowak')
        r = self.client.get('/historia/?szukaj=zzzzNieMa')
        self.assertNotContains(r, 'Kasia Nowak')


class EdycjaUczniaLogowanieTests(TestCaseZamrozonaData):
    """Edycja danych ucznia też ląduje w historii zmian (z listą zmienionych pól)."""

    def setUp(self):
        self.admin = Pracownik.objects.create_superuser('admin', 'a@f.pl', 'Sup3rHaslo!')
        self.nauczyciel = Nauczyciel.objects.create(imie='Jan', nazwisko='Kowalski', email='jan@k.pl')
        PrzedmiotNauczyciela.objects.create(
            nauczyciel=self.nauczyciel, przedmiot='matematyka', poziom='srednia rozszerzenie',
        )
        Dostepnosc.objects.create(
            nauczyciel=self.nauczyciel,
            data_od=date(2026, 10, 5), data_do=date(2026, 10, 5),
            godzina_od='16:00', godzina_do='19:00',
        )
        self.uczen = Uczen.objects.create(
            pierwsza_lekcja=timezone.make_aware(__import__('datetime').datetime(2026, 10, 5, 16, 0)),
            przedmiot='matematyka', poziom='srednia rozszerzenie', szkola='SP 1',
            imie_ucznia='Kasia', nazwisko_rodzica='Nowak', rodzic='Ewa Nowak',
            telefon_glowny='600100200', email_glowny='ewa@f.pl',
            korepetytor='Jan Kowalski', kto_umowil='admin', umowil=self.admin,
        )

    def test_edytuj_ucznia_loguje_zmienione_pola(self):
        self.client.force_login(self.admin)
        dane = {
            'data_pierwszej_lekcji': '2026-10-05',
            'godzina_pierwszej_lekcji': '16:00',
            'przedmiot': 'matematyka',
            'poziom': 'srednia rozszerzenie',
            'imie_ucznia': 'Kasia',
            'nazwisko_rodzica': 'Nowak',
            'rodzic': 'Ewa Kowalska',  # <- zmiana
            'telefon_glowny': '600100200',
            'email_glowny': 'ewa@f.pl',
            'telefon_dodatkowy': '',
            'email_dodatkowy': '',
            'korepetytor': 'Jan Kowalski',
            'notatka_od_rodzica': '',
        }
        r = self.client.post(f'/uczniowie/{self.uczen.id}/edytuj/', dane, follow=True)
        self.assertEqual(r.status_code, 200)
        w = HistoriaZmian.objects.filter(akcja='edycja_ucznia', uczen=self.uczen).get()
        self.assertIn('rodzic', w.opis)
        self.uczen.refresh_from_db()
        self.assertEqual(self.uczen.rodzic, 'Ewa Kowalska')