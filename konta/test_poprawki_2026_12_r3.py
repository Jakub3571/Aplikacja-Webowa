# -*- coding: utf-8 -*-
"""Runda 3 raportu szefa: testy regresyjne (poprawki 1-14)."""
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from .models import (
    Dostepnosc, Lekcja, Naleznosc, Nauczyciel, OcenaLekcji, Pracownik,
    PrzedmiotNauczyciela, Uczen,
)
from .views import _etap_ucznia, _rozliczenia_za_miesiac, MIESIACE


def _uczen(**kw):
    bazowe = dict(
        pierwsza_lekcja=timezone.now() + timedelta(days=2),
        przedmiot='matematyka', poziom='podstawówka', szkola='SP 1',
        imie_ucznia='Kasia', nazwisko_rodzica='Nowak', rodzic='Ewa Nowak',
        telefon_glowny='600100200', email_glowny='ewa@f.pl', telefon_dodatkowy='',
        korepetytor='Anna Kowalska', kto_umowil='setter',
    )
    bazowe.update(kw)
    return Uczen.objects.create(**bazowe)


class Runda3Bazowa(TestCase):
    def setUp(self):
        self.szef = Pracownik.objects.create_superuser('admin', 'a@f.pl', 'Sup3rHaslo!')
        self.setter = Pracownik.objects.create_user('setter', 's@f.pl', 'Sup3rHaslo!')
        self.nauczyciel = Nauczyciel.objects.create(imie='Anna', nazwisko='Kowalska', email='anna@k.pl')
        self.tutor = Pracownik.objects.create_user('anna', 'anna2@f.pl', 'Sup3rHaslo!', nauczyciel=self.nauczyciel)
        PrzedmiotNauczyciela.objects.create(
            nauczyciel=self.nauczyciel, przedmiot='matematyka', poziom='podstawowka', stawka=Decimal('100'),
        )

    def _slot(self, dzien, godz=time(16, 0), do=time(20, 0)):
        Dostepnosc.objects.create(
            nauczyciel=self.nauczyciel, data_od=dzien, data_do=dzien,
            godzina_od=godz, godzina_do=do,
        )


class EdycjaUczniaTerminTests(Runda3Bazowa):
    """#1: formularz edycji pokazuje godzinę w lokalnej strefie (nie UTC-1); samo zapisanie nie cofa.
    #2: zmiana terminu w edycji przesuwa też lekcję i blokadę u K."""

    def setUp(self):
        super().setUp()
        self.dzien = timezone.localdate() + timedelta(days=3)
        self._slot(self.dzien)
        self.uczen = _uczen(
            umowil=self.setter,
            pierwsza_lekcja=timezone.make_aware(datetime.combine(self.dzien, time(10, 20))),
        )
        Lekcja.objects.create(
            uczen=self.uczen,
            data=timezone.make_aware(datetime.combine(self.dzien, time(10, 20))),
        )
        self.client.force_login(self.setter)

    def _dane(self, **zmiany):
        d = {
            'data_pierwszej_lekcji': self.dzien.isoformat(),
            'godzina_pierwszej_lekcji': '10:20',
            'przedmiot': 'matematyka', 'poziom': 'podstawowka',
            'imie_ucznia': 'Kasia', 'nazwisko_rodzica': 'Nowak', 'rodzic': 'Ewa Nowak',
            'szkola': 'SP 1',
            'telefon_glowny': '600100200', 'email_glowny': 'ewa@f.pl',
            'telefon_dodatkowy': '', 'email_dodatkowy': '',
            'korepetytor': 'Anna Kowalska', 'notatka_od_rodzica': '',
        }
        d.update(zmiany)
        return d

    def test_formularz_pokazuje_lokalna_godzine(self):
        r = self.client.get(f'/uczniowie/{self.uczen.id}/edytuj/')
        form = r.context['form']
        self.assertEqual(form.initial['godzina_pierwszej_lekcji'], '10:20')
        self.assertEqual(form.initial['data_pierwszej_lekcji'], self.dzien)
        self.assertContains(r, 'value="10:20"')

    def test_samo_zapisanie_nie_cofa_godziny(self):
        stary = self.uczen.pierwsza_lekcja
        self.client.post(f'/uczniowie/{self.uczen.id}/edytuj/', self._dane(telefon_glowny='600999888'), follow=True)
        self.uczen.refresh_from_db()
        self.assertEqual(timezone.localtime(self.uczen.pierwsza_lekcja), timezone.localtime(stary))

    def test_zmiana_terminu_przesuwa_lekcje_i_blokade(self):
        dzien2 = self.dzien + timedelta(days=1)
        self._slot(dzien2)
        self.client.post(f'/uczniowie/{self.uczen.id}/edytuj/', self._dane(
            data_pierwszej_lekcji=dzien2.isoformat(), godzina_pierwszej_lekcji='16:00',
        ), follow=True)
        self.uczen.refresh_from_db()
        self.assertEqual(timezone.localtime(self.uczen.pierwsza_lekcja).date(), dzien2)
        self.assertEqual(timezone.localtime(self.uczen.pierwsza_lekcja).strftime('%H:%M'), '16:00')
        lekcja = Lekcja.objects.get(uczen=self.uczen, przedmiot_karta__isnull=True)
        self.assertEqual(timezone.localtime(lekcja.data).date(), dzien2)
        self.assertFalse(Dostepnosc.objects.filter(nauczyciel=self.nauczyciel, data_od=self.dzien, godzina_od=time(10, 20)).exists())
        self.assertTrue(Dostepnosc.objects.filter(nauczyciel=self.nauczyciel, data_od=dzien2, godzina_od=time(16, 0)).exists())

    def test_zmieniony_termin_zajety_nie_przechodzi(self):
        inny = _uczen(imie_ucznia='Ola', telefon_glowny='600111', email_glowny='o@f.pl')
        Lekcja.objects.create(uczen=inny, data=timezone.make_aware(datetime.combine(self.dzien, time(16, 0))))
        stary = self.uczen.pierwsza_lekcja
        r = self.client.post(f'/uczniowie/{self.uczen.id}/edytuj/', self._dane(godzina_pierwszej_lekcji='16:00'), follow=True)
        self.assertContains(r, 'nie jest dostępny')
        self.uczen.refresh_from_db()
        self.assertEqual(timezone.localtime(self.uczen.pierwsza_lekcja), timezone.localtime(stary))
        lekcja = Lekcja.objects.get(uczen=self.uczen, przedmiot_karta__isnull=True)
        self.assertEqual(timezone.localtime(lekcja.data), timezone.localtime(stary))


class RozliczeniaArchiwumTests(Runda3Bazowa):
    """#3: archiwizacja ucznia NIE zabiera wypłaty K ani prowizji setterowi za odbyte lekcje."""

    def test_zarchiwizowany_uczen_liczy_sie_do_rozliczen(self):
        uczen = _uczen(umowil=self.setter)
        teraz = timezone.now()
        lekcja = Lekcja.objects.create(uczen=uczen, data=teraz - timedelta(days=2))
        OcenaLekcji.objects.create(lekcja=lekcja, odbyla_sie=True, temat='x', skupienie=5, zadanie_domowe='-', wypelnil=self.tutor)
        rozliczenia_przed, prowizje_przed, _ = _rozliczenia_za_miesiac(teraz.year, teraz.month)
        kwota_przed = next(r['kwota'] for r in rozliczenia_przed if r['nauczyciel'].id == self.nauczyciel.id)
        prow_przed = next(p['prowizja'] for p in prowizje_przed if p['pracownik'].id == self.setter.id)
        uczen.zakonczona = True
        uczen.save(update_fields=['zakonczona'])
        rozliczenia_po, prowizje_po, _ = _rozliczenia_za_miesiac(teraz.year, teraz.month)
        kwota_po = next(r['kwota'] for r in rozliczenia_po if r['nauczyciel'].id == self.nauczyciel.id)
        prow_po = next(p['prowizja'] for p in prowizje_po if p['pracownik'].id == self.setter.id)
        self.assertEqual(kwota_przed, kwota_po)
        self.assertEqual(prow_przed, prow_po)
        self.assertGreater(kwota_po, Decimal('0'))
        self.assertGreater(prow_po, Decimal('0'))


class OcenaLekcjiOdwolanePrzyszleTests(Runda3Bazowa):
    """#4: formularza NIE ma dla lekcji odwołanej ani (dla K) dla przyszłej."""

    def test_odwolana_lekcja_blokuje_formularz(self):
        uczen = _uczen()
        lekcja = Lekcja.objects.create(uczen=uczen, data=timezone.now() - timedelta(hours=2), odwolana=True)
        self.client.force_login(self.tutor)
        r = self.client.get(f'/lekcja/{lekcja.id}/ocena/')
        self.assertEqual(r.status_code, 302)
        r = self.client.post(f'/lekcja/{lekcja.id}/ocena/', {'odbyla_sie': 'tak', 'temat': 'x', 'skupienie': '5', 'zadanie_domowe': '-'})
        self.assertEqual(r.status_code, 302)
        self.assertFalse(OcenaLekcji.objects.filter(lekcja=lekcja).exists())

    def test_przyszla_lekcja_blokuje_formularz_k(self):
        uczen = _uczen()
        lekcja = Lekcja.objects.create(uczen=uczen, data=timezone.now() + timedelta(days=2))
        self.client.force_login(self.tutor)
        r = self.client.post(f'/lekcja/{lekcja.id}/ocena/', {'odbyla_sie': 'tak', 'temat': 'x', 'skupienie': '5', 'zadanie_domowe': '-'})
        self.assertEqual(r.status_code, 302)
        self.assertFalse(OcenaLekcji.objects.filter(lekcja=lekcja).exists())


class EtapOdwolanaLekcjaTests(Runda3Bazowa):
    """#7: odwołana lekcja (także przyszła) → uczeń w „Nie odbyła się”, a nie w „Nowi”."""

    def test_przyszla_odwolana_lekcja_to_nie_odbyla(self):
        uczen = _uczen()
        Lekcja.objects.create(uczen=uczen, data=timezone.now() + timedelta(days=2), odwolana=True)
        self.assertEqual(_etap_ucznia(uczen), 'nie_odbyla')

    def test_odwolana_bez_kolejnej_przyszlej_to_nie_odbyla(self):
        uczen = _uczen()
        Lekcja.objects.create(uczen=uczen, data=timezone.now() - timedelta(days=1), odwolana=True)
        self.assertEqual(_etap_ucznia(uczen), 'nie_odbyla')

    def test_odwolana_z_kolejna_przyszla_to_nowy(self):
        uczen = _uczen()
        Lekcja.objects.create(uczen=uczen, data=timezone.now() - timedelta(days=1), odwolana=True)
        Lekcja.objects.create(uczen=uczen, data=timezone.now() + timedelta(days=2))
        self.assertEqual(_etap_ucznia(uczen), 'nowy')


class PotwierdzilLekcjeTests(Runda3Bazowa):
    """#8: na liście lekcji widać, kto potwierdził (K feedbackiem / setter przyciskiem)."""

    def test_widac_kto_potwierdzil(self):
        uczen = _uczen(umowil=self.setter)
        lekcja = Lekcja.objects.create(uczen=uczen, data=timezone.now() - timedelta(hours=3))
        OcenaLekcji.objects.create(lekcja=lekcja, odbyla_sie=True, temat='x', skupienie=5, zadanie_domowe='-', wypelnil=self.tutor)
        self.client.force_login(self.setter)
        r = self.client.get('/lekcje/')
        self.assertContains(r, 'Potwierdził:')
        self.assertContains(r, 'Anna Kowalska')
        self.assertContains(r, 'korepetytor')


class DwuklikDodawanieUczniaTests(Runda3Bazowa):
    """#5: podwójne kliknięcie „Dodaj ucznia” nie tworzy duplikatu."""

    def test_dwuklik_tworzy_jednego_ucznia(self):
        dzien = timezone.localdate() + timedelta(days=3)
        self._slot(dzien)
        self.client.force_login(self.setter)
        dane = {
            'data_pierwszej_lekcji': dzien.isoformat(),
            'godzina_pierwszej_lekcji': '16:00',
            'przedmiot': 'matematyka', 'poziom': 'podstawowka',
            'imie_ucznia': 'Kasia', 'nazwisko_rodzica': 'Nowak', 'rodzic': 'Ewa Nowak',
            'szkola': 'SP 1',
            'telefon_glowny': '600100200', 'email_glowny': 'ewa@f.pl',
            'telefon_dodatkowy': '', 'email_dodatkowy': '',
            'korepetytor': 'Anna Kowalska', 'notatka_od_rodzica': '',
            'auto_wyslij_meet': 'on',
        }
        self.client.post('/uczniowie/', dane, follow=True)
        r = self.client.post('/uczniowie/', dane, follow=True)
        self.assertEqual(Uczen.objects.filter(imie_ucznia='Kasia').count(), 1)

    def test_guard_dwukliku_gdy_pierwszy_zapis_w_toku(self):
        dzien = timezone.localdate() + timedelta(days=3)
        self._slot(dzien)
        _uczen(imie_ucznia='Kasia', nazwisko_rodzica='Nowak', telefon_glowny='600100200')
        self.client.force_login(self.setter)
        dane = {
            'data_pierwszej_lekcji': dzien.isoformat(),
            'godzina_pierwszej_lekcji': '16:00',
            'przedmiot': 'matematyka', 'poziom': 'podstawowka',
            'imie_ucznia': 'Kasia', 'nazwisko_rodzica': 'Nowak', 'rodzic': 'Ewa Nowak',
            'szkola': '',
            'telefon_glowny': '600100200', 'email_glowny': 'ewa@f.pl',
            'telefon_dodatkowy': '', 'email_dodatkowy': '',
            'korepetytor': 'Anna Kowalska', 'notatka_od_rodzica': '',
        }
        r = self.client.post('/uczniowie/', dane, follow=True)
        self.assertContains(r, 'już dodany przed chwilą')
        self.assertEqual(Uczen.objects.filter(imie_ucznia='Kasia').count(), 1)


class KomunikatyTests(Runda3Bazowa):
    """#6: komunikat o mailu „-” i dokładny powód odrzucenia godziny."""

    def test_komunikat_gdy_mail_to_myslnik(self):
        dzien = timezone.localdate() + timedelta(days=3)
        self._slot(dzien)
        self.client.force_login(self.setter)
        dane = {
            'data_pierwszej_lekcji': dzien.isoformat(),
            'godzina_pierwszej_lekcji': '16:00',
            'przedmiot': 'matematyka', 'poziom': 'podstawowka',
            'imie_ucznia': 'Kasia', 'nazwisko_rodzica': 'Nowak', 'rodzic': 'Ewa Nowak',
            'szkola': '',
            'telefon_glowny': '-', 'email_glowny': '-',
            'telefon_dodatkowy': '', 'email_dodatkowy': '',
            'korepetytor': 'Anna Kowalska', 'notatka_od_rodzica': '',
        }
        r = self.client.post('/uczniowie/', dane, follow=True)
        self.assertContains(r, 'w polu e-mail jest wpisane „-”')

    def test_powod_kolizji_w_komunikacie(self):
        dzien = timezone.localdate() + timedelta(days=3)
        self._slot(dzien, godz=time(16, 0), do=time(18, 0))
        inny = _uczen(imie_ucznia='Ola', telefon_glowny='600111', email_glowny='o@f.pl')
        Lekcja.objects.create(uczen=inny, data=timezone.make_aware(datetime.combine(dzien, time(16, 0))))
        self.client.force_login(self.setter)
        dane = {
            'data_pierwszej_lekcji': dzien.isoformat(),
            'godzina_pierwszej_lekcji': '16:30',
            'przedmiot': 'matematyka', 'poziom': 'podstawowka',
            'imie_ucznia': 'Kasia', 'nazwisko_rodzica': 'Nowak', 'rodzic': 'Ewa Nowak',
            'szkola': '',
            'telefon_glowny': '600100200', 'email_glowny': 'ewa@f.pl',
            'telefon_dodatkowy': '', 'email_dodatkowy': '',
            'korepetytor': 'Anna Kowalska', 'notatka_od_rodzica': '',
        }
        r = self.client.post('/uczniowie/', dane, follow=True)
        self.assertContains(r, 'koliduje z jego inną lekcją')
        self.assertEqual(Uczen.objects.filter(imie_ucznia='Kasia').count(), 0)


class SzkolaWBazieTests(Runda3Bazowa):
    """#12: pole Szkoła jest w formularzu dodawania i zapisuje się do bazy."""

    def test_formularz_ma_szkole_i_zapisuje(self):
        dzien = timezone.localdate() + timedelta(days=3)
        self._slot(dzien)
        self.client.force_login(self.setter)
        r = self.client.get('/uczniowie/')
        self.assertContains(r, 'id_szkola')
        dane = {
            'data_pierwszej_lekcji': dzien.isoformat(),
            'godzina_pierwszej_lekcji': '16:00',
            'przedmiot': 'matematyka', 'poziom': 'podstawowka',
            'imie_ucznia': 'Kasia', 'nazwisko_rodzica': 'Nowak', 'rodzic': 'Ewa Nowak',
            'szkola': 'SP 12 w Warszawie',
            'telefon_glowny': '600100200', 'email_glowny': 'ewa@f.pl',
            'telefon_dodatkowy': '', 'email_dodatkowy': '',
            'korepetytor': 'Anna Kowalska', 'notatka_od_rodzica': '',
        }
        self.client.post('/uczniowie/', dane, follow=True)
        self.assertEqual(Uczen.objects.get(imie_ucznia='Kasia').szkola, 'SP 12 w Warszawie')


class MiesiacTylkoTrzyTests(Runda3Bazowa):
    """#14: wybór miesiąca u settera tylko poprzedni/bieżący/następny — dalej się nie cofnie."""

    def test_stary_miesiac_wraca_do_biezacego(self):
        _uczen(umowil=self.setter)
        self.client.force_login(self.setter)
        dzis = timezone.localdate()
        r = self.client.get('/lekcje/?rok=2020&miesiac=1')
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, f'{MIESIACE[dzis.month - 1]} {dzis.year}')
        self.assertNotContains(r, 'styczeń 2020')

    def test_poprzedni_i_nastepny_dzialaja(self):
        _uczen(umowil=self.setter)
        self.client.force_login(self.setter)
        dzis = timezone.localdate()
        pop = (dzis.year - 1, 12) if dzis.month == 1 else (dzis.year, dzis.month - 1)
        nast = (dzis.year + 1, 1) if dzis.month == 12 else (dzis.year, dzis.month + 1)
        r = self.client.get(f'/lekcje/?rok={pop[0]}&miesiac={pop[1]}')
        self.assertContains(r, f'{MIESIACE[pop[1] - 1]} {pop[0]}')
        r = self.client.get(f'/lekcje/?rok={nast[0]}&miesiac={nast[1]}')
        self.assertContains(r, f'{MIESIACE[nast[1] - 1]} {nast[0]}')