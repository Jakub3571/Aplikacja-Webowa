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

class Przypomnienia60MinNauczycielTests(TestCase):
    """r13: 60 min przed każdą lekcją (jednorazową/cykliczną/umówioną) mail dostają
    ZARÓWNO rodzice (oba adresy), JAK I korepetytor prowadzący lekcję."""

    def setUp(self):
        from konta.models import Nauczyciel
        self.anna = Nauczyciel.objects.create(imie='Anna', nazwisko='Kowalska', email='anna@k.pl')

    def test_korepetytor_i_rodzic_dostaja_maila(self):
        u = _uczen('rodzic@f.pl', 'rodzic2@f.pl')
        lekcja = Lekcja.objects.create(uczen=u, data=timezone.now() + timedelta(minutes=30))
        call_command('wyslij_przypomnienia')
        self.assertEqual(len(mail.outbox), 2)
        do_rodzicow = [m for m in mail.outbox if m.to == ['rodzic@f.pl', 'rodzic2@f.pl']]
        do_nauczyciela = [m for m in mail.outbox if m.to == ['anna@k.pl']]
        self.assertEqual(len(do_rodzicow), 1)
        self.assertEqual(len(do_nauczyciela), 1)
        self.assertIn('Przypomnienie: zajęcia matematyka', do_rodzicow[0].subject)
        self.assertIn('Kasia', do_nauczyciela[0].subject)
        self.assertIn('Anna', do_nauczyciela[0].body)
        self.assertIn('Kasia Nowak', do_nauczyciela[0].body)
        self.assertTrue(PrzypomnienieLekcji.objects.filter(lekcja=lekcja).exists())
        # drugi przebieg — już nie wysyła (znacznik)
        call_command('wyslij_przypomnienia')
        self.assertEqual(len(mail.outbox), 2)

    def test_lekcja_z_karty_przedmiotu_leci_do_korepetytora_z_karty(self):
        from konta.models import Nauczyciel, PrzedmiotUcznia
        Nauczyciel.objects.create(imie='Piotr', nazwisko='Lis', email='piotr@k.pl')
        u = _uczen('rodzic@f.pl')  # korepetytor ucznia: Anna Kowalska (z setUp)
        karta = PrzedmiotUcznia.objects.create(
            uczen=u, przedmiot='fizyka', poziom='rozszerzenie', korepetytor='Piotr Lis',
        )
        Lekcja.objects.create(uczen=u, data=timezone.now() + timedelta(minutes=30), przedmiot_karta=karta)
        call_command('wyslij_przypomnienia')
        do_piotra = [m for m in mail.outbox if m.to == ['piotr@k.pl']]
        self.assertEqual(len(do_piotra), 1)
        self.assertIn('fizyka', do_piotra[0].subject)
        self.assertFalse([m for m in mail.outbox if m.to == ['anna@k.pl']])

    def test_korepetytor_bez_emaila_dostaje_tylko_rodzic(self):
        self.anna.email = ''
        self.anna.save()
        u = _uczen('rodzic@f.pl')
        lekcja = Lekcja.objects.create(uczen=u, data=timezone.now() + timedelta(minutes=30))
        call_command('wyslij_przypomnienia')
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ['rodzic@f.pl'])
        self.assertTrue(PrzypomnienieLekcji.objects.filter(lekcja=lekcja).exists())