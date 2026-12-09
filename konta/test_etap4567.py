
"""Etapy 4-6 listy szefa (03.12.2026):
4  archiwizacja: rozliczenia liczą też uczniów zarchiwizowanych; zwolnij_blokady
   nie odwołuje lekcji z wypełnionym feedbackiem;
5a rytm zakresu: lekcja kończy się najpóźniej o 'do' zakresu;
5b godziny dziś: POST z godziną z przeszłości jest odrzucany; godzina spoza
   siatki 6:00-20:55 (np. 21:55) przechodzi walidację pola choice;
6a widget daty formatuje Y-m-d (input type=date);
6b strzałki miesięcy na krańcach okna 3 miesięcy są wyłączone."""
from datetime import date, datetime, time, timedelta

from django.test import TestCase
from django.utils import timezone

from konta.forms import FormularzUcznia
from konta.models import (Dostepnosc, Lekcja, Nauczyciel, OcenaLekcji, Pracownik,
                          PrzedmiotNauczyciela, Uczen)
from konta.views import _rozliczenia_za_miesiac, _rytm_zakresu, zwolnij_blokady_ucznia


class BazaEtapy(TestCase):
    def setUp(self):
        self.nauczyciel = Nauczyciel.objects.create(
            imie='Jan', nazwisko='Kowalski', email='jan@k.pl', stawka=40)
        PrzedmiotNauczyciela.objects.create(
            nauczyciel=self.nauczyciel,
            przedmiot='matematyka', poziom='srednia rozszerzenie', stawka=40)
        self.szef = Pracownik.objects.create_superuser('szef', 'szef@f.pl', 'Sup3rHaslo!')
        self.client.force_login(self.szef)
        self.dzis = timezone.localdate()
        self.rok, self.miesiac = self.dzis.year, self.dzis.month
        dzien_lekcji = date(self.rok, self.miesiac, min(self.dzis.day, 2))
        self.poczatek = timezone.make_aware(datetime.combine(dzien_lekcji, time(10, 0)))

    def _uczen(self, zakonczona=False):
        return Uczen.objects.create(
            imie_ucznia='N5', nazwisko_rodzica='Nadp',
            rodzic='Ewa Nadp', szkola='',
            telefon_glowny='600000001', email_glowny='n5@f.pl',
            telefon_dodatkowy='', email_dodatkowy='',
            przedmiot='matematyka', poziom='srednia rozszerzenie',
            korepetytor='Jan Kowalski', kto_umowil='szef', umowil=self.szef,
            pierwsza_lekcja=self.poczatek, zakonczona=zakonczona)

    def _lekcja_z_feedbackiem(self, uczen, data):
        l = Lekcja.objects.create(uczen=uczen, data=data)
        OcenaLekcji.objects.create(
            lekcja=l, odbyla_sie=True, temat='Temat', wypelnil=self.szef)
        return l

    def _dane_ucznia(self, data_txt, godzina):
        return {
            'data_pierwszej_lekcji': data_txt,
            'godzina_pierwszej_lekcji': godzina,
            'przedmiot': 'matematyka',
            'poziom': 'srednia rozszerzenie',
            'imie_ucznia': 'Nowy',
            'nazwisko_rodzica': 'Nowak',
            'rodzic': 'Ewa Nowak',
            'szkola': '',
            'telefon_glowny': '600999888',
            'email_glowny': 'nowak@f.pl',
            'telefon_dodatkowy': '',
            'email_dodatkowy': '',
            'korepetytor': 'Jan Kowalski',
            'notatka_od_rodzica': '',
        }

    def test_etap4_rozliczenia_licza_zarchiwizowanego(self):
        u = self._uczen(zakonczona=True)
        self._lekcja_z_feedbackiem(u, self.poczatek)
        self._lekcja_z_feedbackiem(u, self.poczatek + timedelta(days=1))
        rozliczenia, prowizje, _ = _rozliczenia_za_miesiac(self.rok, self.miesiac)
        jan = next(r for r in rozliczenia if r['nauczyciel'].id == self.nauczyciel.id)
        self.assertEqual(jan['liczba_odbytych'], 2)
        self.assertEqual(jan['kwota'], 80)
        self.assertEqual(prowizje[0]['nowi_lekcja'], 1)

    def test_etap4_widok_platnosci_rozliczenia_obejmuja_archiwum(self):
        u = self._uczen(zakonczona=True)
        self._lekcja_z_feedbackiem(u, self.poczatek)
        r = self.client.get('/platnosci/')
        jan = next(x for x in r.context['rozliczenia']
                   if x['nauczyciel'].id == self.nauczyciel.id)
        self.assertEqual(jan['liczba_odbytych'], 1)

    def test_etap4_zwolnij_blokady_nie_tyka_lekcji_z_feedbackiem(self):
        u = self._uczen()
        przyszla_bez = Lekcja.objects.create(
            uczen=u, data=timezone.now() + timedelta(days=1))
        przyszla_z = self._lekcja_z_feedbackiem(u, timezone.now() + timedelta(days=2))
        odwolane = zwolnij_blokady_ucznia(u)
        self.assertEqual(odwolane, 1)
        przyszla_bez.refresh_from_db()
        przyszla_z.refresh_from_db()
        self.assertTrue(przyszla_bez.odwolana)
        self.assertFalse(przyszla_z.odwolana)

    def test_etap5a_rytm_nie_wychodzi_poza_zakres(self):
        krok = timedelta(minutes=65)
        s = datetime(2000, 1, 1, 10, 0)
        e = datetime(2000, 1, 1, 14, 0)
        sloty = _rytm_zakresu(s, e, krok)
        godziny = [x.strftime('%H:%M') for x in sloty]
        self.assertIn('12:10', godziny)
        self.assertNotIn('13:15', godziny)
        self.assertNotIn('14:20', godziny)
        for x in sloty:
            self.assertLessEqual(x + timedelta(minutes=60), e)

    def test_etap5a_zakres_z_polgodziny_i_po_2200_odrzucony_r18(self):
        # r18: zakres "od-do" tylko pelne godziny 6:00-22:00 — 19:45-23:30 odrzucone
        dzien = self.dzis + timedelta(days=1)
        r = self.client.post(
            f'/nauczyciele/{self.nauczyciel.id}/kalendarz/dane/',
            {'akcja': 'zaznacz_zakres', 'dzien': dzien.isoformat(),
             'od': '19:45', 'do': '23:30'},
        )
        self.assertEqual(r.status_code, 400)
        self.assertFalse(Dostepnosc.objects.filter(nauczyciel=self.nauczyciel, data_od=dzien).exists())

    def test_etap5b_godzina_spoza_siatki_6_20_jest_w_choices(self):
        form = FormularzUcznia(
            self._dane_ucznia(self.dzis.isoformat(), '21:55'),
            przedmiot='matematyka', poziom='srednia rozszerzenie')
        wybor = form.fields['godzina_pierwszej_lekcji'].choices
        self.assertIn(('21:55', '21:55'), wybor)

    def test_etap5b_lekcja_w_przeszlosci_odrzucona(self):
        Dostepnosc.objects.create(
            nauczyciel=self.nauczyciel, data_od=self.dzis, data_do=self.dzis,
            godzina_od=time(6, 0), godzina_do=time(23, 0))
        teraz = timezone.localtime().replace(tzinfo=None)
        t = (teraz - timedelta(minutes=30)).replace(second=0, microsecond=0)
        t = t.replace(minute=(t.minute // 5) * 5)
        if t.date() != self.dzis or t.time() < time(6, 30):
            self.skipTest('o tej godzinie nie da się przetestować przeszłości')
        r = self.client.post('/uczniowie/', self._dane_ucznia(
            self.dzis.isoformat(), t.strftime('%H:%M')))
        self.assertContains(r, 'Nie można umówić lekcji w przeszłości')
        self.assertFalse(Uczen.objects.filter(nazwisko_rodzica='Nowak').exists())

    def test_etap6a_widget_daty_formatuje_ymd(self):
        u = self._uczen()
        form = FormularzUcznia(
            instance=u, przedmiot='matematyka', poziom='srednia rozszerzenie')
        w = form.fields['data_pierwszej_lekcji'].widget
        self.assertEqual(w.format, '%Y-%m-%d')
        self.assertEqual(w.format_value(date(2026, 12, 4)), '2026-12-04')

    def test_etap6b_strzalki_na_krancach_okna_wylaczone(self):
        r = self.client.get('/lekcje/')
        self.assertTrue(r.context['strzalka_poprz_aktywna'])
        self.assertTrue(r.context['strzalka_nast_aktywna'])
        if self.dzis.month == 12:
            nast = (self.dzis.year + 1, 1)
        else:
            nast = (self.dzis.year, self.dzis.month + 1)
        r = self.client.get(f'/lekcje/?rok={nast[0]}&miesiac={nast[1]}')
        self.assertTrue(r.context['strzalka_poprz_aktywna'])
        self.assertFalse(r.context['strzalka_nast_aktywna'])
        self.assertContains(r, 'strzalka-off')
