# -*- coding: utf-8 -*-
"""Lista szefa runda 5: stawka-NULL backfill, sync 1. lekcji, komunikaty przywróć,
przerwa vs lekcje, rok=99999, hasło podobne, święta w cyklicznych, mobile CSS,
dymek tel w Mój tydzień, edycja ucznia (diaczki + komunikat), zgłoszenie przesunięcia,
blokada wyścigu setterów."""
import importlib
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from konta.models import (
    Dostepnosc, Lekcja, Nauczyciel, OcenaLekcji, Pracownik, PrzedmiotNauczyciela,
    PrzerwaDnia, Uczen, Zgloszenie,
)


def _uczen(**kw):
    bazowe = dict(
        pierwsza_lekcja=timezone.make_aware(datetime.combine(self.dzien, time(14, 0))),
        przedmiot='matematyka', poziom='podstawowka', szkola='SP 1',
        imie_ucznia='Kasia', nazwisko_rodzica='Nowak', rodzic='Ewa Nowak',
        telefon_glowny='600111222', email_glowny='e@f.pl', telefon_dodatkowy='',
        korepetytor='Anna Kowalska', kto_umowil='szef',
    )
    bazowe.update(kw)
    return Uczen.objects.create(**bazowe)


class BazaR5(TestCase):
    def setUp(self):
        self.szef = Pracownik.objects.create_superuser('admin', 'a@f.pl', 'Sup3rHaslo!')
        self.nauczyciel = Nauczyciel.objects.create(imie='Anna', nazwisko='Kowalska', email='anna@k.pl', aktywny=True, stawka=Decimal('40'))
        self.tutor = Pracownik.objects.create_user('anna', 'anna@f.pl', 'Sup3rHaslo!', nauczyciel=self.nauczyciel)
        PrzedmiotNauczyciela.objects.create(
            nauczyciel=self.nauczyciel, przedmiot='matematyka', poziom='podstawowka', stawka=Decimal('40'),
        )
        self.uczen = _uczen(umowil=self.szef)
        self.lekcja = Lekcja.objects.create(uczen=self.uczen, data=timezone.make_aware(datetime.combine(self.dzien, time(14, 0))))
        for dzien in (self.dzien, self.dzien2):
            Dostepnosc.objects.create(
                nauczyciel=self.nauczyciel, data_od=dzien, data_do=dzien,
                godzina_od=time(14, 0), godzina_do=time(16, 0), cykliczny=True, cykliczny_okres=1,
            )
        self.adres = f'/nauczyciele/{self.nauczyciel.id}/kalendarz/dane/'


class StawkaBackfillTests(BazaR5):
    def test_lekcja_bez_snapshota_dostaje_stawke_i_nie_przelicza_sie_wstecz(self):
        from django.apps import apps
        from konta.views import _rozliczenia_za_miesiac
        self.lekcja.stawka = None
        self.lekcja.save(update_fields=['stawka'])
        OcenaLekcji.objects.create(lekcja=self.lekcja, odbyla_sie=True, temat='Ułamki')
        migracja = importlib.import_module('konta.migrations.0047_backfill_lekcja_stawka')
        migracja.backfill_stawki(apps, None)
        self.lekcja.refresh_from_db()
        self.assertEqual(self.lekcja.stawka, Decimal('40'))
        # po zmianie stawki K raport dalej liczy starą (zamrożoną) stawkę
        PrzedmiotNauczyciela.objects.filter(nauczyciel=self.nauczyciel).update(stawka=Decimal('45'))
        rozliczenia, _, _ = _rozliczenia_za_miesiac(2026, 10)
        wiersz = next(r for r in rozliczenia if r['nauczyciel'].id == self.nauczyciel.id)
        self.assertEqual(wiersz['kwota'], Decimal('40'))


class PierwszaLekcjaSyncTests(BazaR5):
    def test_przesun_przez_szefa_gdy_pl_wskazuje_na_stary_zaginiony_termin(self):
        # pl wskazuje na termin, którego już nie ma wśród aktywnych lekcji → poprawiamy na najwcześniejszą
        dzis = timezone.localdate()
        pon = dzis + timedelta(days=(7 - dzis.weekday()) % 7 or 7)  # przyszły poniedziałek
        wt = pon + timedelta(days=1)
        self.uczen.pierwsza_lekcja = timezone.make_aware(datetime.combine(pon, time(16, 0)))
        self.uczen.save(update_fields=['pierwsza_lekcja'])
        self.lekcja.data = timezone.make_aware(datetime.combine(pon, time(14, 0)))
        self.lekcja.save(update_fields=['data'])
        Dostepnosc.objects.create(nauczyciel=self.nauczyciel, data_od=wt, data_do=wt, godzina_od=time(14, 0), godzina_do=time(16, 0))
        self.client.force_login(self.szef)
        r = self.client.post(self.adres, {
            'dzien': pon.isoformat(), 'akcja': 'przesun_lekcje', 'lekcja_id': self.lekcja.id,
            'nowy_dzien': wt.isoformat(), 'nowa_godzina': '14:00',
        })
        self.assertEqual(r.status_code, 200, r.content[:200])
        self.uczen.refresh_from_db()
        self.assertEqual(timezone.localtime(self.uczen.pierwsza_lekcja), timezone.make_aware(datetime.combine(wt, time(14, 0))))

    def test_umow_ponownie_aktualizuje_pierwsza_lekcje(self):
        self.client.force_login(self.szef)
        r = self.client.post('/lekcje/', {
            'akcja': 'umow_ponownie', 'lekcja_id': self.lekcja.id,
            'data': self.dzien2.isoformat(), 'godzina': '14:00', 'korepetytor': 'Anna Kowalska',
        }, follow=True)
        self.assertEqual(r.status_code, 200)
        self.uczen.refresh_from_db()
        self.assertEqual(timezone.localtime(self.uczen.pierwsza_lekcja), timezone.make_aware(datetime.combine(self.dzien2, time(14, 0))))


class PrzywrocKomunikatyTests(BazaR5):
    def test_przywroc_ucznia_ma_info_o_lekcjach(self):
        self.uczen.zakonczona = True
        self.uczen.save(update_fields=['zakonczona'])
        self.client.force_login(self.szef)
        r = self.client.post(f'/uczniowie/{self.uczen.id}/przywroc/', follow=True)
        self.assertContains(r, 'od nowa')

    def test_przywroc_wspolprace_ma_info_o_lekcjach(self):
        self.nauczyciel.aktywny = False
        self.nauczyciel.save(update_fields=['aktywny'])
        self.client.force_login(self.szef)
        r = self.client.post(f'/nauczyciele/{self.nauczyciel.id}/przywroc-wspolprace/', follow=True)
        self.assertContains(r, 'Wznowiono współpracę')


class PrzerwaVsLekcjeTests(BazaR5):
    def test_przerwa_dluzsza_niz_odstep_miedzy_lekcjami_blokuje(self):
        dzien = self.dzien
        Lekcja.objects.create(uczen=self.uczen, data=timezone.make_aware(datetime(2026, 10, 14, 12, 0)))
        u2 = _uczen(imie_ucznia='Marek', nazwisko_rodzica='Lis', telefon_glowny='600999888', email_glowny='m@f.pl')
        Lekcja.objects.create(uczen=u2, data=timezone.make_aware(datetime(2026, 10, 14, 12, 5)))
        self.client.force_login(self.szef)
        r = self.client.post(self.adres, {'dzien': dzien.isoformat(), 'akcja': 'zapisz_przerwe', 'przerwa': '30'})
        self.assertEqual(r.status_code, 400)
        self.assertIn('odstęp między lekcjami', r.json()['blad'])
        self.assertFalse(PrzerwaDnia.objects.filter(data=dzien).exists())

    def test_przerwa_krotsza_niz_odstep_przechodzi(self):
        dzien = self.dzien
        self.lekcja.delete()  # lekcja z setUpa (14:00) też należy do tego K — przeszkadzałaby w parze
        Lekcja.objects.create(uczen=self.uczen, data=timezone.make_aware(datetime(2026, 10, 14, 12, 0)))
        u2 = _uczen(imie_ucznia='Marek', nazwisko_rodzica='Lis', telefon_glowny='600999888', email_glowny='m@f.pl')
        Lekcja.objects.create(uczen=u2, data=timezone.make_aware(datetime(2026, 10, 14, 13, 30))) # odstęp od końca 12:00 (13:00) do 13:30 = 30 min → przerwa 30 przechodzi
        self.client.force_login(self.szef)
        r = self.client.post(self.adres, {'dzien': dzien.isoformat(), 'akcja': 'zapisz_przerwe', 'przerwa': '30'})
        self.assertEqual(r.status_code, 200, r.content[:200])
        self.assertTrue(PrzerwaDnia.objects.filter(data=dzien, minuty=30).exists())


class KalendarzRokTests(BazaR5):
    def test_rok_99999_nie_daje_500(self):
        self.client.force_login(self.szef)
        r = self.client.get('/kalendarz/?rok=99999&miesiac=12')
        self.assertEqual(r.status_code, 200)


class HasloPodobneTests(BazaR5):
    def test_komunikat_z_polskimi_cudzyslowami(self):
        self.client.force_login(self.szef)
        r = self.client.post('/zmiana-hasla/', {
            'old_password': 'Sup3rHaslo!', 'new_password1': 'admin', 'new_password2': 'admin',
        }, follow=True)
        self.assertContains(r, '„nazwy użytkownika”')


class SwietaTests(BazaR5):
    def test_czy_swieto(self):
        from konta.views import _czy_swieto, _wielkanoc
        self.assertTrue(_czy_swieto(date(2027, 1, 1)))
        self.assertTrue(_czy_swieto(date(2027, 12, 25)))
        self.assertTrue(_czy_swieto(_wielkanoc(2027)))          # Wielkanoc 2027 = 28.03
        self.assertTrue(_czy_swieto(_wielkanoc(2027) + timedelta(days=1)))
        self.assertFalse(_czy_swieto(date(2027, 1, 2)))
        self.assertEqual(_wielkanoc(2027), date(2027, 3, 28))

    def test_cykliczny_zakres_nie_kopiuje_sie_na_1_stycznia(self):
        from konta.views import _rozszerz_cyklicznie
        # piątek 25.12.2026 + 7 dni = 1.01.2027 (święto) → pomijamy; 8.01 już tak
        Dostepnosc.objects.create(
            nauczyciel=self.nauczyciel, data_od=date(2026, 12, 25), data_do=date(2026, 12, 25),
            godzina_od=time(16, 0), godzina_do=time(18, 0), cykliczny=True, cykliczny_okres=1,
        )
        _rozszerz_cyklicznie(self.nauczyciel, date(2026, 12, 25), time(16, 0), time(18, 0), okres=1)
        self.assertFalse(Dostepnosc.objects.filter(nauczyciel=self.nauczyciel, data_od=date(2027, 1, 1)).exists())
        self.assertTrue(Dostepnosc.objects.filter(nauczyciel=self.nauczyciel, data_od=date(2027, 1, 8)).exists())


class MojTydzienTelTests(BazaR5):
    def test_dymek_lekcji_pokazuje_telefon_i_notatke(self):
        dzis = timezone.localdate()
        pon = dzis - timedelta(days=dzis.weekday())
        self.lekcja.data = timezone.make_aware(datetime.combine(pon, time(14, 0)))
        self.lekcja.save(update_fields=['data'])
        self.uczen.notatka_od_rodzica = 'Dziecko ma ADHD'
        self.uczen.save(update_fields=['notatka_od_rodzica'])
        self.client.force_login(self.tutor)
        r = self.client.get('/moj-tydzien/')
        self.assertContains(r, 'tel: 600111222')
        self.assertContains(r, 'Dziecko ma ADHD')


class EdytujUczenKomunikatyTests(BazaR5):
    def setUp(self):
        super().setUp()
        self.dzien_ok = timezone.localdate() + timedelta(days=3)
        self.dzien_zly = timezone.localdate() + timedelta(days=4)
        Dostepnosc.objects.create(
            nauczyciel=self.nauczyciel, data_od=self.dzien_ok, data_do=self.dzien_ok,
            godzina_od=time(14, 0), godzina_do=time(16, 0),
        )

    def _dane(self, **nad):
        d = {
            'uczen_imie_nazwisko': 'Kasia Nowak', 'przedmiot': 'matematyka', 'poziom': 'podstawowka',
            'data_pierwszej_lekcji': self.dzien_ok.isoformat(), 'godzina_pierwszej_lekcji': '14:00',
            'rodzic': 'Ewa Nowak', 'szkola': 'SP 1', 'telefon_glowny': '600111222', 'email_glowny': 'e@f.pl',
            'telefon_dodatkowy': '', 'email_dodatkowy': '', 'korepetytor': 'Anna Kowalska',
            'notatka_od_rodzica': '',
        }
        d.update(nad)
        return d

    def test_duplikat_telefonu_ma_polskie_znaki(self):
        _uczen(imie_ucznia='Inny', nazwisko_rodzica='Uczen', telefon_glowny='600111222', email_glowny='i@f.pl')
        self.client.force_login(self.szef)
        r = self.client.post(f'/uczniowie/{self.uczen.id}/edytuj/', self._dane(), follow=True)
        self.assertContains(r, 'już w bazie')
        self.assertContains(r, 'Sprawdź')

    def test_gdy_termin_nieudany_to_ostrzezenie_nie_sukces(self):
        # nowy termin poza zakresem K (brak Dostepnosc w nowym dniu) → błąd + warning, NIE sam sukces
        self.client.force_login(self.szef)
        r = self.client.post(f'/uczniowie/{self.uczen.id}/edytuj/', self._dane(
            data_pierwszej_lekcji=self.dzien_zly.isoformat(), godzina_pierwszej_lekcji='14:00'), follow=True)
        self.assertContains(r, 'NIE zostały zmienione')
        self.assertNotContains(r, 'zostały zaktualizowane.')


class ZgloszeniePrzesunieciaTekstTests(BazaR5):
    def test_gdy_termin_poza_godzinami_nie_pisze_ze_sa_zajecia(self):
        # dzień bez zakresu K (środa) 17:00 — wolny, ale poza godzinami
        dzis = timezone.localdate()
        pon = dzis + timedelta(days=(7 - dzis.weekday()) % 7 or 7)  # przyszły poniedziałek
        wt = pon + timedelta(days=1)
        self.lekcja.data = timezone.make_aware(datetime.combine(pon, time(14, 0)))
        self.lekcja.save(update_fields=['data'])
        self.client.force_login(self.tutor)
        r = self.client.post(self.adres, {
            'dzien': pon.isoformat(), 'akcja': 'przesun_lekcje', 'lekcja_id': self.lekcja.id,
            'nowy_dzien': (pon + timedelta(days=2)).isoformat(), 'nowa_godzina': '17:00',
        })
        self.assertEqual(r.status_code, 403)
        blad = r.json()['blad']
        self.assertIn('poza godzinami pracy', blad)
        self.assertNotIn('są zajęcia', blad)
        self.assertEqual(Zgloszenie.objects.filter(autor=self.tutor, zrealizowane=False).count(), 1)


class WyscigSetterowTests(BazaR5):
    def test_drugi_setter_dostepny_slot_dostaje_blad_i_nie_tworzy_ucznia(self):
        from unittest import mock
        from konta import views
        dzien = timezone.localdate() + timedelta(days=3)
        Dostepnosc.objects.create(
            nauczyciel=self.nauczyciel, data_od=dzien, data_do=dzien,
            godzina_od=time(14, 0), godzina_do=time(16, 0),
        )
        self.client.force_login(self.szef)
        dane = {
            'uczen_imie_nazwisko': 'W9 WyscigB', 'przedmiot': 'matematyka', 'poziom': 'podstawowka',
            'data_pierwszej_lekcji': dzien.isoformat(), 'godzina_pierwszej_lekcji': '14:00',
            'rodzic': 'Rodzic B', 'szkola': 'SP 1', 'telefon_glowny': '600222333', 'email_glowny': 'b@f.pl',
            'telefon_dodatkowy': '', 'email_dodatkowy': '', 'korepetytor': 'Anna Kowalska',
            'notatka_od_rodzica': '',
        }
        # symulacja wyścigu: pierwsze sprawdzenia = wolny, sprawdzenie w transakcji = zajęty
        licznik = {'n': 0}
        def fake(*a, **k):
            licznik['n'] += 1
            return licznik['n'] <= 2
        with mock.patch.object(views, 'nauczyciel_wolny_o', fake):
            r = self.client.post('/uczniowie/', dane, follow=True)
        self.assertContains(r, 'zajęty przez inną osobę')
        self.assertFalse(Uczen.objects.filter(nazwisko_rodzica='WyscigB').exists())