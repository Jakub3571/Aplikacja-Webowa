# -*- coding: utf-8 -*-
"""Webhook Discorda per korepetytor (Nauczyciel.discord_webhook_url):
- przy dodaniu ucznia z 1. lekcja POST leci na PRYWATNY kanal korepetytora
  (jesli ma ustawiony webhook), inaczej na globalny DISCORD_WEBHOOK_URL
  ze wzmianka <@discord_id>;
- przy zmianie korepetytora ucznia nowy korepetytor tez dostaje powiadomienie;
- webhook ustawia/zmienia TYLKO szef/koordynator (Uzytkownicy -> edytuj konto
  lub formularz nowego konta) - korepetytor tego pola nie widzi;
- blad webhooka nie psuje zapisu ucznia."""
import json
import os
from datetime import date, datetime, time, timedelta
from unittest import mock

from django.test import TestCase
from django.utils import timezone

from konta.models import Dostepnosc, Nauczyciel, Pracownik
from konta.models import PrzedmiotNauczyciela, Uczen

WEBHOOK_T = 'https://discord.com/api/webhooks/111111/aaa-token'
WEBHOOK_G = 'https://discord.com/api/webhooks/999999/globalny-token'
WEBHOOK_OLA = 'https://discord.com/api/webhooks/222222/ola-token'
WEBHOOK_NEW = 'https://discord.com/api/webhooks/333333/nowy'
WEBHOOK_ADAS = 'https://discord.com/api/webhooks/444444/adas'
DISCORD_ID = '123456789012345678'


class BazaWebhook(TestCase):
    def setUp(self):
        self.nauczyciel = Nauczyciel.objects.create(
            imie='Jan', nazwisko='Kowalski', email='jan@k.pl',
            discord_webhook_url=WEBHOOK_T, discord_id=DISCORD_ID,
        )
        PrzedmiotNauczyciela.objects.create(
            nauczyciel=self.nauczyciel,
            przedmiot='matematyka', poziom='srednia rozszerzenie',
        )
        self.szef = Pracownik.objects.create_superuser(
            'szef', 'szef@f.pl', 'Sup3rHaslo!')
        self.umawiacz = Pracownik.objects.create_user(
            'umawiacz', 'u@f.pl', 'Sup3rHaslo!')
        self.konto_korp = Pracownik.objects.create_user(
            'jkowalski', 'jan@k.pl', 'Sup3rHaslo!')
        self.konto_korp.nauczyciel = self.nauczyciel
        self.konto_korp.save()
        self.dzien = date.today() + timedelta(days=7)
        Dostepnosc.objects.create(
            nauczyciel=self.nauczyciel,
            data_od=self.dzien, data_do=self.dzien,
            godzina_od=time(10, 0), godzina_do=time(18, 0),
        )
        self.dane = {
            'data_pierwszej_lekcji': self.dzien.isoformat(),
            'godzina_pierwszej_lekcji': '10:00',
            'przedmiot': 'matematyka',
            'poziom': 'srednia rozszerzenie',
            'imie_ucznia': 'Kasia',
            'nazwisko_rodzica': 'Nowak',
            'rodzic': 'Ewa Nowak',
            'telefon_glowny': '600100200',
            'email_glowny': 'ewa@f.pl',
            'telefon_dodatkowy': '',
            'email_dodatkowy': '',
            'korepetytor': 'Jan Kowalski',
            'notatka_od_rodzica': '',
        }

    def _post_ucznia(self):
        return self.client.post('/uczniowie/', self.dane)

    def _wywolania(self, m):
        out = []
        for call in m.call_args_list:
            req = call[0][0]
            out.append({
                'url': req.full_url,
                'payload': json.loads(req.data.decode('utf-8')),
            })
        return out


class PowiadomieniePierwszaLekcjaTests(BazaWebhook):
    def test_prywatny_webhook_korepetytora_ma_priorytet(self):
        self.client.force_login(self.umawiacz)
        with mock.patch.dict(os.environ, {'DISCORD_WEBHOOK_URL': WEBHOOK_G}), \
                mock.patch('urllib.request.urlopen') as m:
            r = self._post_ucznia()
        self.assertEqual(r.status_code, 302)
        self.assertEqual(Uczen.objects.count(), 1)
        wywolania = self._wywolania(m)
        self.assertEqual(len(wywolania), 1)
        self.assertEqual(wywolania[0]['url'], WEBHOOK_T)
        tresc = wywolania[0]['payload']['content']
        self.assertIn('Kasia Nowak', tresc)
        self.assertIn('matematyka', tresc)
        self.assertIn('<@' + DISCORD_ID + '>', tresc)
        self.assertIn(self.dzien.strftime('%d.%m.%Y'), tresc)

    def test_fallback_na_globalny_ze_wzmianka(self):
        self.nauczyciel.discord_webhook_url = ''
        self.nauczyciel.save()
        self.client.force_login(self.umawiacz)
        with mock.patch.dict(os.environ, {'DISCORD_WEBHOOK_URL': WEBHOOK_G}), \
                mock.patch('urllib.request.urlopen') as m:
            r = self._post_ucznia()
        self.assertEqual(r.status_code, 302)
        wywolania = self._wywolania(m)
        self.assertEqual(len(wywolania), 1)
        self.assertEqual(wywolania[0]['url'], WEBHOOK_G)
        self.assertTrue(
            wywolania[0]['payload']['content'].startswith('<@' + DISCORD_ID + '>'))

    def test_bez_zadnego_webhooka_nie_strzela_i_nie_psuje(self):
        self.nauczyciel.discord_webhook_url = ''
        self.nauczyciel.save()
        self.client.force_login(self.umawiacz)
        env = {k: v for k, v in os.environ.items() if k != 'DISCORD_WEBHOOK_URL'}
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch('urllib.request.urlopen') as m:
            r = self._post_ucznia()
        self.assertEqual(r.status_code, 302)
        self.assertEqual(Uczen.objects.count(), 1)
        m.assert_not_called()

    def test_blad_webhooka_nie_psuje_zapisu_ucznia(self):
        self.client.force_login(self.umawiacz)
        with mock.patch('urllib.request.urlopen', side_effect=OSError('blad')):
            r = self._post_ucznia()
        self.assertEqual(r.status_code, 302)
        self.assertEqual(Uczen.objects.count(), 1)

    def test_zmiana_korepetytora_wysyla_do_nowego(self):
        drugi = Nauczyciel.objects.create(
            imie='Ola', nazwisko='Zet', email='ola@k.pl',
            discord_webhook_url=WEBHOOK_OLA,
        )
        PrzedmiotNauczyciela.objects.create(
            nauczyciel=drugi,
            przedmiot='matematyka', poziom='srednia rozszerzenie',
        )
        start = timezone.make_aware(datetime.combine(self.dzien, time(10, 0)))
        uczen = Uczen.objects.create(
            pierwsza_lekcja=start,
            przedmiot='matematyka', poziom='srednia rozszerzenie',
            imie_ucznia='Kasia', nazwisko_rodzica='Nowak',
            rodzic='Ewa Nowak', telefon_glowny='600100200',
            email_glowny='ewa@f.pl',
            korepetytor='Jan Kowalski', kto_umowil='umawiacz',
            umowil=self.umawiacz,
        )
        self.client.force_login(self.szef)
        dane = dict(self.dane)
        dane['korepetytor'] = 'Ola Zet'
        with mock.patch('urllib.request.urlopen') as m:
            r = self.client.post('/uczniowie/%d/edytuj/' % uczen.id, dane)
        self.assertEqual(r.status_code, 302)
        wywolania = self._wywolania(m)
        self.assertEqual(len(wywolania), 1)
        self.assertEqual(wywolania[0]['url'], WEBHOOK_OLA)
        uczen.refresh_from_db()
        self.assertEqual(uczen.korepetytor, 'Ola Zet')


class WebhookNaKoncieTests(BazaWebhook):
    def _edytuj(self, webhook):
        url = '/uzytkownicy/%d/edytuj/' % self.konto_korp.id
        return self.client.post(url, {
            'zapisz_discord_webhook': '1',
            'discord_webhook_url': webhook,
        })

    def test_szef_ustawia_webhook_przy_edycji_konta(self):
        self.client.force_login(self.szef)
        r = self._edytuj(WEBHOOK_NEW)
        self.assertEqual(r.status_code, 302)
        self.nauczyciel.refresh_from_db()
        self.assertEqual(self.nauczyciel.discord_webhook_url, WEBHOOK_NEW)

    def test_szef_usuwa_webhook_pustym_polem(self):
        self.client.force_login(self.szef)
        r = self._edytuj('')
        self.assertEqual(r.status_code, 302)
        self.nauczyciel.refresh_from_db()
        self.assertEqual(self.nauczyciel.discord_webhook_url, '')

    def test_zly_webhook_odrzucony_i_niezapisany(self):
        self.client.force_login(self.szef)
        r = self._edytuj('https://evil.example/phishing')
        self.assertEqual(r.status_code, 302)
        self.nauczyciel.refresh_from_db()
        self.assertEqual(self.nauczyciel.discord_webhook_url, WEBHOOK_T)

    def test_pracownik_nie_ma_dostepu_do_edycji_konta(self):
        self.client.force_login(self.umawiacz)
        url = '/uzytkownicy/%d/edytuj/' % self.konto_korp.id
        r = self.client.get(url)
        self.assertEqual(r.status_code, 403)
        r = self._edytuj('https://discord.com/api/webhooks/666666/x')
        self.assertEqual(r.status_code, 403)
        self.nauczyciel.refresh_from_db()
        self.assertEqual(self.nauczyciel.discord_webhook_url, WEBHOOK_T)

    def test_korepetytor_nie_widzi_webhooka_na_swoim_konto(self):
        self.client.force_login(self.konto_korp)
        r = self.client.get('/moj-tydzien/')
        self.assertEqual(r.status_code, 200)
        self.assertNotIn(WEBHOOK_T, r.content.decode())
        r = self.client.get(
            '/korepetytorzy/dane/?przedmiot=matematyka&poziom=srednia+rozszerzenie')
        self.assertNotIn(WEBHOOK_T, r.content.decode())

    def test_korepetytor_nie_moze_zmienic_webhooka(self):
        self.client.force_login(self.konto_korp)
        url = '/nauczyciele/%d/kalendarz/dane/' % self.nauczyciel.id
        r = self.client.post(url, {
            'dzien': date.today().isoformat(),
            'akcja': 'zapisz_discord_id',
            'discord_id': '999888777666555444',
            'discord_webhook_url': 'https://discord.com/api/webhooks/666666/x',
        })
        self.assertEqual(r.status_code, 200)
        self.nauczyciel.refresh_from_db()
        self.assertEqual(self.nauczyciel.discord_id, '999888777666555444')
        self.assertEqual(self.nauczyciel.discord_webhook_url, WEBHOOK_T)

    def _nowe_konto(self, username, email, webhook):
        return {
            'username': username, 'first_name': 'A', 'last_name': 'B',
            'email': email, 'telefon': '',
            'haslo1': 'M0taneHaslo!', 'haslo2': 'M0taneHaslo!',
            'rola': 'nauczyciel',
            'w_przedmiot': ['matematyka'],
            'w_poziom': ['podstawowka'],
            'w_stawka': ['100'],
            'discord_webhook_url': webhook,
        }

    def test_tworzenie_konta_korepetytora_z_webhookiem(self):
        self.client.force_login(self.szef)
        dane = self._nowe_konto('ami', 'adas@f.pl', WEBHOOK_ADAS)
        dane['first_name'] = 'Adas'
        dane['last_name'] = 'Mialczynski'
        r = self.client.post('/uzytkownicy/', dane, follow=True)
        self.assertEqual(r.status_code, 200)
        karta = Nauczyciel.objects.get(email='adas@f.pl')
        self.assertEqual(karta.discord_webhook_url, WEBHOOK_ADAS)

    def test_tworzenie_konta_bez_webhooka_dziala(self):
        self.client.force_login(self.szef)
        dane = self._nowe_konto('bezweb', 'beata@f.pl', '')
        r = self.client.post('/uzytkownicy/', dane, follow=True)
        self.assertEqual(r.status_code, 200)
        karta = Nauczyciel.objects.get(email='beata@f.pl')
        self.assertEqual(karta.discord_webhook_url, '')

    def test_zly_webhook_przy_tworzeniu_konta_odrzuca_formularz(self):
        self.client.force_login(self.szef)
        dane = self._nowe_konto('zlyweb', 'zly@f.pl', 'nie-to-webhook')
        r = self.client.post('/uzytkownicy/', dane)
        self.assertEqual(r.status_code, 200)
        self.assertFalse(Pracownik.objects.filter(username='zlyweb').exists())
        self.assertFalse(Nauczyciel.objects.filter(email='zly@f.pl').exists())

class DiscordRetry429Tests(BazaWebhook):
    """r15: HTTP 429 (rate limit Discorda) = retry z backoffem — 3 próby, potem sukces."""

    def _uczen(self):
        return Uczen.objects.create(
            pierwsza_lekcja=timezone.now() + timedelta(days=5),
            przedmiot='matematyka', poziom='srednia rozszerzenie', szkola='SP 1',
            imie_ucznia='Kasia', nazwisko_rodzica='Nowak', rodzic='Ewa Nowak',
            telefon_glowny='600', email_glowny='ewa@f.pl', telefon_dodatkowy='',
            korepetytor='Jan Kowalski', kto_umowil='szef',
        )

    def test_429_dwa_razy_potem_sukces_trzy_wywolania(self):
        import urllib.error
        from konta.views import wyslij_discord_pierwsza_lekcja

        class Odpowiedz:
            def read(self):
                return b'ok'
            def __enter__(self):
                return self
            def __exit__(self, *a):
                return False

        def fake_urlopen(zadanie, timeout=0):
            fake_urlopen.calls += 1
            if fake_urlopen.calls <= 2:
                raise urllib.error.HTTPError(zadanie.full_url, 429, 'Too Many Requests', {}, None)
            return Odpowiedz()
        fake_urlopen.calls = 0

        with mock.patch('urllib.request.urlopen', side_effect=fake_urlopen), \
             mock.patch('time.sleep') as sen:
            wyslij_discord_pierwsza_lekcja(None, self._uczen())
        self.assertEqual(fake_urlopen.calls, 3)
        self.assertEqual(sen.call_count, 2)

    def test_blad_nie_rzuca_wyjatka(self):
        import urllib.error
        from konta.views import wyslij_discord_pierwsza_lekcja

        def fake_urlopen(zadanie, timeout=0):
            raise urllib.error.HTTPError(zadanie.full_url, 500, 'Server Error', {}, None)

        with mock.patch('urllib.request.urlopen', side_effect=fake_urlopen), \
             mock.patch('time.sleep'):
            wyslij_discord_pierwsza_lekcja(None, self._uczen())