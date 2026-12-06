# -*- coding: utf-8 -*-
"""Testy komend backup_bazy / wyslij_backup_mailem: dzień tygodnia, --teraz,
limit rozmiaru (gzip .gz), logowanie do logi_maili.txt, rotacja kopii."""
import gzip
import sqlite3
import tempfile
from datetime import date
from pathlib import Path
from unittest import mock

from django.core import mail
from django.core.management import call_command
from django.test import TestCase, override_settings

from konta.models import Pracownik


@override_settings(EMAILE_POWIADOMIEN=['biuro@f.pl'])
class WyslijBackupMailemTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        (self.base / 'backupy').mkdir()
        self.kopia = self.base / 'backupy' / f'backup_{date.today():%Y-%m-%d}.sqlite3'
        self.kopia.write_bytes(b'SQLite format 3\x00' + b'x' * 1024)
        Pracownik.objects.create_superuser('admin', 'a@f.pl', 'Sup3rHaslo!')

    def _run(self, *args):
        with override_settings(BASE_DIR=self.base):
            call_command('wyslij_backup_mailem', *args)

    def test_teraz_wysyla_bez_wzgledu_na_dzien(self):
        self._run('--teraz')
        self.assertEqual(len(mail.outbox), 1)
        nazwa, tresc, mime = mail.outbox[0].attachments[0]
        self.assertTrue(nazwa.endswith('.sqlite3'), nazwa)
        self.assertEqual(tresc, self.kopia.read_bytes())

    def test_w_niedziele_wysyla_bez_teraz(self):
        with mock.patch('konta.management.commands.wyslij_backup_mailem.date') as mock_date:
            mock_date.today.return_value = date(2026, 12, 6)  # niedziela
            self._run()
        self.assertEqual(len(mail.outbox), 1)

    def test_w_dzien_powszedni_bez_teraz_pomija(self):
        with mock.patch('konta.management.commands.wyslij_backup_mailem.date') as mock_date:
            mock_date.today.return_value = date(2026, 12, 7)  # poniedziałek
            self._run()
        self.assertEqual(len(mail.outbox), 0)

    def test_duzy_backup_leci_jako_gz_i_sukces_w_logu(self):
        import konta.management.commands.wyslij_backup_mailem as modul
        with mock.patch.object(modul, 'LIMIT_MB', 0):  # każdy plik jest "za duży"
            self._run('--teraz')
        self.assertEqual(len(mail.outbox), 1)
        nazwa, tresc, mime = mail.outbox[0].attachments[0]
        self.assertTrue(nazwa.endswith('.sqlite3.gz'), nazwa)
        self.assertEqual(gzip.decompress(tresc), self.kopia.read_bytes())
        # plik tymczasowy .gz posprzątany
        self.assertFalse(list((self.base / 'backupy').glob('*.gz')))
        log = (self.base / 'logi_maili.txt').read_text(encoding='utf-8')
        self.assertIn('backup_mailem | OK', log)


class BackupBazyTests(TestCase):
    def test_kopia_przez_api_sqlite_i_rotacja(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        zrodlo = base / 'db.sqlite3'
        conn = sqlite3.connect(str(zrodlo))
        conn.execute('CREATE TABLE t (id INTEGER)')
        conn.commit()
        conn.close()
        katalog = base / 'backupy'
        katalog.mkdir()
        for i in range(12):
            (katalog / f'backup_2026-11-{i + 1:02d}.sqlite3').write_bytes(b'stara kopia')
        with override_settings(BASE_DIR=base):
            call_command('backup_bazy')
        kopie = sorted(katalog.glob('backup_*.sqlite3'))
        self.assertEqual(len(kopie), 8)  # rotacja do 8
        dzis = katalog / f'backup_{date.today():%Y-%m-%d}.sqlite3'
        self.assertTrue(dzis.exists())
        conn = sqlite3.connect(str(dzis))
        self.assertEqual(conn.execute('SELECT count(*) FROM sqlite_master').fetchone()[0], 1)
        conn.close()