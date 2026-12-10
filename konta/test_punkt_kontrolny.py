"""Etap 1 punktu kontrolnego uprawnień (idea Agent Defender):
model DecyzjaUprawnienia, sprawdz_uprawnienie() i dekorator @punkt_kontrolny.
Etap 1 NIE zmienia działania istniejących widoków — tylko loguje decyzje."""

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

    def test_koordynator_moze_dezaktywowac_ale_nie_usuwac_na_stale(self):
        decyzja, _ = sprawdz_uprawnienie(self.koordynator, 'dezaktywuj_konto')
        self.assertEqual(decyzja, DOZWOL)
        decyzja, _ = sprawdz_uprawnienie(self.koordynator, 'usun_konto_na_stale')
        self.assertEqual(decyzja, ODRZUC)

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