"""Etap 1+2 punktu kontrolnego uprawnień (idea Agent Defender):
model DecyzjaUprawnienia, sprawdz_uprawnienie(), dekorator @punkt_kontrolny
podpięty pod wrażliwe widoki. Każda próba (dozwolona/odrzucona) jest w logu."""

from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import AnonymousUser
from django.http import HttpResponse
from django.test import RequestFactory, TestCase

from konta.models import DecyzjaUprawnienia, Nauczyciel, Pracownik
from konta.uprawnienia import (
    AKCJE_UPRAWNIENIA,
    DOZWOL,
    ODRZUC,
    punkt_kontrolny,
    rola_uzytkownika,
    sprawdz_uprawnienie,
)


def _prosty_widok(request):
    return HttpResponse('OK')


class BazaPunktKontrolny(TestCase):
    def setUp(self):
        self.szef = Pracownik.objects.create_superuser('szef', 's@f.pl', 'Sup3rHaslo!')
        self.koordynator = Pracownik.objects.create_user('koordynator1', 'k@f.pl', 'Sup3rHaslo!')
        self.koordynator.stanowisko = 'koordynator'
        self.koordynator.save()
        self.pracownik = Pracownik.objects.create_user('pracownik', 'p@f.pl', 'Sup3rHaslo!')
        self.nauczyciel = Nauczyciel.objects.create(imie='Anna', nazwisko='Kowalska', email='a@k.pl')
        self.korepetytor = Pracownik.objects.create_user('tutor', 't@f.pl', 'Sup3rHaslo!', nauczyciel=self.nauczyciel)


class RolaUzytkownikaTests(BazaPunktKontrolny):
    def test_role_rozpoznawane(self):
        self.assertEqual(rola_uzytkownika(self.szef), 'szef')
        self.assertEqual(rola_uzytkownika(self.koordynator), 'koordynator')
        self.assertEqual(rola_uzytkownika(self.korepetytor), 'korepetytor')
        self.assertEqual(rola_uzytkownika(self.pracownik), 'pracownik')
        self.assertEqual(rola_uzytkownika(AnonymousUser()), 'niezalogowany')

    def test_katalog_akcji_ma_role_i_opis(self):
        for akcja, polisa in AKCJE_UPRAWNIENIA.items():
            with self.subTest(akcja=akcja):
                self.assertTrue(polisa['role'], 'pusta lista ról')
                self.assertTrue(polisa['opis'])


class SprawdzUprawnienieTests(BazaPunktKontrolny):
    def test_szef_dostaje_dozwol_i_loguje_decyzje(self):
        decyzja, powod = sprawdz_uprawnienie(self.szef, 'usun_konto_na_stale')
        self.assertEqual(decyzja, DOZWOL)
        self.assertEqual(DecyzjaUprawnienia.objects.count(), 1)
        d = DecyzjaUprawnienia.objects.first()
        self.assertEqual(d.uzytkownik, self.szef)
        self.assertEqual(d.akcja, 'usun_konto_na_stale')
        self.assertEqual(d.decyzja, DOZWOL)
        self.assertIn('szef', d.powod)

    def test_pracownik_dostaje_odrzuc_i_loguje(self):
        decyzja, powod = sprawdz_uprawnienie(self.pracownik, 'usun_konto_na_stale')
        self.assertEqual(decyzja, ODRZUC)
        self.assertIn('pracownik', powod)
        self.assertEqual(DecyzjaUprawnienia.objects.first().decyzja, ODRZUC)

    def test_koordynator_nie_moze_dezaktywowac_ani_usuwac_na_stale(self):
        # zgodne z obecnym działaniem aplikacji: zarządzanie kontami = tylko szef
        decyzja, _ = sprawdz_uprawnienie(self.koordynator, 'dezaktywuj_konto')
        self.assertEqual(decyzja, ODRZUC)
        decyzja, _ = sprawdz_uprawnienie(self.koordynator, 'usun_konto_na_stale')
        self.assertEqual(decyzja, ODRZUC)
        decyzja, _ = sprawdz_uprawnienie(self.koordynator, 'zarzadzaj_uzytkownikami')
        self.assertEqual(decyzja, DOZWOL)

    def test_nieznana_akcja_fail_closed(self):
        decyzja, powod = sprawdz_uprawnienie(self.szef, 'tajna_akcja')
        self.assertEqual(decyzja, ODRZUC)
        self.assertIn('Nieznana akcja', powod)

    def test_niezalogowany_odrzucony_i_log_ma_brak_uzytkownika(self):
        decyzja, _ = sprawdz_uprawnienie(AnonymousUser(), 'usun_konto_na_stale')
        self.assertEqual(decyzja, ODRZUC)
        d = DecyzjaUprawnienia.objects.first()
        self.assertIsNone(d.uzytkownik)

    def test_request_dodaje_ip_i_user_agent_do_logu(self):
        rf = RequestFactory()
        req = rf.post('/x/', REMOTE_ADDR='10.0.0.1', HTTP_USER_AGENT='test-agent/1.0')
        req.user = self.szef
        sprawdz_uprawnienie(self.szef, 'zakoncz_wspolprace', request=req, szczegoly='uczeń #5')
        d = DecyzjaUprawnienia.objects.first()
        self.assertEqual(d.ip, '10.0.0.1')
        self.assertEqual(d.user_agent, 'test-agent/1.0')
        self.assertEqual(d.szczegoly, 'uczeń #5')

    def test_x_forwarded_for_wchodzi_do_logu(self):
        rf = RequestFactory()
        req = rf.post('/x/', HTTP_X_FORWARDED_FOR='203.0.113.7, 10.0.0.1', REMOTE_ADDR='10.0.0.1')
        req.user = self.szef
        sprawdz_uprawnienie(self.szef, 'zakoncz_wspolprace', request=req)
        self.assertEqual(DecyzjaUprawnienia.objects.first().ip, '203.0.113.7')


class PunktKontrolnyDekoratorTests(BazaPunktKontrolny):
    def _request(self, user):
        req = RequestFactory().post('/x/', REMOTE_ADDR='192.168.1.10', HTTP_USER_AGENT='dekorator-test')
        req.user = user
        return req

    def test_dozwolony_widok_przechodzi(self):
        widok = punkt_kontrolny('webhook_discord')(_prosty_widok)
        r = widok(self._request(self.pracownik))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(DecyzjaUprawnienia.objects.count(), 1)
        self.assertEqual(DecyzjaUprawnienia.objects.first().decyzja, DOZWOL)

    def test_odrzucony_widok_dostaje_403_i_log(self):
        widok = punkt_kontrolny('usun_konto_na_stale')(_prosty_widok)
        r = widok(self._request(self.pracownik))
        self.assertEqual(r.status_code, 403)
        self.assertIn(b'odrzucona', r.content)
        d = DecyzjaUprawnienia.objects.first()
        self.assertEqual(d.decyzja, ODRZUC)
        self.assertEqual(d.ip, '192.168.1.10')

    def test_kolejnosc_pod_login_required_niezalogowany_dostaje_redirect(self):
        # dekorator POD @login_required: najpierw przekierowanie na logowanie (302),
        # punkt kontrolny w ogóle się nie wykonuje (brak wpisu w logu, brak 403)
        widok = login_required(punkt_kontrolny('usun_konto_na_stale')(_prosty_widok))
        r = widok(self._request(AnonymousUser()))
        self.assertEqual(r.status_code, 302)
        self.assertEqual(DecyzjaUprawnienia.objects.count(), 0)


class PunktKontrolnyIntegracjaTests(BazaPunktKontrolny):
    """Etap 2: dekoratory na prawdziwych widokach — decyzja zgodna z dawnymi
    guardami (nic się nie zmienia w działaniu), każda próba jest w logu."""

    def _uczen(self):
        from datetime import datetime
        from django.utils import timezone
        from konta.models import Uczen
        return Uczen.objects.create(
            pierwsza_lekcja=timezone.make_aware(datetime(2026, 10, 6, 17)),
            przedmiot='matematyka', poziom='podstawowka',
            imie_ucznia='Kasia', nazwisko_rodzica='Nowak', rodzic='Ewa Nowak',
            telefon_glowny='600100200', email_glowny='e@f.pl',
            telefon_dodatkowy='', email_dodatkowy='',
            korepetytor='Anna Kowalska', kto_umowil='szef',
        )

    def test_pracownik_na_uzytkownikach_dostaje_403_i_log(self):
        self.client.force_login(self.pracownik)
        DecyzjaUprawnienia.objects.all().delete()
        r = self.client.get('/uzytkownicy/')
        self.assertEqual(r.status_code, 403)
        d = DecyzjaUprawnienia.objects.get()
        self.assertEqual(d.akcja, 'zarzadzaj_uzytkownikami')
        self.assertEqual(d.decyzja, ODRZUC)
        self.assertEqual(d.uzytkownik, self.pracownik)
        self.assertTrue(d.ip)  # klient testowy ma REMOTE_ADDR

    def test_koordynator_na_uzytkownikach_przechodzi_i_loguje_dozwol(self):
        self.client.force_login(self.koordynator)
        DecyzjaUprawnienia.objects.all().delete()
        r = self.client.get('/uzytkownicy/')
        self.assertEqual(r.status_code, 200)
        d = DecyzjaUprawnienia.objects.get()
        self.assertEqual(d.decyzja, DOZWOL)
        self.assertEqual(d.akcja, 'zarzadzaj_uzytkownikami')

    def test_koordynator_nie_dezaktywuje_konta_403_i_log(self):
        self.client.force_login(self.koordynator)
        DecyzjaUprawnienia.objects.all().delete()
        r = self.client.post(f'/uzytkownicy/{self.pracownik.id}/konto/')
        self.assertEqual(r.status_code, 403)
        self.pracownik.refresh_from_db()
        self.assertTrue(self.pracownik.is_active)  # konto nietknięte
        d = DecyzjaUprawnienia.objects.get()
        self.assertEqual(d.akcja, 'dezaktywuj_konto')
        self.assertEqual(d.decyzja, ODRZUC)

    def test_szef_dezaktywuje_konto_i_loguje_dozwol(self):
        self.client.force_login(self.szef)
        DecyzjaUprawnienia.objects.all().delete()
        r = self.client.post(f'/uzytkownicy/{self.pracownik.id}/konto/', follow=True)
        self.assertEqual(r.status_code, 200)
        self.pracownik.refresh_from_db()
        self.assertFalse(self.pracownik.is_active)
        # follow=True przechodzi też przez redirect na /uzytkownicy/ — bierzemy wpis o akcji
        d = DecyzjaUprawnienia.objects.filter(akcja='dezaktywuj_konto').get()
        self.assertEqual(d.decyzja, DOZWOL)
        self.assertEqual(d.akcja, 'dezaktywuj_konto')

    def test_pracownik_nie_zakonczy_wspolpracy_403_i_log(self):
        uczen = self._uczen()
        self.client.force_login(self.pracownik)
        DecyzjaUprawnienia.objects.all().delete()
        r = self.client.post(f'/uczniowie/{uczen.id}/zakoncz/')
        self.assertEqual(r.status_code, 403)
        uczen.refresh_from_db()
        self.assertFalse(uczen.zakonczona)
        d = DecyzjaUprawnienia.objects.get()
        self.assertEqual(d.akcja, 'zakoncz_wspolprace')
        self.assertEqual(d.decyzja, ODRZUC)

    def test_szef_zakonczy_wspolprace_i_loguje_dozwol(self):
        uczen = self._uczen()
        self.client.force_login(self.szef)
        DecyzjaUprawnienia.objects.all().delete()
        r = self.client.post(f'/uczniowie/{uczen.id}/zakoncz/', follow=True)
        self.assertEqual(r.status_code, 200)
        uczen.refresh_from_db()
        self.assertTrue(uczen.zakonczona)
        d = DecyzjaUprawnienia.objects.filter(akcja='zakoncz_wspolprace').get()
        self.assertEqual(d.decyzja, DOZWOL)

    def test_pracownik_na_platnosciach_403_i_log(self):
        self.client.force_login(self.pracownik)
        DecyzjaUprawnienia.objects.all().delete()
        r = self.client.get('/platnosci/')
        self.assertEqual(r.status_code, 403)
        d = DecyzjaUprawnienia.objects.get()
        self.assertEqual(d.akcja, 'zakladka_platnosci')
        self.assertEqual(d.decyzja, ODRZUC)

class StronaLoguDecyzjiTests(BazaPunktKontrolny):
    """Etap 3 pkt 1: /decyzje-uprawnien/ — log punktu kontrolnego, tylko szef."""

    def test_szef_widzi_log_z_decyzja(self):
        sprawdz_uprawnienie(self.pracownik, 'usun_konto_na_stale')
        self.client.force_login(self.szef)
        r = self.client.get('/decyzje-uprawnien/')
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'usun_konto_na_stale')
        self.assertContains(r, 'odrzucona')
        self.assertContains(r, 'tabela-siata')

    def test_pracownik_i_koordynator_nie_widza_logu(self):
        for u in (self.pracownik, self.koordynator):
            with self.subTest(u=u.username):
                self.client.force_login(u)
                r = self.client.get('/decyzje-uprawnien/')
                self.assertEqual(r.status_code, 403)

    def test_niezalogowany_dostaje_redirect(self):
        r = self.client.get('/decyzje-uprawnien/')
        self.assertEqual(r.status_code, 302)


class WebhookDiscordLogTests(BazaPunktKontrolny):
    """Etap 3 pkt 3: wysłanie webhooka Discord = akcja na zewnątrz → log decyzji."""

    def _uczen(self):
        from datetime import datetime
        from django.utils import timezone
        from konta.models import Uczen
        return Uczen.objects.create(
            pierwsza_lekcja=timezone.make_aware(datetime(2026, 10, 6, 17)),
            przedmiot='matematyka', poziom='srednia rozszerzenie',
            imie_ucznia='Kasia', nazwisko_rodzica='Nowak', rodzic='Ewa Nowak',
            telefon_glowny='600100200', email_glowny='e@f.pl',
            telefon_dodatkowy='', email_dodatkowy='',
            korepetytor='Anna Kowalska', kto_umowil='szef',
        )

    def test_wysylka_webhooka_laduje_w_logu(self):
        import os
        from unittest import mock
        from konta.views import wyslij_discord_pierwsza_lekcja
        uczen = self._uczen()
        req = RequestFactory().post('/x/')
        req.user = self.szef
        with mock.patch.dict(os.environ, {'DISCORD_WEBHOOK_URL': 'https://discord.com/api/webhooks/test/abc'}):
            with mock.patch('urllib.request.urlopen') as urlopen:
                odp = mock.MagicMock()
                odp.status = 204
                urlopen.return_value.__enter__.return_value = odp
                wyslij_discord_pierwsza_lekcja(req, uczen)
        self.assertEqual(urlopen.call_count, 1)
        d = DecyzjaUprawnienia.objects.filter(akcja='webhook_discord').get()
        self.assertEqual(d.decyzja, DOZWOL)
        self.assertEqual(d.uzytkownik, self.szef)
        self.assertIn('Kasia Nowak', d.szczegoly)

    def test_bez_webhooka_nie_ma_wpisu_w_logu(self):
        import os
        from unittest import mock
        from konta.views import wyslij_discord_pierwsza_lekcja
        uczen = self._uczen()
        req = RequestFactory().post('/x/')
        req.user = self.szef
        env = {k: v for k, v in os.environ.items() if k != 'DISCORD_WEBHOOK_URL'}
        with mock.patch.dict(os.environ, env, clear=True):
            with mock.patch('urllib.request.urlopen') as urlopen:
                wyslij_discord_pierwsza_lekcja(req, uczen)
        urlopen.assert_not_called()
        self.assertFalse(DecyzjaUprawnienia.objects.filter(akcja='webhook_discord').exists())