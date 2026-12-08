# -*- coding: utf-8 -*-
"""Wysyła najnowszy backup bazy na Google Drive (do folderu GDRIVE_FOLDER_ID).

Każdy plik dostaje nazwę z datą i dniem tygodnia oraz opis w Drive, np.:
  backup_2026-12-06_niedziela.sqlite3.gz
  opis: "Backup bazy panelu z dnia 2026-12-06 (niedziela), rozmiar oryginału 1.6 MB, uczniów w bazie: 42"
Plik leci skompresowany (gzip) — mniejszy transfer. Ten sam dzień nie ląduje dwa razy (dedup po nazwie).

Autoryzacja (kolejność):
1) token użytkownika OAuth — plik GDRIVE_TOKEN_FILE (domyślnie BASE_DIR/gdrive_token.json,
   w .gitignore). Pliki lecą jako użytkownik (właściciel folderu) — działa też na zwykłe
   konto Gmail (konto usługi nie ma własnego limitu storage i w „Mój Dysk” dostanie 403).
2) konto usługi (service account) — plik GDRIVE_SERVICE_ACCOUNT_FILE (domyślnie
   BASE_DIR/gdrive_service_account.json, w .gitignore); działa tylko gdy folder jest
   w Shared Drive (Dysk współdzielony) — wtedy udostępnić e-mailowi konta usługi.

CRON (razem z mailem backupu), np.:
  cd ~/aplikacja-webowa && source ~/venv/bin/activate && GDRIVE_FOLDER_ID=... python manage.py backup_do_drive
"""
import gzip
import shutil
from datetime import date
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand

DNI_TYGODNIA = ['poniedziałek', 'wtorek', 'środa', 'czwartek', 'piątek', 'sobota', 'niedziela']


def nazwa_i_opis(plik, liczba_uczniow=None):
    """Nazwa pliku na Drive i jego opis: data + dzień tygodnia + rozmiar (+ liczba uczniów)."""
    dzien = date.fromisoformat(plik.name.replace('backup_', '').replace('.sqlite3', ''))
    dzien_tyg = DNI_TYGODNIA[dzien.weekday()]
    rozmiar_mb = plik.stat().st_size / (1024 * 1024)
    nazwa = f'backup_{dzien:%Y-%m-%d}_{dzien_tyg}.sqlite3.gz'
    opis = f'Backup bazy panelu z dnia {dzien:%Y-%m-%d} ({dzien_tyg}), rozmiar oryginału {rozmiar_mb:.1f} MB'
    if liczba_uczniow is not None:
        opis += f', uczniów w bazie: {liczba_uczniow}'
    return nazwa, opis


class Command(BaseCommand):
    help = 'Wysyła najnowszy backup bazy na Google Drive (gzip; nazwa z datą i dniem tygodnia, opis w Drive).'

    def handle(self, *args, **options):
        katalog = Path(settings.BASE_DIR) / 'backupy'
        kopie = sorted(katalog.glob('backup_*.sqlite3'))
        if not kopie:
            self.stdout.write('Brak plików backupu — najpierw uruchom backup_bazy.')
            return
        plik = kopie[-1]  # najnowszy

        folder_id = (getattr(settings, 'GDRIVE_FOLDER_ID', '') or '').strip()
        cred = Path(getattr(settings, 'GDRIVE_SERVICE_ACCOUNT_FILE', '') or (Path(settings.BASE_DIR) / 'gdrive_service_account.json'))
        token = Path(getattr(settings, 'GDRIVE_TOKEN_FILE', '') or (Path(settings.BASE_DIR) / 'gdrive_token.json'))
        log = Path(settings.BASE_DIR) / 'logi_maili.txt'
        if not folder_id or not (token.exists() or cred.exists()):
            self.stdout.write('Pominięto Drive: brak GDRIVE_FOLDER_ID albo pliku gdrive_token.json / gdrive_service_account.json.')
            with open(log, 'a', encoding='utf-8') as f:
                f.write(f'{date.today()} | backup_drive | pominięto (brak konfiguracji GDRIVE_FOLDER_ID / klucz JSON)\n')
            return
        try:
            from google.oauth2 import service_account
            from google.oauth2.credentials import Credentials as UserCredentials
            from googleapiclient.discovery import build
            from googleapiclient.http import MediaFileUpload
        except ImportError:
            self.stdout.write('Pominięto Drive: brak bibliotek — pip install google-api-python-client google-auth.')
            return

        from konta.models import Uczen
        nazwa, opis = nazwa_i_opis(plik, Uczen.objects.count())
        tmp_gz = plik.with_name(plik.name + '.drive.gz')
        media = None
        try:
            with open(plik, 'rb') as f_in, gzip.open(tmp_gz, 'wb', compresslevel=9) as f_out:
                shutil.copyfileobj(f_in, f_out)
            if token.exists():
                # token użytkownika (OAuth) — pliki lecą jako użytkownik, działa na zwykłym Gmailu
                credentials = UserCredentials.from_authorized_user_file(
                    str(token), scopes=['https://www.googleapis.com/auth/drive'],
                )
            else:
                # konto usługi — tylko Shared Drive (SA nie ma własnego storage w „Mój Dysk”)
                credentials = service_account.Credentials.from_service_account_file(
                    str(cred),
                    scopes=['https://www.googleapis.com/auth/drive.file'],
                )
            service = build('drive', 'v3', credentials=credentials, cache_discovery=False)
            # dedup: ten sam dzień nie ląduje dwa razy (cron może odpalić się częściej)
            istnieje = service.files().list(
                q=f"name = '{nazwa}' and '{folder_id}' in parents and trashed = false",
                fields='files(id,name)',
                pageSize=1,
            ).execute().get('files', [])
            if istnieje:
                with open(log, 'a', encoding='utf-8') as f:
                    f.write(f"{date.today()} | backup_drive | pominięto — {nazwa} już jest na Drive (id={istnieje[0].get('id')})\n")
                self.stdout.write(f'{nazwa} już jest na Drive — pomijam.')
                return
            body = {'name': nazwa, 'description': opis, 'parents': [folder_id]}
            media = MediaFileUpload(str(tmp_gz), mimetype='application/gzip', resumable=True)
            stworzony = service.files().create(body=body, media_body=media, fields='id,name,webViewLink').execute()
            with open(log, 'a', encoding='utf-8') as f:
                f.write(f"{date.today()} | backup_drive | OK {stworzony.get('name')} id={stworzony.get('id')}\n")
            self.stdout.write(self.style.SUCCESS(f'Backup na Drive: {stworzony.get("name")} ({stworzony.get("webViewLink", "")})'))
        except Exception as e:
            with open(log, 'a', encoding='utf-8') as f:
                f.write(f'{date.today()} | backup_drive | {e}\n')
            self.stdout.write(f'BLAD DRIVE: {e}')
            # r15: alert mailowy przy każdym nieudanym backupie — wygasły token / brak dostępu
            # nie może przejść niezauważone (token w trybie testowym wygasa po 7 dniach)
            try:
                from django.core.mail import send_mail
                odbiorcy = [a for a in getattr(settings, 'EMAILE_POWIADOMIEN', []) if a]
                if odbiorcy:
                    send_mail(
                        'UWAGA: backup na Google Drive NIE został wysłany',
                        f'{date.today()} | backup_drive | {e}\n\nJeśli błąd to invalid_grant — '
                        'wygeneruj nowy gdrive_token.json lokalnie (gdrive_auth.py) i prześlij na serwer.',
                        None,
                        odbiorcy,
                    )
            except Exception:
                pass
        finally:
            if media is not None:
                fd = getattr(media, '_fd', None)
                if fd is not None:
                    try:
                        fd.close()  # MediaFileUpload nie ma close() — zamykamy uchwyt sami (Windows blokuje otwarty plik przy unlink)
                    except Exception:
                        pass
                    media._fd = None
            try:
                if tmp_gz.exists():
                    tmp_gz.unlink(missing_ok=True)
            except OSError:
                pass  # Windows: plik jeszcze gdzieś otwarty — temp i tak zniknie