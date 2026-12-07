# -*- coding: utf-8 -*-
"""Lista szefa runda 6 MNIEJSZE (8-18): loginy kont, kwoty (format + „Na pewno?”),
telefon-ostrzeżenie, komunikaty oceny, link Meet https, wersja edycji ucznia,
gramatyka walidatora hasła, odwołanie minionej lekcji, puste „＋ Dodaj lekcję”."""
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from konta.forms import FormularzUstawienPlatnosci, FormularzUstawienProwizji, FormularzUzytkownika
from konta.models import (
    Dostepnosc, Lekcja, Nauczyciel, OcenaLekcji, Pracownik, PrzedmiotNauczyciela,
    UstawieniaPlatnosci, UstawieniaProwizji, Uczen, Wplata,
)


def _uczen(**kw):
    bazowe = dict(
        pierwsza_lekcja=timezone.make_aware(datetime(2026, 12, 7, 16, 10)),
        przedmiot='matematyka', poziom='podstawowka', szkola='SP 1',
        imie_ucznia='Kasia', nazwisko_rodzica='Nowak', rodzic='Ewa Nowak',
        telefon_glowny='600111222', email_glowny='e@f.pl', telefon_dodatkowy='',
        korepetytor='Anna Kowalska', kto_umowil='szef',
    )
    bazowe.update(kw)
    return Uczen.objects.create(**bazowe)


class BazaM(TestCase):
    def setUp(self):
        self.szef = Pracownik.objects.create_superuser('admin', 'a@f.pl', 'Sup3rHaslo!')
        self.nauczyciel = Nauczyciel.objects.create(
            imie='Anna', nazwisko='Kowalska', email='anna@k.pl', aktywny=True, stawka=Decimal('40'),
        )
        self.tutor = Pracownik.objects.create_user('anna', 'anna2@k.pl', 'Sup3rHaslo!', nauczyciel=self.nauczyciel)
        PrzedmiotNauczyciela.objects.create(
            nauczyciel=self.nauczyciel, przedmiot='matematyka', poziom='podstawowka', stawka=Decimal('40'),
        )
        self.uczen = _uczen()
        self.lekcja = Lekcja.objects.create(uczen=self.uczen, data=timezone.make_aware(datetime(2026, 12, 7, 16, 10)))
        dzien = date(2026, 12, 7)
        Dostepnosc.objects.create(
            nauczyciel=self.nauczyciel, data_od=dzien, data_do=dzien,
            godzina_od=time(14, 0), godzina_do=time(18, 0),
        )
        self.adres = f'/nauczyciele/{self.nauczyciel.id}/kalendarz/dane/'


class KontaWalidacjaTests(TestCase):
    def _form(self, username, first='Jan', last='Kowalski'):
        return FormularzUzytkownika(data={
            'rola': 'pracownik', 'username': username, 'first_name': first, 'last_name': last,
            'email': '', 'telefon': '', 'haslo1': 'Sup3rHaslo!', 'haslo2': 'Sup3rHaslo!',
            'discord_webhook_url': '',
        })

    def test_login_z_polskimi_znakami_odrzucony(self):
        f = self._form('claude-żółw')
        self.assertFalse(f.is_valid())
        self.assertIn('login', str(f.errors).lower())

    def test_login_rozniacy_sie_wielkoscia_liter_odrzucony(self):
        Pracownik.objects.create_user('claude-setter', 'c@f.pl', 'Sup3rHaslo!')
        f = self._form('Claude-Setter')
        self.assertFalse(f.is_valid())
        self.assertIn('już istnieje', str(f.errors))

    def test_brak_imienia_lub_nazwiska_odrzucony(self):
        self.assertFalse(self._form('nowy1', first='', last='Kowalski').is_valid())
        self.assertFalse(self._form('nowy2', first='Jan', last='').is_valid())

    def test_duza_stawka_wymaga_potwierdzenia(self):
        from django.http import QueryDict
        def qd(potwierdzam=False):
            q = QueryDict('', mutable=True)
            q.update({'rola': 'nauczyciel', 'username': 'k9999', 'first_name': 'K', 'last_name': 'L',
                      'email': 'k9@f.pl', 'telefon': '', 'haslo1': 'Sup3rHaslo!', 'haslo2': 'Sup3rHaslo!',
                      'discord_webhook_url': ''})
            q.setlist('w_przedmiot', ['matematyka'])
            q.setlist('w_poziom', ['podstawowka'])
            q.setlist('w_stawka', ['9999'])
            if potwierdzam:
                q['potwierdzam_stawka'] = '1'
            return q
        f = FormularzUzytkownika(qd())
        self.assertFalse(f.is_valid())
        self.assertIn('Na pewno tyle', str(f.errors))
        f2 = FormularzUzytkownika(qd(potwierdzam=True))
        self.assertTrue(f2.is_valid(), f2.errors)


class KwotyTests(BazaM):
    def test_prowizja_przecinek_przechodzi(self):
        f = FormularzUstawienProwizji({'prowizja_pierwsza_lekcja': '50,5', 'prowizja_fanpage': '10'})
        self.assertTrue(f.is_valid(), f.errors)
        self.assertEqual(f.cleaned_data['prowizja_pierwsza_lekcja'], Decimal('50.5'))

    def test_kwota_okresu_spacja_i_przecinek(self):
        u = UstawieniaPlatnosci.objects.create(uczen=self.uczen, rodzaj='miesieczna', kwota_okresu=Decimal('500'), termin_dzien=10, cena_lekcji=Decimal('90'), cena_dodatkowej=Decimal('90'))
        f = FormularzUstawienPlatnosci({
            'rodzaj': 'miesieczna', 'kwota_okresu': '1 200,50', 'termin_dzien': '10',
            'cena_lekcji': '90', 'cena_dodatkowej': '90', 'reszta_miesiaca': '',
        }, instance=u)
        self.assertTrue(f.is_valid(), f.errors)
        self.assertEqual(f.cleaned_data['kwota_okresu'], Decimal('1200.50'))

    def test_wplata_ze_spacja_zapisuje_sie(self):
        self.client.force_login(self.szef)
        self.client.post(f'/platnosci/uczen/{self.uczen.id}/', {'zaplacono_czesciowo': '1', 'kwota': '1 000', 'tytul': 'test'}, follow=True)
        self.assertTrue(Wplata.objects.filter(uczen=self.uczen, kwota=Decimal('1000')).exists())

    def test_duza_wplata_bez_potwierdzenia_nie_zapisuje(self):
        self.client.force_login(self.szef)
        r = self.client.post(f'/platnosci/uczen/{self.uczen.id}/', {'zaplacono_czesciowo': '1', 'kwota': '5000'}, follow=True)
        self.assertContains(r, 'Na pewno tyle')
        self.assertFalse(Wplata.objects.filter(uczen=self.uczen, kwota=Decimal('5000')).exists())
        self.client.post(f'/platnosci/uczen/{self.uczen.id}/', {'zaplacono_czesciowo': '1', 'kwota': '5000', 'potwierdzam': '1'}, follow=True)
        self.assertTrue(Wplata.objects.filter(uczen=self.uczen, kwota=Decimal('5000')).exists())

    def test_duza_kwota_okresu_wymaga_potwierdzenia(self):
        UstawieniaPlatnosci.objects.create(uczen=self.uczen, rodzaj='po_lekcji', kwota_okresu=Decimal('0'), termin_dzien=10, cena_lekcji=Decimal('90'), cena_dodatkowej=Decimal('90'))
        self.client.force_login(self.szef)
        r = self.client.post(f'/platnosci/uczen/{self.uczen.id}/', {
            'zapisz_ustawienia': '1', 'rodzaj': 'miesieczna', 'kwota_okresu': '36 000',
            'termin_dzien': '10', 'cena_lekcji': '90', 'cena_dodatkowej': '90', 'reszta_miesiaca': '',
        }, follow=True)
        self.assertContains(r, 'Na pewno tyle')
        u = UstawieniaPlatnosci.objects.get(uczen=self.uczen)
        self.assertNotEqual(u.kwota_okresu, Decimal('36000'))


class TelefonOstrzezenieTests(BazaM):
    def test_telefon_z_literami_dostaje_ostrzezenie_ale_przechodzi(self):
        self.client.force_login(self.szef)
        # data względna (jutro) — test ma przechodzić o każdej porze dnia
        dzien = timezone.localdate() + timedelta(days=1)
        Dostepnosc.objects.create(
            nauczyciel=self.nauczyciel, data_od=dzien, data_do=dzien,
            godzina_od=time(14, 0), godzina_do=time(18, 0),
        )
        r = self.client.post('/uczniowie/', {
            'uczen_imie_nazwisko': 'Test Tel', 'przedmiot': 'matematyka', 'poziom': 'podstawowka',
            'data_pierwszej_lekcji': dzien.isoformat(), 'godzina_pierwszej_lekcji': '14:00',
            'rodzic': 'Rodzic', 'szkola': 'SP', 'telefon_glowny': '60O7OO8OO', 'email_glowny': 't@f.pl',
            'telefon_dodatkowy': '', 'email_dodatkowy': '', 'korepetytor': 'Anna Kowalska',
            'notatka_od_rodzica': '',
        }, follow=True)
        self.assertContains(r, 'wygląda podejrzanie')
        self.assertTrue(Uczen.objects.filter(telefon_glowny='60O7OO8OO').exists())


class OcenaLekcjiKomunikatyTests(BazaM):
    def test_przyszla_lekcja_pisze_nie_zaczela_sie(self):
        # lekcja w przyszłości (za 1 dzień) — test ma przechodzić o każdej porze dnia
        przyszla = Lekcja.objects.create(uczen=self.uczen, data=timezone.now() + timedelta(days=1))
        self.client.force_login(self.tutor)
        r = self.client.get(f'/lekcja/{przyszla.id}/ocena/', follow=True)
        self.assertContains(r, 'jeszcze się nie zaczęła')

    def test_pola_tekstu_w_formularzu_wymagaja_kreski(self):
        lekcja = Lekcja.objects.create(uczen=self.uczen, data=timezone.now() - timedelta(hours=2))
        self.client.force_login(self.tutor)
        r = self.client.post(f'/lekcja/{lekcja.id}/ocena/', {
            'odbyla_sie': 'tak', 'temat': 'Ułamki', 'skupienie': '5',
            'skupienie_wyjasnienie': '', 'dobrze_poszlo': '', 'nie_poszlo': '', 'zadanie_domowe': '',
        }, follow=True)
        self.assertContains(r, 'co dobrze poszło')
        self.assertFalse(OcenaLekcji.objects.filter(lekcja=lekcja).exists())
        r = self.client.post(f'/lekcja/{lekcja.id}/ocena/', {
            'odbyla_sie': 'tak', 'temat': 'Ułamki', 'skupienie': '5',
            'skupienie_wyjasnienie': '', 'dobrze_poszlo': '-', 'nie_poszlo': '-', 'zadanie_domowe': '-',
        }, follow=True)
        ocena = OcenaLekcji.objects.get(lekcja=lekcja)
        self.assertTrue(ocena.odbyla_sie)
        self.assertEqual(ocena.zadanie_domowe, '-')


class LinkMeetTests(BazaM):
    def test_link_bez_https_dostaje_scheme(self):
        from konta.views import _norm_link_meet
        self.assertEqual(_norm_link_meet('meet.google.com/abc-defg-hij'), 'https://meet.google.com/abc-defg-hij')
        self.assertEqual(_norm_link_meet('https://meet.google.com/x'), 'https://meet.google.com/x')
        self.assertEqual(_norm_link_meet(''), '')

    def test_blad_link_meet_helper(self):
        from konta.views import _blad_link_meet
        self.assertIsNone(_blad_link_meet(''))
        self.assertIsNone(_blad_link_meet(None))
        self.assertIsNone(_blad_link_meet('https://meet.google.com/abc-defg-hij'))
        self.assertIsNone(_blad_link_meet('https://meet.google.com/ABC-DEFG-HIJ'))
        for zly in ('https://meet.google.com/', 'https://meet.google.com/abc',
                    'https://meet.google.com/abc-def', 'https://meet.google.com/abc-defg-hijx',
                    'https://zoom.us/j/123', 'meet.google.com'):
            self.assertIsNotNone(_blad_link_meet(zly), zly)

    def test_zapisz_link_bez_kodu_odrzucony(self):
        self.client.force_login(self.tutor)
        for zly in ('https://meet.google.com/', 'https://meet.google.com/abc', 'https://meet.google.com/abc-def'):
            r = self.client.post(self.adres, {
                'dzien': '2026-12-07', 'akcja': 'zapisz_link', 'link_meet': zly,
            })
            self.assertEqual(r.status_code, 400, zly)
            self.assertIn('kod', r.json()['blad'])
        self.nauczyciel.refresh_from_db()
        self.assertEqual(self.nauczyciel.link_meet, '')

    def test_zapisz_link_pelny_zapisuje(self):
        self.client.force_login(self.tutor)
        r = self.client.post(self.adres, {
            'dzien': '2026-12-07', 'akcja': 'zapisz_link',
            'link_meet': 'https://meet.google.com/abc-defg-hij',
        })
        self.assertEqual(r.status_code, 200)
        self.nauczyciel.refresh_from_db()
        self.assertEqual(self.nauczyciel.link_meet, 'https://meet.google.com/abc-defg-hij')

    def test_cykliczna_link_bez_kodu_odrzucony(self):
        self.client.force_login(self.szef)
        r = self.client.post(f'/uczniowie/{self.uczen.id}/lekcja-cykliczna/', {
            'okres': 'miesiac', 'link_meet': 'https://meet.google.com/abc',
            'data_od': '2026-12-08', 'data_do': '2026-12-31',
            'slot_dzien': ['1'], 'slot_godzina': ['15:00'],
        }, follow=True)
        self.assertContains(r, 'kodem spotkania')
        self.uczen.refresh_from_db()
        self.assertEqual(self.uczen.link_meet, '')
        self.assertEqual(Lekcja.objects.filter(uczen=self.uczen).count(), 1)


class AkcjeKalendarzaTests(BazaM):
    def test_odwolanie_minionej_lekcji_przez_k_dostaje_podpowiedz(self):
        stara = Lekcja.objects.create(uczen=self.uczen, data=timezone.now() - timedelta(days=2))
        self.client.force_login(self.tutor)
        r = self.client.post(self.adres, {
            'dzien': (timezone.localdate() - timedelta(days=2)).isoformat(),
            'akcja': 'odwolaj_lekcje', 'lekcja_id': stara.id,
        })
        self.assertEqual(r.status_code, 400)
        self.assertIn('formularz po lekcji', r.json()['blad'])
        stara.refresh_from_db()
        self.assertFalse(stara.odwolana)

    def test_dodaj_lekcje_nieistniejacy_uczen_pisze_wybierz_ucznia(self):
        self.client.force_login(self.tutor)
        r = self.client.post('/lekcje/', {'szybka_lekcja': '1', 'uczen_id': '999999', 'data': '2026-12-08', 'godzina': '15:00'}, follow=True)
        self.assertContains(r, 'Wybierz ucznia z listy')
        self.assertNotContains(r, 'Archiwum')

    def test_setter_odbyla_przyszla_lekcja_pisze_nie_odbyla_sie(self):
        przyszla = Lekcja.objects.create(uczen=self.uczen, data=timezone.now() + timedelta(hours=3))
        self.client.force_login(self.szef)
        r = self.client.post('/lekcje/', {'akcja': 'setter_odbyla', 'lekcja_id': przyszla.id}, follow=True)
        self.assertContains(r, 'jeszcze się nie odbyła')

    def test_puste_imie_osobnym_polem_w_edycji_da_blad(self):
        self.client.force_login(self.szef)
        r = self.client.post(f'/uczniowie/{self.uczen.id}/edytuj/', {
            'wersja_edycji': str(self.uczen.wersja_edycji),
            'imie_ucznia': '', 'nazwisko_rodzica': 'Nowak',
            'przedmiot': 'matematyka', 'poziom': 'podstawowka',
            'rodzic': 'Ewa Nowak', 'szkola': 'SP 1', 'telefon_glowny': '600111222', 'email_glowny': 'e@f.pl',
            'telefon_dodatkowy': '', 'email_dodatkowy': '', 'korepetytor': 'Anna Kowalska',
            'notatka_od_rodzica': '',
        }, follow=True)
        self.assertContains(r, 'Wpisz imię ucznia')
        self.uczen.refresh_from_db()
        self.assertEqual(self.uczen.imie_ucznia, 'Kasia')
        self.assertEqual(self.uczen.nazwisko_rodzica, 'Nowak')

    def test_dodaj_lekcje_bez_ucznia_pisze_komunikat(self):
        self.client.force_login(self.tutor)
        r = self.client.post('/lekcje/', {'szybka_lekcja': '1', 'uczen_id': '', 'data': '2026-12-08', 'godzina': '15:00'}, follow=True)
        self.assertContains(r, 'wybierz ucznia')

    def test_szybka_lekcja_uczen_z_archiwum_pisze_komunikat_zamiast_404(self):
        self.uczen.zakonczona = True
        self.uczen.save(update_fields=['zakonczona'])
        self.client.force_login(self.tutor)
        r = self.client.post('/lekcje/', {'szybka_lekcja': '1', 'uczen_id': self.uczen.id, 'data': '2026-12-08', 'godzina': '15:00'}, follow=True)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'Archiwum')
        self.assertFalse(Lekcja.objects.filter(uczen=self.uczen, data__date=date(2026, 12, 8)).exists())

    def test_umow_kolejna_uczen_z_archiwum_pisze_komunikat_zamiast_404(self):
        self.uczen.zakonczona = True
        self.uczen.save(update_fields=['zakonczona'])
        self.client.force_login(self.szef)
        r = self.client.post('/lekcje/', {'akcja': 'umow_kolejna', 'uczen_id': self.uczen.id, 'data': '2026-12-08', 'godzina': '15:00', 'korepetytor': 'Anna Kowalska'}, follow=True)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'Archiwum')
        self.assertFalse(Lekcja.objects.filter(uczen=self.uczen, data__date=date(2026, 12, 8)).exists())


class EdycjaWersjaTests(BazaM):
    def _dane(self, **nad):
        d = {
            'wersja_edycji': str(self.uczen.wersja_edycji),
            'uczen_imie_nazwisko': 'Kasia Nowak', 'przedmiot': 'matematyka', 'poziom': 'podstawowka',
            'rodzic': 'Ewa Nowak', 'szkola': 'SP 1', 'telefon_glowny': '600111222', 'email_glowny': 'e@f.pl',
            'telefon_dodatkowy': '', 'email_dodatkowy': '', 'korepetytor': 'Anna Kowalska',
            'notatka_od_rodzica': '',
        }
        d.update(nad)
        return d

    def test_konflikt_wersji_blokuje_zapis(self):
        self.uczen.wersja_edycji = 5
        self.uczen.save(update_fields=['wersja_edycji'])
        self.client.force_login(self.szef)
        r = self.client.post(f'/uczniowie/{self.uczen.id}/edytuj/', self._dane(wersja_edycji='3', telefon_glowny='600999000'), follow=True)
        self.assertContains(r, 'Ktoś inny edytował')
        self.uczen.refresh_from_db()
        self.assertEqual(self.uczen.telefon_glowny, '600111222')

    def test_zapis_podnosi_wersje(self):
        self.client.force_login(self.szef)
        self.client.post(f'/uczniowie/{self.uczen.id}/edytuj/', self._dane(telefon_glowny='600999000'), follow=True)
        self.uczen.refresh_from_db()
        self.assertEqual(self.uczen.telefon_glowny, '600999000')
        self.assertEqual(self.uczen.wersja_edycji, 1)

class PrzeliczPierwszeLekcjeTests(BazaM):
    def test_przelicza_tylko_urwane_wskazania_i_jest_idempotentne(self):
        # lekcja została przesunięta (stary błąd): pl wskazuje na 16:10, lekcja jest o 15:00
        self.lekcja.data = timezone.make_aware(datetime(2026, 12, 7, 15, 0))
        self.lekcja.save(update_fields=['data'])
        self.assertEqual(self.uczen.pierwsza_lekcja, timezone.make_aware(datetime(2026, 12, 7, 16, 10)))
        call_command('przelicz_pierwsze_lekcje')
        self.uczen.refresh_from_db()
        self.assertEqual(self.uczen.pierwsza_lekcja, timezone.make_aware(datetime(2026, 12, 7, 15, 0)))
        # drugie odpalenie nic nie zmienia
        call_command('przelicz_pierwsze_lekcje')
        self.uczen.refresh_from_db()
        self.assertEqual(self.uczen.pierwsza_lekcja, timezone.make_aware(datetime(2026, 12, 7, 15, 0)))

class HasloGramatykaTests(TestCase):
    def test_haslo_podobne_do_loginu_ma_dopelniacz(self):
        from konta.validators import PlPodobienstwoHaslaValidator
        u = Pracownik(username='claude-setter')
        v = PlPodobienstwoHaslaValidator()
        try:
            v.validate('claude-setter123', u)
            self.fail('powinno rzucić ValidationError')
        except Exception as e:
            self.assertIn('nazwy użytkownika', str(e))