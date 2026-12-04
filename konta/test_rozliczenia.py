# -*- coding: utf-8 -*-
"""Etap 4d: rozliczenia korepetytorów (tylko lekcje z feedbackiem, miesiąc, stawka z poziomem),
prowizje setterów (1. lekcja + fanpage, stawki z Ustawień), raport rozliczeń CSV/mail,
fanpage tylko dla szefa, dzienny raport cron."""
from datetime import datetime, time, timedelta
from decimal import Decimal

from django.core import mail
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from konta.models import (
    HistoriaZmian, Lekcja, Nauczyciel, OcenaLekcji, Pracownik, PrzedmiotNauczyciela,
    RaportPlatnosci, Uczen, UstawieniaProwizji,
)
from konta.views import _rozliczenia_za_miesiac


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


def _lekcja_odbyta(uczen, kiedy, odwolana=False, odbyla=True):
    lekcja = Lekcja.objects.create(uczen=uczen, data=kiedy, odwolana=odwolana)
    if odbyla is not None:
        OcenaLekcji.objects.create(lekcja=lekcja, odbyla_sie=odbyla, temat='Lekcja testowa' if odbyla else '')
    return lekcja


def _pierwszy_dzien_miesiaca(dzis):
    return dzis.replace(day=1)


def _pierwszy_dzien_poprzedniego_miesiaca(dzis):
    return (dzis.replace(day=1) - timedelta(days=1)).replace(day=1)


def _pierwszy_dzien_nastepnego_miesiaca(dzis):
    nast = (dzis.replace(day=1) + timedelta(days=32)).replace(day=1)
    return nast


class RozliczeniaKorepetytorTests(TestCase):
    def setUp(self):
        self.admin = Pracownik.objects.create_superuser('admin', 'a@f.pl', 'Sup3rHaslo!')
        self.setter = Pracownik.objects.create_user('setter', 's@f.pl', 'Sup3rHaslo!')
        self.nauczyciel = Nauczyciel.objects.create(
            imie='Jan', nazwisko='Kowalski', email='j@f.pl', stawka=Decimal('40'), aktywny=True,
        )
        PrzedmiotNauczyciela.objects.create(
            nauczyciel=self.nauczyciel, przedmiot='matematyka', poziom='podstawowka', stawka=Decimal('40'),
        )
        self.uczen = _uczen(umowil=self.setter, zaplacone=True)

    def test_liczy_tylko_lekcje_z_feedbackiem_w_wybranym_miesiacu(self):
        dzis = timezone.localdate()
        start = _pierwszy_dzien_miesiaca(dzis)
        nast = _pierwszy_dzien_nastepnego_miesiaca(dzis)
        _lekcja_odbyta(self.uczen, timezone.make_aware(datetime.combine(start, time(10, 0)))
                       if start < dzis else timezone.make_aware(datetime.combine(dzis, time(10, 0))), odbyla=True)
        _lekcja_odbyta(self.uczen, timezone.make_aware(datetime.combine(dzis, time(11, 0))), odbyla=None)  # bez feedbacku
        _lekcja_odbyta(self.uczen, timezone.make_aware(datetime.combine(dzis, time(12, 0))), odwolana=True)  # odwołana
        _lekcja_odbyta(self.uczen, timezone.make_aware(datetime.combine(dzis, time(13, 0))), odbyla=False)  # nie odbyła
        _lekcja_odbyta(self.uczen, timezone.make_aware(datetime.combine(nast, time(10, 0))), odbyla=True)  # następny miesiąc
        rozliczenia, _, _ = _rozliczenia_za_miesiac(dzis.year, dzis.month, [self.uczen])
        self.assertEqual(len(rozliczenia), 1)
        self.assertEqual(rozliczenia[0]['liczba_odbytych'], 1)
        self.assertEqual(rozliczenia[0]['kwota'], Decimal('40'))
        # w następnym miesiącu: 1 lekcja
        rozliczenia2, _, _ = _rozliczenia_za_miesiac(nast.year, nast.month, [self.uczen])
        self.assertEqual(rozliczenia2[0]['liczba_odbytych'], 1)

    def test_strona_pokazuje_stawke_z_poziomem_i_miesiac(self):
        self.client.force_login(self.admin)
        dzis = timezone.localdate()
        r = self.client.get(f'/platnosci/?rok={dzis.year}&miesiac={dzis.month}')
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'matematyka (podstawowka):')  # stawka z poziomem w kolumnie
        self.assertContains(r, '40,00')
        self.assertContains(r, 'Pobierz raport')
        self.assertContains(r, 'Prowizja')


class ProwizjeSetterowTests(TestCase):
    def setUp(self):
        self.admin = Pracownik.objects.create_superuser('admin', 'a@f.pl', 'Sup3rHaslo!')
        self.setter = Pracownik.objects.create_user('setter', 's@f.pl', 'Sup3rHaslo!')
        self.uczen1 = _uczen(umowil=self.setter, imie_ucznia='Tomek', nazwisko_rodzica='Kowal')
        self.uczen2 = _uczen(umowil=self.setter, imie_ucznia='Janko', nazwisko_rodzica='Kowal', na_fanpage=True)
        self.uczen3 = _uczen(umowil=self.setter, imie_ucznia='Ola', nazwisko_rodzica='Wis')

    def test_prowizja_za_pierwsza_lekcje_i_fanpage(self):
        dzis = timezone.localdate()
        start = _pierwszy_dzien_miesiaca(dzis)
        poprz = _pierwszy_dzien_poprzedniego_miesiaca(dzis)
        poprzedni_m = poprz
        kiedy1 = timezone.make_aware(datetime.combine(start, time(10, 0)))
        _lekcja_odbyta(self.uczen1, kiedy1 if start < dzis else timezone.make_aware(datetime.combine(dzis, time(10, 0))))
        _lekcja_odbyta(self.uczen2, kiedy1 if start < dzis else timezone.make_aware(datetime.combine(dzis, time(11, 0))))
        _lekcja_odbyta(self.uczen3, timezone.make_aware(datetime.combine(poprzedni_m, time(10, 0))))  # zeszły miesiąc
        uczniowie = [self.uczen1, self.uczen2, self.uczen3]
        _, prowizje, stawki = _rozliczenia_za_miesiac(dzis.year, dzis.month, uczniowie)
        self.assertEqual(stawki.prowizja_pierwsza_lekcja, Decimal('50'))
        wpis = [p for p in prowizje if p['pracownik'] == self.setter][0]
        self.assertEqual(wpis['nowi_lekcja'], 2)
        self.assertEqual(wpis['nowi_fanpage'], 1)
        self.assertEqual(wpis['prowizja'], Decimal('110'))  # 2×50 + 1×10
        # w zeszłym miesiącu liczy się tylko uczeń3
        _, prowizje2, _ = _rozliczenia_za_miesiac(poprzedni_m.year, poprzedni_m.month, uczniowie)
        wpis2 = [p for p in prowizje2 if p['pracownik'] == self.setter][0]
        self.assertEqual(wpis2['nowi_lekcja'], 1)
        self.assertEqual(wpis2['prowizja'], Decimal('50'))

    def test_strona_pokazuje_prowizje(self):
        dzis = timezone.localdate()
        _lekcja_odbyta(self.uczen1, timezone.make_aware(datetime.combine(dzis, time(10, 0))))
        self.client.force_login(self.admin)
        r = self.client.get(f'/platnosci/?rok={dzis.year}&miesiac={dzis.month}')
        self.assertContains(r, '<strong>50,00 zł</strong>')  # prowizja 1×50


class UstawieniaTests(TestCase):
    def setUp(self):
        self.admin = Pracownik.objects.create_superuser('admin', 'a@f.pl', 'Sup3rHaslo!')
        self.setter = Pracownik.objects.create_user('setter', 's@f.pl', 'Sup3rHaslo!')

    def test_tylko_szef(self):
        self.client.force_login(self.setter)
        self.assertEqual(self.client.get('/ustawienia/').status_code, 403)
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get('/ustawienia/').status_code, 200)

    def test_szef_zmienia_stawki(self):
        self.client.force_login(self.admin)
        r = self.client.post('/ustawienia/', {
            'zapisz_prowizje': '1',
            'prowizja_pierwsza_lekcja': '60',
            'prowizja_fanpage': '15',
        }, follow=True)
        self.assertEqual(r.status_code, 200)
        ust = UstawieniaProwizji.objects.get()
        self.assertEqual(ust.prowizja_pierwsza_lekcja, Decimal('60'))
        self.assertEqual(ust.prowizja_fanpage, Decimal('15'))
        hist = HistoriaZmian.objects.filter(akcja='zmiana_ustawien')
        self.assertEqual(hist.count(), 1)
        self.assertIn('50,00 zł → 60,00 zł', hist.first().opis)

    def test_zapis_bez_zmiany_nie_loguje_historii(self):
        self.client.force_login(self.admin)
        self.client.post('/ustawienia/', {'zapisz_prowizje': '1', 'prowizja_pierwsza_lekcja': '60', 'prowizja_fanpage': '15'})
        self.assertEqual(HistoriaZmian.objects.filter(akcja='zmiana_ustawien').count(), 1)
        self.client.post('/ustawienia/', {'zapisz_prowizje': '1', 'prowizja_pierwsza_lekcja': '60', 'prowizja_fanpage': '15'})
        self.assertEqual(HistoriaZmian.objects.filter(akcja='zmiana_ustawien').count(), 1)


class FanpageTests(TestCase):
    def setUp(self):
        self.admin = Pracownik.objects.create_superuser('admin', 'a@f.pl', 'Sup3rHaslo!')
        self.setter = Pracownik.objects.create_user('setter', 's@f.pl', 'Sup3rHaslo!')
        self.uczen = _uczen(umowil=self.setter)
        self.url = reverse('edytuj_ucznia', args=[self.uczen.id])

    def test_fanpage_tylko_szef(self):
        self.client.force_login(self.setter)
        r = self.client.post(self.url, {'przelacz_fanpage': '1'})
        self.assertEqual(r.status_code, 403)
        self.uczen.refresh_from_db()
        self.assertFalse(self.uczen.na_fanpage)
        self.client.force_login(self.admin)
        r = self.client.post(self.url, {'przelacz_fanpage': '1'}, follow=True)
        self.assertEqual(r.status_code, 200)
        self.uczen.refresh_from_db()
        self.assertTrue(self.uczen.na_fanpage)
        self.assertTrue(HistoriaZmian.objects.filter(akcja='zmiana_fanpage', uczen=self.uczen).exists())


class RaportRozliczenTests(TestCase):
    def setUp(self):
        self.admin = Pracownik.objects.create_superuser('admin', 'a@f.pl', 'Sup3rHaslo!')
        self.setter = Pracownik.objects.create_user('setter', 's@f.pl', 'Sup3rHaslo!')
        self.nauczyciel = Nauczyciel.objects.create(
            imie='Jan', nazwisko='Kowalski', email='j@f.pl', stawka=Decimal('40'), aktywny=True,
        )
        PrzedmiotNauczyciela.objects.create(
            nauczyciel=self.nauczyciel, przedmiot='matematyka', poziom='podstawowka', stawka=Decimal('40'),
        )
        self.uczen = _uczen(umowil=self.setter, zaplacone=True)
        dzis = timezone.localdate()
        _lekcja_odbyta(self.uczen, timezone.make_aware(datetime.combine(dzis, time(10, 0))))

    def test_pobierz_csv(self):
        self.client.force_login(self.admin)
        dzis = timezone.localdate()
        r = self.client.get(f'/platnosci/raport-rozliczen/?rok={dzis.year}&miesiac={dzis.month}&pobierz=1')
        self.assertEqual(r.status_code, 200)
        self.assertIn('attachment', r['Content-Disposition'])
        self.assertIn('raport_rozliczen', r['Content-Disposition'])
        tresc = r.content.decode('utf-8-sig')
        self.assertIn('Jan Kowalski', tresc)
        self.assertIn('matematyka (podstawowka): 40', tresc)
        self.assertIn('40,00', tresc)
        self.assertIn('setter', tresc)

    def test_wyslij_mailem_do_ksiegowej(self):
        self.client.force_login(self.admin)
        dzis = timezone.localdate()
        r = self.client.post('/platnosci/raport-rozliczen/', {
            'wyslij': '1', 'rok': dzis.year, 'miesiac': dzis.month,
            'email_ksiegowej': 'ksiegowa@firma.pl',
        }, follow=True)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn('ksiegowa@firma.pl', mail.outbox[0].to)
        self.assertEqual(len(mail.outbox[0].attachments), 1)
        self.assertTrue(RaportPlatnosci.objects.filter(email_odbiorcy='ksiegowa@firma.pl').exists())
        self.assertTrue(HistoriaZmian.objects.filter(akcja='wyslano_raport_rozliczen').exists())

    def test_dostep_tylko_szef_koordynator(self):
        self.client.force_login(self.setter)
        self.assertEqual(self.client.get('/platnosci/raport-rozliczen/?pobierz=1').status_code, 403)


class RaportDziennyCommandTests(TestCase):
    def setUp(self):
        self.admin = Pracownik.objects.create_superuser('admin', 'a@f.pl', 'Sup3rHaslo!')
        self.setter = Pracownik.objects.create_user('setter', 's@f.pl', 'Sup3rHaslo!')

    def test_raport_dzienny_zawiera_tylko_dzisiejszych(self):
        dzis = timezone.now()
        nowy = _uczen(umowil=self.setter, imie_ucznia='Kasia', nazwisko_rodzica='Nowak')
        stary = _uczen(umowil=self.setter, imie_ucznia='Ola', nazwisko_rodzica='Wis')
        Uczen.objects.filter(pk=stary.pk).update(dodano=dzis - timedelta(days=1))
        call_command('raport_dzienny')
        self.assertEqual(len(mail.outbox), 1)
        temat = mail.outbox[0].subject
        tresc = mail.outbox[0].body
        self.assertIn('Raport dzienny', temat)
        self.assertIn('Kasia Nowak', tresc)
        self.assertIn('setter', tresc)
        self.assertNotIn('Ola Wis', tresc)
