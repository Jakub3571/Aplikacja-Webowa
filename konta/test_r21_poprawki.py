# -*- coding: utf-8 -*-
"""Etap r21 — poprawki z listy szefa:
1. 🔁 gdy nic się nie zmieściło — stare lekcje zostają nietknięte;
2. 🔁 ostrzeżenie „zmieściło się tylko X z Y terminów” + endpoint godziny-zakresu;
3. 🔁 komunikat „nie ma w grafiku korepetytora” + odrzucenie duplikatu terminu;
4. 🔁 „od” najwcześniej dziś, „do” najpóźniej 30.06 roku szkolnego;
5. 🔁 dostęp dla koordynatora;
6. odwołana przyszła lekcja od razu w „Nie odbyła się” z „lekcja odwołana” i „Umów ponownie”;
7. „Mój tydzień”: faktyczne godziny po połączeniu zakresów;
8. polskie znaki w komunikacie o pełnych godzinach."""
from datetime import date, datetime, time, timedelta

from django.test import TestCase
from django.utils import timezone

from .models import Dostepnosc, Lekcja, Nauczyciel, Pracownik, PrzerwaDnia, Uczen


def _nastepny_czwartek():
    d = date.today()
    return d + timedelta(days=(3 - d.weekday()) % 7 or 7)


def _nauczyciel(przerwa=5):
    return Nauczyciel.objects.create(
        imie='K2', nazwisko='Kowalski', email='k2@k.pl', przerwa=przerwa)


def _dodaj_czwartki(nauczyciel, tygodnie, godz_od=time(6, 0), godz_do=time(12, 0)):
    pierwszy = _nastepny_czwartek()
    for i in range(tygodnie):
        d = pierwszy + timedelta(weeks=i)
        Dostepnosc.objects.create(
            nauczyciel=nauczyciel, data_od=d, data_do=d,
            godzina_od=godz_od, godzina_do=godz_do)


def _uczen(nauczyciel, imie='Tx', nazwisko='Test', umowil=None):
    return Uczen.objects.create(
        pierwsza_lekcja=timezone.now() + timedelta(days=1),
        przedmiot='matematyka', poziom='podstawowka', szkola='SP 1',
        imie_ucznia=imie, nazwisko_rodzica=nazwisko, rodzic='Rodzic Test',
        telefon_glowny='600100200', email_glowny='r@f.pl', telefon_dodatkowy='',
        korepetytor=f'{nauczyciel.imie} {nauczyciel.nazwisko}', kto_umowil='szef',
        umowil=umowil)


class R21Baza(TestCase):
    def setUp(self):
        self.szef = Pracownik.objects.create_superuser('szef', 'szef@f.pl', 'Sup3rHaslo!')
        self.koord = Pracownik.objects.create_user('koordynator1', 'k@f.pl', 'Sup3rHaslo!')
        self.koord.stanowisko = 'koordynator'
        self.koord.save()
        self.setter = Pracownik.objects.create_user('setter', 's@f.pl', 'Sup3rHaslo!')
        self.nauczyciel = _nauczyciel()
        _dodaj_czwartki(self.nauczyciel, 6)
        self.czwartek = _nastepny_czwartek()
        self.url = lambda u: f'/uczniowie/{u.id}/lekcja-cykliczna/'

    def _post_cykliczna(self, uczen, sloty, data_od=None, data_do=None):
        data = {
            'data_od': (data_od or self.czwartek).isoformat(),
            'data_do': (data_do or self.czwartek + timedelta(weeks=5)).isoformat(),
            'slot_dzien': [str(s[0]) for s in sloty],
            'slot_godzina': [s[1] for s in sloty],
            'link_meet': '',
        }
        return self.client.post(self.url(uczen), data, follow=True)


class Pkt1StareLekcjeNietkniete(R21Baza):
    def test_gdy_nic_sie_nie_zmiescilo_stare_lekcje_zostaja(self):
        self.client.force_login(self.szef)
        uczen = _uczen(self.nauczyciel)
        stara = Lekcja.objects.create(
            uczen=uczen, data=timezone.make_aware(datetime.combine(self.czwartek, time(10, 0))))
        inny = _uczen(self.nauczyciel, imie='Inny', nazwisko='X')
        Lekcja.objects.create(
            uczen=inny, data=timezone.make_aware(datetime.combine(self.czwartek, time(6, 0))))
        odp = self._post_cykliczna(uczen, [(3, '06:00')], data_do=self.czwartek)
        stara.refresh_from_db()
        self.assertFalse(stara.odwolana)
        tresc = odp.content.decode('utf-8')
        self.assertIn('Nie wpisałem żadnego terminu', tresc)
        self.assertNotIn('Odwołano', tresc)


class Pkt2GodzinyWspolne(R21Baza):
    def test_ostrzezenie_zmiescilo_sie_tylko_x_z_y(self):
        self.client.force_login(self.szef)
        PrzerwaDnia.objects.create(nauczyciel=self.nauczyciel, data=self.czwartek, minuty=10)
        uczen = _uczen(self.nauczyciel)
        odp = self._post_cykliczna(uczen, [(3, '09:30')])
        self.assertIn('zmieściło się tylko 1 z 6 terminów', odp.content.decode('utf-8'))

    def test_endpoint_godziny_zakresu_zwraca_czesc_wspolna(self):
        self.client.force_login(self.szef)
        PrzerwaDnia.objects.create(nauczyciel=self.nauczyciel, data=self.czwartek, minuty=10)
        od = self.czwartek
        do = self.czwartek + timedelta(weeks=5)
        odp = self.client.get(
            f'/godziny-zakresu/?nauczyciel={self.nauczyciel.id}&dzien=3'
            f'&od={od.isoformat()}&do={do.isoformat()}')
        dane = odp.json()
        self.assertEqual(dane['godziny'], ['06:00'])
        self.assertNotIn('09:30', dane['godziny'])


class Pkt3KomunikatGrafikIDuplikat(R21Baza):
    def test_godzina_spoza_grafiku_ma_wlasny_komunikat(self):
        self.client.force_login(self.szef)
        uczen = _uczen(self.nauczyciel)
        odp = self._post_cykliczna(uczen, [(3, '06:30')])
        tresc = odp.content.decode('utf-8')
        self.assertIn('nie ma w grafiku korepetytora', tresc)
        self.assertNotIn('ma już wtedy lekcję', tresc)

    def test_duplikat_terminu_jest_odrzucany(self):
        self.client.force_login(self.szef)
        uczen = _uczen(self.nauczyciel)
        odp = self._post_cykliczna(uczen, [(3, '07:05'), (3, '07:05')])
        self.assertIn('Powtórzony termin', odp.content.decode('utf-8'))
        self.assertEqual(Lekcja.objects.filter(uczen=uczen).count(), 0)


class Pkt4ZakresDat(R21Baza):
    def test_data_od_z_przeszlosci_odrzucona(self):
        self.client.force_login(self.szef)
        uczen = _uczen(self.nauczyciel)
        wczoraj = date.today() - timedelta(days=1)
        odp = self._post_cykliczna(uczen, [(3, '07:05')], data_od=wczoraj, data_do=self.czwartek)
        self.assertIn('nie może być z przeszłości', odp.content.decode('utf-8'))

    def test_data_do_po_30_czerwca_odrzucona(self):
        self.client.force_login(self.szef)
        uczen = _uczen(self.nauczyciel)
        od = date.today()
        rok_szk = od.year + 1 if od.month >= 7 else od.year
        do = date(rok_szk + 1, 12, 31)
        odp = self._post_cykliczna(uczen, [(3, '07:05')], data_od=od, data_do=do)
        tresc = odp.content.decode('utf-8')
        self.assertIn('koniec roku szkolnego', tresc)
        self.assertIn('30.06', tresc)


class Pkt5Koordynator(R21Baza):
    def test_koordynator_ma_dostep_do_cyklicznych(self):
        self.client.force_login(self.koord)
        uczen = _uczen(self.nauczyciel)
        odp = self.client.get(self.url(uczen))
        self.assertEqual(odp.status_code, 200)


class Pkt6OdwolanaPrzyszlaLekcja(R21Baza):
    def test_od_razu_w_nie_odbyla_z_odznaka(self):
        self.client.force_login(self.setter)
        uczen = _uczen(self.nauczyciel, umowil=self.setter)
        Lekcja.objects.create(uczen=uczen, data=timezone.now() + timedelta(days=1), odwolana=True)
        html = self.client.get('/lekcje/').content.decode('utf-8')
        self.assertIn('lekcja odwołana', html)
        self.assertIn('Umów ponownie', html)
        nowi = html.split('id="tabela-nowi"')[1].split('</table>')[0]
        nie_odbyla = html.split('id="tabela-nie-odbyla"')[1].split('</table>')[0]
        self.assertNotIn(f'uczen-{uczen.id}', nowi)
        self.assertIn(f'uczen-{uczen.id}', nie_odbyla)


class Pkt7SlotyPoPolaczeniuZakresow(R21Baza):
    def test_moj_tydzien_pokazuje_faktyczne_godziny(self):
        Dostepnosc.objects.create(
            nauczyciel=self.nauczyciel, data_od=self.czwartek, data_do=self.czwartek,
            godzina_od=time(6, 0), godzina_do=time(9, 0))
        Dostepnosc.objects.create(
            nauczyciel=self.nauczyciel, data_od=self.czwartek, data_do=self.czwartek,
            godzina_od=time(9, 0), godzina_do=time(12, 0))
        u = Pracownik.objects.create_user('k2', 'k2u@f.pl', 'Sup3rHaslo!')
        u.nauczyciel = self.nauczyciel
        u.save()
        self.client.force_login(u)
        odp = self.client.get(f'/moj-tydzien/?rok={self.czwartek.year}&miesiac={self.czwartek.month}&dzien={self.czwartek.day}')
        self.assertIn('lekcje: 06:00, 07:05, 08:10, 09:15, 10:20', odp.content.decode('utf-8'))


class Pkt8PolskieZnaki(R21Baza):
    def test_komunikat_pelne_godziny_po_polsku(self):
        self.client.force_login(self.szef)
        jutro = date.today() + timedelta(days=1)
        odp = self.client.post(
            f'/nauczyciele/{self.nauczyciel.id}/kalendarz/dane/',
            {'dzien': jutro.isoformat(), 'akcja': 'zaznacz_zakres', 'od': '05:00', 'do': '08:00', 'tryb': 'zaznacz'})
        self.assertEqual(odp.status_code, 400)
        blad = odp.json()['blad']
        self.assertIn('pełne godziny', blad)
        self.assertIn('6:00 do 21:00', blad)