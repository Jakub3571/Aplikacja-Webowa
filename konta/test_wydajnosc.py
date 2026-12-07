"""Wydajnosc (duzy ruch na PA): panel dostepnosci i AJAX godzin maja miec
zbiorcze zapytania (stala liczba, nie per nauczyciel x dzien x slot).
Przed optymalizacja: /uczniowie/ = 527 zapytan, AJAX godziny = 64 (przy 5 K)."""
from datetime import date, datetime, time, timedelta

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from decimal import Decimal

from konta.models import (Dostepnosc, Lekcja, Nauczyciel, OcenaLekcji,
                          Pracownik, PrzedmiotNauczyciela,
                          UstawieniaPlatnosci, Uczen, Wplata)


class WydajnoscTests(TestCase):
    def setUp(self):
        self.user = Pracownik.objects.create_superuser('szef', 's@f.pl', 'Sup3rHaslo!')
        self.client.force_login(self.user)
        self.dzis = timezone.localdate()
        pon = self.dzis - timedelta(days=self.dzis.weekday())
        for i in range(5):
            n = Nauczyciel.objects.create(
                imie='N%d' % i, nazwisko='N%d' % i, email='n%d@k.pl' % i)
            PrzedmiotNauczyciela.objects.create(
                nauczyciel=n, przedmiot='matematyka', poziom='podstawowka', stawka=90)
            for d in range(7):
                dd = pon + timedelta(days=d)
                k = datetime.combine(date(2000, 1, 1), time(8, 0))
                while k < datetime.combine(date(2000, 1, 1), time(18, 0)):
                    Dostepnosc.objects.create(
                        nauczyciel=n, data_od=dd, data_do=dd,
                        godzina_od=k.time(),
                        godzina_do=(k + timedelta(minutes=30)).time())
                    k += timedelta(minutes=30)
            u = Uczen.objects.create(
                pierwsza_lekcja=timezone.make_aware(datetime.combine(pon, time(10, 0))),
                przedmiot='matematyka', poziom='podstawowka', szkola='',
                imie_ucznia='K', nazwisko_rodzica='N', rodzic='R',
                telefon_glowny='6', email_glowny='e@f.pl', telefon_dodatkowy='',
                korepetytor='N%d N%d' % (i, i), kto_umowil='szef')
            for d in range(3):
                Lekcja.objects.create(
                    uczen=u,
                    data=timezone.make_aware(
                        datetime.combine(pon + timedelta(days=d), time(10, 0))))

    def test_uczniowie_strona_ma_malo_zapytan(self):
        with CaptureQueriesContext(connection) as ctx:
            r = self.client.get('/uczniowie/')
        self.assertEqual(r.status_code, 200)
        self.assertLess(len(ctx.captured_queries), 60)


class LekcjeWydajnoscTests(TestCase):
    """Umowieni (/lekcje/) przy wielu uczniach (r9): stala liczba zapytan, bez N+1 per uczen."""

    def setUp(self):
        self.user = Pracownik.objects.create_superuser('szef', 's@f.pl', 'Sup3rHaslo!')
        self.client.force_login(self.user)
        dzis = timezone.localdate()
        self.dzis = dzis
        n = Nauczyciel.objects.create(
            imie='Anna', nazwisko='Kowalska', email='a@k.pl', aktywny=True, stawka=Decimal('90'))
        PrzedmiotNauczyciela.objects.create(
            nauczyciel=n, przedmiot='matematyka', poziom='podstawowka', stawka=Decimal('90'))
        for i in range(40):
            u = Uczen.objects.create(
                pierwsza_lekcja=timezone.make_aware(datetime.combine(dzis - timedelta(days=30), time(16, 0))),
                przedmiot='matematyka', poziom='podstawowka', szkola='',
                imie_ucznia='U%d' % i, nazwisko_rodzica='N%d' % i, rodzic='R%d' % i,
                telefon_glowny='600111222', email_glowny='u%d@f.pl' % i, telefon_dodatkowy='',
                korepetytor='Anna Kowalska', kto_umowil='szef',
            )
            UstawieniaPlatnosci.objects.create(
                uczen=u, rodzaj='po_lekcji', cena_lekcji=Decimal('90'),
                cena_dodatkowej=Decimal('90'), termin_dzien=10,
            )
            for d in range(5):
                l = Lekcja.objects.create(
                    uczen=u, stawka=Decimal('90'),
                    data=timezone.make_aware(datetime.combine(dzis - timedelta(days=20 + d), time(10, 0))),
                )
                OcenaLekcji.objects.create(
                    lekcja=l, odbyla_sie=True, temat='ulamki', skupienie=4, zadanie_domowe='-')
            Lekcja.objects.create(
                uczen=u, stawka=Decimal('90'),
                data=timezone.make_aware(datetime.combine(dzis + timedelta(days=1), time(15, 0))),
            )
            Wplata.objects.create(uczen=u, kwota=Decimal('100'), data_wplywu=dzis)

    def test_lekcje_strona_ma_malo_zapytan(self):
        with CaptureQueriesContext(connection) as ctx:
            r = self.client.get('/lekcje/')
        self.assertEqual(r.status_code, 200)
        self.assertLess(len(ctx.captured_queries), 60)

    def test_ajax_godziny_ma_malo_zapytan(self):
        data = (self.dzis + timedelta(days=1)).isoformat()
        dd = date.fromisoformat(data)
        for n in Nauczyciel.objects.filter(aktywny=True):
            k = datetime.combine(date(2000, 1, 1), time(8, 0))
            while k < datetime.combine(date(2000, 1, 1), time(18, 0)):
                Dostepnosc.objects.get_or_create(
                    nauczyciel=n, data_od=dd, data_do=dd,
                    godzina_od=k.time(),
                    godzina_do=(k + timedelta(minutes=30)).time())
                k += timedelta(minutes=30)
        with CaptureQueriesContext(connection) as ctx:
            r = self.client.get(
                '/korepetytorzy/dane/?tryb=godziny&przedmiot=matematyka'
                '&poziom=podstawowka&data=' + data)
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()['godziny'])
        self.assertLess(len(ctx.captured_queries), 40)


class PlatnosciWydajnoscTests(TestCase):
    """Płatności przy wielu uczniach (r8): stała liczba zapytań, bez N+1 per uczeń."""

    def setUp(self):
        self.user = Pracownik.objects.create_superuser('szef', 's@f.pl', 'Sup3rHaslo!')
        self.client.force_login(self.user)
        dzis = timezone.localdate()
        for i in range(40):
            u = Uczen.objects.create(
                pierwsza_lekcja=timezone.make_aware(datetime.combine(dzis - timedelta(days=30), time(10, 0))),
                przedmiot='matematyka', poziom='podstawowka', szkola='',
                imie_ucznia='U%d' % i, nazwisko_rodzica='N%d' % i, rodzic='R%d' % i,
                telefon_glowny='600111222', email_glowny='u%d@f.pl' % i, telefon_dodatkowy='',
                korepetytor='Anna Kowalska', kto_umowil='szef',
            )
            UstawieniaPlatnosci.objects.create(
                uczen=u, rodzaj='miesieczna', kwota_okresu=Decimal('300'),
                cena_lekcji=Decimal('90'), cena_dodatkowej=Decimal('90'), termin_dzien=10,
            )
            for d in range(4):
                Lekcja.objects.create(
                    uczen=u, stawka=Decimal('90'),
                    data=timezone.make_aware(datetime.combine(dzis - timedelta(days=30 + d), time(10, 0))),
                )
            Wplata.objects.create(uczen=u, kwota=Decimal('100'), data_wplywu=dzis)

    def test_platnosci_strona_ma_malo_zapytan(self):
        with CaptureQueriesContext(connection) as ctx:
            r = self.client.get('/platnosci/')
        self.assertEqual(r.status_code, 200)
        self.assertLess(len(ctx.captured_queries), 60)
