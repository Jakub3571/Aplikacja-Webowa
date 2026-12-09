# -*- coding: utf-8 -*-
"""Runda 2 raportu (30.11 wieczór): testy regresyjne dla błędów 21–31 + „Drobne”.

Krytyczne:
21. usun_caly_zakres usuwa tylko TEN dzień tygodnia (obie ścieżki: szef + zgłoszenie);
22. zmiana rodzaju płatności NIE dolicza „reszty miesiąca” automatycznie;
23. formularz po lekcji tylko PO zakończeniu lekcji.
Ważne:
24/25. „umów ponownie” przesuwa tę samą lekcję; przywrócenie odwołanej przez K = zgłoszenie;
26. setter nie nadpisuje odpowiedzi korepetytora;
27. dezaktywacja K z przyszłymi lekcjami — blokada + lista;
28. archiwizacja odwołuje przyszłe lekcje, dług zostaje na liście przeterminowanych;
29. zgłoszenie przesunięcia zawiera wybrany dzień/godzinę, błędna godzina nie tworzy zgłoszenia;
30. stawki prowizji „zamykane” per miesiąc (snapshot);
31. import bankowy: duplikaty po numerze operacji, walidacja kwoty wpłaty, ujemne kwoty.
"""
import io
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from django.contrib.messages import get_messages
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.utils import timezone

from .import_bankowy import parsuj_csv, sugestie_uczniow
from .models import (
    Dostepnosc, Lekcja, Naleznosc, Nauczyciel, OcenaLekcji, Pracownik,
    PrzedmiotNauczyciela, StawkiProwizjiMiesiaca, Uczen, UstawieniaPlatnosci,
    UstawieniaProwizji, Wplata, Zgloszenie,
)
from .platnosci import przeterminowane, saldo_ucznia
from .views import _rozliczenia_za_miesiac, _zastosuj_zgloszenie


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


def _slot(nauczyciel, dzien, godz, cykliczny=True):
    return Dostepnosc.objects.create(
        nauczyciel=nauczyciel, data_od=dzien, data_do=dzien,
        godzina_od=godz, godzina_do=(datetime.combine(dzien, godz) + timedelta(minutes=30)).time(),
        cykliczny=cykliczny, cykliczny_okres=1,
    )


class Runda2Bazowa(TestCase):
    def setUp(self):
        self.szef = Pracownik.objects.create_superuser('admin', 'a@f.pl', 'Sup3rHaslo!')
        self.setter = Pracownik.objects.create_user('setter', 's@f.pl', 'Sup3rHaslo!')
        self.nauczyciel = Nauczyciel.objects.create(imie='Anna', nazwisko='Kowalska', email='anna@k.pl')
        self.tutor = Pracownik.objects.create_user('anna', 'anna2@f.pl', 'Sup3rHaslo!', nauczyciel=self.nauczyciel)
        PrzedmiotNauczyciela.objects.create(nauczyciel=self.nauczyciel, przedmiot='matematyka', poziom='podstawowka', stawka=Decimal('100'))
        self.adres = f'/nauczyciele/{self.nauczyciel.id}/kalendarz/dane/'


class UsunCalyZakresTylkoTenDzienTests(Runda2Bazowa):
    """#21: 🗑️ przy cyklicznym zakresie usuwa tylko TEN dzień tygodnia, nie pozostałe."""

    def setUp(self):
        super().setUp()
        # środy i wtorki 14:00–16:00 cyklicznie od 07.10.2026 do 31.08.2027
        d = date(2026, 10, 6)
        while d <= date(2027, 8, 31):
            if d.weekday() in (1, 2):  # wtorek, środa
                for godz in (time(14, 0), time(14, 30), time(15, 0), time(15, 30)):
                    _slot(self.nauczyciel, d, godz)
            d += timedelta(days=1)

    def test_szef_usuwa_tylko_srody_od_dnia_w_przod(self):
        self.client.force_login(self.szef)
        r = self.client.post(self.adres, {'dzien': '2026-10-14', 'akcja': 'usun_caly_zakres', 'od': '14:00', 'do': '16:00'})
        self.assertEqual(r.status_code, 200)
        # środy od 14.10 w przód zniknęły...
        self.assertFalse(Dostepnosc.objects.filter(nauczyciel=self.nauczyciel, data_od__gte=date(2026, 10, 14), data_od__week_day=4).exists())
        # ...a wtorki 14:00–16:00 zostały nietknięte (także po 14.10)
        self.assertTrue(Dostepnosc.objects.filter(
            nauczyciel=self.nauczyciel, data_od__gte=date(2026, 10, 14), data_od__week_day=3,
            godzina_od=time(14, 0),
        ).exists())
        # środa PRZED 14.10 też zostaje
        self.assertEqual(Dostepnosc.objects.filter(nauczyciel=self.nauczyciel, data_od=date(2026, 10, 7)).count(), 4)

    def test_zgloszenie_usun_caly_zakres_tez_tylko_ten_dzien_tygodnia(self):
        zg = Zgloszenie.objects.create(
            autor=self.tutor, kategoria='zajęcia', tresc='x', strona='/moj-tydzien/',
            dane={'akcja': 'usun_caly_zakres', 'nauczyciel_id': self.nauczyciel.id,
                  'dzien': '2026-10-14', 'od': '14:00', 'do': '16:00'},
        )
        ok, _ = _zastosuj_zgloszenie(zg, kto=self.szef)
        self.assertTrue(ok)
        self.assertFalse(Dostepnosc.objects.filter(nauczyciel=self.nauczyciel, data_od__gte=date(2026, 10, 14), data_od__week_day=4).exists())
        self.assertTrue(Dostepnosc.objects.filter(
            nauczyciel=self.nauczyciel, data_od__gte=date(2026, 10, 14), data_od__week_day=3,
        ).exists())


class OcenaLekcjiPoZakonczeniuTests(Runda2Bazowa):
    """#23: formularz „odbyła się” tylko PO zakończeniu lekcji."""

    def test_korepetytor_nie_wypelni_przyszlej_lekcji(self):
        uczen = _uczen()
        lekcja = Lekcja.objects.create(uczen=uczen, data=timezone.now() + timedelta(days=2))
        self.client.force_login(self.tutor)
        r = self.client.get(f'/lekcja/{lekcja.id}/ocena/')
        self.assertEqual(r.status_code, 302)  # redirect z komunikatem
        r = self.client.post(f'/lekcja/{lekcja.id}/ocena/', {'odbyla_sie': 'tak', 'temat': 'x', 'skupienie': '5', 'zadanie_domowe': '-'})
        self.assertEqual(r.status_code, 302)
        self.assertFalse(OcenaLekcji.objects.filter(lekcja=lekcja).exists())

    def test_po_zakonczeniu_lekcji_mozna(self):
        uczen = _uczen()
        lekcja = Lekcja.objects.create(uczen=uczen, data=timezone.now() - timedelta(hours=2))
        self.client.force_login(self.tutor)
        r = self.client.post(f'/lekcja/{lekcja.id}/ocena/', {'odbyla_sie': 'tak', 'temat': 'ułamki', 'skupienie': '5', 'zadanie_domowe': '-', 'dobrze_poszlo': '-', 'nie_poszlo': '-'})
        self.assertEqual(r.status_code, 302)
        self.assertTrue(OcenaLekcji.objects.filter(lekcja=lekcja, odbyla_sie=True).exists())


class SetterNieNadpisujeKorepetytoraTests(Runda2Bazowa):
    """#26: gdy K już zaznaczył „nie odbyła się”, przycisk settera nic nie zmienia."""

    def test_setter_nie_nadpisuje_odpowiedzi_k(self):
        uczen = _uczen(umowil=self.setter)
        lekcja = Lekcja.objects.create(uczen=uczen, data=timezone.now() - timedelta(hours=3))
        OcenaLekcji.objects.create(lekcja=lekcja, odbyla_sie=False, powod_nieodbycia='uczen_nie_przyszedl', wypelnil=self.tutor)
        self.client.force_login(self.setter)
        r = self.client.post('/lekcje/', {'akcja': 'setter_odbyla', 'lekcja_id': lekcja.id}, follow=True)
        self.assertContains(r, 'Korepetytor już zaznaczył')
        ocena = OcenaLekcji.objects.get(lekcja=lekcja)
        self.assertFalse(ocena.odbyla_sie)
        self.assertEqual(ocena.powod_nieodbycia, 'uczen_nie_przyszedl')


class DezaktywacjaKorepetytoraTests(Runda2Bazowa):
    """#27: dezaktywacja K z przyszłymi lekcjami jest blokowana + pokazuje listę."""

    def test_blokada_gdy_przyszle_lekcje(self):
        uczen = _uczen()
        Lekcja.objects.create(uczen=uczen, data=timezone.now() + timedelta(days=3))
        self.client.force_login(self.szef)
        r = self.client.get(f'/uzytkownicy/{self.tutor.id}/konto/')
        self.assertContains(r, 'przyszłych lekcji')
        r = self.client.post(f'/uzytkownicy/{self.tutor.id}/konto/', follow=True)
        self.assertContains(r, 'przepnij uczniów')
        self.tutor.refresh_from_db()
        self.assertTrue(self.tutor.is_active)
        self.nauczyciel.refresh_from_db()
        self.assertTrue(self.nauczyciel.aktywny)

    def test_bez_lekcji_dezaktywacja_dziala(self):
        self.client.force_login(self.szef)
        self.client.post(f'/uzytkownicy/{self.tutor.id}/konto/')
        self.tutor.refresh_from_db()
        self.assertFalse(self.tutor.is_active)

    def test_zakoncz_wspolprace_tez_blokuje(self):
        uczen = _uczen()
        Lekcja.objects.create(uczen=uczen, data=timezone.now() + timedelta(days=3))
        self.client.force_login(self.szef)
        self.client.post(f'/nauczyciele/{self.nauczyciel.id}/zakoncz-wspolprace/', follow=True)
        self.nauczyciel.refresh_from_db()
        self.assertTrue(self.nauczyciel.aktywny)


class ArchiwizacjaOdwolujeLekcjeTests(Runda2Bazowa):
    """#28: archiwizacja odwołuje przyszłe lekcje; dług zostaje na liście przeterminowanych."""

    def test_zakoncz_ucznia_odwoluje_przyszle_lekcje(self):
        uczen = _uczen()
        przeszla = Lekcja.objects.create(uczen=uczen, data=timezone.now() - timedelta(days=1))
        przyszla = Lekcja.objects.create(uczen=uczen, data=timezone.now() + timedelta(days=3))
        self.client.force_login(self.szef)
        self.client.post(f'/uczniowie/{uczen.id}/zakoncz/', {'powod_archiwum': 'cena'}, follow=True)
        uczen.refresh_from_db()
        self.assertTrue(uczen.zakonczona)
        przeszla.refresh_from_db()
        przyszla.refresh_from_db()
        self.assertFalse(przeszla.odwolana)
        self.assertTrue(przyszla.odwolana)

    def test_dlug_zarchiwizowanego_na_liscie_przeterminowanych(self):
        uczen = _uczen()
        Lekcja.objects.create(uczen=uczen, data=timezone.now() - timedelta(days=3))  # winien 90, termin minął
        uczen.zakonczona = True
        uczen.save(update_fields=['zakonczona'])
        wynik = przeterminowane()
        self.assertTrue(any(w['uczen'].id == uczen.id and w['kwota'] == Decimal('90') for w in wynik))

    def test_powod_inne_wymaga_dopisku(self):
        uczen = _uczen()
        self.client.force_login(self.szef)
        r = self.client.post(f'/uczniowie/{uczen.id}/zakoncz/', {'powod_archiwum': 'inne', 'powod_archiwum_inne': ''}, follow=True)
        self.assertContains(r, 'dopisek')
        uczen.refresh_from_db()
        self.assertFalse(uczen.zakonczona)


class PrzesunZgloszenieTests(Runda2Bazowa):
    """#29: zgłoszenie przesunięcia zawiera dzień+godzinę; błędna godzina (25:00) nie tworzy zgłoszenia."""

    def setUp(self):
        super().setUp()
        self.uczen = _uczen()
        self.lekcja = Lekcja.objects.create(uczen=self.uczen, data=timezone.make_aware(datetime(2026, 10, 14, 14, 0)))
        _slot(self.nauczyciel, date(2026, 10, 14), time(14, 0))
        _slot(self.nauczyciel, date(2026, 10, 15), time(14, 0))
        Dostepnosc.objects.filter(nauczyciel=self.nauczyciel).update(godzina_do=time(15, 0))
    def test_badelna_godzina_25_00_nie_tworzy_zgloszenia(self):
        self.client.force_login(self.tutor)
        r = self.client.post(self.adres, {
            'dzien': '2026-10-14', 'akcja': 'przesun_lekcje', 'lekcja_id': self.lekcja.id,
            'nowy_dzien': '2026-10-15', 'nowa_godzina': '25:00',
        })
        self.assertEqual(r.status_code, 400)
        self.assertEqual(Zgloszenie.objects.count(), 0)

NOWE:
    def test_zgloszenie_zawiera_wybrany_termin(self):
        dzis = timezone.localdate()
        pon = dzis + timedelta(days=(7 - dzis.weekday()) % 7 or 7)  # przyszły poniedziałek
        wt = pon + timedelta(days=1)
        lekcja = Lekcja.objects.create(uczen=self.uczen, data=timezone.make_aware(datetime.combine(pon, time(14, 0))))
        _slot(self.nauczyciel, wt, time(14, 0))
        Dostepnosc.objects.filter(nauczyciel=self.nauczyciel, data_od=wt).update(godzina_do=time(15, 0))
        self.client.force_login(self.tutor)
        r = self.client.post(self.adres, {
            'dzien': pon.isoformat(), 'akcja': 'przesun_lekcje', 'lekcja_id': lekcja.id,
            'nowy_dzien': wt.isoformat(), 'nowa_godzina': '14:00',
        })
        self.assertEqual(r.status_code, 403)
        zg = Zgloszenie.objects.get(autor=self.tutor)
        self.assertEqual(zg.dane.get('nowy_dzien'), wt.isoformat())
        self.assertEqual(zg.dane.get('nowa_godzina'), '14:00')
        self.assertIn(f'{wt:%d.%m.%Y}', zg.tresc)
        self.assertIn('14:00', zg.tresc)
        ok, komunikat = _zastosuj_zgloszenie(zg, kto=self.szef)
        self.assertTrue(ok)
        lekcja.refresh_from_db()
        self.assertEqual(timezone.localtime(lekcja.data).date(), wt)

    def test_przywroc_odwolanej_przez_k_to_zgloszenie(self):
        # #25: K nie może sam przywrócić odwołanej lekcji — leci zgłoszenie
        self.lekcja.odwolana = True
        self.lekcja.save(update_fields=['odwolana'])
        self.client.force_login(self.tutor)
        r = self.client.post(self.adres, {'dzien': '2026-10-14', 'akcja': 'przywroc_lekcje', 'lekcja_id': self.lekcja.id})
        self.assertEqual(r.status_code, 403)
        self.lekcja.refresh_from_db()
        self.assertTrue(self.lekcja.odwolana)
        self.assertEqual(Zgloszenie.objects.filter(autor=self.tutor, dane__akcja='przywroc_lekcje').count(), 1)


class StawkiProwizjiSnapshotTests(Runda2Bazowa):
    """#30: zmiana stawek nie zmienia raportu za zamknięty miesiąc."""

    def test_zamkniety_miesiac_ma_snapshot(self):
        uczen = _uczen(umowil=self.setter)
        # pierwsza odbyta lekcja z feedbackiem w zeszłym miesiącu
        teraz = timezone.now()
        zeszly = (teraz.replace(day=1) - timedelta(days=1))
        lekcja = Lekcja.objects.create(uczen=uczen, data=timezone.make_aware(datetime.combine(zeszly, time(10, 0))))
        OcenaLekcji.objects.create(lekcja=lekcja, odbyla_sie=True, temat='x', skupienie=5, zadanie_domowe='-')
        self.client.force_login(self.szef)
        # pierwszy raport za zeszły miesiąc „zamyka” go (snapshot 50/10)
        self.client.get(f'/platnosci/raport-rozliczen/?rok={zeszly.year}&miesiac={zeszly.month}')
        self.assertTrue(StawkiProwizjiMiesiaca.objects.filter(rok=zeszly.year, miesiac=zeszly.month).exists())
        # zmiana stawek w ustawieniach
        self.client.post('/ustawienia/', {'zapisz_prowizje': '1', 'prowizja_pierwsza_lekcja': '70', 'prowizja_fanpage': '20'})
        # raport za zamknięty miesiąc nadal liczy ze starych stawek (50)
        _, prowizje, stawki = _rozliczenia_za_miesiac(zeszly.year, zeszly.month, list(Uczen.objects.all()))
        self.assertEqual(stawki.prowizja_pierwsza_lekcja, Decimal('50'))
        self.assertEqual(prowizje[0]['prowizja'], Decimal('50'))
        # bieżący miesiąc liczy z nowych stawek (bez snapshotu)
        _, _, stawki2 = _rozliczenia_za_miesiac(teraz.year, teraz.month, list(Uczen.objects.all()))
        self.assertEqual(stawki2.prowizja_pierwsza_lekcja, Decimal('70'))

    def test_ujemna_prowizja_odrzucona(self):
        self.client.force_login(self.szef)
        self.client.post('/ustawienia/', {'zapisz_prowizje': '1', 'prowizja_pierwsza_lekcja': '-50', 'prowizja_fanpage': '10'})
        ust = UstawieniaProwizji.objects.get()
        self.assertEqual(ust.prowizja_pierwsza_lekcja, Decimal('50'))


class ImportBankowyRunda2Tests(Runda2Bazowa):
    """#31: duplikaty po numerze operacji; walidacja kwoty; sugestie nie łapią wszystkiego."""

    def test_dwie_identyczne_wplaty_z_roznymi_numerami_operacji(self):
        csv_txt = (
            "Data;Kwota;Tytuł;Nadawca;Numer operacji\r\n"
            "27.11.2026;90,00;R2 U3 Utest 27.11;MAMA U3;111\r\n"
            "27.11.2026;90,00;R2 U3 Utest 27.11;MAMA U3;222\r\n"
        )
        wiersze, _ = parsuj_csv(io.BytesIO(csv_txt.encode('utf-8')))
        self.assertEqual(len(wiersze), 2)
        self.assertNotEqual(wiersze[0]['hash'], wiersze[1]['hash'])
        self.client.force_login(self.szef)
        self.client.post('/platnosci/import-bank/', {
            'upload': '1',
            'plik': SimpleUploadedFile('h.csv', csv_txt.encode('utf-8'), content_type='text/csv'),
        }, follow=True)
        self.assertEqual(Wplata.objects.count(), 2)

    def test_ponowny_import_tego_samego_pliku_dalej_duplikat(self):
        csv_txt = "Data;Kwota;Tytuł;Nadawca;Numer operacji\r\n27.11.2026;90,00;BLIK;MAMA;111\r\n"
        self.client.force_login(self.szef)
        for _ in range(2):
            self.client.post('/platnosci/import-bank/', {
                'upload': '1',
                'plik': SimpleUploadedFile('h.csv', csv_txt.encode('utf-8'), content_type='text/csv'),
            }, follow=True)
        self.assertEqual(Wplata.objects.count(), 1)

    def test_plik_nie_csv_daje_czytelny_komunikat(self):
        self.client.force_login(self.szef)
        r = self.client.post('/platnosci/import-bank/', {
            'upload': '1',
            'plik': SimpleUploadedFile('h.bin', b'\x00\x01\x02 binary', content_type='application/octet-stream'),
        }, follow=True)
        self.assertContains(r, 'nie wygląda na CSV')

    def test_zaplacono_czesciowo_1e3_i_8_cyfr_odrzucone(self):
        uczen = _uczen()
        url = f'/platnosci/uczen/{uczen.id}/'
        self.client.force_login(self.szef)
        for zla in ('1e3', '12345678', 'abc', '-50'):
            self.client.post(url, {'zaplacono_czesciowo': '1', 'kwota': zla})
            self.assertFalse(Wplata.objects.filter(uczen=uczen).exists(), f'kwota {zla} nie powinna przejść')
        self.client.post(url, {'zaplacono_czesciowo': '1', 'kwota': '70'})
        self.assertEqual(Wplata.objects.filter(uczen=uczen).count(), 1)

    def test_sugestie_nie_lapia_wszystkich(self):
        u1 = _uczen(imie_ucznia='R2', nazwisko_rodzica='U3 Utest', rodzic='Rodzic Utest')
        u2 = _uczen(imie_ucznia='R2', nazwisko_rodzica='U5 Inny', rodzic='Rodzic Inny', email_glowny='i@f.pl', telefon_glowny='600999')
        sug = sugestie_uczniow('R2 U3 Utest 27.11', 'MAMA U3')
        self.assertIn(u1, sug)
        self.assertNotIn(u2, sug)


class DrobneRunda2Tests(Runda2Bazowa):
    """Drobne: zakres w przeszłości / o 23:00, link Meet, dodatkowa lekcja, stawka 0, żalenie."""

    def test_zakres_w_przeszlosci_odrzucony(self):
        self.client.force_login(self.tutor)
        wczoraj = (timezone.localdate() - timedelta(days=1)).isoformat()
        r = self.client.post(self.adres, {'dzien': wczoraj, 'akcja': 'zaznacz_zakres', 'od': '14:00', 'do': '16:00'})
        self.assertEqual(r.status_code, 400)
        self.assertIn('przeszłości', r.json()['blad'])

    def test_zakres_od_23_odrzucony(self):
        self.client.force_login(self.tutor)
        jutro = (timezone.localdate() + timedelta(days=1)).isoformat()
        r = self.client.post(self.adres, {'dzien': jutro, 'akcja': 'zaznacz_zakres', 'od': '23:00', 'do': '23:30'})
        self.assertEqual(r.status_code, 400)

    def test_link_meet_wymaga_meet_google_com(self):
        self.client.force_login(self.tutor)
        dzis = timezone.localdate().isoformat()
        r = self.client.post(self.adres, {'dzien': dzis, 'akcja': 'zapisz_link', 'link_meet': 'https://zoom.us/j/123'})
        self.assertEqual(r.status_code, 400)
        r = self.client.post(self.adres, {'dzien': dzis, 'akcja': 'zapisz_link', 'link_meet': 'https://meet.google.com/abc-defg-hij'})
        self.assertEqual(r.status_code, 200)
        self.nauczyciel.refresh_from_db()
        self.assertEqual(self.nauczyciel.link_meet, 'https://meet.google.com/abc-defg-hij')

    def test_dodatkowa_lekcja_dwuklik_i_zawieszony(self):
        uczen = _uczen()
        url = f'/platnosci/uczen/{uczen.id}/'
        self.client.force_login(self.szef)
        self.client.post(url, {'dodatkowa_lekcja': '1'})
        self.client.post(url, {'dodatkowa_lekcja': '1'})  # dwuklik
        self.assertEqual(Naleznosc.objects.filter(uczen=uczen, zrodlo='dodatkowa').count(), 1)
        uczen.zawieszona = True
        uczen.save(update_fields=['zawieszona'])
        self.client.post(url, {'dodatkowa_lekcja': '1'})
        self.assertEqual(Naleznosc.objects.filter(uczen=uczen, zrodlo='dodatkowa').count(), 1)

    def test_stawka_zero_i_duplikat_przedmiotu(self):
        self.client.force_login(self.szef)
        url = f'/uzytkownicy/{self.tutor.id}/edytuj/'
        r = self.client.post(url, {'dodaj_przedmiot': '1', 'przedmiot': 'fizyka', 'poziom': 'podstawowka', 'stawka': '0'}, follow=True)
        self.assertContains(r, 'większą od 0')
        self.assertFalse(PrzedmiotNauczyciela.objects.filter(nauczyciel=self.nauczyciel, przedmiot='fizyka').exists())
        # ten sam przedmiot+poziom (już z setUp, stawka 100) z inną stawką — ostrzeżenie o nadpisaniu
        r = self.client.post(url, {'dodaj_przedmiot': '1', 'przedmiot': 'matematyka', 'poziom': 'podstawowka', 'stawka': '120'}, follow=True)
        self.assertContains(r, 'nadpisano')
        self.assertEqual(PrzedmiotNauczyciela.objects.filter(nauczyciel=self.nauczyciel, przedmiot='matematyka', poziom='podstawowka').count(), 1)

    def test_przedmioty_z_poziomami(self):
        from .models import PrzedmiotUcznia
        uczen = _uczen(przedmiot='matematyka', poziom='podstawówka')
        PrzedmiotUcznia.objects.create(uczen=uczen, przedmiot='fizyka', poziom='średnia rozszerzenie', korepetytor='Anna Kowalska')
        self.assertEqual(uczen.przedmioty_z_poziomami(), 'matematyka (podstawówka), fizyka (średnia rozszerzenie)')

    def test_zazalenie_zostaje_na_stronie_i_blad_keep_tekst(self):
        self.client.force_login(self.tutor)
        r = self.client.post('/zazalenia/', {'kategoria': 'aplikacja', 'notatka': 'test zgłoszenia', 'strona': '/moj-tydzien/'}, follow=False)
        self.assertEqual(r.status_code, 302)
        self.assertEqual(r.url, '/moj-tydzien/')
        self.assertEqual(Zgloszenie.objects.count(), 1)
        # błąd walidacji (zła kategoria, ale tekst wpisany) — wraca na tę samą stronę i zachowuje szkic
        r = self.client.post('/zazalenia/', {'kategoria': 'zla', 'notatka': 'test zgłoszenia 2', 'strona': '/moj-tydzien/'}, follow=False)
        self.assertEqual(r.url, '/moj-tydzien/')
        self.assertEqual(Zgloszenie.objects.count(), 1)
        r = self.client.get('/moj-tydzien/')
        self.assertContains(r, 'test zgłoszenia 2')  # szkic wraca do pola notatki


class UmowKolejnaInnyPrzedmiotTests(Runda2Bazowa):
    """Drobne: K od innego przedmiotu → komunikat „nie uczy tego przedmiotu”."""

    def test_komunikat_nie_uczy_przedmiotu(self):
        inny = Nauczyciel.objects.create(imie='Piotr', nazwisko='Fizyk', email='p@f.pl')
        PrzedmiotNauczyciela.objects.create(nauczyciel=inny, przedmiot='fizyka', poziom='podstawowka', stawka=Decimal('100'))
        _slot(inny, date.today() + timedelta(days=3), time(16, 0))
        uczen = _uczen(umowil=self.setter, przedmiot='matematyka', poziom='podstawówka')
        self.client.force_login(self.setter)
        dzien = date.today() + timedelta(days=3)
        r = self.client.post('/lekcje/', {
            'akcja': 'umow_kolejna', 'uczen_id': uczen.id,
            'data': dzien.isoformat(), 'godzina': '16:00', 'korepetytor': 'Piotr Fizyk',
        }, follow=True)
        self.assertContains(r, 'nie uczy przedmiotu')
        self.assertFalse(Lekcja.objects.filter(uczen=uczen, data__date=dzien).exists())