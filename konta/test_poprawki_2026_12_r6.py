# -*- coding: utf-8 -*-
"""Lista szefa runda 6 (WAŻNE): umów-ponownie na odbytej lekcji, zawieszony uczeń,
edycja (przedmiot K + imię ucznia), 1. lekcja po przesunięciu admina, komunikaty
zawieś/wznów z liczbą odwołanych lekcji, przerwa tylko względem własnych lekcji K
(odstęp od końca jednej do początku następnej), backup na Google Drive."""
import tempfile
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path

from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone

from konta.models import (
    Dostepnosc, Lekcja, Nauczyciel, OcenaLekcji, Pracownik, PrzedmiotNauczyciela,
    PrzerwaDnia, Uczen,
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


class BazaR6(TestCase):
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
        self.uczen.pierwsza_lekcja = self.lekcja.data
        self.uczen.save(update_fields=['pierwsza_lekcja'])
        dzien = date(2026, 12, 7)
        Dostepnosc.objects.create(
            nauczyciel=self.nauczyciel, data_od=dzien, data_do=dzien,
            godzina_od=time(14, 0), godzina_do=time(18, 0),
        )
        self.adres = f'/nauczyciele/{self.nauczyciel.id}/kalendarz/dane/'

    def _dane_edycji(self, **nad):
        d = {
            'uczen_imie_nazwisko': 'Kasia Nowak', 'przedmiot': 'matematyka', 'poziom': 'podstawowka',
            'rodzic': 'Ewa Nowak', 'szkola': 'SP 1', 'telefon_glowny': '600111222', 'email_glowny': 'e@f.pl',
            'telefon_dodatkowy': '', 'email_dodatkowy': '', 'korepetytor': 'Anna Kowalska',
            'notatka_od_rodzica': '',
        }
        d.update(nad)
        return d


class UmowPonownieOdbylaTests(BazaR6):
    def test_odbyta_lekcja_nie_przesuwa_sie_i_pisze_komunikat(self):
        OcenaLekcji.objects.create(lekcja=self.lekcja, odbyla_sie=True, temat='ok')
        self.client.force_login(self.szef)
        stara = self.lekcja.data
        r = self.client.post('/lekcje/', {
            'akcja': 'umow_ponownie', 'lekcja_id': self.lekcja.id,
            'data': '2026-12-08', 'godzina': '15:00', 'korepetytor': 'Anna Kowalska',
        }, follow=True)
        self.assertContains(r, 'Ta lekcja już się odbyła')
        self.lekcja.refresh_from_db()
        self.assertEqual(self.lekcja.data, stara)
        self.assertTrue(OcenaLekcji.objects.filter(lekcja=self.lekcja, odbyla_sie=True).exists())


class ZawieszonyUczenTests(BazaR6):
    def test_szybka_lekcja_blokuje_zawieszonego(self):
        self.uczen.zawieszona = True
        self.uczen.save(update_fields=['zawieszona'])
        self.client.force_login(self.tutor)
        r = self.client.post('/lekcje/', {
            'szybka_lekcja': '1', 'uczen_id': self.uczen.id,
            'data': '2026-12-08', 'godzina': '15:00',
        }, follow=True)
        self.assertContains(r, 'zawieszoną współpracę')
        self.assertFalse(Lekcja.objects.filter(uczen=self.uczen, data__date=date(2026, 12, 8)).exists())

    def test_umow_kolejna_blokuje_zawieszonego(self):
        self.uczen.zawieszona = True
        self.uczen.save(update_fields=['zawieszona'])
        self.client.force_login(self.szef)
        r = self.client.post('/lekcje/', {
            'akcja': 'umow_kolejna', 'uczen_id': self.uczen.id,
            'data': '2026-12-08', 'godzina': '15:00', 'korepetytor': 'Anna Kowalska',
        }, follow=True)
        self.assertContains(r, 'zawieszoną współpracę')
        self.assertFalse(Lekcja.objects.filter(uczen=self.uczen, data__date=date(2026, 12, 8)).exists())


class EdycjaWalidacjaTests(BazaR6):
    def test_przedmiot_spoza_listy_k_blokuje_zapis(self):
        claude = Nauczyciel.objects.create(
            imie='Claude', nazwisko='Korepetytor', email='c@k.pl', aktywny=True, stawka=Decimal('40'),
        )
        PrzedmiotNauczyciela.objects.create(
            nauczyciel=claude, przedmiot='matematyka', poziom='podstawowka', stawka=Decimal('40'),
        )
        self.uczen.korepetytor = 'Claude Korepetytor'
        self.uczen.save(update_fields=['korepetytor'])
        self.client.force_login(self.szef)
        r = self.client.post(
            f'/uczniowie/{self.uczen.id}/edytuj/',
            self._dane_edycji(przedmiot='angielski', korepetytor='Claude Korepetytor'),
            follow=True,
        )
        self.assertContains(r, 'nie uczy przedmiotu')
        self.uczen.refresh_from_db()
        self.assertEqual(self.uczen.przedmiot, 'matematyka')

    def test_puste_imie_w_edycji_nie_kasuje(self):
        self.client.force_login(self.szef)
        self.client.post(
            f'/uczniowie/{self.uczen.id}/edytuj/',
            self._dane_edycji(uczen_imie_nazwisko='   '),
            follow=True,
        )
        self.uczen.refresh_from_db()
        self.assertEqual(self.uczen.imie_ucznia, 'Kasia')

    def test_jedno_slowo_nie_dubluje_sie_w_nazwisku(self):
        from konta.forms import FormularzUcznia
        f = FormularzUcznia(data={
            'uczen_imie_nazwisko': 'H09', 'przedmiot': 'matematyka', 'poziom': 'podstawowka',
            'data_pierwszej_lekcji': '2026-12-10', 'godzina_pierwszej_lekcji': '16:00',
            'rodzic': 'Rodzic', 'szkola': 'SP', 'telefon_glowny': '600111222', 'email_glowny': 'e@f.pl',
            'telefon_dodatkowy': '', 'email_dodatkowy': '', 'korepetytor': 'Anna Kowalska',
            'notatka_od_rodzica': '',
        }, przedmiot='matematyka', poziom='podstawowka')
        self.assertTrue(f.is_valid(), f.errors)
        self.assertEqual(f.cleaned_data['imie_ucznia'], 'H09')
        self.assertEqual(f.cleaned_data['nazwisko_rodzica'], '-')


class PierwszaLekcjaPoPrzesunieciuTests(BazaR6):
    def test_przesun_pierwszej_lekcji_przez_szefa_aktualizuje_pl_mimo_cyklu(self):
        # scenariusz na datach względnych (jutro) — test ma przechodzić o każdej porze dnia
        dzien = timezone.localdate() + timedelta(days=1)
        godz_stara = time(16, 10)
        godz_nowa = time(14, 0)
        Dostepnosc.objects.all().delete()
        Dostepnosc.objects.create(
            nauczyciel=self.nauczyciel, data_od=dzien, data_do=dzien,
            godzina_od=time(14, 0), godzina_do=time(18, 0),
        )
        Lekcja.objects.all().delete()
        lekcja = Lekcja.objects.create(uczen=self.uczen, data=timezone.make_aware(datetime.combine(dzien, godz_stara)))
        self.uczen.pierwsza_lekcja = lekcja.data
        self.uczen.save(update_fields=['pierwsza_lekcja'])
        # jest też przyszła lekcja o tej samej godzinie w kolejnym tygodniu (cykl) — stary kod zostawiał pl na 16:10
        Lekcja.objects.create(uczen=self.uczen, data=timezone.make_aware(datetime.combine(dzien + timedelta(days=7), godz_stara)))
        self.client.force_login(self.szef)
        r = self.client.post(self.adres, {
            'dzien': dzien.isoformat(), 'akcja': 'przesun_lekcje', 'lekcja_id': lekcja.id,
            'nowy_dzien': dzien.isoformat(), 'nowa_godzina': f'{godz_nowa:%H:%M}',
        })
        self.assertEqual(r.status_code, 200, r.content[:200])
        self.uczen.refresh_from_db()
        self.assertEqual(
            timezone.localtime(self.uczen.pierwsza_lekcja),
            timezone.make_aware(datetime.combine(dzien, godz_nowa)),
        )


class ZawiesWznowKomunikatyTests(BazaR6):
    def test_wznow_ucznia_liczy_odwolane_i_jest_idempotentny(self):
        # dwie PRZYSZŁE lekcje na datach względnych — test ma przechodzić o każdej porze dnia
        Lekcja.objects.all().delete()
        Lekcja.objects.create(uczen=self.uczen, data=timezone.now() + timedelta(days=1))
        Lekcja.objects.create(uczen=self.uczen, data=timezone.now() + timedelta(days=2))
        url = f'/platnosci/uczen/{self.uczen.id}/'
        self.client.force_login(self.szef)
        self.client.post(url, {'zawies': '1'}, follow=True)
        self.assertTrue(Uczen.objects.get(pk=self.uczen.pk).zawieszona)
        r = self.client.post(url, {'wznow': '1'}, follow=True)
        self.assertContains(r, 'Wznowiono współpracę.')
        self.assertContains(r, 'Odwołane lekcje (2) trzeba umówić ponownie.')  ## dwie przyszłe lekcje z tego testu
        r2 = self.client.post(url, {'wznow': '1'}, follow=True)
        self.assertContains(r2, 'nie była zawieszona')
        self.client.post(url, {'zawies': '1'}, follow=True)
        r3 = self.client.post(url, {'zawies': '1'}, follow=True)
        self.assertContains(r3, 'była już zawieszona')

    def test_przywroc_wspolprace_nauczyciela_idempotentny_i_z_liczba(self):
        self.nauczyciel.aktywny = False
        self.nauczyciel.save(update_fields=['aktywny'])
        Lekcja.objects.create(uczen=self.uczen, data=timezone.now() + timedelta(days=2), odwolana=True)
        self.client.force_login(self.szef)
        url = f'/nauczyciele/{self.nauczyciel.id}/przywroc-wspolprace/'
        r = self.client.post(url, follow=True)
        self.assertContains(r, 'Wznowiono współpracę')
        self.assertContains(r, 'Odwołane lekcje (1) trzeba umówić ponownie.')
        r2 = self.client.post(url, follow=True)
        self.assertContains(r2, 'nie była zawieszona')


class PrzerwaTylkoWlasneLekcjeTests(BazaR6):
    def test_lekcja_innego_k_20min_obok_nie_blokuje(self):
        Nauczyciel.objects.create(imie='Claude', nazwisko='K4', email='c4@k.pl', aktywny=True, stawka=Decimal('40'))
        dzien = date(2026, 12, 8)
        Lekcja.objects.create(uczen=self.uczen, data=timezone.make_aware(datetime(2026, 12, 8, 9, 30)))
        u2 = _uczen(
            imie_ucznia='B4', nazwisko_rodzica='X', telefon_glowny='600999888',
            email_glowny='b@f.pl', korepetytor='Claude K4',
        )
        Lekcja.objects.create(uczen=u2, data=timezone.make_aware(datetime(2026, 12, 8, 9, 50)))
        self.client.force_login(self.szef)
        r = self.client.post(self.adres, {'dzien': dzien.isoformat(), 'akcja': 'zapisz_przerwe', 'przerwa': '30'})
        self.assertEqual(r.status_code, 200, r.content[:200])
        self.assertTrue(PrzerwaDnia.objects.filter(nauczyciel=self.nauczyciel, data=dzien, minuty=30).exists())

    def test_wlasne_lekcje_licza_od_konca_do_poczatku(self):
        dzien = date(2026, 12, 8)
        Lekcja.objects.create(uczen=self.uczen, data=timezone.make_aware(datetime(2026, 12, 8, 9, 30)))
        Lekcja.objects.create(uczen=self.uczen, data=timezone.make_aware(datetime(2026, 12, 8, 10, 45)))
        # koniec pierwszej 10:30, start drugiej 10:45 → odstęp 15 min → przerwa 30 blokowana
        self.client.force_login(self.szef)
        r = self.client.post(self.adres, {'dzien': dzien.isoformat(), 'akcja': 'zapisz_przerwe', 'przerwa': '30'})
        self.assertEqual(r.status_code, 400)
        self.assertIn('odstęp 15 min', r.json()['blad'])
        # a przy odstępie 30 min (11:00) przerwa 30 przechodzi
        Lekcja.objects.filter(data__date=dzien, data__time=time(10, 45)).update(data=timezone.make_aware(datetime(2026, 12, 8, 11, 0)))
        r = self.client.post(self.adres, {'dzien': dzien.isoformat(), 'akcja': 'zapisz_przerwe', 'przerwa': '30'})
        self.assertEqual(r.status_code, 200, r.content[:200])


class BackupDoDriveTests(TestCase):
    def test_nazwa_i_opis_z_data_i_dniem_tygodnia(self):
        from konta.management.commands.backup_do_drive import nazwa_i_opis
        with tempfile.TemporaryDirectory() as t:
            p = Path(t) / 'backup_2026-12-06.sqlite3'
            p.write_bytes(b'x' * 2048)
            nazwa, opis = nazwa_i_opis(p, 12)
        self.assertEqual(nazwa, 'backup_2026-12-06_niedziela.sqlite3.gz')  # 2026-12-06 to niedziela
        self.assertIn('2026-12-06 (niedziela)', opis)
        self.assertIn('uczniów w bazie: 12', opis)

    def test_dedup_i_upload_z_mockowanym_drive(self):
        try:
            import googleapiclient.discovery  # noqa: F401
            import google.oauth2.service_account  # noqa: F401
        except ImportError:
            self.skipTest('brak bibliotek google w środowisku testowym')
        from unittest import mock as _mock
        with tempfile.TemporaryDirectory() as t:
            base = Path(t)
            (base / 'backupy').mkdir()
            (base / 'backupy' / 'backup_2026-12-06.sqlite3').write_bytes(b'sqlite' * 100)
            (base / 'gdrive_service_account.json').write_text('{}')
            with override_settings(BASE_DIR=base, GDRIVE_FOLDER_ID='FOLDER123', GDRIVE_SERVICE_ACCOUNT_FILE=str(base / 'gdrive_service_account.json')):
                with (_mock.patch('google.oauth2.service_account.Credentials.from_service_account_file', return_value=object()),
                      _mock.patch('googleapiclient.discovery.build') as mock_build):
                    files = _mock.Mock()
                    service = _mock.Mock()
                    service.files.return_value = files
                    files.list.return_value.execute.return_value = {'files': []}
                    files.create.return_value.execute.return_value = {
                        'id': 'X1', 'name': 'backup_2026-12-06_niedziela.sqlite3.gz', 'webViewLink': 'http://x',
                    }
                    mock_build.return_value = service
                    call_command('backup_do_drive')
                    self.assertEqual(files.create.call_count, 1)
                    media_obj = files.create.call_args.kwargs['media_body']
                    self.assertTrue(media_obj._fd is None or media_obj._fd.closed)  # uchwyt zamknięty (Windows: unlink)
                    cialo = files.create.call_args.kwargs['body']
                    self.assertEqual(cialo['name'], 'backup_2026-12-06_niedziela.sqlite3.gz')
                    self.assertIn('2026-12-06 (niedziela)', cialo['description'])
                    self.assertEqual(cialo['parents'], ['FOLDER123'])
                    # drugi raz: plik już jest na Drive → bez uploadu
                    files.list.return_value.execute.return_value = {'files': [{'id': 'X1', 'name': cialo['name']}]}
                    call_command('backup_do_drive')
                    self.assertEqual(files.create.call_count, 1)

    def test_token_oauth_wybierany_gdy_jest_plik_token(self):
        try:
            import google.oauth2.credentials  # noqa: F401
            import googleapiclient.discovery  # noqa: F401
        except ImportError:
            self.skipTest('brak bibliotek google w środowisku testowym')
        from unittest import mock as _mock
        with tempfile.TemporaryDirectory() as t:
            base = Path(t)
            (base / 'backupy').mkdir()
            (base / 'backupy' / 'backup_2026-12-06.sqlite3').write_bytes(b'sqlite' * 100)
            (base / 'gdrive_token.json').write_text('{"token": "x", "refresh_token": "y", "client_id": "c", "client_secret": "s", "token_uri": "u", "scopes": []}')
            with override_settings(BASE_DIR=base, GDRIVE_FOLDER_ID='FOLDER123',
                                   GDRIVE_TOKEN_FILE=str(base / 'gdrive_token.json'),
                                   GDRIVE_SERVICE_ACCOUNT_FILE=str(base / 'nie_ma.json')):
                with (_mock.patch('google.oauth2.credentials.Credentials.from_authorized_user_file', return_value=object()) as mock_usr,
                      _mock.patch('googleapiclient.discovery.build') as mock_build):
                    files = _mock.Mock()
                    service = _mock.Mock()
                    service.files.return_value = files
                    files.list.return_value.execute.return_value = {'files': []}
                    files.create.return_value.execute.return_value = {
                        'id': 'X1', 'name': 'backup_2026-12-06_niedziela.sqlite3.gz', 'webViewLink': 'http://x',
                    }
                    mock_build.return_value = service
                    call_command('backup_do_drive')
                    mock_usr.assert_called_once()
                    self.assertEqual(files.create.call_count, 1)
                    self.assertEqual(files.create.call_args.kwargs['body']['parents'], ['FOLDER123'])
                    media_obj = files.create.call_args.kwargs['media_body']
                    self.assertTrue(media_obj._fd is None or media_obj._fd.closed)  # uchwyt zamknięty (Windows: unlink)

    def test_bez_konfiguracji_pomija_i_loguje(self):
        with tempfile.TemporaryDirectory() as t:
            base = Path(t)
            (base / 'backupy').mkdir()
            (base / 'backupy' / 'backup_2026-12-06.sqlite3').write_bytes(b'x' * 100)
            with override_settings(BASE_DIR=base, GDRIVE_FOLDER_ID=''):
                call_command('backup_do_drive')
            log = (base / 'logi_maili.txt').read_text(encoding='utf-8')
            self.assertIn('backup_drive | pominięto', log)