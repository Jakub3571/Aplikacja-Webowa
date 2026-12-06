# -*- coding: utf-8 -*-
"""Przypomnienia mailowe: placeholder '-' jako e-mail nie może lecieć do SMTP
(Gmail odpowiada 501) ani powodować spamu w logu — lekcja/osoba dostaje znacznik."""
from datetime import datetime, timedelta

from django.core import mail
from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from konta.models import Lekcja, PrzypomnienieDzienne, PrzypomnienieLekcji, Uczen


def _uczen(email_glowny, email_dodatkowy=''):
    return Uczen.objects.create(
        pierwsza_lekcja=timezone.make_aware(datetime(2026, 12, 7, 16)),
        przedmiot='matematyka', poziom='podstawa', szkola='SP 1',
        imie_ucznia='Kasia', nazwisko_rodzica='Nowak', rodzic='Ewa Nowak',
        telefon_glowny='600111222', email_glowny=email_glowny, telefon_dodatkowy='',
        email_dodatkowy=email_dodatkowy, korepetytor='Anna Kowalska', kto_umowil='szef',
    )


class Przypomnienia60MinTests(TestCase):
    def test_minus_jako_email_nie_leci_i_dostaje_znacznik(self):
        u = _uczen('-')
        lekcja = Lekcja.objects.create(uczen=u, data=timezone.now() + timedelta(minutes=30))
        call_command('wyslij_przypomnienia')
        self.assertEqual(len(mail.outbox), 0)
        self.assertTrue(PrzypomnienieLekcji.objects.filter(lekcja=lekcja).exists())

    def test_prawidlowy_email_dostaje_przypomnienie(self):
        u = _uczen('rodzic@f.pl')
        Lekcja.objects.create(uczen=u, data=timezone.now() + timedelta(minutes=30))
        call_command('wyslij_przypomnienia')
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ['rodzic@f.pl'])


class PrzypomnieniaJutroTests(TestCase):
    def test_minus_jako_email_nie_leci_i_dostaje_znacznik_dzienny(self):
        u = _uczen('-')
        jutro = timezone.localtime(timezone.now()).date() + timedelta(days=1)
        start = timezone.make_aware(datetime.combine(jutro, datetime.min.time())) + timedelta(hours=10)
        Lekcja.objects.create(uczen=u, data=start)
        call_command('wyslij_przypomnienia_jutro')
        self.assertEqual(len(mail.outbox), 0)
        self.assertTrue(PrzypomnienieDzienne.objects.filter(typ='uczen', ref_id=u.id, data=jutro).exists())