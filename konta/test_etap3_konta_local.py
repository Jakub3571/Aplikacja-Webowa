
"""Etap 3 listy szefa (sekcja Drobne): konto utworzone bez adresu e-mail
dostaje automatyczny login@konta.local - wtedy NIE wysylamy maila
powitalnego i komunikat mowi wprost, ze nic nie wyslano (adres nie istnieje)."""
from django.core import mail
from django.test import TestCase

from konta.models import Pracownik


class BazaKontaLocal(TestCase):
    def setUp(self):
        self.szef = Pracownik.objects.create_superuser('szef', 'szef@f.pl', 'Sup3rHaslo!')
        self.client.force_login(self.szef)

    def _dane(self, username, email):
        return {
            'username': username,
            'first_name': 'Test',
            'last_name': 'Testowy',
            'email': email,
            'telefon': '',
            'haslo1': 'M0taneHaslo!',
            'haslo2': 'M0taneHaslo!',
            'rola': 'pracownik',
        }

    def _komunikaty(self, response):
        return [str(m) for m in response.context['messages']]

    def _powitalne(self):
        return [m for m in mail.outbox if m.subject.startswith('Witamy w zespole')]

    def test_bez_emaila_bez_wysylki_jest_ostrzezenie(self):
        r = self.client.post('/uzytkownicy/', self._dane('bezmaila', ''), follow=True)
        self.assertEqual(r.status_code, 200)
        u = Pracownik.objects.get(username='bezmaila')
        self.assertTrue(u.email.endswith('@konta.local'))
        self.assertEqual(len(self._powitalne()), 0)
        kom = self._komunikaty(r)
        self.assertTrue(any('Nie wysłano powitalnego e-maila' in k for k in kom))
        self.assertFalse(any('wysłany na adres' in k for k in kom))

    def test_prawdziwy_email_normalnie_wysyla_mail(self):
        r = self.client.post('/uzytkownicy/', self._dane('zmailem', 'nowy@f.pl'), follow=True)
        self.assertEqual(r.status_code, 200)
        powitalne = self._powitalne()
        self.assertEqual(len(powitalne), 1)
        self.assertEqual(powitalne[0].to, ['nowy@f.pl'])
        kom = self._komunikaty(r)
        self.assertTrue(any('Powitalny e-mail wysłany' in k for k in kom))
