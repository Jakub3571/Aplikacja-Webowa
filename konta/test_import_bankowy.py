# -*- coding: utf-8 -*-
"""Etap 4c: import CSV z banku — parser (kodowanie, separator, kwoty), duplikaty,
pamięć nadawców, sugestie po tytule, przypisanie ręczne, podział wpłaty między uczniów."""
import io
from datetime import date, timedelta
from decimal import Decimal

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.utils import timezone

from konta.import_bankowy import norm_tekst, parsuj_csv, parsuj_kwota, sugestie_uczniow
from konta.models import HistoriaZmian, Lekcja, Nadawca, Pracownik, Uczen, Wplata
from konta.platnosci import przeterminowane, saldo_ucznia

CSV_UTF8 = (
    "Data transakcji;Tytuł;Nadawca;Kwota;Saldo po transakcji\r\n"
    "28.11.2026;BLIK Kasia Nowak 11.2026;KOWALSKA EWA;90,00;1 000,00\r\n"
    "27.11.2026;za Tomka i Janka Kowalskich;KOWALSKI JAN;360,00;910,00\r\n"
    "26.11.2026;przelew wychodzący;KOWALSKI JAN;-25,00;1 275,00\r\n"
)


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


def _upload(client, csv_text=CSV_UTF8, nazwa='historia.csv', encoding='utf-8'):
    return client.post('/platnosci/import-bank/', {
        'upload': '1',
        'plik': SimpleUploadedFile(nazwa, csv_text.encode(encoding), content_type='text/csv'),
    }, follow=True)


class ParserTests(TestCase):
    def test_utf8_sredniki(self):
        wiersze, naglowki = parsuj_csv(io.BytesIO(CSV_UTF8.encode('utf-8')))
        self.assertEqual(naglowki[0], 'Data transakcji')
        self.assertEqual(len(wiersze), 2)  # wychodzący (-25) pominięty
        self.assertEqual(wiersze[0]['data'], date(2026, 11, 28))
        self.assertEqual(wiersze[0]['kwota'], Decimal('90'))
        self.assertEqual(wiersze[0]['tytul'], 'BLIK Kasia Nowak 11.2026')
        self.assertEqual(wiersze[0]['nadawca'], 'KOWALSKA EWA')
        self.assertEqual(len(wiersze[0]['hash']), 40)

    def test_cp1250_z_polskimi_znakami(self):
        csv_txt = "Data;Tytuł;Nadawca;Kwota\r\n28.11.2026;Zażółć gęślą jaźń;KOWALSKI;50,00\r\n"
        wiersze, _ = parsuj_csv(io.BytesIO(csv_txt.encode('cp1250')))
        self.assertEqual(len(wiersze), 1)
        self.assertIn('Zażółć', wiersze[0]['tytul'])

    def test_kwota_formaty(self):
        self.assertEqual(parsuj_kwota('1 234,56 zł'), Decimal('1234.56'))
        self.assertEqual(parsuj_kwota('1.234,56'), Decimal('1234.56'))
        self.assertEqual(parsuj_kwota('90,00'), Decimal('90'))
        self.assertEqual(parsuj_kwota('-25,00'), Decimal('-25'))  # ujemne idzie dalej, parsuj_csv je pomija
        self.assertIsNone(parsuj_kwota('abc'))

    def test_norm_tekst(self):
        self.assertEqual(norm_tekst('  KOWALSKA   Ewa '), 'kowalska ewa')
        self.assertEqual(norm_tekst('Zażółć'), 'zazolc')  # ł -> l


class ImportBankowyTests(TestCase):
    def setUp(self):
        self.admin = Pracownik.objects.create_superuser('admin', 'a@f.pl', 'Sup3rHaslo!')
        self.setter = Pracownik.objects.create_user('setter', 's@f.pl', 'Sup3rHaslo!')
        self.kasia = _uczen(umowil=self.setter)
        self.tomek = _uczen(umowil=self.setter, imie_ucznia='Tomek', nazwisko_rodzica='Kowal',
                            rodzic='Jan Kowalski', email_glowny='jan@f.pl', telefon_glowny='600100300')
        self.janko = _uczen(umowil=self.setter, imie_ucznia='Janko', nazwisko_rodzica='Kowal',
                            rodzic='Jan Kowalski', email_glowny='jan2@f.pl', telefon_glowny='600100400')
        self.url = '/platnosci/import-bank/'

    def test_dostep_tylko_szef_koordynator(self):
        self.client.force_login(self.setter)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(self.url).status_code, 200)

    def test_upload_tworzy_wplaty_i_pomija_duplikaty(self):
        self.client.force_login(self.admin)
        r = _upload(self.client)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(Wplata.objects.count(), 2)  # oba wpływy, oba nieprzypisane
        self.assertTrue(Wplata.objects.filter(uczen__isnull=True).count() == 2)
        self.assertTrue(HistoriaZmian.objects.filter(akcja='import_bankowy').exists())
        _upload(self.client)  # ten sam plik drugi raz
        self.assertEqual(Wplata.objects.count(), 2)  # duplikaty pominięte

    def test_pamiec_nadawcy_dopasowuje_automatycznie(self):
        Nadawca.objects.create(nazwa='KOWALSKA EWA', nazwa_norm=norm_tekst('KOWALSKA EWA'), uczen=self.kasia)
        self.client.force_login(self.admin)
        _upload(self.client)
        w = Wplata.objects.get(nadawca='KOWALSKA EWA')
        self.assertEqual(w.uczen, self.kasia)
        # druga wpłata od innego nadawcy zostaje nieprzypisana
        self.assertEqual(Wplata.objects.filter(uczen__isnull=True).count(), 1)

    def test_przypisz_recznie_i_zapamietaj_nadawce(self):
        self.client.force_login(self.admin)
        _upload(self.client)
        w = Wplata.objects.get(nadawca='KOWALSKA EWA')
        r = self.client.post(self.url, {
            'przypisz': '1', 'wp': w.id, 'uczniowie': [str(self.kasia.id)], 'zapamietaj': '1',
        }, follow=True)
        self.assertEqual(r.status_code, 200)
        w.refresh_from_db()
        self.assertEqual(w.uczen, self.kasia)
        self.assertTrue(Nadawca.objects.filter(nazwa_norm=norm_tekst('KOWALSKA EWA'), uczen=self.kasia).exists())
        self.assertTrue(HistoriaZmian.objects.filter(akcja='przypisano_wplate').exists())
        # kolejny import od tego nadawcy dopasowuje się sam
        csv2 = "Data transakcji;Tytuł;Nadawca;Kwota\r\n29.11.2026;BLIK;KOWALSKA EWA;45,00\r\n"
        _upload(self.client, csv2)
        self.assertEqual(Wplata.objects.get(kwota=Decimal('45')).uczen, self.kasia)

    def test_sugestie_po_tytule_rodzenstwo(self):
        sug = sugestie_uczniow('za Tomka i Janka Kowalskich', 'KOWALSKI JAN')
        self.assertIn(self.tomek, sug)
        self.assertIn(self.janko, sug)
        self.assertNotIn(self.kasia, sug)
        sug2 = sugestie_uczniow('BLIK Kasia Nowak 11.2026', '')
        self.assertEqual(sug2, [self.kasia])

    def test_podzial_wplaty_miedzy_uczniow(self):
        self.client.force_login(self.admin)
        _upload(self.client)
        w = Wplata.objects.get(kwota=Decimal('360'))
        r = self.client.post(self.url, {
            'przypisz': '1', 'wp': w.id,
            'uczniowie': [str(self.tomek.id), str(self.janko.id)],
            f'kwota_{self.tomek.id}': '200', f'kwota_{self.janko.id}': '160',
            'zapamietaj': '1',
        }, follow=True)
        self.assertEqual(r.status_code, 200)
        w.refresh_from_db()
        self.assertTrue(w.rozdzielona)
        self.assertTrue(w.uczen is None)
        dzieci = Wplata.objects.filter(rozdzielona=False, import_hash__startswith=w.import_hash)
        self.assertEqual(dzieci.count(), 2)
        self.assertEqual(saldo_ucznia(self.tomek), Decimal('-200'))  # oryginał rozdzielony nie liczy się
        self.assertEqual(saldo_ucznia(self.janko), Decimal('-160'))
        self.assertEqual(Nadawca.objects.filter(nazwa_norm=norm_tekst('KOWALSKI JAN')).count(), 0)  # przy podziale nie zapamiętujemy nadawcy
        self.assertTrue(HistoriaZmian.objects.filter(akcja='podzielono_wplate').exists())

    def test_podzial_zla_suma_nie_zapisuje(self):
        self.client.force_login(self.admin)
        _upload(self.client)
        w = Wplata.objects.get(kwota=Decimal('360'))
        self.client.post(self.url, {
            'przypisz': '1', 'wp': w.id,
            'uczniowie': [str(self.tomek.id), str(self.janko.id)],
            f'kwota_{self.tomek.id}': '100', f'kwota_{self.janko.id}': '100',
        }, follow=True)
        w.refresh_from_db()
        self.assertFalse(w.rozdzielona)
        self.assertIsNone(w.uczen)
        self.assertEqual(Wplata.objects.count(), 2)  # bez dzieci

    def test_import_zdejmuje_z_listy_przeterminowanych(self):
        # Kasia ma lekcję 5 dni temu → winien 90, przeterminowane
        Lekcja.objects.create(uczen=self.kasia, data=timezone.now() - timedelta(days=5), odwolana=False)
        self.assertEqual(len(przeterminowane()), 1)
        Nadawca.objects.create(nazwa='KOWALSKA EWA', nazwa_norm=norm_tekst('KOWALSKA EWA'), uczen=self.kasia)
        self.client.force_login(self.admin)
        _upload(self.client)
        self.assertEqual(przeterminowane(), [])
        self.assertEqual(saldo_ucznia(self.kasia), Decimal('0'))

    def test_upload_bez_pliku(self):
        self.client.force_login(self.admin)
        r = self.client.post(self.url, {'upload': '1'}, follow=True)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(Wplata.objects.count(), 0)
