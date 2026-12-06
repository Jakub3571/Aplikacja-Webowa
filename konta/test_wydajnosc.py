"""Wydajnosc (duzy ruch na PA): panel dostepnosci i AJAX godzin maja miec
zbiorcze zapytania (stala liczba, nie per nauczyciel x dzien x slot).
Przed optymalizacja: /uczniowie/ = 527 zapytan, AJAX godziny = 64 (przy 5 K)."""
from datetime import date, datetime, time, timedelta

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from konta.models import (Dostepnosc, Lekcja, Nauczyciel, Pracownik,
                          PrzedmiotNauczyciela, Uczen)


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
