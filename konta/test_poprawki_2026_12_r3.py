# -*- coding: utf-8 -*-
"""Runda 3 poprawek szefa (punkty 1-14) \u2014 testy regresyjne.

Pokrycie: edycja ucznia (czas lokalny, przesuwanie terminu z walidacj\u0105),
rozliczenia z archiwum i nieaktywnymi korepetytorami, blokada formularza
po odwo\u0142anej lekcji, etap ucznia przy odwo\u0142anej lekcji, \u201ePotwierdzi\u0142\u201d na
li\u015bcie lekcji, guard podw\u00f3jnego klikni\u0119cia, komunikaty (e-mail \u201e-\u201d, przerwa),
pole szko\u0142a, clamp miesi\u0105ca do trzech miesi\u0119cy."""
from datetime import date, datetime, time, timedelta

from django.test import TestCase
from django.utils import timezone

from konta.models import (
    Dostepnosc, Lekcja, Nauczyciel, OcenaLekcji, Pracownik, PrzedmiotNauczyciela, Uczen,
)
from konta.views import _etap_ucznia, _rozliczenia_za_miesiac


class _BazaR3(TestCase):
    """Wsp\u00f3lna baza: szef, setter, korepetytor Jan (przerwa 10 min, zakres 16:00-20:00)
    i ucze\u0144 Kasia z 1. lekcj\u0105 jutro o 16:00."""

    def setUp(self):
        from django.core.cache import cache
        cache.clear()  # guard dwukliku trzyma klucz w cache \u2014 izolujemy testy
        self.szef = Pracownik.objects.create_superuser('admin', 'a@f.pl', 'Sup3rHaslo!')
        self.setter = Pracownik.objects.create_user('setter', 's@f.pl', 'Sup3rHaslo!')
        self.nauczyciel = Nauczyciel.objects.create(
            imie='Jan', nazwisko='Kowalski', email='jan@n.pl', przerwa=10,
        )
        self.konto_jan = Pracownik.objects.create_user(
            'jan', 'jan2@n.pl', 'Sup3rHaslo!', first_name='Jan', last_name='Kowalski',
            nauczyciel=self.nauczyciel,
        )
        PrzedmiotNauczyciela.objects.create(
            nauczyciel=self.nauczyciel, przedmiot='matematyka', poziom='srednia podstawa', stawka=100,
        )
        self.dzien = date.today() + timedelta(days=1)
        for i in range(8):
            dd = self.dzien + timedelta(days=i)
            Dostepnosc.objects.create(
                nauczyciel=self.nauczyciel, data_od=dd, data_do=dd,
                godzina_od=time(16, 0), godzina_do=time(20, 0),
            )
        self.uczen = Uczen.objects.create(
            pierwsza_lekcja=timezone.make_aware(datetime.combine(self.dzien, time(16, 0))),
            przedmiot='matematyka', poziom='srednia podstawa', szkola='SP 1',
            imie_ucznia='Kasia', nazwisko_rodzica='Nowak', rodzic='Ewa Nowak',
            telefon_glowny='600100200', email_glowny='ewa@f.pl',
            korepetytor='Jan Kowalski', kto_umowil='setter', umowil=self.setter,
        )
        self.lekcja = Lekcja.objects.create(uczen=self.uczen, data=self.uczen.pierwsza_lekcja)

    def _dane_ucznia(self, **nadpisz):
        dane = {
            'data_pierwszej_lekcji': self.dzien.isoformat(),
            'godzina_pierwszej_lekcji': '18:20',
            'przedmiot': 'matematyka',
            'poziom': 'srednia podstawa',
            'imie_ucznia': 'Nowy',
            'nazwisko_rodzica': 'Uczen',
            'rodzic': 'Rodzic Uczen',
            'telefon_glowny': '600999888',
            'email_glowny': 'nowy@f.pl',
            'telefon_dodatkowy': '',
            'email_dodatkowy': '',
            'korepetytor': 'Jan Kowalski',
            'notatka_od_rodzica': '',
        }
        dane.update(nadpisz)
        return dane

    def _dane_edycji(self, **nadpisz):
        dane = {
            'data_pierwszej_lekcji': self.dzien.isoformat(),
            'godzina_pierwszej_lekcji': '16:00',
            'przedmiot': 'matematyka',
            'poziom': 'srednia podstawa',
            'imie_ucznia': 'Kasia',
            'nazwisko_rodzica': 'Nowak',
            'rodzic': 'Ewa Nowak',
            'szkola': 'SP 1',
            'telefon_glowny': '600100200',
            'email_glowny': 'ewa@f.pl',
            'telefon_dodatkowy': '',
            'email_dodatkowy': '',
            'korepetytor': 'Jan Kowalski',
            'notatka_od_rodzica': '',
        }
        dane.update(nadpisz)
        return dane


class EdycjaUczniaTerminTests(_BazaR3):
    """Punkt 1 i 2: edycja ucznia \u2014 czas lokalny w GET i przesuwanie terminu w POST."""

    def test_get_pokazuje_godzine_lokalna(self):
        # pierwsza_lekcja zapisana jako aware 16:00 czasu lokalnego (Warszawa);
        # GET musi pokaza\u0107 16:00 (a nie godzin\u0119 UTC = 15:00)
        self.client.force_login(self.szef)
        r = self.client.get(f'/uczniowie/{self.uczen.id}/edytuj/')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.context['form'].initial['godzina_pierwszej_lekcji'], '16:00')
        self.assertEqual(r.context['form'].initial['data_pierwszej_lekcji'], self.dzien)

    def test_post_przesuwa_lekcje_i_blokade_godziny(self):
        self.client.force_login(self.szef)
        nowy_dzien = self.dzien + timedelta(days=2)
        r = self.client.post(
            f'/uczniowie/{self.uczen.id}/edytuj/',
            self._dane_edycji(data_pierwszej_lekcji=nowy_dzien.isoformat(), godzina_pierwszej_lekcji='17:10'),
            follow=True,
        )
        self.assertEqual(r.status_code, 200)
        self.uczen.refresh_from_db()
        self.assertEqual(
            timezone.localtime(self.uczen.pierwsza_lekcja),
            timezone.make_aware(datetime.combine(nowy_dzien, time(17, 10))),
        )
        # ta sama lekcja przesuni\u0119ta (nie nowa), stara blokada usuni\u0119ta, nowa dodana
        self.lekcja.refresh_from_db()
        self.assertEqual(timezone.localtime(self.lekcja.data).date(), nowy_dzien)
        self.assertEqual(timezone.localtime(self.lekcja.data).strftime('%H:%M'), '17:10')
        self.assertEqual(Lekcja.objects.filter(uczen=self.uczen, przedmiot_karta__isnull=True).count(), 1)
        self.assertFalse(Dostepnosc.objects.filter(
            nauczyciel=self.nauczyciel, data_od=self.dzien, godzina_od=time(16, 0),
        ).exists())
        self.assertTrue(Dostepnosc.objects.filter(
            nauczyciel=self.nauczyciel, data_od=nowy_dzien, godzina_od=time(17, 10),
        ).exists())

    def test_post_odrzuca_kolizje_i_zostawia_stary_termin(self):
        # inny ucze\u0144 ma ju\u017c lekcj\u0119 u Jana w nowym terminie \u2014 przesuni\u0119cie musi by\u0107 odrzucone
        obcy = Uczen.objects.create(
            pierwsza_lekcja=timezone.make_aware(datetime.combine(self.dzien, time(18, 0))),
            przedmiot='fizyka', poziom='srednia podstawa',
            imie_ucznia='Ola', nazwisko_rodzica='Wis', rodzic='Ala Wis',
            telefon_glowny='600200300', email_glowny='ola@f.pl',
            korepetytor='Jan Kowalski', kto_umowil='setter', umowil=self.setter,
        )
        nowy_dzien = self.dzien + timedelta(days=2)
        Lekcja.objects.create(
            uczen=obcy, data=timezone.make_aware(datetime.combine(nowy_dzien, time(17, 10))),
        )
        self.client.force_login(self.szef)
        r = self.client.post(
            f'/uczniowie/{self.uczen.id}/edytuj/',
            self._dane_edycji(data_pierwszej_lekcji=nowy_dzien.isoformat(), godzina_pierwszej_lekcji='17:10'),
            follow=True,
        )
        self.assertContains(r, 'Nie mo\u017cna przesun\u0105\u0107 lekcji')
        self.assertContains(r, 'koliduje')
        self.uczen.refresh_from_db()
        self.assertEqual(timezone.localtime(self.uczen.pierwsza_lekcja).date(), self.dzien)
        self.lekcja.refresh_from_db()
        self.assertEqual(timezone.localtime(self.lekcja.data).date(), self.dzien)


class RozliczeniaArchiwumTests(TestCase):
    """Punkt 3: rozliczenia obejmuj\u0105 uczni\u00f3w z archiwum i nieaktywnych korepetytor\u00f3w."""

    def setUp(self):
        self.anna = Nauczyciel.objects.create(
            imie='Anna', nazwisko='Kowalska', email='anna@k.pl', aktywny=False,
        )
        PrzedmiotNauczyciela.objects.create(
            nauczyciel=self.anna, przedmiot='matematyka', poziom='srednia podstawa', stawka=90,
        )

    def _uczen_z_odbyta(self, zakonczona):
        u = Uczen.objects.create(
            pierwsza_lekcja=timezone.now() - timedelta(days=5),
            przedmiot='matematyka', poziom='srednia podstawa',
            imie_ucznia='Kasia', nazwisko_rodzica='Nowak', rodzic='Ewa Nowak',
            telefon_glowny='600100200', email_glowny='ewa@f.pl',
            korepetytor='Anna Kowalska', zakonczona=zakonczona,
        )
        lekcja = Lekcja.objects.create(uczen=u, data=timezone.now() - timedelta(days=2))
        OcenaLekcji.objects.create(
            lekcja=lekcja, odbyla_sie=True, temat='U\u0142amki', skupienie=5, zadanie_domowe='-',
        )
        return u

    def test_rozliczenia_obejmuja_archiwum_i_nieaktywnego_nauczyciela(self):
        self._uczen_z_odbyta(zakonczona=True)
        teraz = timezone.now()
        # bez 3. argumentu funkcja sama bierze WSZYSTKICH uczni\u00f3w (tak\u017ce zarchiwizowanych)
        rozliczenia, _, _ = _rozliczenia_za_miesiac(teraz.year, teraz.month)
        wiersz = next((r for r in rozliczenia if r['nauczyciel'].id == self.anna.id), None)
        self.assertIsNotNone(wiersz, 'nieaktywny korepetytor z uczniem z archiwum znikn\u0105\u0142 z rozlicze\u0144')
        self.assertEqual(wiersz['liczba_odbytych'], 1)
        self.assertEqual(wiersz['kwota'], 90)

    def test_rozliczenia_dla_aktywnego_ucznia_dzialaja_jak_przedtem(self):
        self._uczen_z_odbyta(zakonczona=False)
        teraz = timezone.now()
        rozliczenia, _, _ = _rozliczenia_za_miesiac(teraz.year, teraz.month)
        wiersz = next((r for r in rozliczenia if r['nauczyciel'].id == self.anna.id), None)
        self.assertIsNotNone(wiersz)
        self.assertEqual(wiersz['liczba_uczniow'], 1)


class OcenaLekcjiOdwolanePrzyszleTests(_BazaR3):
    """Punkt 4: formularza po odwo\u0142anej lekcji nie mo\u017cna wype\u0142ni\u0107 (dla nikogo),
    przysz\u0142\u0105 lekcj\u0119 mo\u017ce wype\u0142ni\u0107 tylko szef."""

    def _dane_tak(self):
        return {
            'odbyla_sie': 'tak', 'temat': 'Temat', 'skupienie': '5',
            'dobrze_poszlo': '-', 'nie_poszlo': '-', 'zadanie_domowe': '-',
        }

    def test_odwolana_lekcja_blokuje_formularz_takze_dla_szefa(self):
        self.lekcja.data = timezone.now() - timedelta(hours=2)
        self.lekcja.odwolana = True
        self.lekcja.save(update_fields=['data', 'odwolana'])
        self.client.force_login(self.szef)
        r = self.client.get(f'/lekcja/{self.lekcja.id}/ocena/')
        self.assertEqual(r.status_code, 302)
        r = self.client.post(f'/lekcja/{self.lekcja.id}/ocena/', self._dane_tak(), follow=True)
        self.assertContains(r, 'odwo\u0142ana')
        self.assertFalse(OcenaLekcji.objects.filter(lekcja=self.lekcja).exists())

    def test_przyszla_lekcja_blokuje_korepetytora(self):
        self.client.force_login(self.konto_jan)
        r = self.client.get(f'/lekcja/{self.lekcja.id}/ocena/')
        self.assertEqual(r.status_code, 302)
        self.assertEqual(r.url, '/moj-tydzien/')
        r = self.client.post(f'/lekcja/{self.lekcja.id}/ocena/', self._dane_tak(), follow=True)
        self.assertFalse(OcenaLekcji.objects.filter(lekcja=self.lekcja).exists())

    def test_szef_moze_wypelnic_formularz_przyszlej_lekcji(self):
        self.client.force_login(self.szef)
        r = self.client.post(f'/lekcja/{self.lekcja.id}/ocena/', self._dane_tak(), follow=True)
        self.assertEqual(r.status_code, 200)
        ocena = OcenaLekcji.objects.get(lekcja=self.lekcja)
        self.assertTrue(ocena.odbyla_sie)
        self.assertEqual(ocena.wypelnil, self.szef)


class EtapOdwolanaLekcjaTests(_BazaR3):
    """Punkt 7: etap ucznia liczony z najnowszej lekcji (dowolna data) + odznaka w widoku."""

    def test_odwolana_bez_przyszlej_aktywnej_to_nie_odbyla(self):
        self.lekcja.data = timezone.now() - timedelta(hours=2)
        self.lekcja.odwolana = True
        self.lekcja.save(update_fields=['data', 'odwolana'])
        self.assertEqual(_etap_ucznia(self.uczen), 'nie_odbyla')
        # w widoku sekcji \u201eNie odby\u0142a si\u0119\u201d pokazuje si\u0119 odznaka \u201elekcja odwo\u0142ana\u201d
        self.client.force_login(self.setter)
        r = self.client.get('/lekcje/')
        self.assertContains(r, 'lekcja odwo\u0142ana')

    def test_odwolana_z_przyszla_aktywna_wraca_do_nowych(self):
        self.lekcja.data = timezone.now() - timedelta(hours=2)
        self.lekcja.odwolana = True
        self.lekcja.save(update_fields=['data', 'odwolana'])
        Lekcja.objects.create(uczen=self.uczen, data=timezone.now() + timedelta(days=3))
        self.assertEqual(_etap_ucznia(self.uczen), 'nowy')

    def test_przyszla_nieodwolana_lekcja_to_etap_nowy(self):
        self.assertEqual(_etap_ucznia(self.uczen), 'nowy')


class PotwierdzilLekcjeTests(_BazaR3):
    """Punkt 8: na li\u015bcie lekcji wida\u0107, kto potwierdzi\u0142 (\u201ePotwierdzi\u0142: \u2026\u201d)."""

    def test_lekcje_pokazuja_kto_potwierdzil(self):
        self.lekcja.data = timezone.now() - timedelta(hours=2)
        self.lekcja.save(update_fields=['data'])
        OcenaLekcji.objects.create(
            lekcja=self.lekcja, odbyla_sie=True, temat='U\u0142amki', skupienie=5,
            zadanie_domowe='-', wypelnil=self.konto_jan,
        )
        self.client.force_login(self.setter)
        r = self.client.get('/lekcje/')
        self.assertContains(r, 'Potwierdzi\u0142:')
        self.assertContains(r, 'Jan Kowalski')
        self.assertContains(r, 'korepetytor')


class DwuklikDodawanieUczniaTests(_BazaR3):
    """Punkt 5: podw\u00f3jne klikni\u0119cie \u201eDodaj ucznia\u201d nie tworzy duplikatu."""

    def test_dwuklik_nie_tworzy_duplikatu(self):
        self.client.force_login(self.setter)
        dane = self._dane_ucznia()
        r1 = self.client.post('/uczniowie/', dane, follow=True)
        self.assertContains(r1, 'zosta\u0142 dodany')
        r2 = self.client.post('/uczniowie/', dane, follow=True)
        self.assertContains(r2, 'podw\u00f3jne klikni\u0119cie')
        self.assertEqual(Uczen.objects.filter(imie_ucznia='Nowy', nazwisko_rodzica='Uczen').count(), 1)


class KomunikatyTests(_BazaR3):
    """Punkt 6: osobny komunikat dla e-maila \u201e-\u201d i wskazanie przerwy jako przyczyny."""

    def test_mail_minus_daje_osobny_komunikat(self):
        self.client.force_login(self.setter)
        r = self.client.post('/uczniowie/', self._dane_ucznia(email_glowny='-'), follow=True)
        self.assertContains(r, 'W polu e-mail jest wpisane \u201e-\u201d')

    def test_odmowa_wskazuje_przerwe_jako_przyczyne(self):
        # godzina 17:00 wypada w przerwie 17:00-17:10 (po slocie 16:00, przerwa 10 min)
        self.client.force_login(self.setter)
        dzien = self.dzien + timedelta(days=3)  # dzie\u0144 bez \u017cadnych lekcji u Jana
        r = self.client.post(
            '/uczniowie/',
            self._dane_ucznia(data_pierwszej_lekcji=dzien.isoformat(), godzina_pierwszej_lekcji='17:00'),
            follow=True,
        )
        self.assertContains(r, 'przerwie')
        self.assertFalse(Uczen.objects.filter(imie_ucznia='Nowy').exists())


class SzkolaWBazieTests(_BazaR3):
    """Punkt 12: pole \u201eszko\u0142a\u201d jest w formularzach i zapisuje si\u0119 do bazy."""

    def test_szkola_zapisuje_sie_i_pokazuje_w_formularzach(self):
        self.client.force_login(self.setter)
        r = self.client.post('/uczniowie/', self._dane_ucznia(szkola='SP 12 w Warszawie'), follow=True)
        self.assertContains(r, 'zosta\u0142 dodany')
        uczen = Uczen.objects.get(imie_ucznia='Nowy', nazwisko_rodzica='Uczen')
        self.assertEqual(uczen.szkola, 'SP 12 w Warszawie')
        r = self.client.get('/uczniowie/')
        self.assertContains(r, 'Szko\u0142a')
        self.client.force_login(self.szef)
        r = self.client.get(f'/uczniowie/{self.uczen.id}/edytuj/')
        self.assertContains(r, 'Szko\u0142a')


class MiesiacTylkoTrzyTests(_BazaR3):
    """Punkt 14: wyb\u00f3r miesi\u0105ca w /lekcje/ ograniczony do poprzedniego / bie\u017c\u0105cego / nast\u0119pnego."""

    def test_miesiac_sprzed_75_dni_wraca_do_biezacego(self):
        self.client.force_login(self.setter)
        dzis = timezone.localdate()
        stary = dzis - timedelta(days=75)
        r = self.client.get(f'/lekcje/?rok={stary.year}&miesiac={stary.month}')     
        self.assertEqual(r.status_code, 200)
        self.assertEqual((r.context['rok'], r.context['miesiac']), (dzis.year, dzis.month))
        # Kasia (termin w bie\u017c\u0105cym miesi\u0105cu) nadal widoczna, stary miesi\u0105c nie \u201eprzywraca\u201d nikogo
        self.assertContains(r, 'Kasia')

    def test_dozwolone_sa_tylko_trzy_miesiace(self):
        self.client.force_login(self.setter)
        dzis = timezone.localdate()
        if dzis.month == 1:
            poprz = (dzis.year - 1, 12)
        else:
            poprz = (dzis.year, dzis.month - 1)
        if dzis.month == 12:
            nast = (dzis.year + 1, 1)
        else:
            nast = (dzis.year, dzis.month + 1)
        for rok, miesiac in (poprz, (dzis.year, dzis.month), nast):
            r = self.client.get(f'/lekcje/?rok={rok}&miesiac={miesiac}')
            self.assertEqual(r.status_code, 200)
            self.assertEqual((r.context['rok'], r.context['miesiac']), (rok, miesiac))