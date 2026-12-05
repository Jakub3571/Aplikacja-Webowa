# -*- coding: utf-8 -*-
"""Jednorazowe czyszczenie starych wierszy: usuwa tagi HTML z pól tekstowych
(Uczen, Zgloszenie, Nauczyciel, Pracownik) — dane wprowadzone przed audytem XSS.

Uruchomienie: python manage.py wyczyść_html
"""
from django.core.management.base import BaseCommand
from django.utils.html import strip_tags

from konta.models import Nauczyciel, Pracownik, Uczen, Zgloszenie

TEKSTOWE = ('CharField', 'TextField', 'EmailField', 'URLField')


def _pola_tekstowe(model):
    return [
        f.name for f in model._meta.fields
        if f.get_internal_type() in TEKSTOWE and f.name != 'password'
    ]


def _wyczyść_wartość(wartosc):
    if isinstance(wartosc, str) and '<' in wartosc:
        return strip_tags(wartosc), True
    return wartosc, False


class Command(BaseCommand):
    help = 'Usuwa tagi HTML ze starych rekordów (uczniowie, zgłoszenia, nauczyciele, pracownicy).'

    def handle(self, *args, **options):
        for model in (Uczen, Zgloszenie, Nauczyciel, Pracownik):
            pola = _pola_tekstowe(model)
            zmienione = 0
            for obiekt in model.objects.all():
                zm = []
                for p in pola:
                    nowa, czy_zmieniono = _wyczyść_wartość(getattr(obiekt, p))
                    if czy_zmieniono:
                        setattr(obiekt, p, nowa)
                        zm.append(p)
                # dane JSON zgłoszenia (np. nazwa ucznia w zgłoszeniu o przesunięcie)
                if model is Zgloszenie and isinstance(obiekt.dane, dict):
                    for k in list(obiekt.dane):
                        nowa, czy_zmieniono = _wyczyść_wartość(obiekt.dane[k])
                        if czy_zmieniono:
                            obiekt.dane[k] = nowa
                            if 'dane' not in zm:
                                zm.append('dane')
                if zm:
                    obiekt.save(update_fields=zm)
                    zmienione += 1
            self.stdout.write(f'{model.__name__}: wyczyszczono {zmienione} rekordów')
        self.stdout.write(self.style.SUCCESS('Czyszczenie zakończone.'))