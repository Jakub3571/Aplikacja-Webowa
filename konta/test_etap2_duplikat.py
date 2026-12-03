
"""Etap 2 listy szefa (punkt 12): ostrzezenie o duplikacie ucznia.
Gdy przy DODAWANIU lub EDYCJI ucznia telefon_glowny / email_glowny
jest juz w bazie innego AKTYWNEGO ucznia - pokazuje sie warning
(zapis ucznia NIE jest blokowany, to tylko ostrzezenie)."""
from datetime import date, datetime, time, timedelta

from django.test import TestCase
from django.utils import timezone

from konta.models import Dostepnosc, Nauczyciel, Pracownik
from konta.models import PrzedmiotNauczyciela, Uczen


class BazaDuplikat(TestCase):
    def setUp(self):
        self.nauczyciel = Nauczyciel.objects.create(
            imie='Jan', nazwisko='Kowalski', email='jan@k.pl')
        PrzedmiotNauczyciela.objects.create(
            nauczyciel=self.nauczyciel,
            przedmiot='matematyka', poziom='srednia rozszerzenie')
        self.szef = Pracownik.objects.create_superuser(
            'szef', 'szef@f.pl', 'Sup3rHaslo!')
        self.client.force_login(self.szef)
        self.dzien = date.today() + timedelta(days=7)
        Dostepnosc.objects.create(
            nauczyciel=self.nauczyciel,
            data_od=self.dzien, data_do=self.dzien,
            godzina_od=time(10, 0), godzina_do=time(18, 0))
        self.pierwsza = timezone.make_aware(
            datetime.combine(self.dzien, time(10, 0)))
        self.a = self._uczen(
            imie='Krzysztof', nazwisko='Krzys',
            telefon='600111222', mail='krzys@f.pl')
        self.dane = {
            'data_pierwszej_lekcji': self.dzien.isoformat(),
            'godzina_pierwszej_lekcji': '10:00',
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

    def _uczen(self, imie, nazwisko, telefon, mail):
        return Uczen.objects.create(
            imie_ucznia=imie, nazwisko_rodzica=nazwisko,
            rodzic='Ewa ' + nazwisko, szkola='',
            telefon_glowny=telefon, email_glowny=mail,
            telefon_dodatkowy='', email_dodatkowy='',
            przedmiot='matematyka', poziom='srednia rozszerzenie',
            korepetytor='Jan Kowalski', kto_umowil='szef', umowil=self.szef,
            pierwsza_lekcja=self.pierwsza)

    def _komunikaty(self, response):
        return [str(m) for m in response.context['messages']]

    def _ma_duplikat(self, response):
        return any('duplikat' in k for k in self._komunikaty(response))

    def _dane_edycji(self, **nadpisz):
        dane = dict(self.dane)
        dane.pop('data_pierwszej_lekcji')
        dane.pop('godzina_pierwszej_lekcji')
        dane.update(nadpisz)
        return dane

    def test_dodawanie_telefon_duplikat_ostrzega(self):
        dane = dict(self.dane, telefon_glowny='600111222')
        r = self.client.post('/uczniowie/', dane, follow=True)
        self.assertTrue(self._ma_duplikat(r))
        self.assertTrue(any('600111222' in k for k in self._komunikaty(r)))
        self.assertTrue(Uczen.objects.filter(nazwisko_rodzica='Nowak').exists())

    def test_dodawanie_email_duplikat_ostrzega_wielkosc_liter(self):
        dane = dict(self.dane, email_glowny='KRZYS@f.pl')
        r = self.client.post('/uczniowie/', dane, follow=True)
        self.assertTrue(self._ma_duplikat(r))
        self.assertTrue(any('KRZYS@f.pl' in k for k in self._komunikaty(r)))

    def test_dodawanie_bez_duplikatu_bez_ostrzezenia(self):
        r = self.client.post('/uczniowie/', self.dane, follow=True)
        self.assertFalse(self._ma_duplikat(r))

    def test_dodawanie_telefon_minus_nie_ostrzega(self):
        dane = dict(self.dane, telefon_glowny='-', email_glowny='-')
        r = self.client.post('/uczniowie/', dane, follow=True)
        self.assertFalse(self._ma_duplikat(r))

    def test_edycja_telefon_duplikat_ostrzega(self):
        b = self._uczen('Bartek', 'Bartkowiak', '600333444', 'bartek@f.pl')
        dane = self._dane_edycji(telefon_glowny='600111222')
        r = self.client.post(f'/uczniowie/{b.id}/edytuj/', dane, follow=True)
        self.assertTrue(self._ma_duplikat(r))
        self.assertTrue(any('600111222' in k for k in self._komunikaty(r)))

    def test_edycja_email_duplikat_ostrzega(self):
        b = self._uczen('Bartek', 'Bartkowiak', '600333444', 'bartek@f.pl')
        dane = self._dane_edycji(email_glowny='Krzys@F.pl')
        r = self.client.post(f'/uczniowie/{b.id}/edytuj/', dane, follow=True)
        self.assertTrue(self._ma_duplikat(r))

    def test_edycja_wlasny_kontakt_bez_ostrzezenia(self):
        dane = self._dane_edycji(
            imie_ucznia='Krzysztof', nazwisko_rodzica='Krzys',
            telefon_glowny='600111222', email_glowny='krzys@f.pl')
        r = self.client.post(f'/uczniowie/{self.a.id}/edytuj/', dane, follow=True)
        self.assertFalse(self._ma_duplikat(r))

    def test_zakonczony_uczen_nie_jest_duplikatem(self):
        self.a.zakonczona = True
        self.a.save()
        dane = dict(self.dane, telefon_glowny='600111222', email_glowny='krzys@f.pl')
        r = self.client.post('/uczniowie/', dane, follow=True)
        self.assertFalse(self._ma_duplikat(r))
