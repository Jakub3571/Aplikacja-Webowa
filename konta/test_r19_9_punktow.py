# -*- coding: utf-8 -*-
"""Etap r19 — punkty z najnowszej listy szefa (test nocny 16.12):
1. koordynator może wejść do kalendarza K i odwołać/przesunąć lekcję (bez 403);
2. odwołanie lekcji TRWAJĄCEJ jest blokowane („ta lekcja właśnie trwa”);
3. należność „po lekcji” pojawia się dopiero PO zakończeniu lekcji;
4. odwołana przyszła lekcja od razu daje etap „nie_odbyla” u settera;
5. przesunięcie na miniony termin → „Ten termin już minął” (kalendarz + zgłoszenie);
6. ostrzeżenie o duplikacie wskazuje ucznia po imię+nazwisko (nie rodzeństwo);
7. komunikat „ostatnia lekcja” w Mój tydzień pokazuje faktyczne wolne godziny;
8. literówka „Korepetycjecje” → „Korepetycje” (tytuły stron);
9. przycisk „Przejdź do dnia” na zgłoszeniu „usuń zakres”."""
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from .models import Dostepnosc, Lekcja, Nauczyciel, Pracownik, PrzedmiotNauczyciela, Uczen, Zgloszenie
from .platnosci import saldo_ucznia, ustawienia_platnosci
from .views import _etap_ucznia, _ostrzez_duplikat, _zastosuj_zgloszenie, wolne_godziny_nauczyciela


def _nauczyciel():
    n = Nauczyciel.objects.create(imie='Anna', nazwisko='Kowalska', email='anna@k.pl', przerwa=10)
    PrzedmiotNauczyciela.objects.create(
        nauczyciel=n, przedmiot='matematyka', poziom='podstawowka', stawka=Decimal('100'))
    return n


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


class R19Baza(TestCase):
    def setUp(self):
        self.szef = Pracownik.objects.create_superuser('admin', 'a@f.pl', 'Sup3rHaslo!')
        self.koordynator = Pracownik.objects.create_user('koord', 'k@f.pl', 'Sup3rHaslo!')
        self.koordynator.stanowisko = 'koordynator'
        self.koordynator.save()
        self.nauczyciel = _nauczyciel()
        self.adres = f'/nauczyciele/{self.nauczyciel.id}/kalendarz/dane/'
        self.jutro = timezone.localdate() + timedelta(days=1)


class KoordynatorKalendarzR19Tests(R19Baza):
    """Punkt 1: koordynator wchodzi do kalendarza K i odwołuje/przesuwa bez zgłoszenia."""

    def setUp(self):
        super().setUp()
        self.client.force_login(self.koordynator)
        self.uczen = _uczen(self.nauczyciel)
        self.lekcja = Lekcja.objects.create(
            uczen=self.uczen, data=timezone.make_aware(datetime.combine(self.jutro, time(16, 0))))

    def test_moj_tydzien_cudzego_k_200(self):
        r = self.client.get(f'/moj-tydzien/{self.nauczyciel.id}/')
        self.assertEqual(r.status_code, 200)

    def test_koordynator_przesuwa_lekcje_bez_zgloszenia(self):
        Dostepnosc.objects.create(
            nauczyciel=self.nauczyciel, data_od=self.jutro, data_do=self.jutro,
            godzina_od=time(14, 0), godzina_do=time(20, 0))
        r = self.client.post(self.adres, {
            'dzien': self.jutro.isoformat(), 'akcja': 'przesun_lekcje',
            'lekcja_id': self.lekcja.id,
            'nowy_dzien': self.jutro.isoformat(), 'nowa_godzina': '17:30',
        })
        self.assertEqual(r.status_code, 200, r.content[:200])
        self.lekcja.refresh_from_db()
        self.assertEqual(timezone.localtime(self.lekcja.data).strftime('%H:%M'), '17:30')
        self.assertEqual(Zgloszenie.objects.count(), 0)

    def test_koordynator_odwoluje_lekcje_bez_zgloszenia(self):
        r = self.client.post(self.adres, {
            'dzien': self.jutro.isoformat(), 'akcja': 'odwolaj_lekcje', 'lekcja_id': self.lekcja.id,
        })
        self.assertEqual(r.status_code, 200, r.content[:200])
        self.lekcja.refresh_from_db()
        self.assertTrue(self.lekcja.odwolana)
        self.assertEqual(Zgloszenie.objects.count(), 0)


class TrwajacaLekcjaR19Tests(R19Baza):
    """Punkt 2: odwołanie lekcji trwającej jest blokowane — nawet dla szefa."""

    def setUp(self):
        super().setUp()
        self.client.force_login(self.szef)
        self.uczen = _uczen(self.nauczyciel)
        self.lekcja = Lekcja.objects.create(uczen=self.uczen, data=timezone.now() - timedelta(minutes=10))

    def test_odwolanie_trwajacej_zablokowane(self):
        r = self.client.post(self.adres, {
            'dzien': timezone.localdate().isoformat(), 'akcja': 'odwolaj_lekcje',
            'lekcja_id': self.lekcja.id,
        })
        self.assertEqual(r.status_code, 400)
        self.assertIn('właśnie trwa', r.json()['blad'])
        self.lekcja.refresh_from_db()
        self.assertFalse(self.lekcja.odwolana)

    def test_zgloszenie_odwolania_trwajacej_odrzucone(self):
        zg = Zgloszenie.objects.create(
            autor=self.szef, kategoria='zajęcia', tresc='odwołać',
            dane={'akcja': 'odwolaj_lekcje', 'nauczyciel_id': self.nauczyciel.id,
                  'dzien': timezone.localdate().isoformat(), 'lekcja_id': self.lekcja.id},
        )
        ok, msg = _zastosuj_zgloszenie(zg, kto=self.szef)
        self.assertFalse(ok)
        self.assertIn('właśnie trwa', msg)
        self.lekcja.refresh_from_db()
        self.assertFalse(self.lekcja.odwolana)


class NaleznoscPoLekcjiR19Tests(R19Baza):
    """Punkt 3: należność „po lekcji” dopiero PO zakończeniu lekcji (dziś)."""

    def test_lekcja_dzis_przyszla_nie_nalicza(self):
        if (timezone.now() + timedelta(hours=1)).date() != timezone.localdate():
            self.skipTest('za późno w nocy — lekcja „+1h” byłaby już jutro')
        uczen = _uczen(self.nauczyciel)
        u = ustawienia_platnosci(uczen)
        u.rodzaj = 'po_lekcji'
        u.cena_lekcji = Decimal('90')
        u.save()
        Lekcja.objects.create(uczen=uczen, data=timezone.now() + timedelta(hours=1))
        self.assertEqual(saldo_ucznia(uczen), Decimal('0'))

    def test_lekcja_dzis_zakonczona_nalicza(self):
        uczen = _uczen(self.nauczyciel)
        u = ustawienia_platnosci(uczen)
        u.rodzaj = 'po_lekcji'
        u.cena_lekcji = Decimal('90')
        u.save()
        Lekcja.objects.create(uczen=uczen, data=timezone.now() - timedelta(hours=2))
        self.assertEqual(saldo_ucznia(uczen), Decimal('90'))


class EtapOdwolanejR19Tests(R19Baza):
    """Punkt 4: odwołana przyszła lekcja → od razu „nie_odbyla” (bez czekania na termin)."""

    def test_odwolana_przyszla_lekcja_nie_odbyla(self):
        uczen = _uczen(self.nauczyciel)
        Lekcja.objects.create(uczen=uczen, odwolana=True, data=timezone.now() + timedelta(days=1))
        self.assertEqual(_etap_ucznia(uczen), 'nie_odbyla')

    def test_odwolana_przyszla_plus_nowa_umowiona_nowy(self):
        uczen = _uczen(self.nauczyciel)
        Lekcja.objects.create(uczen=uczen, odwolana=True, data=timezone.now() + timedelta(days=1))
        Lekcja.objects.create(uczen=uczen, odwolana=False, data=timezone.now() + timedelta(days=2))
        self.assertEqual(_etap_ucznia(uczen), 'nowy')


class TerminMinionyR19Tests(R19Baza):
    """Punkt 5: przesunięcie na miniony termin → „Ten termin już minął”."""

    def setUp(self):
        super().setUp()
        if timezone.localtime().time() <= time(6, 0):
            self.skipTest('przed 6:00 rano nie ma dziś jeszcze minionego terminu >= 6:00')
        self.client.force_login(self.szef)
        self.uczen = _uczen(self.nauczyciel)
        self.dzis = timezone.localdate()
        self.lekcja = Lekcja.objects.create(
            uczen=self.uczen, data=timezone.make_aware(datetime.combine(self.dzis, time(12, 0))))

    def test_przesun_na_miniony_termin_blad(self):
        r = self.client.post(self.adres, {
            'dzien': self.dzis.isoformat(), 'akcja': 'przesun_lekcje',
            'lekcja_id': self.lekcja.id,
            'nowy_dzien': self.dzis.isoformat(), 'nowa_godzina': '06:00',
        })
        self.assertEqual(r.status_code, 400)
        self.assertIn('już minął', r.json()['blad'])

    def test_zgloszenie_przesun_na_miniony_termin_blad(self):
        zg = Zgloszenie.objects.create(
            autor=self.szef, kategoria='zajęcia', tresc='przesuń',
            dane={'akcja': 'przesun_lekcje', 'nauczyciel_id': self.nauczyciel.id,
                  'dzien': self.dzis.isoformat(), 'lekcja_id': self.lekcja.id,
                  'nowy_dzien': self.dzis.isoformat(), 'nowa_godzina': '06:00'},
        )
        ok, msg = _zastosuj_zgloszenie(zg, kto=self.szef)
        self.assertFalse(ok)
        self.assertIn('już minął', msg)


class DuplikatR19Tests(R19Baza):
    """Punkt 6: ostrzeżenie wskazuje ucznia o tym samym imię+nazwisko, nie rodzeństwo."""

    def test_ten_sam_uczen_po_imie_nazwisko(self):
        _uczen(self.nauczyciel, imie_ucznia='Nocny', nazwisko_rodzica='Nx002', telefon_glowny='600000002')
        _uczen(self.nauczyciel, imie_ucznia='Nocna', nazwisko_rodzica='Nx100', telefon_glowny='600000002')
        msgs = _ostrzez_duplikat('Nocny', 'Nx002', '600000002', '')
        self.assertEqual(len(msgs), 1)
        self.assertIn('Nocny Nx002', msgs[0])
        self.assertNotIn('Nx100', msgs[0])

    def test_tylko_telefon_wskazuje_rodzenstwo(self):
        _uczen(self.nauczyciel, imie_ucznia='Nocna', nazwisko_rodzica='Nx100', telefon_glowny='600000002')
        msgs = _ostrzez_duplikat('Inny', 'Uczen', '600000002', '')
        self.assertEqual(len(msgs), 1)
        self.assertIn('Nx100', msgs[0])
        self.assertIn('rodzeństw', msgs[0])


class OstatniaLekcjaFaktycznaR19Tests(R19Baza):
    """Punkt 7: „ostatnia lekcja” w Mój tydzień = faktycznie ostatni wolny slot dnia."""

    def test_ostatnia_z_wolnych_godzin(self):
        dzien = self.jutro
        Dostepnosc.objects.create(
            nauczyciel=self.nauczyciel, data_od=dzien, data_do=dzien,
            godzina_od=time(8, 0), godzina_do=time(16, 0))
        uczen = _uczen(self.nauczyciel)
        Lekcja.objects.create(uczen=uczen, data=timezone.make_aware(datetime.combine(dzien, time(8, 0))))
        self.client.force_login(self.szef)
        r = self.client.get(f'/moj-tydzien/{self.nauczyciel.id}/',
                            {'rok': dzien.year, 'miesiac': dzien.month, 'dzien': dzien.day})
        self.assertEqual(r.status_code, 200)
        dni = {d['data']: d for d in r.context['dni']}
        zakresy = dni[dzien]['zakresy']
        self.assertEqual(len(zakresy), 1)
        wolne = wolne_godziny_nauczyciela(self.nauczyciel, dzien)
        w_zakresie = [h for h in wolne if time(8, 0) <= datetime.strptime(h, '%H:%M').time() < time(16, 0)]
        self.assertTrue(w_zakresie)
        self.assertEqual(zakresy[0]['ostatnia'], w_zakresie[-1])
        self.assertEqual(
            zakresy[0]['koniec'],
            (datetime.combine(dzien, datetime.strptime(w_zakresie[-1], '%H:%M').time())
             + timedelta(minutes=60)).strftime('%H:%M'),
        )


class TytulyBezLiterowkiR19Tests(R19Baza):
    """Punkt 8: w tytułach stron „Nowoczesne Korepetycje” (bez literówki)."""

    def test_strona_403_bez_literowki(self):
        setter = Pracownik.objects.create_user('setter', 's@f.pl', 'Sup3rHaslo!')
        self.client.force_login(setter)
        r = self.client.get('/zgloszenia/')
        self.assertEqual(r.status_code, 403)
        tresc = r.content.decode('utf-8')
        self.assertNotIn('Korepetycjecje', tresc)
        self.assertIn('Nowoczesne Korepetycje', tresc)

    def test_logowanie_bez_literowki(self):
        r = self.client.get('/')
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, 'Korepetycjecje')
        self.assertContains(r, 'Nowoczesne Korepetycje')


class PrzejdzDoDniaR19Tests(R19Baza):
    """Punkt 9: zgłoszenie „usuń zakres” ma przycisk „Przejdź do dnia”."""

    def test_link_do_dnia_w_zgloszeniu(self):
        Zgloszenie.objects.create(
            autor=self.szef, kategoria='zajęcia', tresc='usuń zakres 08:00–12:00',
            dane={'akcja': 'usun_zakres', 'nauczyciel_id': self.nauczyciel.id,
                  'dzien': '2026-12-20', 'od': '08:00', 'do': '12:00'},
        )
        self.client.force_login(self.szef)
        r = self.client.get('/zgloszenia/')
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, f'/moj-tydzien/{self.nauczyciel.id}/?rok=2026')
        self.assertContains(r, 'miesiac=12')
        self.assertContains(r, 'dzien=20')
        self.assertContains(r, 'Przejdź do dnia')