# -*- coding: utf-8 -*-
"""Etap 4b: płatności — ustawienia per uczeń, należności (po lekcji / okresowe), saldo,
przeterminowane, akcje (Zapłacono / częściowo / dodatkowa lekcja / zawieś-wznów),
proporcja przy zmianie rodzaju w środku miesiąca, historia zmian."""
import calendar
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from konta.models import HistoriaZmian, Lekcja, Naleznosc, OcenaLekcji, Pracownik, Uczen, UstawieniaPlatnosci, Wplata
from konta.platnosci import naleznosci_ucznia, przeterminowane, saldo_ucznia, ustawienia_platnosci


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


def _lekcja(uczen, kiedy, odwolana=False):
    return Lekcja.objects.create(uczen=uczen, data=kiedy, odwolana=odwolana)


class UstawieniaTests(TestCase):
    def setUp(self):
        self.admin = Pracownik.objects.create_superuser('admin', 'a@f.pl', 'Sup3rHaslo!')
        self.setter = Pracownik.objects.create_user('setter', 's@f.pl', 'Sup3rHaslo!')

    def test_nowy_uczen_zaczyna_od_po_lekcji(self):
        u = _uczen(umowil=self.setter)
        ust = ustawienia_platnosci(u)
        self.assertEqual(ust.rodzaj, 'po_lekcji')
        self.assertEqual(ust.cena_lekcji, Decimal('90'))
        self.assertEqual(ust.cena_dodatkowej, Decimal('90'))
        self.assertEqual(ust.termin_dzien, 10)

    def test_cena_rozszerzenie_120(self):
        u = _uczen(umowil=self.setter, poziom='srednia rozszerzenie')
        ust = ustawienia_platnosci(u)
        self.assertEqual(ust.cena_lekcji, Decimal('120'))
        self.assertEqual(ust.cena_dodatkowej, Decimal('120'))


class NaleznosciSaldoTests(TestCase):
    def setUp(self):
        self.admin = Pracownik.objects.create_superuser('admin', 'a@f.pl', 'Sup3rHaslo!')
        self.setter = Pracownik.objects.create_user('setter', 's@f.pl', 'Sup3rHaslo!')
        self.uczen = _uczen(umowil=self.setter)

    def test_naleznosc_pojawia_sie_po_terminie_lekcji(self):
        _lekcja(self.uczen, timezone.now() - timedelta(days=1))
        _lekcja(self.uczen, timezone.now() + timedelta(days=3))  # przyszła — jeszcze nie
        self.assertEqual(saldo_ucznia(self.uczen), Decimal('90'))
        n = naleznosci_ucznia(self.uczen)
        self.assertEqual(len(n), 1)
        self.assertEqual(n[0]['kwota'], Decimal('90'))
        # termin = następny dzień po lekcji
        self.assertEqual(n[0]['termin'], (timezone.now() - timedelta(days=1)).date() + timedelta(days=1))

    def test_odwolana_lekcja_nie_nalicza(self):
        _lekcja(self.uczen, timezone.now() - timedelta(days=1), odwolana=True)
        self.assertEqual(saldo_ucznia(self.uczen), Decimal('0'))

    def test_nie_odbyla_sie_nie_nalicza(self):
        lekcja = _lekcja(self.uczen, timezone.now() - timedelta(days=1))
        OcenaLekcji.objects.create(lekcja=lekcja, odbyla_sie=False, powod_nieodbycia='uczen_nie_przyszedl')
        self.assertEqual(saldo_ucznia(self.uczen), Decimal('0'))

    def test_okresowa_miesieczna(self):
        dzis = timezone.localdate()
        self.uczen.pierwsza_lekcja = timezone.make_aware(datetime.combine(dzis.replace(day=1), time(10, 0)))
        self.uczen.save()
        u = ustawienia_platnosci(self.uczen)
        u.rodzaj = 'miesieczna'
        u.kwota_okresu = Decimal('360')
        u.termin_dzien = 10
        u.save()
        self.assertEqual(saldo_ucznia(self.uczen), Decimal('360'))
        n = naleznosci_ucznia(self.uczen)
        self.assertEqual(len(n), 1)
        self.assertEqual(n[0]['termin'], dzis.replace(day=min(10, 28)))

    def test_saldo_naleznosci_minus_wplaty(self):
        _lekcja(self.uczen, timezone.now() - timedelta(days=1))  # winien 90
        Wplata.objects.create(uczen=self.uczen, kwota=Decimal('30'), data_wplywu=timezone.localdate())
        self.assertEqual(saldo_ucznia(self.uczen), Decimal('60'))

    def test_przeterminowane(self):
        _lekcja(self.uczen, timezone.now() - timedelta(days=5))  # termin wczoraj → przeterminowane
        wynik = przeterminowane()
        self.assertEqual(len(wynik), 1)
        self.assertEqual(wynik[0]['uczen'], self.uczen)
        self.assertEqual(wynik[0]['kwota'], Decimal('90'))

    def test_przeterminowane_nie_ma_gdy_zaplacono(self):
        _lekcja(self.uczen, timezone.now() - timedelta(days=5))
        Wplata.objects.create(uczen=self.uczen, kwota=Decimal('90'), data_wplywu=timezone.localdate())
        self.assertEqual(przeterminowane(), [])


class AkcjePlatnosciTests(TestCase):
    def setUp(self):
        self.admin = Pracownik.objects.create_superuser('admin', 'a@f.pl', 'Sup3rHaslo!')
        self.setter = Pracownik.objects.create_user('setter', 's@f.pl', 'Sup3rHaslo!')
        self.uczen = _uczen(umowil=self.setter)
        self.url = f'/platnosci/uczen/{self.uczen.id}/'

    def test_dostep_tylko_szef_koordynator(self):
        self.client.force_login(self.setter)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(self.url).status_code, 200)

    def test_zaplacono_calkowicie(self):
        _lekcja(self.uczen, timezone.now() - timedelta(days=2))
        self.client.force_login(self.admin)
        r = self.client.post(self.url, {'zaplacono': '1'}, follow=True)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(saldo_ucznia(self.uczen), Decimal('0'))
        self.assertEqual(Wplata.objects.filter(uczen=self.uczen).count(), 1)
        self.assertTrue(HistoriaZmian.objects.filter(akcja='zaplacono', uczen=self.uczen).exists())
        self.assertEqual(przeterminowane(), [])

    def test_zaplacono_czesciowo_zostaje_na_liscie(self):
        _lekcja(self.uczen, timezone.now() - timedelta(days=2))  # winien 90
        self.client.force_login(self.admin)
        self.client.post(self.url, {'zaplacono_czesciowo': '1', 'kwota': '70', 'tytul': 'BLIK Kasia 11.2026'})
        self.assertEqual(saldo_ucznia(self.uczen), Decimal('20'))
        w = Wplata.objects.get(uczen=self.uczen)
        self.assertEqual(w.kwota, Decimal('70'))
        self.assertEqual(w.tytul, 'BLIK Kasia 11.2026')
        self.assertTrue(HistoriaZmian.objects.filter(akcja='zaplacono_czesciowo').exists())
        # nadal na liście przeterminowanych, ale z mniejszą kwotą
        wynik = przeterminowane()
        self.assertEqual(len(wynik), 1)
        self.assertEqual(wynik[0]['kwota'], Decimal('20'))

    def test_zaplacono_czesciowo_zla_kwota(self):
        self.client.force_login(self.admin)
        self.client.post(self.url, {'zaplacono_czesciowo': '1', 'kwota': 'abc'})
        self.assertEqual(Wplata.objects.count(), 0)

    def test_dodatkowa_lekcja(self):
        self.client.force_login(self.admin)
        self.client.post(self.url, {'dodatkowa_lekcja': '1'})
        n = Naleznosc.objects.get(uczen=self.uczen)
        self.assertEqual(n.kwota, Decimal('90'))
        self.assertEqual(n.zrodlo, 'dodatkowa')
        self.assertEqual(saldo_ucznia(self.uczen), Decimal('90'))
        self.assertTrue(HistoriaZmian.objects.filter(akcja='dodatkowa_lekcja').exists())

    def test_zawies_i_wznow(self):
        self.client.force_login(self.admin)
        self.client.post(self.url, {'zawies': '1'})
        self.uczen.refresh_from_db()
        self.assertTrue(self.uczen.zawieszona)
        self.assertIsNotNone(self.uczen.zawieszono_kiedy)
        self.assertTrue(HistoriaZmian.objects.filter(akcja='zawieszono').exists())
        self.client.post(self.url, {'wznow': '1'})
        self.uczen.refresh_from_db()
        self.assertFalse(self.uczen.zawieszona)
        self.assertTrue(HistoriaZmian.objects.filter(akcja='wznowiono').exists())

    def test_zawieszony_wypada_z_panelu_umowieni(self):
        widoczny = _uczen(umowil=self.setter, imie_ucznia='Ola', nazwisko_rodzica='Wis')
        self.uczen.zawieszona = True
        self.uczen.save()
        self.client.force_login(self.setter)
        lok = timezone.localtime(widoczny.pierwsza_lekcja)
        r = self.client.get(f'/lekcje/?rok={lok.year}&miesiac={lok.month}')
        self.assertContains(r, 'Ola Wis')
        self.assertNotContains(r, 'Kasia Nowak')

    def test_zmiana_rodzaju_nie_dolicza_automatycznie(self):
        # 2 lekcje w bieżącym miesiącu (od dziś) × 90 = 180 zł za resztę miesiąca
        # daty ograniczone do bieżącego miesiąca — test odporny na przełom miesiąca
        teraz = timezone.now()
        dzis = teraz.date()
        _lekcja(self.uczen, timezone.make_aware(datetime.combine(dzis, time(12, 0))))

        self.client.force_login(self.admin)
        r = self.client.post(self.url, {
            'zapisz_ustawienia': '1',
            'rodzaj': 'miesieczna',
            'kwota_okresu': '360',
            'termin_dzien': '10',
            'cena_lekcji': '90',
            'cena_dodatkowej': '90',
        }, follow=True)
        self.assertEqual(r.status_code, 200)
        u = UstawieniaPlatnosci.objects.get(uczen=self.uczen)
        self.assertEqual(u.rodzaj, 'miesieczna')
        przejscie = Naleznosc.objects.filter(uczen=self.uczen, zrodlo='przejscie')
        self.assertFalse(przejscie.exists())

        # okresy liczone od następnego miesiąca
        nastepny = date(teraz.year + (1 if teraz.month == 12 else 0), 1 if teraz.month == 12 else teraz.month + 1, 1)
        self.assertEqual(u.okresy_start, nastepny)
        # saldo = 0: okres bieżącego miesiąca nie naliczony, lekcja „po lekcji” zastąpiona
        # przez okres (i nic nie doliczyliśmy automatycznie)
        self.assertEqual(saldo_ucznia(self.uczen), Decimal('0'))
        self.assertTrue(HistoriaZmian.objects.filter(akcja='zmiana_platnosci').exists())
u000A    def test_zmiana_rodzaju_ujemne_kwoty_odrzucone(self):~u000A        # runda 2 (#31): ujemne kwoty w ustawieniach platnosci nie przechodza~u000A        self.client.force_login(self.admin)~u000A        self.client.post(self.url, {~u000A            'zapisz_ustawienia': '1',~u000A            'rodzaj': 'miesieczna',~u000A            'kwota_okresu': '-100',~u000A            'termin_dzien': '10',~u000A            'cena_lekcji': '-90',~u000A            'cena_dodatkowej': '90',~u000A        }, follow=True)~u000A        u = UstawieniaPlatnosci.objects.get(uczen=self.uczen)~u000A        self.assertEqual(u.rodzaj, 'po_lekcji')~u000A        self.assertEqual(u.cena_lekcji, Decimal('90'))~u000A            'cena_lekcji': '90',~u000A            'cena_dodatkowej': '90',~u000A            'reszta_miesiaca': '120',~u000A        }, follow=True)~u000A        przejscie = Naleznosc.objects.filter(uczen=self.uczen, zrodlo='przejscie').get()~u000A        self.assertEqual(przejscie.kwota, Decimal('120'))~u000A        self.assertIn('r~u0119cznie', przejscie.opis)~u000A        self.client.post(self.url, {~u000A            'zapisz_ustawienia': '1',~u000A            'rodzaj': 'miesieczna',~u000A            'kwota_okresu': '360',~u000A            'termin_dzien': '10',~u000A    def test_zmiana_rodzaju_z_reczna_reszta_miesiaca(self):~u000A        # runda 2 (#22): reszta miesiaca tylko jako wpisana kwota~u000A        teraz = timezone.now()~u000A        self.client.force_login(self.admin)

    def test_zmiana_rodzaju_wymaga_kwoty(self):
        self.client.force_login(self.admin)
        self.client.post(self.url, {
            'zapisz_ustawienia': '1', 'rodzaj': 'miesieczna',
            'kwota_okresu': '', 'termin_dzien': '10', 'cena_lekcji': '90', 'cena_dodatkowej': '90',
        })
        u = UstawieniaPlatnosci.objects.get(uczen=self.uczen)
        self.assertEqual(u.rodzaj, 'po_lekcji')  # nie zapisało się

    def test_strona_platnosci_pokazuje_przeterminowane_i_saldo(self):
        _lekcja(self.uczen, timezone.now() - timedelta(days=3))
        self.client.force_login(self.admin)
        r = self.client.get('/platnosci/')
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'Przeterminowane płatności')
        self.assertContains(r, 'Kasia Nowak')
        self.assertContains(r, '90')
        # karta ucznia linkuje z listy
        self.assertContains(r, f'/platnosci/uczen/{self.uczen.id}/')

    def test_zawieszenie_wstrzymuje_naliczanie_okresow(self):
        dzis = timezone.localdate()
        self.uczen.pierwsza_lekcja = timezone.make_aware(datetime.combine(dzis.replace(day=1), time(10, 0)))
        self.uczen.save()
        u = ustawienia_platnosci(self.uczen)
        u.rodzaj = 'miesieczna'
        u.kwota_okresu = Decimal('360')
        u.save()
        self.assertEqual(saldo_ucznia(self.uczen), Decimal('360'))
        # zawieszenie ustawione „wczoraj o północy” — bieżący okres już się zaczął 1.,
        # więc testujemy przyszły okres: zawieszenie przed początkiem miesiąca blokuje
        self.uczen.zawieszona = True
        self.uczen.zawieszono_kiedy = timezone.make_aware(
            datetime.combine(dzis.replace(day=1) - timedelta(days=1), time(23, 0))
        )
        self.uczen.save()
        self.assertEqual(saldo_ucznia(self.uczen), Decimal('0'))
