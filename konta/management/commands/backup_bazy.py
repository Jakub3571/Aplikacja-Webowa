# -*- coding: utf-8 -*-
"""Tworzy kopię zapasową bazy do katalogu backupy/ (data w nazwie pliku).

Kopia robiona przez API sqlite (backup online), więc jest spójna nawet gdy
ktoś w tym samym momencie zapisuje do bazy (zwykły shutil.copy2 mógłby dać
uszkodzony plik). Po kopii zostawiamy tylko ostatnie ZOSTAW_KOPII plików.
"""
import sqlite3
from datetime import date
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand

ZOSTAW_KOPII = 8


class Command(BaseCommand):
    help = 'Tworzy kopię zapasową bazy danych do katalogu backupy/ (data w nazwie pliku).'

    def handle(self, *args, **options):
        sciezka_bazy = Path(settings.BASE_DIR) / 'db.sqlite3'
        katalog_backupow = Path(settings.BASE_DIR) / 'backupy'
        katalog_backupow.mkdir(exist_ok=True)

        if not sciezka_bazy.exists():
            self.stdout.write(self.style.ERROR('Nie znaleziono pliku bazy (db.sqlite3).'))
            return

        nazwa = f'backup_{date.today():%Y-%m-%d}.sqlite3'
        cel = katalog_backupow / nazwa
        zrodlo = sqlite3.connect(str(sciezka_bazy))
        docelowy = sqlite3.connect(str(cel))
        try:
            zrodlo.backup(docelowy)
        finally:
            docelowy.close()
            zrodlo.close()
        self.stdout.write(self.style.SUCCESS(f'Kopia zapasowa zapisana: {cel} ({cel.stat().st_size / 1024:.0f} KB)'))

        # rotacja: zostawiamy tylko ostatnie ZOSTAW_KOPII kopii (sort po nazwie = po dacie)
        for stary in sorted(katalog_backupow.glob('backup_*.sqlite3'))[:-ZOSTAW_KOPII]:
            stary.unlink(missing_ok=True)