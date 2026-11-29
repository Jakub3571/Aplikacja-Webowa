# -*- coding: utf-8 -*-
"""Etap 4e: zgłoszenia — blokada podwójnego wysłania (dubel w 10 s) + przycisk „Przejdź do lekcji”."""
from datetime import timedelta

from django.test import TestCase
from django.utils import timezone

from konta.models import Lekcja, Pracownik, Uczen, Zgloszenie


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


class BlokadaDubliTests(TestCase):
    def setUp(self):
        self.user = Pracownik.objects.create_user('setter', 's@f.pl', 'Sup3rHaslo!')
        self.client.force_login(self.user)

    def _post(self, notatka, strona='/pulpit/'):
        return self.client.post('/zazalenia/', {
            'kategoria': 'aplikacja', 'notatka': notatka, 'strona': strona,
        }, follow=True)

    def test_dubel_w_10s_tworzy_jeden_rekord(self):
        self._post('Prośba o zmianę godziny')
        r = self._post('Prośba o zmianę godziny')
        self.assertEqual(Zgloszenie.objects.count(), 1)
        self.assertContains(r, 'zostało już wysłane')

    def test_rozne_notatki_tworza_dwa(self):
        self._post('Pierwsza treść')
        self._post('Druga treść')
        self.assertEqual(Zgloszenie.objects.count(), 2)

    def test_ta_sama_notatka_ale_inna_strona_to_nie_dubel(self):
        self._post('Ta sama treść', '/pulpit/')
        self._post('Ta sama treść', '/lekcje/')
        self.assertEqual(Zgloszenie.objects.count(), 2)

    def test_stare_zgloszenie_nie_blokuje_nowego(self):
        self._post('Stara treść')
        # postarzamy utworzone o minutę — poza oknem 10 s
        Zgloszenie.objects.update(utworzone=timezone.now() - timedelta(seconds=60))
        self._post('Stara treść')
        self.assertEqual(Zgloszenie.objects.count(), 2)

    def test_dubel_od_innego_uzytkownika_nie_blokuje(self):
        self._post('Wspólna treść')
        inny = Pracownik.objects.create_user('inny', 'i@f.pl', 'Sup3rHaslo!')
        self.client.force_login(inny)
        self._post('Wspólna treść')
        self.assertEqual(Zgloszenie.objects.count(), 2)


class PrzejdzDoLekcjiTests(TestCase):
    def setUp(self):
        self.admin = Pracownik.objects.create_superuser('admin', 'a@f.pl', 'Sup3rHaslo!')
        self.setter = Pracownik.objects.create_user('setter', 's@f.pl', 'Sup3rHaslo!')
        self.uczen = _uczen(umowil=self.setter)

    def test_przycisk_w_liscie_zgloszen(self):
        lekcja = Lekcja.objects.create(uczen=self.uczen, data=timezone.now())
        Zgloszenie.objects.create(
            autor=self.setter, kategoria='zajęcia', tresc='odwołać zajęcia', strona='/kalendarz/',
            dane={'akcja': 'odwolaj_lekcje', 'lekcja_id': lekcja.id,
                  'uczen_id': self.uczen.id, 'uczen': str(self.uczen),
                  'dzien': timezone.localdate().isoformat()},
        )
        self.client.force_login(self.admin)
        r = self.client.get('/zgloszenia/')
        self.assertEqual(r.status_code, 200)
        lok = timezone.localtime(lekcja.data)
        self.assertContains(r, 'Przejdź do lekcji')
        # w HTML & w href jest eskejpowane jako &amp;
        self.assertContains(r, f'/lekcje/?rok={lok.year}&amp;miesiac={lok.month}#uczen-{self.uczen.id}')

    def test_bez_danych_brak_przycisku(self):
        Zgloszenie.objects.create(
            autor=self.setter, kategoria='aplikacja', tresc='pytanie o aplikację', strona='/pulpit/',
        )
        self.client.force_login(self.admin)
        r = self.client.get('/zgloszenia/')
        self.assertNotContains(r, 'Przejdź do lekcji')

    def test_kotwica_wiersza_na_stronie_lekcji(self):
        self.client.force_login(self.admin)
        lok = timezone.localtime(self.uczen.pierwsza_lekcja)
        r = self.client.get(f'/lekcje/?rok={lok.year}&miesiac={lok.month}')
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, f'id="uczen-{self.uczen.id}"')

    def test_zgloszenia_403_dla_settera(self):
        self.client.force_login(self.setter)
        self.assertEqual(self.client.get('/zgloszenia/').status_code, 403)
