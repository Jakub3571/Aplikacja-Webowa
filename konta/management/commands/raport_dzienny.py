# -*- coding: utf-8 -*-
"""Codzienny raport nowo dodanych uczniów („kto kogo gdzie") — e-mail na EMAILE_POWIADOMIEN.

Cron na PythonAnywhere (zakładka Tasks), codziennie np. o 20:00:
    cd ~/aplikacja-webowa && python manage.py raport_dzienny
"""
import datetime
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand
from django.core.mail import send_mail
from django.utils import timezone

from konta.models import Uczen


class Command(BaseCommand):
    help = 'Wysyła e-mailem dzienny raport nowych uczniów (kto, kogo, gdzie, kiedy 1. lekcja).'

    def handle(self, *args, **options):
        dzis = timezone.localdate()
        nowi = Uczen.objects.filter(dodano__date=dzis).select_related('umowil').order_by('dodano')
        odbiorcy = list(getattr(settings, 'EMAILE_POWIADOMIEN', []))
        if not odbiorcy:
            self.stdout.write('Brak odbiorców (EMAILE_POWIADOMIEN jest puste).')
            return
        if nowi:
            linie = [f'Nowi uczniowie dodani {dzis:%d.%m.%Y} ({len(nowi)}):', '']
            for u in nowi:
                umowil = (u.umowil.get_full_name() or u.umowil.username) if u.umowil else (u.kto_umowil or '—')
                pierwsza = f'{timezone.localtime(u.pierwsza_lekcja):%d.%m.%Y %H:%M}' if u.pierwsza_lekcja else '—'
                linie.append(
                    f'— {u.imie_ucznia} {u.nazwisko_rodzica} | {u.przedmiot} ({u.poziom}) | '
                    f'korepetytor: {u.korepetytor} | umówił: {umowil} | 1. lekcja: {pierwsza}'
                )
            tresc = '\n'.join(linie)
        else:
            tresc = f'Brak nowych uczniów {dzis:%d.%m.%Y}.'
        try:
            send_mail(
                f'[{dzis:%d.%m.%Y}] Raport dzienny — nowi uczniowie',
                tresc,
                None,
                odbiorcy,
            )
            self.stdout.write(f'Raport dzienny wysłany ({len(nowi)} nowych uczniów).')
        except Exception as e:
            plik = Path(settings.BASE_DIR) / 'logi_maili.txt'
            with open(plik, 'a', encoding='utf-8') as f:
                f.write(f'{datetime.datetime.now():%Y-%m-%d %H:%M:%S} | raport_dzienny | {e}\n')
            self.stdout.write(f'BŁĄD WYSYŁKI: {e}')
