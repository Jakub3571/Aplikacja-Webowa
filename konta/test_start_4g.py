# -*- coding: utf-8 -*-
"""Etap 4g: Start — „Na dziś” dla szefa/koordynatora + instrukcja krok po kroku dla settera/korepetytora."""
from datetime import timedelta
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from konta.models import Lekcja, Nauczyciel, OcenaLekcji, Pracownik, Uczen, UstawieniaPlatnosci, Zgloszenie


def _uczen(**kw):
    bazowe = dict(
        pierwsza_lekcja=timezone.now() + timedelta(days=2),
        przedmiot='matematyka', poziom='podstawówka', szkola='SP 1',
        imie_ucznia='Kasia', nazwisko_rodzica='Nowak', rodzic='Ewa Nowak',
        telefon_glowny='600100200', email_glowny='ewa@f.pl',
        korepetytor='Jan Kowalski', kto_umowil='setter', umowil=None,
    )
    bazowe.update(kw)
    return Uczen.objects.create(**bazowe)


class NaDzisTests(TestCase):
    def setUp(self):
        self.admin = Pracownik.objects.create_superuser('admin', 'a@f.pl', 'Sup3rHaslo!')
        self.setter = Pracownik.objects.create_user('setter', 's@f.pl', 'Sup3rHaslo!')
        self.client.force_login(self.admin)

    def test_szef_widzi_na_dzis(self):
        r = self.client.get('/pulpit/')
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'Na dziś')
        self.assertContains(r, 'Przeterminowane płatności')
        self.assertContains(r, 'Aktywne zgłoszenia')
        self.assertContains(r, 'Lekcje bez feedbacku')
        self.assertContains(r, 'bez fanpage')
        self.assertContains(r, 'Braki danych')

    def test_na_dzis_pokazuje_aktywne_zgloszenie(self):
        Zgloszenie.objects.create(autor=self.setter, kategoria='aplikacja', tresc='nie dziala cos', strona='/pulpit/')
        r = self.client.get('/pulpit/')
        self.assertContains(r, 'Aktywne zgłoszenia (1)')
        self.assertContains(r, 'nie dziala cos')

    def test_na_dzis_pokazuje_lekcje_bez_feedbacku(self):
        u = _uczen(umowil=self.setter)
        Lekcja.objects.create(uczen=u, data=timezone.now() - timedelta(days=1))  # bez oceny
        r = self.client.get('/pulpit/')
        self.assertContains(r, 'Lekcje bez feedbacku (1)')
        self.assertContains(r, 'Kasia Nowak')

    def test_na_dzis_bez_fanpage_ponad_48h(self):
        u = _uczen(umowil=self.setter, na_fanpage=False)
        lekcja = Lekcja.objects.create(uczen=u, data=timezone.now() - timedelta(hours=72))
        OcenaLekcji.objects.create(lekcja=lekcja, odbyla_sie=True, temat='x')
        r = self.client.get('/pulpit/')
        self.assertContains(r, 'bez fanpage > 48 h (1)')
        self.assertContains(r, 'Kasia Nowak')
        # uczeń NA fanpage nie ląduje na liście
        u.na_fanpage = True
        u.save(update_fields=['na_fanpage'])
        r = self.client.get('/pulpit/')
        self.assertContains(r, 'bez fanpage > 48 h (0)')

    def test_na_dzis_braki_danych(self):
        _uczen(umowil=self.setter, telefon_glowny='-', email_glowny='-')
        r = self.client.get('/pulpit/')
        self.assertContains(r, 'Braki danych (1)')
        self.assertContains(r, 'telefon')
        self.assertContains(r, 'e-mail')

    def test_na_dzis_przeterminowana_platnosc(self):
        dzis = timezone.localdate()
        poprz = (dzis.replace(day=1) - timedelta(days=1)).replace(day=1)  # 1. dzień zeszłego miesiąca
        u = _uczen(umowil=self.setter)
        UstawieniaPlatnosci.objects.create(
            uczen=u, rodzaj='miesieczna', kwota_okresu=Decimal('100'),
            termin_dzien=1, okresy_start=poprz,
        )
        r = self.client.get('/pulpit/')
        self.assertContains(r, 'Przeterminowane płatności (1)')
        self.assertContains(r, 'Kasia Nowak')
        self.assertContains(r, '200,00')  # dwa okresy (zeszły + bieżący miesiąc) po 100 zł


class InstrukcjaTests(TestCase):
    def setUp(self):
        self.admin = Pracownik.objects.create_superuser('admin', 'a@f.pl', 'Sup3rHaslo!')
        self.setter = Pracownik.objects.create_user('setter', 's@f.pl', 'Sup3rHaslo!')

    def test_setter_widzi_instrukcje_bez_na_dzis(self):
        self.client.force_login(self.setter)
        r = self.client.get('/pulpit/')
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'Instrukcja korzystania z panelu')
        self.assertContains(r, 'Dodaj ucznia')
        self.assertNotContains(r, 'Na dziś')

    def test_korepetytor_widzi_instrukcje_i_moj_tydzien(self):
        n = Nauczyciel.objects.create(imie='Jan', nazwisko='Kowalski', email='j@f.pl', aktywny=True)
        Pracownik.objects.create_user('kowal', 'k@f.pl', 'Sup3rHaslo!', nauczyciel=n)
        self.client.force_login(Pracownik.objects.get(username='kowal'))
        r = self.client.get('/pulpit/')
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'Jesteś korepetytorem')
        self.assertContains(r, 'Mój tydzień')
        self.assertNotContains(r, 'Na dziś')

    def test_szef_nie_widzi_instrukcji(self):
        self.client.force_login(self.admin)
        r = self.client.get('/pulpit/')
        self.assertNotContains(r, 'Instrukcja korzystania z panelu')


class PulpitUkladTests(TestCase):
    """Etap 4h: Start — karty jedna pod drugą, pełna szerokość (klasa pulpit-uklad)."""

    def setUp(self):
        self.admin = Pracownik.objects.create_superuser('admin', 'a@f.pl', 'Sup3rHaslo!')
        self.setter = Pracownik.objects.create_user('setter', 's@f.pl', 'Sup3rHaslo!')

    def test_szef_i_setter_maja_pulpit_uklad(self):
        self.client.force_login(self.admin)
        r = self.client.get('/pulpit/')
        self.assertContains(r, '<div class="pulpit-uklad">')
        self.client.force_login(self.setter)
        r = self.client.get('/pulpit/')
        self.assertContains(r, '<div class="pulpit-uklad">')

    def test_css_pulpit_uklad_karta_pelna_szerokosc(self):
        import os
        from django.conf import settings
        sciezka = os.path.join(settings.BASE_DIR, 'static', 'css', 'style.css')
        with open(sciezka, encoding='utf-8') as plik:
            css = plik.read()
        self.assertIn('.pulpit-uklad { display: flex; flex-direction: column; gap: 1rem; }', css)
        self.assertIn('.pulpit-uklad .karta { margin-top: 0; max-width: none; width: 100%; }', css)
