"""Punkt kontrolny uprawnień (idea jak w Agent Defender / Veristade):

każda wrażliwa akcja aplikacji jest sprawdzana PRZED wykonaniem —
decyzja (dozwól / odrzuć / do zatwierdzenia przez człowieka) wraz z powodem
i adresem IP trafia do modelu DecyzjaUprawnienia (pełny log do wglądu).

„Pisanie” nie oznacza „wysyłania”: każda akcja ma osobną polisę
(wpis w AKCJE_UPRAWNIENIA), niezależnie od pozostałych uprawnień roli.
"""

from functools import wraps

from django.http import HttpResponseForbidden

from konta.models import DecyzjaUprawnienia

DOZWOL = 'dozwol'
ODRZUC = 'odrzuc'
DO_ZATWIERDZENIA = 'do_zatwierdzenia'

# Katalog akcji przechodzących przez punkt kontrolny.
# 'role': role, które mają automatycznie DOZWOL; pozostałe dostają ODRZUC.
# Etap 2 podpina dekorator @punkt_kontrolny pod konkretne widoki.
AKCJE_UPRAWNIENIA = {
    'usun_ucznia_na_stale': {
        'role': ['szef'],
        'opis': 'Usunięcie ucznia na stałe (wraz z lekcjami)',
    },
    'zakoncz_wspolprace': {
        'role': ['szef'],
        'opis': 'Zakończenie współpracy z uczniem (archiwizacja)',
    },
    'dezaktywuj_konto': {
        'role': ['szef'],
        'opis': 'Dezaktywacja konta pracownika (trafia do archiwum)',
    },
    'przywroc_konto': {
        'role': ['szef'],
        'opis': 'Przywrócenie konta z archiwum',
    },
    'usun_konto_na_stale': {
        'role': ['szef'],
        'opis': 'Usunięcie konta na stałe z archiwum',
    },
    'zarzadzaj_uzytkownikami': {
        'role': ['szef', 'koordynator'],
        'opis': 'Zakładka Użytkownicy (dodawanie kont, przegląd)',
    },
    'zakladka_platnosci': {
        'role': ['szef', 'koordynator'],
        'opis': 'Zakładka Płatności (w tym wysyłka raportu mailem)',
    },
    'webhook_discord': {
        'role': ['szef', 'koordynator', 'korepetytor', 'pracownik'],
        'opis': 'Powiadomienie Discord przy pierwszej lekcji (etap 3: wywołanie w POST)',
    },
}


def rola_uzytkownika(u):
    """Rola konta: szef / koordynator / korepetytor / pracownik / niezalogowany.

    Celowo lokalna kopia logiki (taka sama jak czy_szef / czy_koordynator
    w views.py), żeby uniknąć importu cyklicznego views <-> uprawnienia.
    """
    if not u.is_authenticated:
        return 'niezalogowany'
    if u.is_superuser or u.username.strip().lower() == 'admin':
        return 'szef'
    stan = (getattr(u, 'stanowisko', '') or '').strip().lower()
    if stan == 'koordynator' or u.username.strip().lower().startswith('koordynator'):
        return 'koordynator'
    if getattr(u, 'nauczyciel_id', None):
        return 'korepetytor'
    return 'pracownik'


def _ip_z_requestu(request):
    xff = request.META.get('HTTP_X_FORWARDED_FOR')
    if xff:
        return xff.split(',')[0].strip()
    return request.META.get('REMOTE_ADDR')


def sprawdz_uprawnienie(user, akcja, request=None, szczegoly=''):
    """Sprawdza akcję PRZED wykonaniem i zapisuje decyzję do logu.

    Zwraca krotkę (decyzja, powód). Decyzja: DOZWOL / ODRZUC / DO_ZATWIERDZENIA.
    Nieznana akcja = ODRZUC (fail closed: lepiej zablokować niż przepuścić).
    """
    rola = rola_uzytkownika(user)
    if rola == 'niezalogowany':
        decyzja, powod = ODRZUC, 'Użytkownik niezalogowany.'
    elif akcja not in AKCJE_UPRAWNIENIA:
        decyzja, powod = ODRZUC, f'Nieznana akcja „{akcja}".'
    elif rola in AKCJE_UPRAWNIENIA[akcja]['role']:
        decyzja, powod = DOZWOL, f'Rola „{rola}" ma uprawnienie do akcji „{akcja}".'
    else:
        decyzja, powod = ODRZUC, f'Rola „{rola}" nie ma uprawnienia do akcji „{akcja}".'

    ip = None
    user_agent = ''
    if request is not None:
        user_agent = request.META.get('HTTP_USER_AGENT', '')[:300]
        ip = _ip_z_requestu(request)

    DecyzjaUprawnienia.objects.create(
        uzytkownik=user if user.is_authenticated else None,
        akcja=akcja,
        decyzja=decyzja,
        powod=powod,
        szczegoly=szczegoly,
        ip=ip,
        user_agent=user_agent,
    )
    return decyzja, powod


def punkt_kontrolny(akcja):
    """Dekorator widoku: przed wykonaniem widoku sprawdza uprawnienie.

    Używaj POD @login_required (najpierw logowanie, potem uprawnienia),
    żeby niezalogowany użytkownik dostał przekierowanie, a nie 403:

        @login_required
        @punkt_kontrolny('usun_konto_na_stale')
        def widok(request, ...):
            ...
    """
    def dekorator(widok):
        @wraps(widok)
        def otoczka(request, *args, **kwargs):
            decyzja, powod = sprawdz_uprawnienie(request.user, akcja, request=request)
            if decyzja == ODRZUC:
                return HttpResponseForbidden(f'Brak uprawnień — akcja „{akcja}" odrzucona. {powod}')
            if decyzja == DO_ZATWIERDZENIA:
                # Etap 3: kolejka ręcznego zatwierdzania przez szefa.
                # Do tego czasu fail closed — akcja zatrzymana.
                return HttpResponseForbidden(f'Akcja „{akcja}" wymaga zatwierdzenia przez szefa.')
            return widok(request, *args, **kwargs)
        return otoczka
    return dekorator