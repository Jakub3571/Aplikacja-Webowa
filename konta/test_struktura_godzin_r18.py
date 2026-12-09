# -*- coding: utf-8 -*-
"""Etap r18 (struktura godzin, wg wiadomości szefa z testu nocnego):
- siatka „Mój tydzień” i kafelki dnia: TYLKO pełne godziny 6:00–21:00 (bez :30);
- zakres „od–do”: tylko pełne godziny, od ≥ 6:00, do ≤ 22:00 (ostatnia lekcja 21:00–22:00);
- nic przed 6:00 — stare/„przekręcone” zakresy (np. 0:00–6:00) są obcinane w _zakresy_dnia;
- przesunięcie lekcji (kalendarz + zgłoszenie), edycja ucznia i zajęcia cykliczne:
  godzina zajęć tylko 6:00–21:00.
Godziny LEKCJI nadal idą rytmem zakresu (60 min + przerwa), np. 7:10, 8:20."""
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from .models import Dostepnosc, Lekcja, Nauczyciel, Pracownik, PrzedmiotNauczyciela, Uczen
from .views import _zakresy_dnia, wolne_godziny_nauczyciela


def _uczen(nauczyciel, **kw):
    bazowe = dict(
        pierwsza_lekcja=timezone.now() + timedelta(days=2),
        przedmiot='matematyka', poziom='podstawowka', szkola='SP 1',
        imie_ucznia='Kasia', nazwisko_rodzica='Nowak', rodzic='Ewa Nowak',
        telefon_glowny='600100200', email_glowny='ewa@f.pl', telefon_dodatkowy='',
        korepetytor=f'{nauczyciel.imie} {nauczyciel.nazwisko}', kto_umowil='szef',
    )
    bazowe.update(kw)
    return Uczen.objects.create(**bazowe)


class StrukturaGodzinR18Baza(TestCase):
    def setUp(self):
        self.szef = Pracownik.objects.create_superuser('admin', 'a@f.pl', 'Sup3rHaslo!')
        self.nauczyciel = Nauczyciel.objects.create(imie='Anna', nazwisko='Kowalska', email='anna@k.pl', przerwa=10)
        PrzedmiotNauczyciela.objects.create(
            nauczyciel=self.nauczyciel, przedmiot='matematyka', poziom='podstawowka', stawka=Decimal('100'))
        self.client.force_login(self.szef)
        self.adres = f'/nauczyciele/{self.nauczyciel.id}/kalendarz/dane/'
        self.jutro = timezone.localdate() + timedelta(days=1)

    def _zakres(self, od, do, dzien=None, tryb=None):
        dane = {'dzien': (dzien or self.jutro).isoformat(), 'akcja': 'zaznacz_zakres', 'od': od, 'do': do}
        if tryb:
            dane['tryb'] = tryb
        return self.client.post(self.adres, dane)

    def _przelacz(self, godzina, dzien=None):
        return self.client.post(self.adres, {
            'dzien': (dzien or self.jutro).isoformat(), 'akcja': 'przelacz_godzine', 'godzina': godzina})


class PrzelaczGodzineR18Tests(StrukturaGodzinR18Baza):
    """Pojedyncza godzina: tylko pełne 6:00–21:00."""

    def test_polgodziny_odrzucone(self):
        for g in ('6:30', '7:30', '20:30'):
            r = self._przelacz(g)
            self.assertEqual(r.status_code, 400, g)
            self.assertIn('pelne', r.json()['blad'])

    def test_przed_6_i_po_21_odrzucone(self):
        for g in ('5:00', '5:30', '22:00', '23:00'):
            r = self._przelacz(g)
            self.assertEqual(r.status_code, 400, g)

    def test_pelne_godziny_brzegowe_przechodza(self):
        self.assertEqual(self._przelacz('6:00').status_code, 200)
        self.assertEqual(self._przelacz('21:00').status_code, 200)


class ZaznaczZakresR18Tests(StrukturaGodzinR18Baza):
    """Zakres od–do: pełne godziny, 6:00 ≤ od < do ≤ 22:00."""

    def test_polgodziny_odrzucone(self):
        r = self._zakres('6:30', '10:00')
        self.assertEqual(r.status_code, 400)
        self.assertIn('pełne godziny', r.json()['blad'])

    def test_przed_6_odrzucone(self):
        self.assertEqual(self._zakres('5:00', '10:00').status_code, 400)

    def test_do_powyzej_21_odrzucone(self):
        self.assertEqual(self._zakres('6:00', '22:00').status_code, 400)
        self.assertEqual(self._zakres('6:00', '23:00').status_code, 400)
        self.assertEqual(self._zakres('20:30', '21:00').status_code, 400)

    def test_brzegowe_zakresy_przechodza(self):
        self.assertEqual(self._zakres('6:00', '21:00').status_code, 200)
        self.assertEqual(self._zakres('20:00', '21:00').status_code, 200)

    def test_odznaczenie_starego_zakresu_dozwolone(self):
        # legacy: da się usunąć nawet zakres spoza nowych zasad (np. 19:45–23:30)
        r = self._zakres('19:45', '23:30', tryb='odznacz')
        self.assertEqual(r.status_code, 200)


class SiatkaMojTydzienR18Tests(StrukturaGodzinR18Baza):
    """„Mój tydzień”: lista od–do tylko pełne godziny 6:00–22:00; kafelki dnia 6:00–21:00."""

    def test_moj_tydzien_godziny_tylko_pelne_6_21(self):
        r = self.client.get(f'/moj-tydzien/{self.nauczyciel.id}/')
        self.assertEqual(r.status_code, 200)
        godziny = r.context['godziny']
        self.assertEqual(godziny, [f'{h:02d}:00' for h in range(6, 22)])
        self.assertFalse(any(g.endswith(':30') for g in godziny))

    def test_kafelki_dnia_tylko_pelne_6_21(self):
        r = self._przelacz('16:00')
        self.assertEqual(r.status_code, 200)
        etykiety = [k['etykieta'] for k in r.json()['kafelki']]
        self.assertEqual(etykiety, [f'{h:02d}:00' for h in range(6, 22)])
        self.assertNotIn('6:30', etykiety)
        self.assertIn('21:00', etykiety)


class CykliczneR18Tests(StrukturaGodzinR18Baza):
    """Formularz zajęć cyklicznych: godziny 6:00–21:00; POST poza 6:00–21:00 pomijany."""

    def setUp(self):
        super().setUp()
        self.uczen = _uczen(self.nauczyciel)
        d = self.jutro
        while d <= self.jutro + timedelta(days=30):
            Dostepnosc.objects.create(
                nauczyciel=self.nauczyciel, data_od=d, data_do=d,
                godzina_od=time(16, 0), godzina_do=time(20, 0))
            d += timedelta(days=1)

    def _post_cykliczna(self, dzien_tyg, godzina):
        dzis = timezone.localdate()
        return self.client.post(f'/uczniowie/{self.uczen.id}/lekcja-cykliczna/', {
            'okres': 'miesiac',
            'data_od': dzis.isoformat(),
            'data_do': (dzis + timedelta(days=30)).isoformat(),
            'slot_dzien': [str(dzien_tyg)],
            'slot_godzina': [godzina],
            'link_meet': '',
        }, follow=True)

    def test_formularz_godziny_6_21(self):
        r = self.client.get(f'/uczniowie/{self.uczen.id}/lekcja-cykliczna/')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.context['godziny'], [f'{h:02d}:00' for h in range(6, 22)])

    def test_slot_przed_6_i_po_20_pominiety(self):
        for g in ('5:00', '20:30', '21:30', '23:00'):
            self._post_cykliczna(1, g)
        self.assertFalse(Lekcja.objects.filter(uczen=self.uczen, odwolana=False).exists())

    def test_slot_w_godzinach_pracy_tworzy_lekcje(self):
        r = self._post_cykliczna(1, '16:00')
        self.assertContains(r, 'umówione')
        self.assertTrue(Lekcja.objects.filter(uczen=self.uczen, odwolana=False, data__hour=16).exists())


class PrzesunLekcjeGodzinyR18Tests(StrukturaGodzinR18Baza):
    """Przesunięcie lekcji w kalendarzu: nowa godzina tylko 6:00–21:00."""

    def setUp(self):
        super().setUp()
        self.uczen = _uczen(self.nauczyciel)
        dzien = self.jutro
        self.lekcja = Lekcja.objects.create(uczen=self.uczen, data=timezone.make_aware(datetime.combine(dzien, time(16, 0))))

    def _przesun(self, godzina):
        return self.client.post(self.adres, {
            'dzien': self.jutro.isoformat(), 'akcja': 'przesun_lekcje',
            'lekcja_id': self.lekcja.id,
            'nowy_dzien': self.jutro.isoformat(), 'nowa_godzina': godzina,
        })

    def test_godzina_spoza_6_20_odrzucona(self):
        for g in ('5:00', '20:30', '22:00', '23:30'):
            r = self._przesun(g)
            self.assertEqual(r.status_code, 400, g)
            self.assertIn('poza godzinami pracy', r.json()['blad'])
        self.lekcja.refresh_from_db()
        self.assertEqual(timezone.localtime(self.lekcja.data).time(), time(16, 0))


class ZakresyDniaObciecieR18Tests(StrukturaGodzinR18Baza):
    """_zakresy_dnia obcina legacy zakresy do 6:00–22:00 (fix „północ–6:00”).
    Wolne godziny nigdy nie wychodzą poza 6:00–21:00 (start lekcji)."""

    def test_zakres_polnoc_6_i_6_2330_obciete(self):
        dzien = self.jutro
        Dostepnosc.objects.create(
            nauczyciel=self.nauczyciel, data_od=dzien, data_do=dzien,
            godzina_od=time(0, 0), godzina_do=time(6, 0))   # „przekręcony” slot północy
        Dostepnosc.objects.create(
            nauczyciel=self.nauczyciel, data_od=dzien, data_do=dzien,
            godzina_od=time(6, 0), godzina_do=time(23, 30))  # legacy zakres do 23:30
        zakresy = _zakresy_dnia(self.nauczyciel, dzien)
        self.assertEqual(zakresy, [(datetime.combine(dzien, time(6, 0)), datetime.combine(dzien, time(21, 0)))])


    def test_wolne_godziny_nie_wychodza_poza_6_21(self):
        dzien = self.jutro
        Dostepnosc.objects.create(
            nauczyciel=self.nauczyciel, data_od=dzien, data_do=dzien,
            godzina_od=time(0, 0), godzina_do=time(23, 59))  # makabryczny legacy zakres
        wolne = wolne_godziny_nauczyciela(self.nauczyciel, dzien)
        self.assertTrue(wolne)
        for h in wolne:
            t = datetime.strptime(h, '%H:%M').time()
            self.assertGreaterEqual(t, time(6, 0), h)
            self.assertLessEqual(t, time(20, 0), h)  # ostatni start 20:00...
            self.assertLessEqual(
                (datetime.combine(dzien, t) + timedelta(minutes=60)).time(), time(21, 0), h)  # ...koniec max 21:00