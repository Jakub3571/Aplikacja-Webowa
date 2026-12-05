# -*- coding: utf-8 -*-
"""Pelny audyt XSS: pola ucznia/zgloszenia z HTML/JS nie moga wyjsc surowe
na zadnej stronie panelu (szef i K), w JSON, ani w raporcie HTML."""
from datetime import datetime

from django.test import TestCase
from django.utils import timezone

from konta.models import Lekcja, Nauczyciel, Pracownik, PrzedmiotNauczyciela, Uczen, Zgloszenie

X = '<b>Xss</b><script>alert(1)</script> Test'
MARK = '[x](https://evil.example/)'

STRONY_SZEFA = [
    '/pulpit/', '/uczniowie/', '/baza-uczniow/', '/lekcje/', '/kalendarz/', '/platnosci/',
    '/platnosci/import-bank/', '/platnosci/raport-rozliczen/', '/ustawienia/', '/zmiana-hasla/',
    '/uzytkownicy/', '/archiwum/', '/zgloszenia/', '/historia/', '/raport-platnosci/',
    '/cms-strony/',
]


class AudytXssTests(TestCase):
    def setUp(self):
        self.szef = Pracownik.objects.create_superuser('szef', 'szef@f.pl', 'Sup3rHaslo!')
        self.nauczyciel = Nauczyciel.objects.create(imie=X, nazwisko=X, email='a@k.pl', aktywny=True)
        self.tutor = Pracownik.objects.create_user('tut', 't@f.pl', 'Sup3rHaslo!', nauczyciel=self.nauczyciel)
        PrzedmiotNauczyciela.objects.create(nauczyciel=self.nauczyciel, przedmiot='matematyka', poziom='podstawa')
        self.uczen = Uczen.objects.create(
            pierwsza_lekcja=timezone.make_aware(datetime(2026, 12, 7, 16)),
            przedmiot='matematyka', poziom='podstawa', szkola=X,
            imie_ucznia=X, nazwisko_rodzica=X, rodzic='Rodzic ' + X + ',' + MARK,
            telefon_glowny='600', email_glowny='e@f.pl', telefon_dodatkowy=X,
            email_dodatkowy=MARK, notatka_od_rodzica=X, korepetytor=X + ' ' + X,
            kto_umowil='szef', umowil=self.szef,
        )
        self.lekcja = Lekcja.objects.create(uczen=self.uczen, data=timezone.make_aware(datetime(2026, 12, 7, 16)))
        Zgloszenie.objects.create(autor=self.tutor, kategoria='zajęcia', tresc=X + ' ' + MARK, strona='/lekcje/',
                                  dane={'akcja': 'test', 'uczen': X})

    def _assert_czysto(self, r, label):
        c = r.content
        self.assertNotIn(b'<script>alert(1)</script>', c, label)
        self.assertNotIn(b'<b>Xss</b>', c, label)
        self.assertNotIn(b'<i>X</i>', c, label)

    def test_wszystkie_strony_szefa(self):
        self.client.force_login(self.szef)
        for s in STRONY_SZEFA:
            with self.subTest(strona=s):
                r = self.client.get(s)
                self.assertIn(r.status_code, (200, 301, 302, 403), s)
                if r.status_code == 200 and 'text/html' in r.get('Content-Type', ''):
                    self._assert_czysto(r, s)

    def test_strony_szczegolowe(self):
        self.client.force_login(self.szef)
        strony = [
            f'/uczniowie/{self.uczen.id}/edytuj/', f'/uczniowie/{self.uczen.id}/usun/',
            f'/uczniowie/{self.uczen.id}/lekcja-cykliczna/', f'/platnosci/uczen/{self.uczen.id}/',
            f'/lekcja/{self.lekcja.id}/ocena/', f'/uzytkownicy/{self.tutor.id}/edytuj/',
            f'/nauczyciele/{self.nauczyciel.id}/zakoncz-wspolprace/',
        ]
        for s in strony:
            with self.subTest(strona=s):
                r = self.client.get(s)
                self.assertEqual(r.status_code, 200, s)
                self._assert_czysto(r, s)

    def test_strony_korepetytora(self):
        self.client.force_login(self.tutor)
        for s in ('/pulpit/', '/lekcje/', '/moj-tydzien/', f'/moj-tydzien/{self.nauczyciel.id}/'):
            with self.subTest(strona=s):
                r = self.client.get(s)
                self.assertEqual(r.status_code, 200, s)
                self._assert_czysto(r, s)
        r = self.client.get('/kalendarz/')
        self.assertEqual(r.status_code, 403)  # K nie ma dostepu do zbiorczego — OK

    def test_json_korepetytorzy_dane(self):
        self.client.force_login(self.szef)
        r = self.client.get('/korepetytorzy/dane/?przedmiot=matematyka&poziom=podstawa')
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r['Content-Type'].startswith('application/json'))
        nazwy = [k['nazwa'] for k in r.json()['korepetytorzy']]
        self.assertIn(f'{X} {X}', nazwy)  # czyste dane JSON — bezpieczne w JS po JSON.parse

    def test_kalendarz_dane_post_json(self):
        self.client.force_login(self.szef)
        r = self.client.post(f'/nauczyciele/{self.nauczyciel.id}/kalendarz/dane/',
                             {'dzien': '2026-12-07', 'akcja': 'zaznacz_zakres', 'od': '16:00', 'do': '18:00'})
        self.assertIn(r.status_code, (200, 400, 403))
        self.assertNotIn(b'<script>alert(1)</script>', r.content)

    def test_post_zazalenia_z_xss_i_odczyt_zgloszen(self):
        self.client.force_login(self.szef)
        self.client.post('/zazalenia/', {'kategoria': 'aplikacja', 'notatka': X + ' ' + MARK, 'strona': '/pulpit/'}, follow=True)
        r = self.client.get('/zgloszenia/')
        self._assert_czysto(r, '/zgloszenia/')

    def test_raport_html_ma_ucznia_z_xss(self):
        self.client.force_login(self.szef)
        r = self.client.get('/platnosci/raport-rozliczen/', follow=True)
        self.assertEqual(r.status_code, 200)
        self._assert_czysto(r, '/platnosci/raport-rozliczen/')


class DiscordWebhookTests(AudytXssTests):
    def test_webhook_ekranuje_markdown_danych_ucznia(self):
        import json as _json
        from unittest import mock
        from konta.views import wyslij_discord_pierwsza_lekcja
        k = Nauczyciel.objects.create(imie='Anna', nazwisko='Kowalska', email='k@k.pl', aktywny=True,
                                      discord_webhook_url='https://discord.com/api/webhooks/123/abc', discord_id='999')
        PrzedmiotNauczyciela.objects.create(nauczyciel=k, przedmiot='matematyka', poziom='podstawowka')
        u = Uczen.objects.create(
            pierwsza_lekcja=timezone.make_aware(datetime(2026, 12, 7, 16)),
            przedmiot='matematyka', poziom='podstawowka', szkola=X,
            imie_ucznia=X, nazwisko_rodzica=X, rodzic='Rodzic ' + X + ',' + MARK,
            telefon_glowny='600', email_glowny='e@f.pl', telefon_dodatkowy='',
            korepetytor='Anna Kowalska', kto_umowil='szef ' + X, umowil=self.szef,
        )
        wyslane = {}

        class _Odp:
            def read(self):
                return b'{}'
            def __enter__(self):
                return self
            def __exit__(self, *a):
                return False

        def _falszy_urlopen(req, timeout=None):
            wyslane['data'] = req.data
            return _Odp()

        with mock.patch('urllib.request.urlopen', _falszy_urlopen):
            wyslij_discord_pierwsza_lekcja(None, u)
        self.assertIn('data', wyslane, 'webhook nie został wywołany')
        content = _json.loads(wyslane['data'].decode('utf-8'))['content']
        self.assertIn('**Nowy uczeń u Anna Kowalska**', content)      # nasze pogrubienie zostaje
        self.assertIn('<@999>', content)               # wzmianka korepetytora nadal działa
        self.assertNotIn('[x](', content)              # link markdown NIE przechodzi jako link
        self.assertNotIn('<b>Xss</b>', content)        # surowe HTML NIE przechodzi
        self.assertIn(chr(92) + '<b' + chr(92) + '>Xss', content)  # dane ucznia są ekranowane jako tekst


class FormularzStripTagsTests(AudytXssTests):
    def test_formularz_ucznia_obcina_tagi_html(self):
        from konta.forms import FormularzUcznia
        k = Nauczyciel.objects.create(imie='Anna', nazwisko='Kowalska', email='k@k.pl', aktywny=True)
        PrzedmiotNauczyciela.objects.create(nauczyciel=k, przedmiot='matematyka', poziom='podstawowka')
        f = FormularzUcznia(
            data={
                'uczen_imie_nazwisko': X + ' Nowak',
                'przedmiot': 'matematyka', 'poziom': 'podstawowka',
                'data_pierwszej_lekcji': '2026-12-10', 'godzina_pierwszej_lekcji': '16:00',
                'rodzic': 'Rodzic ' + X, 'szkola': X,
                'telefon_glowny': '600111222', 'email_glowny': 'e@f.pl',
                'telefon_dodatkowy': '', 'email_dodatkowy': '',
                'korepetytor': 'Anna Kowalska', 'notatka_od_rodzica': X,
            },
            przedmiot='matematyka', poziom='podstawowka',
        )
        self.assertTrue(f.is_valid(), f.errors)
        for pole in ('imie_ucznia', 'nazwisko_rodzica', 'rodzic', 'szkola', 'notatka_od_rodzica'):
            self.assertNotIn('<', f.cleaned_data.get(pole) or '', pole)

    def test_zazalenie_obcina_tagi_html(self):
        self.client.force_login(self.szef)
        self.client.post('/zazalenia/', {'kategoria': 'aplikacja', 'notatka': X + ' ' + MARK, 'strona': '/pulpit/'})
        z = Zgloszenie.objects.filter(autor=self.szef).order_by('-id').first()
        self.assertIsNotNone(z)
        self.assertNotIn('<', z.tresc)

class WyczyscHtmlCommandTests(TestCase):
    def test_komenda_usuwa_tagi_html_ze_starych_wierszy(self):
        from django.core.management import call_command
        szef = Pracownik.objects.create_superuser('szef2', 's2@f.pl', 'Sup3rHaslo!')
        u = Uczen.objects.create(
            pierwsza_lekcja=timezone.make_aware(datetime(2026, 12, 7, 16)),
            przedmiot='matematyka', poziom='podstawa', szkola='<b>SP 1</b>',
            imie_ucznia='<script>alert(1)</script>Kasia', nazwisko_rodzica='Nowak',
            rodzic='Rodzic <i>X</i>', telefon_glowny='600111222', email_glowny='e@f.pl',
            telefon_dodatkowy='<b>Xss</b>', email_dodatkowy='', korepetytor='Anna',
            notatka_od_rodzica='<b>Xss</b><script>alert(1)</script>', kto_umowil='szef',
        )
        z = Zgloszenie.objects.create(
            autor=szef, kategoria='zajęcia', tresc='<script>alert(1)</script> halo',
            strona='/lekcje/', dane={'uczen': '<b>Zły</b>', 'lekcja_id': 5},
        )
        call_command('wyczyść_html')
        u.refresh_from_db()
        z.refresh_from_db()
        for pole in ('szkola', 'imie_ucznia', 'rodzic', 'telefon_dodatkowy', 'notatka_od_rodzica'):
            self.assertNotIn('<', getattr(u, pole) or '', pole)
        self.assertIn('Kasia', u.imie_ucznia)
        self.assertNotIn('<', z.tresc)
        self.assertNotIn('<', z.dane['uczen'])
        self.assertEqual(z.dane['lekcja_id'], 5)