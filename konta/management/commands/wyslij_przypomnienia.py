# -*- coding: utf-8 -*-
"""Wysyła przypomnienia o lekcjach (jednorazowych, cyklicznych i umówionych — wszystkie z tabeli Lekcja).

Zasada: przypomnienie leci 60 minut przed startem lekcji — do RODZICÓW (oba maile ucznia)
ORAZ do KOREPETYTORA prowadzącego lekcję.
Jeśli lekcja została dodana później niż na 60 minut przed startem
(np. 20 minut przed), przypomnienie leci natychmiast po dodaniu.
Każda lekcja dostaje przypomnienie tylko raz — zapisujemy znacznik.
"""
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.core.mail import send_mail
from django.utils import timezone

from konta.models import Lekcja, PrzypomnienieLekcji
from konta.views import _nauczyciel_lekcji, zapisz_blad_maila


class Command(BaseCommand):
    help = 'Wysyla przypomnienia o lekcjach (60 min przed startem; natychmiast dla dodanych krotko przed).'

    def handle(self, *args, **options):
        teraz = timezone.now()
        wyslane = 0
        okno = timedelta(minutes=60)
        for lekcja in Lekcja.objects.select_related('uczen').filter(data__gte=teraz, odwolana=False):
            if PrzypomnienieLekcji.objects.filter(lekcja=lekcja).exists():
                continue
            start = timezone.localtime(lekcja.data)
            if start - teraz <= okno:
                uczen = lekcja.uczen
                # pomijamy uczniów z archiwum (zakończona współpraca)
                if uczen.zakonczona:
                    PrzypomnienieLekcji.objects.create(lekcja=lekcja)
                    continue
                # przedmiot i link Meet: z karty przedmiotu dodatkowego, gdy lekcja do niej należy
                if lekcja.przedmiot_karta_id:
                    karta = lekcja.przedmiot_karta
                    przedmiot_info = karta.przedmiot
                    korepetytor_info = karta.korepetytor
                    link_info = karta.link_meet or uczen.link_meet
                else:
                    przedmiot_info = uczen.przedmiot
                    korepetytor_info = uczen.korepetytor
                    link_info = uczen.link_meet
                # przypomnienie idzie na oba maile rodzica (główny + dodatkowy)
                adresy = [a.strip() for a in (uczen.email_glowny, uczen.email_dodatkowy) if a and '@' in a]
                # oraz do korepetytora prowadzącego tę lekcję
                nauczyciel = _nauczyciel_lekcji(lekcja, uczen)
                email_nauczyciela = nauczyciel.email.strip() if (nauczyciel and nauczyciel.email and '@' in nauczyciel.email) else ''
                wyslano_do_kogos = False
                if adresy:
                    tresc = (
                        'Dzień dobry,\n\n'
                        f'przypomnienie o zajęciach {przedmiot_info} dla {uczen.imie_ucznia}:\n\n'
                        f'{start:%d.%m.%Y o godz. %H:%M}\n'
                        f'Korepetytor: {korepetytor_info}\n'
                    )
                    if link_info:
                        tresc += f'\nLink do zajęć: {link_info}\n'
                    tresc += '\nDo zobaczenia na zajęciach!\n'
                    try:
                        send_mail(
                            f'Przypomnienie: zajęcia {przedmiot_info} — {start:%d.%m.%Y %H:%M}',
                            tresc,
                            None,
                            adresy,
                        )
                        wyslano_do_kogos = True
                    except Exception as e:
                        zapisz_blad_maila('przypomnienie_o_lekcji_rodzic', e)
                if email_nauczyciela:
                    tresc_n = (
                        f'Dzień dobry {nauczyciel.imie},\n\n'
                        'przypomnienie o zajęciach:\n\n'
                        f'{start:%d.%m.%Y o godz. %H:%M} — {przedmiot_info}\n'
                        f'Uczeń: {uczen.imie_ucznia} {uczen.nazwisko_rodzica}\n'
                        f'Rodzic: {uczen.rodzic} (tel. {uczen.telefon_glowny})\n'
                    )
                    if link_info:
                        tresc_n += f'\nLink do zajęć: {link_info}\n'
                    tresc_n += '\nDo zobaczenia na zajęciach!\n'
                    try:
                        send_mail(
                            f'Przypomnienie: zajęcia {przedmiot_info} — {uczen.imie_ucznia} — {start:%d.%m.%Y %H:%M}',
                            tresc_n,
                            None,
                            [email_nauczyciela],
                        )
                        wyslano_do_kogos = True
                    except Exception as e:
                        zapisz_blad_maila('przypomnienie_o_lekcji_nauczyciel', e)
                # znacznik tylko gdy nie było komu wysłać albo choć jeden mail poszedł
                # (przy błędzie SMTP próbujemy ponownie w następnym przebiegu)
                if wyslano_do_kogos or not (adresy or email_nauczyciela):
                    PrzypomnienieLekcji.objects.create(lekcja=lekcja)
                if wyslano_do_kogos:
                    wyslane += 1
        self.stdout.write(f'Przypomnienia wyslane: {wyslane}')