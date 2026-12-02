# -*- coding: utf-8 -*-
"""Etap 4f: archiwum — powód zakończenia współpracy + zestawienie per powód."""
from datetime import timedelta

from django.test import TestCase
from django.utils import timezone

from konta.models import HistoriaZmian, Pracownik, Uczen


def _uczen(**kw):
    bazowe = dict(
        pierwsza_lekcja=timezone.now() + timedelta(days=2),
        przedmiot='matematyka', poziom='podstawówka', szkola='SP 1',
        imie_ucznia='Kasia', nazwisko_rodzica='Nowak', rodzic='Ewa Nowak',
        telefon_glowny='600100200', email_glowny='ewa@f.pl',
        korepetytor='Jan Kowalski', kto_umowil='setter', umowil=None,
    )
    bazowe.update(kw)
    return Uczen.objects.create(**bazowe)


class PowodArchiwumTests(TestCase):
    def setUp(self):
        self.admin = Pracownik.objects.create_superuser('admin', 'a@f.pl', 'Sup3rHaslo!')
        self.setter = Pracownik.objects.create_user('setter', 's@f.pl', 'Sup3rHaslo!')
        self.uczen = _uczen(umowil=self.setter)
        self.url = f'/uczniowie/{self.uczen.id}/zakoncz/'

    def test_formularz_ma_wybor_powodu(self):
        self.client.force_login(self.admin)
        r = self.client.get(self.url)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'name="powod_archiwum"')
        self.assertContains(r, 'nie pasował korepetytor')
        self.assertContains(r, 'cel osiągnięty')

    def test_zakoncz_z_powodem_zapisuje_i_loguje(self):
        self.client.force_login(self.admin)
        r = self.client.post(self.url, {'powod_archiwum': 'cena'}, follow=True)
        self.assertEqual(r.status_code, 200)
        self.uczen.refresh_from_db()
        self.assertTrue(self.uczen.zakonczona)
        self.assertEqual(self.uczen.powod_archiwum, 'cena')
        self.assertIsNotNone(self.uczen.zakonczona_kiedy)
        log = HistoriaZmian.objects.filter(akcja='zakonczono_wspolprace', uczen=self.uczen).first()
        self.assertIsNotNone(log)
        self.assertIn('cena', log.opis)

    def test_powod_inne_z_dopiskiem(self):
        self.client.force_login(self.admin)
        self.client.post(self.url, {'powod_archiwum': 'inne', 'powod_archiwum_inne': 'rodzic wyjechał za granicę'})
        self.uczen.refresh_from_db()
        self.assertEqual(self.uczen.powod_archiwum, 'inne')
        self.assertEqual(self.uczen.powod_archiwum_inne, 'rodzic wyjechał za granicę')
        self.assertIn('rodzic wyjechał za granicę', HistoriaZmian.objects.get(akcja='zakonczono_wspolprace').opis)

    def test_bez_powodu_zgodnosc_wsteczna_inne(self):
        # stare formularze/testy bez pola powodu — archiwizuje jako „inne”
        self.client.force_login(self.admin)
        self.client.post(self.url, follow=True)
        self.uczen.refresh_from_db()
        self.assertTrue(self.uczen.zakonczona)
        self.assertEqual(self.uczen.powod_archiwum, 'inne')

    def test_zakoncz_tylko_szef(self):
        self.client.force_login(self.setter)
        self.assertEqual(self.client.post(self.url, {'powod_archiwum': 'cena'}).status_code, 403)
        self.uczen.refresh_from_db()
        self.assertFalse(self.uczen.zakonczona)

    def test_przywroc_czysci_powod(self):
        self.client.force_login(self.admin)
        self.client.post(self.url, {'powod_archiwum': 'brak_czasu'})
        self.client.get(f'/uczniowie/{self.uczen.id}/przywroc/')
        self.uczen.refresh_from_db()
        self.assertFalse(self.uczen.zakonczona)
        self.assertEqual(self.uczen.powod_archiwum, '')
        self.assertIsNone(self.uczen.zakonczona_kiedy)


class ZestawieniePowodowTests(TestCase):
    def setUp(self):
        self.admin = Pracownik.objects.create_superuser('admin', 'a@f.pl', 'Sup3rHaslo!')
        self.setter = Pracownik.objects.create_user('setter', 's@f.pl', 'Sup3rHaslo!')
        self.client.force_login(self.admin)

    def _archiwizuj(self, imie, powod, kiedy=None):
        u = _uczen(imie_ucznia=imie, umowil=self.setter)
        dane = {'powod_archiwum': powod}
        if powod == 'inne':
            dane['powod_archiwum_inne'] = 'dopisek testowy'  # od rundy 2 „inne” wymaga dopisku
        self.client.post(f'/uczniowie/{u.id}/zakoncz/', dane)
        if kiedy is not None:
            Uczen.objects.filter(pk=u.pk).update(zakonczona_kiedy=kiedy)
        return u

    def test_archiwum_pokazuje_powod_i_zestawienie(self):
        self._archiwizuj('Ala', 'cena')
        self._archiwizuj('Bartek', 'cena')
        self._archiwizuj('Celina', 'inne', kiedy=timezone.now() - timedelta(days=40))
        r = self.client.get('/archiwum/')
        self.assertEqual(r.status_code, 200)
        # kolumna powód przy uczniu
        self.assertContains(r, 'cena')
        # zestawienie: cena=2 (w tym miesiącu 2), inne=1 (w tym miesiącu 0 — 40 dni temu)
        self.assertContains(r, 'Zestawienie — z jakiego powodu odeszli')
        self.assertContains(r, 'tabela-zestawienie-powodow')
        self.assertContains(r, '<strong>2</strong>')
        self.assertContains(r, 'bez powodu' if False else 'razem: 3')

    def test_zestawienie_w_tym_miesiacu(self):
        self._archiwizuj('Ala', 'cena')  # dziś
        self._archiwizuj('Bartek', 'cena', kiedy=timezone.now() - timedelta(days=40))  # zeszły miesiąc
        r = self.client.get('/archiwum/')
        # wiersz cena: razem 2, w tym miesiącu 1 — oba pola w jednym <tr>
        self.assertContains(r, '<td>cena</td><td><strong>2</strong></td><td>1</td>')

    def test_stare_archiwum_bez_powodu_w_zestawieniu(self):
        u = _uczen(umowil=self.setter)
        Uczen.objects.filter(pk=u.pk).update(zakonczona=True)  # bez powodu (przed 4f)
        r = self.client.get('/archiwum/')
        self.assertContains(r, 'bez powodu (stare archiwum)')
