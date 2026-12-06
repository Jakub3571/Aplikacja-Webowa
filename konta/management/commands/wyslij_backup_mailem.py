# -*- coding: utf-8 -*-
"""Raz w tygodniu (w niedzielę) wysyła najnowszy backup bazy mailem
na adresy z EMAILE_POWIADOMIEN — kopia 'do szuflady' poza serwerem.

Uruchamiane codziennie cronem; mail leci tylko w niedziele (chyba że --teraz).
Duży backup (> LIMIT_MB) jest przed wysyłką kompresowany do .gz —
Gmail odrzuca całe wiadomości powyżej 25 MB, a załącznik base64 jest o ~37% większy.
Sukces i błąd zapisujemy też do logi_maili.txt (żeby było widać na serwerze).
"""
import gzip
import shutil
from datetime import date
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand
from django.core.mail import EmailMessage

from konta.models import Uczen

LIMIT_MB = 20  # powyżej tego kompresujemy do .gz (limit Gmaila: 25 MB na całą wiadomość)


class Command(BaseCommand):
    help = 'Wysyła najnowszy backup bazy mailem (niedziela; --teraz wymusza od razu).'

    def add_arguments(self, parser):
        parser.add_argument('--teraz', action='store_true', help='Wysyła od razu, bez względu na dzień tygodnia (do testu).')

    def handle(self, *args, **options):
        if not options.get('teraz') and date.today().weekday() != 6:  # 6 = niedziela
            self.stdout.write('Dziś nie niedziela — pomijam.')
            return

        katalog = Path(settings.BASE_DIR) / 'backupy'
        kopie = sorted(katalog.glob('backup_*.sqlite3'))
        if not kopie:
            self.stdout.write('Brak plików backupu — najpierw uruchom backup_bazy.')
            return
        plik = kopie[-1]  # najnowszy

        odbiorcy = list(getattr(settings, 'EMAILE_POWIADOMIEN', []))
        if not odbiorcy:
            self.stdout.write('Brak odbiorców (EMAILE_POWIADOMIEN puste).')
            return

        rozmiar_mb = plik.stat().st_size / (1024 * 1024)
        sciezka_zal = plik
        nazwa_zal = plik.name
        if rozmiar_mb > LIMIT_MB:
            sciezka_zal = plik.with_name(plik.name + '.gz')
            with open(plik, 'rb') as f_in, gzip.open(sciezka_zal, 'wb', compresslevel=9) as f_out:
                shutil.copyfileobj(f_in, f_out)
            nazwa_zal = sciezka_zal.name
            self.stdout.write(f'Backup {rozmiar_mb:.1f} MB > {LIMIT_MB} MB — wysyłam jako {nazwa_zal} ({sciezka_zal.stat().st_size / (1024 * 1024):.1f} MB).')

        liczba_uczniow = Uczen.objects.count()
        log = Path(settings.BASE_DIR) / 'logi_maili.txt'
        try:
            mail = EmailMessage(
                subject=f'Backup bazy — {nazwa_zal}',
                body=(
                    'W załączniku najnowsza kopia zapasowa bazy Panelu pracowniczego.\n'
                    f'Plik: {nazwa_zal} (rozmiar oryginału: {rozmiar_mb:.1f} MB)\n'
                    + ('Uwaga: plik jest spakowany gzip — przed odtworzeniem rozpakuj go (gunzip ' + nazwa_zal + ').\n' if nazwa_zal.endswith('.gz') else '')
                    + f'Uczniów w bazie: {liczba_uczniow}\n\n'
                    'Zalecenie: zapisz załącznik na dysku (np. folder „Backupy firmy”)\n'
                    'i trzymaj przynajmniej 4 ostatnie kopie.\n\n'
                    'Pozdrawiamy,\nPanel pracowniczy'
                ),
                to=odbiorcy,
            )
            mail.attach_file(str(sciezka_zal))
            mail.send()
            with open(log, 'a', encoding='utf-8') as f:
                f.write(f'{date.today()} | backup_mailem | OK wysłano {nazwa_zal} do {odbiorcy}\n')
            self.stdout.write(f'Backup {nazwa_zal} wysłany do: {odbiorcy}')
        except Exception as e:
            with open(log, 'a', encoding='utf-8') as f:
                f.write(f'{date.today()} | backup_mailem | {e}\n')
            self.stdout.write(f'BLAD WYSYLKI: {e}')
        finally:
            if sciezka_zal != plik and sciezka_zal.exists():
                sciezka_zal.unlink(missing_ok=True)