# -*- coding: utf-8 -*-
"""Poprawki 12.2026 (raport szefa): testy regresyjne dla krytycznych i ważnych błędów.

1. Formularz po lekcji „Nie” zapisuje się bez tematu/skupienia/zadania.
2. Edycja ucznia nie wymaga daty/godziny 1. lekcji; e-mail „-” przechodzi.
3. Wypłata korepetytora liczy odbyte lekcje z feedbackiem niezależnie od „Zapłacone”.
4. Prowizja settera tylko za 1. lekcję Z feedbackiem korepetytora (nie sam przycisk).
6. Odwołana lekcja ląduje u settera w „Nie odbyła się”.
7. Zawieszenie współpracy odwołuje przyszłe lekcje (zwalnia grafik).
8. Podwójne kliknięcie ✖️ = jedno zgłoszenie.
14. Dziś nie da się umówić lekcji na godzinę, która już minęła.
16. /kalendarz/ tylko dla szefa/koordynatora.
18. „Usuń ucznia” z lekcjami = archiwum; „cofnij wpłatę” działa.
"""
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from konta.models import (
    Dostepnosc, HistoriaZmian, Lekcja, Nauczyciel, OcenaLekcji, Pracownik,
    PrzedmiotNauczyciela, Uczen, Wplata, Zgloszenie,
)
from konta.views import _etap_ucznia, _rozliczenia_za_miesiac, wolne_godziny_nauczyciela


def _uczen(**kw):
    bazowe = dict(
        pierwsza_lekcja=timezone.now() + timedelta(days=2),
        przedmiot='matematyka', poziom='podstawowka', szkola='SP 1',
        imie_ucznia='Kasia', nazwisko_rodzica='Nowak', rodzic='Ewa Nowak',
        telefon_glowny='600100200', email_glowny='ewa@f.pl',
        telefon_dodatkowy='', email_dodatkowy='',
        korepetytor='Jan Kowalski', kto_umowil='setter',
    )
    bazowe.update(kw)
    return Uczen.objects.create(**bazowe)


def _nauczyciel_z_kontem():
    n = Nauczyciel.objects.create(
        imie='Jan', nazwisko='Kowalski', email='j@f.pl', stawka=Decimal('40'), aktywny=True,
    )
    PrzedmiotNauczyciela.objects.create(
        nauczyciel=n, przedmiot='matematyka', poziom='podstawowka', stawka=Decimal('40'),
    )
    user = Pracownik.objects.create_user('jk', 'jk@f.pl', 'Sup3rHaslo!', nauczyciel=n)
    return n, user


class FormularzNieOdbylaTests(TestCase):
    """Błąd #1: „Nie odbyła się” musi się zapisać mimo pustych pól „tak”."""

    def setUp(self):
        self.n, self.konto = _nauczyciel_z_kontem()
        self.admin = Pracownik.objects.create_superuser('admin', 'a@f.pl', 'Sup3rHaslo!')
        self.uczen = _uczen()
        self.lekcja = Lekcja.objects.create(uczen=self.uczen, data=timezone.now() - timedelta(hours=2))

    def test_nie_z_powodem_zapisuje_sie(self):
        self.client.force_login(self.konto)
        r = self.client.post(f'/lekcja/{self.lekcja.id}/ocena/', {
            'odbyla_sie': 'nie',
            'powod_nieodbycia': 'odwolal_rodzic',
            # pola „tak” celowo PUSTE — serwer i tak je zeruje
            'temat': '', 'skupienie': '', 'zadanie_domowe': '',
        }, follow=True)
        self.assertEqual(r.status_code, 200)
        ocena = OcenaLekcji.objects.get(lekcja=self.lekcja)
        self.assertFalse(ocena.odbyla_sie)
        self.assertEqual(ocena.powod_nieodbycia, 'odwolal_rodzic')
        self.assertEqual(ocena.temat, '')

    def test_nie_bez_powodu_odrzucone(self):
        self.client.force_login(self.konto)
        self.client.post(f'/lekcja/{self.lekcja.id}/ocena/', {
            'odbyla_sie': 'nie', 'powod_nieodbycia': '',
        }, follow=True)
        self.assertFalse(OcenaLekcji.objects.filter(lekcja=self.lekcja).exists())

    def test_blad_w_formularzu_zostawia_wpisane_wartosci(self):
        """Błąd #9: po błędzie (skupienie 3 bez wyjaśnienia) temat zostaje w formularzu."""
        self.client.force_login(self.konto)
        r = self.client.post(f'/lekcja/{self.lekcja.id}/ocena/', {
            'odbyla_sie': 'tak', 'temat': 'Ułamki dziesiętne', 'skupienie': '3',
            'skupienie_wyjasnienie': '', 'zadanie_domowe': '-',
        })
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'Ułamki dziesiętne')  # temat nadal widoczny
        self.assertFalse(OcenaLekcji.objects.filter(lekcja=self.lekcja).exists())


class EdycjaUczniaTests(TestCase):
    """Błąd #2/#13: edycja bez daty/godziny zapisuje zmiany; e-mail „-” przechodzi."""

    def setUp(self):
        self.admin = Pracownik.objects.create_superuser('admin', 'a@f.pl', 'Sup3rHaslo!')
        _nauczyciel_z_kontem()
        self.uczen = _uczen()

    def _dane(self, **nadpisz):
        d = {
            'przedmiot': 'matematyka', 'poziom': 'podstawowka',
            'imie_ucznia': 'Kasia', 'nazwisko_rodzica': 'Nowak', 'rodzic': 'Ewa Nowak',
            'szkola': 'SP 1',
            'telefon_glowny': '600999888',  # zmiana telefonu
            'email_glowny': '-',             # brak maila jako „-” (błąd #13)
            'telefon_dodatkowy': '', 'email_dodatkowy': '',
            'korepetytor': 'Jan Kowalski', 'notatka_od_rodzica': '',
            # data i godzina CELOWO PUSTE — edycja bez zmiany terminu
            'data_pierwszej_lekcji': '', 'godzina_pierwszej_lekcji': '',
        }
        d.update(nadpisz)
        return d

    def test_edycja_bez_daty_i_godziny_zapisuje(self):
        self.client.force_login(self.admin)
        stara_data = self.uczen.pierwsza_lekcja
        r = self.client.post(f'/uczniowie/{self.uczen.id}/edytuj/', self._dane(), follow=True)
        self.assertEqual(r.status_code, 200)
        self.uczen.refresh_from_db()
        self.assertEqual(self.uczen.telefon_glowny, '600999888')
        self.assertEqual(self.uczen.email_glowny, '-')
        self.assertEqual(self.uczen.pierwsza_lekcja, stara_data)  # termin bez zmian

    def test_dodaj_ucznia_z_mailem_kreska(self):
        """Błąd #13: w formularzu dodawania też przyjmuje „-”."""
        self.client.force_login(self.admin)
        dzis = date.today() + timedelta(days=3)
        # korepetytor musi mieć wolną godzinę — dajemy dostępność na ten dzień
        n = Nauczyciel.objects.get(email='j@f.pl')
        Dostepnosc.objects.create(
            nauczyciel=n, data_od=dzis, data_do=dzis,
            godzina_od=time(16, 0), godzina_do=time(20, 0),
        )
        d = self._dane(
            data_pierwszej_lekcji=dzis.isoformat(), godzina_pierwszej_lekcji='16:00',
        )
        r = self.client.post('/uczniowie/', d, follow=True)
        self.assertEqual(r.status_code, 200)
        nowy = Uczen.objects.filter(imie_ucznia='Kasia').order_by('-id').first()
        self.assertIsNotNone(nowy)
        self.assertEqual(nowy.email_glowny, '-')


class RozliczeniaTests(TestCase):
    """Błędy #3/#4: wypłata korepetytora bez względu na „Zapłacone”; prowizja tylko z feedbackiem."""

    def setUp(self):
        self.admin = Pracownik.objects.create_superuser('admin', 'a@f.pl', 'Sup3rHaslo!')
        self.setter = Pracownik.objects.create_user('setter', 's@f.pl', 'Sup3rHaslo!')
        self.n, _ = _nauczyciel_z_kontem()
        # uczeń w pełni opłacony (saldo 0), ale stary znacznik zaplacone=False
        self.uczen = _uczen(umowil=self.setter, zaplacone=False)

    def _lekcja_z_feedbackiem(self, kiedy=None):
        kiedy = kiedy or timezone.now() - timedelta(hours=3)
        l = Lekcja.objects.create(uczen=self.uczen, data=kiedy)
        OcenaLekcji.objects.create(lekcja=l, odbyla_sie=True, temat='Ułamki', skupienie=5, zadanie_domowe='-')
        return l

    def test_wyplata_bez_znacznika_zaplacone(self):
        """Błąd #3: korepetytor dostaje za odbytą lekcję, gdy uczeń ma saldo 0 (bez starego przycisku)."""
        self._lekcja_z_feedbackiem()
        rozliczenia, _, _ = _rozliczenia_za_miesiac(
            timezone.now().year, timezone.now().month, [self.uczen],
        )
        self.assertEqual(len(rozliczenia), 1)
        self.assertEqual(rozliczenia[0]['liczba_odbytych'], 1)
        self.assertEqual(rozliczenia[0]['kwota'], Decimal('40'))

    def test_prowizja_tylko_z_feedbackiem_korepetytora(self):
        """Błąd #4: przycisk settera „odbyła się” NIE daje prowizji (brak feedbacku)."""
        lekcja = Lekcja.objects.create(uczen=self.uczen, data=timezone.now() - timedelta(hours=3))
        self.client.force_login(self.setter)
        self.client.post('/lekcje/', {'akcja': 'setter_odbyla', 'lekcja_id': lekcja.id})
        _, prowizje, _ = _rozliczenia_za_miesiac(
            timezone.now().year, timezone.now().month, [self.uczen],
        )
        wpis = [p for p in prowizje if p['pracownik'] == self.setter][0]
        self.assertEqual(wpis['nowi_lekcja'], 0)
        self.assertEqual(wpis['prowizja'], Decimal('0'))
        # a z prawdziwym feedbackiem — liczy
        ocena, _ = OcenaLekcji.objects.get_or_create(lekcja=lekcja)
        ocena.odbyla_sie = True
        ocena.temat = 'x'
        ocena.skupienie = 5
        ocena.zadanie_domowe = '-'
        ocena.save()
        _, prowizje2, _ = _rozliczenia_za_miesiac(
            timezone.now().year, timezone.now().month, [self.uczen],
        )
        wpis2 = [p for p in prowizje2 if p['pracownik'] == self.setter][0]
        self.assertEqual(wpis2['nowi_lekcja'], 1)
        self.assertEqual(wpis2['prowizja'], Decimal('50'))


class EtapOdwolanejTests(TestCase):
    """Błąd #6: odwołana lekcja → uczeń w „Nie odbyła się” u settera."""

    def setUp(self):
        self.setter = Pracownik.objects.create_user('setter', 's@f.pl', 'Sup3rHaslo!')
        self.uczen = _uczen(umowil=self.setter)

    def test_odwolana_lekcja_etap_nie_odbyla(self):
        l = Lekcja.objects.create(uczen=self.uczen, data=timezone.now() - timedelta(hours=2), odwolana=True)
        self.assertEqual(_etap_ucznia(self.uczen), 'nie_odbyla')

    def test_odwolana_i_umowiona_ponownie_wraca_do_nowych(self):
        Lekcja.objects.create(uczen=self.uczen, data=timezone.now() - timedelta(hours=2), odwolana=True)
        Lekcja.objects.create(uczen=self.uczen, data=timezone.now() + timedelta(days=3))
        self.assertEqual(_etap_ucznia(self.uczen), 'nowy')


class ZawieszenieTests(TestCase):
    """Błąd #7: „Zawieś współpracę” odwołuje przyszłe lekcje (grafik korepetytora wolny)."""

    def setUp(self):
        self.admin = Pracownik.objects.create_superuser('admin', 'a@f.pl', 'Sup3rHaslo!')
        self.uczen = _uczen()

    def test_zawies_odwoluje_przyszle_lekcje(self):
        przyszla = Lekcja.objects.create(uczen=self.uczen, data=timezone.now() + timedelta(days=2))
        przeszla = Lekcja.objects.create(uczen=self.uczen, data=timezone.now() - timedelta(days=2))
        self.client.force_login(self.admin)
        self.client.post(f'/platnosci/uczen/{self.uczen.id}/', {'zawies': '1'})
        przyszla.refresh_from_db()
        przeszla.refresh_from_db()
        self.assertTrue(przyszla.odwolana)
        self.assertFalse(przeszla.odwolana)
        self.uczen.refresh_from_db()
        self.assertTrue(self.uczen.zawieszona)


class ZgloszenieOdwolaniaTests(TestCase):
    """Błąd #8: podwójne kliknięcie ✖️ = jedno aktywne zgłoszenie."""

    def setUp(self):
        self.n, self.konto = _nauczyciel_z_kontem()
        self.uczen = _uczen()
        self.lekcja = Lekcja.objects.create(uczen=self.uczen, data=timezone.now() + timedelta(days=1))
        Dostepnosc.objects.create(
            nauczyciel=self.n, data_od=date.today(), data_do=date.today() + timedelta(days=7),
            godzina_od=time(16, 0), godzina_do=time(20, 0),
        )

    def test_double_click_jedno_zgloszenie(self):
        self.client.force_login(self.konto)
        dane = {
            'dzien': date.today().isoformat(),
            'akcja': 'odwolaj_lekcje',
            'lekcja_id': str(self.lekcja.id),
        }
        r1 = self.client.post(f'/nauczyciele/{self.n.id}/kalendarz/dane/', dane)
        r2 = self.client.post(f'/nauczyciele/{self.n.id}/kalendarz/dane/', dane)
        self.assertEqual(r1.status_code, 403)
        self.assertEqual(r2.status_code, 403)
        self.assertIn('już wysłane', r2.json()['blad'])
        self.assertEqual(
            Zgloszenie.objects.filter(autor=self.konto, zrealizowane=False, dane__lekcja_id=self.lekcja.id).count(),
            1,
        )


class WolneGodzinyTests(TestCase):
    """Błąd #14: dziś nie pokazuje godzin, które już minęły."""

    def test_dzis_bez_przeszlych_godzin(self):
        n, _ = _nauczyciel_z_kontem()
        dzis = date.today()
        Dostepnosc.objects.create(
            nauczyciel=n, data_od=dzis, data_do=dzis,
            godzina_od=time(6, 0), godzina_do=time(21, 0),
        )
        wolne = wolne_godziny_nauczyciela(n, dzis)
        teraz = timezone.localtime()
        for h in wolne:
            hh, mm = int(h[:2]), int(h[3:])
            self.assertGreaterEqual(
                datetime.combine(dzis, time(hh, mm)),
                teraz.replace(tzinfo=None),
                f'godzina {h} już minęła',
            )


class DostepKalendarzaTests(TestCase):
    """Błąd #16: /kalendarz/ i /uczniowie/ tylko dla szefa/koordynatora."""

    def setUp(self):
        self.admin = Pracownik.objects.create_superuser('admin', 'a@f.pl', 'Sup3rHaslo!')
        self.setter = Pracownik.objects.create_user('setter', 's@f.pl', 'Sup3rHaslo!')
        self.n, self.konto = _nauczyciel_z_kontem()

    def test_kalendarz_zbiorczy_403_dla_settera_i_korepetytora(self):
        for u in (self.setter, self.konto):
            self.client.force_login(u)
            self.assertEqual(self.client.get('/kalendarz/').status_code, 403)

    def test_uczniowie_strona_403_dla_korepetytora(self):
        # korepetytor dostaje stronę „Brak dostępu”, nie surowy JSON
        self.client.force_login(self.konto)
        r = self.client.get('/uczniowie/')
        self.assertEqual(r.status_code, 403)
        self.assertContains(r, 'Brak dostępu', status_code=403)


class UsuwanieICofanieTests(TestCase):
    """Błąd #18: usunięcie ucznia z lekcjami = archiwum; cofnięcie wpłaty działa."""

    def setUp(self):
        self.admin = Pracownik.objects.create_superuser('admin', 'a@f.pl', 'Sup3rHaslo!')
        self.uczen = _uczen()

    def test_usun_z_lekcja_trafia_do_archiwum(self):
        Lekcja.objects.create(uczen=self.uczen, data=timezone.now() + timedelta(days=1))
        self.client.force_login(self.admin)
        self.client.post(f'/uczniowie/{self.uczen.id}/usun/')
        self.uczen.refresh_from_db()
        self.assertTrue(self.uczen.zakonczona)
        self.assertTrue(Lekcja.objects.filter(uczen=self.uczen).exists())

    def test_usun_bez_lekcji_kasuje(self):
        self.client.force_login(self.admin)
        self.client.post(f'/uczniowie/{self.uczen.id}/usun/')
        self.assertFalse(Uczen.objects.filter(pk=self.uczen.id).exists())

    def test_cofnij_wplate(self):
        w = Wplata.objects.create(uczen=self.uczen, kwota=Decimal('90'), tytul='test')
        self.client.force_login(self.admin)
        r = self.client.post(
            f'/platnosci/uczen/{self.uczen.id}/',
            {'cofnij_wplate': '1', 'wplata_id': str(w.id)}, follow=True,
        )
        self.assertEqual(r.status_code, 200)
        self.assertFalse(Wplata.objects.filter(pk=w.id).exists())
        self.assertTrue(HistoriaZmian.objects.filter(akcja='cofnieto_wplate').exists())


class HistoriaTests(TestCase):
    """Błąd #17: historia łapie też dodanie ucznia, feedback, przycisk settera, odwołanie."""

    def setUp(self):
        self.admin = Pracownik.objects.create_superuser('admin', 'a@f.pl', 'Sup3rHaslo!')
        self.setter = Pracownik.objects.create_user('setter', 's@f.pl', 'Sup3rHaslo!')
        self.n, self.konto = _nauczyciel_z_kontem()
        self.uczen = _uczen(umowil=self.setter)

    def test_feedback_i_przycisk_settera_w_historii(self):
        lekcja = Lekcja.objects.create(uczen=self.uczen, data=timezone.now() - timedelta(hours=2))
        self.client.force_login(self.konto)
        self.client.post(f'/lekcja/{lekcja.id}/ocena/', {
                   })
        self.assertTrue(HistoriaZmian.objects.filter(akcja='feedback_lekcji').exists())
        self.client.force_login(self.setter)
        self.client.post('/lekcje/', {'akcja': 'setter_odbyla', 'lekcja_id': lekcja.id})
        self.assertTrue(HistoriaZmian.objects.filter(akcja='lekcja_odbyla_setter').exists())~u000A        # K odpowiada ~u201Enie odby~u0142a sięu201D ~u2014 od teraz przycisk settera nic nie nadpisuje (runda 2, #26)~u000A        # najpierw przycisk settera (bez feedbacku K) ~u2014 loguje si~u0119~u000A            'odbyla_sie': 'nie', 'powod_nieodbycia': 'uczen_nie_przyszedl',~u000A        HistoriaZmian.objects.filter(akcja='lekcja_odbyla_setter').delete()~u000A        self.client.force_login(self.setter)~u000A        r = self.client.post('/lekcje/', {'akcja': 'setter_odbyla', 'lekcja_id': lekcja.id}, follow=True)~u000A        self.assertContains(r, 'Korepetytor ju~u017C zaznaczy~u0142')~u000A        self.assertFalse(HistoriaZmian.objects.filter(akcja='lekcja_odbyla_setter').exists())~u000A        ocena = OcenaLekcji.objects.get(lekcja=lekcja)~u000A        self.assertFalse(ocena.odbyla_sie)~u000A

