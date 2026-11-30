# -*- coding: utf-8 -*-
"""Etap S2: /api/opinia — formularz opinii ze strony publicznej (mail na biuro)."""
import json

from django.core import mail
from django.core.cache import cache
from django.test import TestCase, override_settings


@override_settings(EMAILE_POWIADOMIEN=['biuro.nowoczesne.korepetycje@gmail.com'])
class ApiOpiniaTests(TestCase):
    def setUp(self):
        cache.clear()

    def _post(self, dane):
        return self.client.post('/api/opinia/', data=json.dumps(dane), content_type='application/json')

    def test_wysyla_maila_na_biuro(self):
        r = self._post({'name': 'Ewa Nowak', 'text': 'świetne zajęcia, syn w końcu rozumie matematykę!', 'page': '/'})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()['ok'])
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn('biuro.nowoczesne.korepetycje@gmail.com', mail.outbox[0].to)
        self.assertIn('Nowa opinia', mail.outbox[0].subject)
        self.assertIn('Ewa Nowak', mail.outbox[0].body)
        self.assertIn('syn w końcu rozumie', mail.outbox[0].body)

    def test_get_da_405(self):
        r = self.client.get('/api/opinia/')
        self.assertEqual(r.status_code, 405)
        self.assertEqual(len(mail.outbox), 0)

    def test_honeypot_udaje_sukces_bez_maila(self):
        r = self._post({'name': 'Bot', 'text': 'spam spam spam spam spam', 'website': 'x'})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()['ok'])
        self.assertEqual(len(mail.outbox), 0)

    def test_za_krotka_opinia_400(self):
        r = self._post({'name': 'Ewa', 'text': 'krótkie'})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(len(mail.outbox), 0)

    def test_bez_autora_400(self):
        r = self._post({'name': 'E', 'text': 'całkiem długa treść opinii'})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(len(mail.outbox), 0)

    def test_rate_limit_po_5(self):
        for _ in range(5):
            r = self._post({'name': 'Ewa Nowak', 'text': 'Całkiem dobra opinia testowa.'})
            self.assertEqual(r.status_code, 200)
        self.assertEqual(len(mail.outbox), 5)
        r = self._post({'name': 'Ewa Nowak', 'text': 'Szósta próba — rate limit.'})
        self.assertEqual(r.status_code, 200)  # udajemy sukces
        self.assertEqual(len(mail.outbox), 5)  # ale maila już nie ma
