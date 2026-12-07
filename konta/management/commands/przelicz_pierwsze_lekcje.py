# -*- coding: utf-8 -*-
"""Jednorazowe przeliczenie „1. lekcji” (Uczen.pierwsza_lekcja) dla wszystkich uczniów.

Po starych przesunięciach lekcji mogło zostać stare wskazanie — tu ustawiamy
najbliższą aktywną (nieodwołaną) lekcję, ale TYLKO gdy obecne wskazanie wisi
w powietrzu (nie ma takiej aktywnej lekcji). Idempotentne — można puścić wielokrotnie.

Użycie: python manage.py przelicz_pierwsze_lekcje
"""
from django.core.management.base import BaseCommand
from django.utils import timezone

from konta.models import Lekcja, Uczen


class Command(BaseCommand):
    help = 'Przelicza pierwsza_lekcja uczniów (tylko urwane wskazania) = najwcześniejsza aktywna lekcja.'

    def handle(self, *args, **options):
        zmienieni = 0
        for u in Uczen.objects.all().order_by('id'):
            aktywne = list(Lekcja.objects.filter(uczen=u, odwolana=False).order_by('data'))
            if not aktywne:
                continue
            pl = u.pierwsza_lekcja
            if pl is not None:
                pl_ok = timezone.localtime(pl).replace(second=0, microsecond=0)
                if any(timezone.localtime(l.data).replace(second=0, microsecond=0) == pl_ok for l in aktywne):
                    continue  # wskazanie OK — nie ruszamy
            stara = pl
            u.pierwsza_lekcja = aktywne[0].data
            u.save(update_fields=['pierwsza_lekcja'])
            zmienieni += 1
            self.stdout.write(f'{u}: {stara} -> {aktywne[0].data}')
        self.stdout.write(self.style.SUCCESS(
            f'Przeliczono „1. lekcję” u {zmienieni} uczniów (wszyscy uczniowie: {Uczen.objects.count()}).'
        ))