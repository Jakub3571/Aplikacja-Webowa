"""Adresy (URL-e) całego projektu."""
from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.urls import path

from konta import views

urlpatterns = [
    path('admin/', admin.site.urls),
    path('', views.logowanie, name='logowanie'),
    path('wyloguj/', views.wyloguj, name='wyloguj'),
    path('reset-hasla/', views.reset_hasla, name='reset_hasla'),
    path(
        'reset-hasla/wyslane/',
        auth_views.PasswordResetDoneView.as_view(template_name='konta/reset_wyslane.html'),
        name='reset_hasla_wyslane',
    ),
    path(
        'reset/<uidb64>/<token>/',
        views.ResetHaslaPotwierdzWidok.as_view(
            template_name='konta/reset_nowe_haslo.html',
            success_url='/reset-hasla/gotowe/',
        ),
        name='reset_hasla_potwierdz',
    ),
    path(
        'reset-hasla/wygasl/',
        views.reset_hasla_wygasl,
        name='reset_hasla_wygasl',
    ),
    path(
        'reset-hasla/gotowe/',
        auth_views.PasswordResetCompleteView.as_view(template_name='konta/reset_gotowe.html'),
        name='reset_hasla_gotowe',
    ),
    path('pulpit/', views.pulpit, name='pulpit'),
    path('uczniowie/', views.uczniowie, name='uczniowie'),
    path('baza-uczniow/', views.baza_uczniow, name='baza_uczniow'),
    path('nauczyciele/<int:nauczyciel_id>/kalendarz/dane/', views.kalendarz_dane, name='kalendarz_dane'),

    path('moj-tydzien/', views.moj_tydzien, name='moj_tydzien'),
    path('moj-tydzien/<int:nauczyciel_id>/', views.moj_tydzien, name='moj_tydzien_nauczyciela'),
    
    path('lekcje/', views.lekcje, name='lekcje'),
    path('kalendarz/', views.kalendarz_zbiorczy, name='kalendarz_zbiorczy'),
    path('uczniowie/<int:uczen_id>/lekcja-cykliczna/', views.umow_lekcje_cykliczna, name='lekcja_cykliczna'),
    path('lekcja/<int:lekcja_id>/ocena/', views.ocena_lekcji, name='ocena_lekcji'),
    path('decyzje-uprawnien/', views.decyzje_uprawnien, name='decyzje_uprawnien'),
    path('platnosci/', views.platnosci, name='platnosci'),
    path('platnosci/uczen/<int:uczen_id>/', views.platnosci_ucznia, name='platnosci_ucznia'),
    path('platnosci/import-bank/', views.import_bankowy, name='import_bankowy'),
    path('platnosci/raport-rozliczen/', views.raport_rozliczen, name='raport_rozliczen'),
    path('ustawienia/', views.ustawienia, name='ustawienia'),
    path('zmiana-hasla/', views.zmiana_hasla, name='zmiana_hasla'),
    path('uzytkownicy/', views.uzytkownicy, name='uzytkownicy'),
    path('uzytkownicy/<int:user_id>/przelacz-szefa/', views.przelacz_szefa, name='przelacz_szefa'),
    path('uczniowie/<int:uczen_id>/edytuj/', views.edytuj_ucznia, name='edytuj_ucznia'),
    path('uczniowie/<int:uczen_id>/usun/', views.usun_ucznia, name='usun_ucznia'),
    path('uczniowie/<int:uczen_id>/zakoncz/', views.zakoncz_ucznia, name='zakoncz_ucznia'),
    path('uczniowie/<int:uczen_id>/przywroc/', views.przywroc_ucznia, name='przywroc_ucznia'),
    path('korepetytorzy/dane/', views.korepetytorzy_dane, name='korepetytorzy_dane'),
    path('godziny-zakresu/', views.godziny_zakresu, name='godziny_zakresu'),
    path('archiwum/', views.archiwum_uczniow, name='archiwum'),
    path('raport-platnosci/', views.pobierz_raport, name='pobierz_raport'),
    path('raport-platnosci/<int:raport_id>/', views.pobierz_raport_id, name='pobierz_raport_id'),
    path('nauczyciele/<int:nauczyciel_id>/zakoncz-wspolprace/', views.zakoncz_wspolprace, name='zakoncz_wspolprace'),
    path('nauczyciele/<int:nauczyciel_id>/przywroc-wspolprace/', views.przywroc_wspolprace, name='przywroc_wspolprace'),
    path('uzytkownicy/<int:user_id>/edytuj/', views.edytuj_uzytkownika, name='edytuj_uzytkownika'),
    path('uzytkownicy/<int:user_id>/konto/', views.przelacz_konto, name='przelacz_konto'),
    path('uzytkownicy/<int:user_id>/przywroc/', views.przywroc_konto, name='przywroc_konto'),
    path('uzytkownicy/<int:user_id>/usun/', views.usun_konto, name='usun_konto'),
    path('zazalenia/', views.zazalenie, name='zazalenia'),
    path('zgloszenia/', views.zgloszenia, name='zgloszenia'),
    path('historia/', views.historia_zmian, name='historia'),
    path('api/contact', views.api_contact, name='api_contact_ns'),
    path('api/contact/', views.api_contact, name='api_contact'),
    path('api/content', views.api_content, name='api_content_ns'),
    path('api/content/', views.api_content, name='api_content'),
    path('api/opinia', views.api_opinia, name='api_opinia_ns'),
    path('api/opinia/', views.api_opinia, name='api_opinia'),
    path('cms-strony/', views.cms_strony, name='cms_strony'),
]

handler403 = 'konta.views.brak_dostepu'
