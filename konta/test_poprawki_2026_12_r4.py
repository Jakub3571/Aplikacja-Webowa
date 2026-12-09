# -*- coding: utf-8 -*-
"""Lista szefa runda 4: komunikaty umow_kolejna, sync 1. lekcji przy przesunie,
snapshot stawki, szybka lekcja K (zgłoszenie+historia+past), fanpage z karty,
przywróć ucznia info, usun w archiwum, tygodnie w komunikacie, zgłoszenia zastępują,
hasło komunikat, unique constraints, dedup raportu dziennego, kontakt dla K, mobile menu."""
import re
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from django.core import mail
from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings
from django.utils import timezone

from konta.models import (
    Dostepnosc, HistoriaZmian, Lekcja, Nauczyciel, OcenaLekcji, Pracownik,
    PrzedmiotNauczyciela, Uczen, Zgloszenie,
)
from konta.views import _rozliczenia_za_miesiac


def _uczen(**kw):
    bazowe = dict(
        pierwsza_lekcja=timezone.make_aware(datetime.combine(self.dzien, time(14, 0))),
        przedmiot='matematyka', poziom='podstawa', szkola='SP 1',
        imie_ucznia='Kasia', nazwisko_rodzica='Nowak', rodzic='Ewa Nowak',
        telefon_glowny='600111222', email_glowny='e@f.pl', telefon_dodatkowy='',
        korepetytor='Anna Kowalska', kto_umowil='szef',
    )
    bazowe.update(kw)
    return Uczen.objects.create(**bazowe)


class BazaR4(TestCase):
    def setUp(self):
        self.szef = Pracownik.objects.create_superuser('admin', 'a@f.pl', 'Sup3rHaslo!')
        self.nauczyciel = Nauczyciel.objects.create(imie='Anna', nazwisko='Kowalska', email='anna@k.pl')
        self.tutor = Pracownik.objects.create_user('anna', 'anna@f.pl', 'Sup3rHaslo!', nauczyciel=self.nauczyciel)
        PrzedmiotNauczyciela.objects.create(
            nauczyciel=self.nauczyciel, przedmiot='matematyka', poziom='podstawa', stawka=Decimal('45'),
        )
        self.uczen = _uczen(umowil=self.szef)
        self.lekcja = Lekcja.objects.create(uczen=self.uczen, data=timezone.make_aware(datetime.combine(self.dzien, time(14, 0))))
        for dzien in (self.dzien, self.dzien2
            Dostepnosc.objects.create(
                nauczyciel=self.nauczyciel, data_od=dzien, data_do=dzien,
                godzina_od=time(14, 0), godzina_do=time(16, 0), cykliczny=True, cykliczny_okres=1,
            )
        self.adres = f'/nauczyciele/{self.nauczyciel.id}/kalendarz/dane/'


class UmowKolejnaKomunikatyTests(BazaR4):
    def test_pierwszy_sukces_drugi_info_i_jedna_lekcja(self):
        self.client.force_login(self.szef)
        dane = {'akcja': 'umow_kolejna', 'uczen_id': self.uczen.id,
                'data': self.dzien2.isoformat(), 'godzina': '14:00', 'korepetytor': 'Anna Kowalska'}
        r1 = self.client.post('/lekcje/', dane, follow=True)
        self.assertContains(r1, 'Umówiono kolejną lekcję')
        r2 = self.client.post('/lekcje/', dane, follow=True)
        self.assertContains(r2, 'była już umówiona')
        self.assertEqual(Lekcja.objects.filter(uczen=self.uczen, data__date=self.dzien2(), 1)


class PrzesunSyncPierwszaLekcjaTests(BazaR4):

    def test_przesun_przez_szefa_aktualizuje_pierwsza_lekcje(self):
        dzis = timezone.localdate()
        pon = dzis + timedelta(days=(7 - dzis.weekday()) % 7 or 7)  # przyszły poniedziałek
        wt = pon + timedelta(days=1)
        self.uczen.pierwsza_lekcja = timezone.make_aware(datetime.combine(pon, time(14, 0)))
        self.uczen.save(update_fields=['pierwsza_lekcja'])
        self.lekcja.data = timezone.make_aware(datetime.combine(pon, time(14, 0)))
        self.lekcja.save(update_fields=['data'])
        Dostepnosc.objects.create(nauczyciel=self.nauczyciel, data_od=wt, data_do=wt, godzina_od=time(14, 0), godzina_do=time(16, 0))
        self.client.force_login(self.szef)
        r = self.client.post(self.adres, {
            'dzien': pon.isoformat(), 'akcja': 'przesun_lekcje', 'lekcja_id': self.lekcja.id,
            'nowy_dzien': wt.isoformat(), 'nowa_godzina': '14:00',
        })
        self.assertEqual(r.status_code, 200, r.content[:200])
        self.uczen.refresh_from_db()
        self.assertEqual(timezone.localtime(self.uczen.pierwsza_lekcja), timezone.make_aware(datetime.combine(wt, time(14, 0))))



class StawkaSnapshotTests(BazaR4):
    def test_zmiana_stawki_K_nie_przelicza_starej_lekcji(self):
        teraz = timezone.localdate()
        lekcja = Lekcja.objects.create(
            uczen=self.uczen, data=timezone.make_aware(datetime(teraz.year, teraz.month, 2, 17, 30)),
            stawka=Decimal('45'),
        )
        OcenaLekcji.objects.create(lekcja=lekcja, odbyla_sie=True, temat='Ułamki')
        PrzedmiotNauczyciela.objects.filter(nauczyciel=self.nauczyciel).update(stawka=Decimal('50'))
        rozliczenia, _, _ = _rozliczenia_za_miesiac(teraz.year, teraz.month)
        wiersz = next(r for r in rozliczenia if r['nauczyciel'].id == self.nauczyciel.id)
        self.assertEqual(wiersz['kwota'], Decimal('45'))


class SzybkaLekcjaKTests(BazaR4):
    def test_dodaj_lekcje_trafia_do_zgloszen_i_historii(self):
        self.client.force_login(self.tutor)
        dzien = (timezone.localdate() + timedelta(days=3)).isoformat()
        Dostepnosc.objects.create(
            nauczyciel=self.nauczyciel, data_od=date.fromisoformat(dzien), data_do=date.fromisoformat(dzien),
            godzina_od=time(14, 0), godzina_do=time(16, 0),
        )
        dane = {'szybka_lekcja': '1', 'uczen_id': self.uczen.id, 'data': dzien, 'godzina': '14:00'}
        r = self.client.post('/lekcje/', dane, follow=True)
        self.assertContains(r, 'Zapisano lekcję')
        self.assertEqual(Zgloszenie.objects.filter(autor=self.tutor, kategoria='zajęcia').count(), 1)
        self.assertTrue(HistoriaZmian.objects.filter(akcja='dodano_lekcje_korepetytor').exists())
        # drugie identyczne — info, bez dubla
        r2 = self.client.post('/lekcje/', dane, follow=True)
        self.assertContains(r2, 'już istnieje')
        self.assertEqual(Zgloszenie.objects.filter(autor=self.tutor).count(), 1)
        self.assertEqual(Lekcja.objects.filter(uczen=self.uczen, data__date=date.fromisoformat(dzien)).count(), 1)

    def test_lekcja_w_przeszlosci_komunikat_minal(self):
        self.client.force_login(self.tutor)
        wczoraj = (timezone.localdate() - timedelta(days=1)).isoformat()
        r = self.client.post('/lekcje/', {'szybka_lekcja': '1', 'uczen_id': self.uczen.id, 'data': wczoraj, 'godzina': '14:00'}, follow=True)
        self.assertContains(r, 'już minął')
        self.assertFalse(Lekcja.objects.filter(uczen=self.uczen, data__date=date.fromisoformat(wczoraj)).exists())


class FanpageCheckboxTests(BazaR4):
    def test_fanpage_z_karty_widoczny_na_liscie(self):
        teraz = timezone.localdate()
        lekcja = Lekcja.objects.create(
            uczen=self.uczen, data=timezone.make_aware(datetime(teraz.year, teraz.month, 1, 10))
            - timedelta(minutes=120),
        )
        OcenaLekcji.objects.create(lekcja=lekcja, odbyla_sie=True, temat='x')
        self.uczen.na_fanpage = True
        self.uczen.save(update_fields=['na_fanpage'])
        self.client.force_login(self.szef)
        r = self.client.get('/lekcje/')
        wiersze = [w for w in r.context['sekcje']['odbyla'] if w['uczen'].id == self.uczen.id]
        self.assertTrue(wiersze)
        stany = {c[0]: c[2] for c in wiersze[0]['checkboxy']}
        self.assertTrue(stany['na_fanpage'])


class PrzywrocUsunTests(BazaR4):
    def test_przywroc_ucznia_info_o_lekcjach(self):
        self.uczen.zakonczona = True
        self.uczen.save(update_fields=['zakonczona'])
        self.client.force_login(self.szef)
        r = self.client.post(f'/uczniowie/{self.uczen.id}/przywroc/', follow=True)
        self.assertContains(r, 'od nowa')

    def test_usun_z_archiwum_ma_historie_nie_kasuje(self):
        self.uczen.zakonczona = True
        self.uczen.save(update_fields=['zakonczona'])
        self.client.force_login(self.szef)
        r = self.client.get(f'/uczniowie/{self.uczen.id}/usun/')
        self.assertContains(r, 'niemożliwe')
        r = self.client.post(f'/uczniowie/{self.uczen.id}/usun/', follow=True)
        self.assertTrue(Uczen.objects.filter(pk=self.uczen.pk).exists())
        self.assertContains(r, 'Archiwum')


class ZakresTygodnieTests(BazaR4):
    def test_komunikat_pokazuje_tygodnie(self):
        self.client.force_login(self.szef)
        dzien = (timezone.localdate() + timedelta(days=2)).isoformat()
        r = self.client.post(self.adres, {'dzien': dzien, 'akcja': 'zaznacz_zakres', 'od': '16:00', 'do': '18:00'})
        self.assertEqual(r.status_code, 200)
        kom = r.json()['komunikat']
        self.assertRegex(kom, '[0-9]+ tygodni z tym zakresem')
        self.assertNotIn('terminów', kom)


class ZgloszeniaZastepowanieTests(BazaR4):

    def test_nowe_zgloszenie_przesuniecia_zastepuje_stare(self):
        dzis = timezone.localdate()
        pon = dzis + timedelta(days=(7 - dzis.weekday()) % 7 or 7)  # przyszły poniedziałek
        wt = pon + timedelta(days=1)
        self.lekcja.data = timezone.make_aware(datetime.combine(pon, time(14, 0)))
        self.lekcja.save(update_fields=['data'])
        Dostepnosc.objects.create(nauczyciel=self.nauczyciel, data_od=wt, data_do=wt, godzina_od=time(14, 0), godzina_do=time(16, 0))
        self.client.force_login(self.tutor)
        self.client.post(self.adres, {'dzien': pon.isoformat(), 'akcja': 'przesun_lekcje', 'lekcja_id': self.lekcja.id,
                                      'nowy_dzien': wt.isoformat(), 'nowa_godzina': '14:00'})
        r = self.client.post(self.adres, {'dzien': pon.isoformat(), 'akcja': 'przesun_lekcje', 'lekcja_id': self.lekcja.id,
                                          'nowy_dzien': wt.isoformat(), 'nowa_godzina': '15:00'})
        self.assertEqual(r.status_code, 403)
        aktywne = Zgloszenie.objects.filter(autor=self.tutor, zrealizowane=False)
        self.assertEqual(aktywne.count(), 1)
        self.assertIn('15:00', aktywne.first().tresc)



class HasloKomunikatTests(BazaR4):
    def test_komunikat_o_nowym_hasle(self):
        self.client.force_login(self.szef)
        r = self.client.post('/zmiana-hasla/', {
            'old_password': 'Sup3rHaslo!', 'new_password1': 'NoweHaslo123!', 'new_password2': 'NoweHaslo123!',
        }, follow=True)
        self.assertContains(r, 'nowym hasłem')


class UniqueConstraintTests(BazaR4):
    def test_duplikat_lekcji_uczen_data_rzuca_blad(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Lekcja.objects.create(uczen=self.uczen, data=self.lekcja.data)

@override_settings(EMAILE_POWIADOMIEN=['a@f.pl'])
class RaportDziennyDedupTests(BazaR4):
    def test_drugi_raport_tego_samego_dnia_nie_wysyla(self):
        from pathlib import Path
        from django.conf import settings
        plik = Path(settings.BASE_DIR) / '.ostatni_raport_dzienny.txt'
        plik.unlink(missing_ok=True)  # stan ewentualnego prawdziwego runu z dzisiaj — czyścimy przed testem
        self.addCleanup(lambda: plik.unlink(missing_ok=True))
        call_command('raport_dzienny')
        call_command('raport_dzienny')
        self.assertEqual(len(mail.outbox), 1)


class KontaktDlaKTests(BazaR4):
    def test_k_widzi_telefon_i_notatke_w_umowionych(self):
        teraz = timezone.localdate()
        self.uczen.notatka_od_rodzica = 'Dziecko ma ADHD'
        self.uczen.pierwsza_lekcja = timezone.make_aware(datetime(teraz.year, teraz.month, 2, 14))
        self.uczen.save(update_fields=['notatka_od_rodzica', 'pierwsza_lekcja'])
        self.lekcja.data = timezone.make_aware(datetime(teraz.year, teraz.month, 2, 14))
        self.lekcja.save(update_fields=['data'])
        self.client.force_login(self.tutor)
        r = self.client.get('/lekcje/')
        self.assertContains(r, '600111222')
        self.assertContains(r, 'Dziecko ma ADHD')


class MobileMenuTests(BazaR4):
    def test_strona_ma_przycisk_menu_mobilnego(self):
        self.client.force_login(self.szef)
        r = self.client.get('/pulpit/')
        self.assertContains(r, 'menu-mobilne')
        self.assertContains(r, 'bok-lewy')