"""Formularze: logowanie, zmiana hasła, dodawanie ucznia i nauczyciela."""

import re
from datetime import date, datetime, time

from django.utils import timezone

from django import forms
from django.contrib.auth.forms import AuthenticationForm, PasswordChangeForm
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.utils.html import strip_tags
from django.db import transaction

from .models import (
    POZIOMY_NAUCZYCIELA,
    PRZEDMIOTY,
    Nauczyciel,
    Pracownik,
    PrzedmiotNauczyciela,
    PrzedmiotUcznia,
    Uczen,
    UstawieniaPlatnosci,
    UstawieniaProwizji,
)

def norm_kwota_txt(txt):
    """Normalizuje tekst kwoty przed DecimalField: spacje (także nbsp) i przecinek → kropka.
    „1 200,50”, „1200,50” i „1200.50” przechodzą jako 1200.50."""
    return (txt or '').strip().replace(chr(160), '').replace(' ', '').replace(',', '.')


WYBIERZ_PRZEDMIOT = [('', '— wybierz przedmiot —')] + list(PRZEDMIOTY)

POZIOMY = [
    ('', '— wybierz poziom —'),
    ('podstawowka', 'podstawówka'),
    ('srednia podstawa', 'średnia podstawa'),
    ('srednia rozszerzenie', 'średnia rozszerzenie'),
    ('studia', 'studia'),
]

# Mapowanie poziomu ucznia na poziom nauczyciela: 1:1 — te same klucze.
# 'podstawówka' (z ogonkiem) też rozpoznawana — bezpiecznik dla starszych danych.
# Poziomy 'srednia rozszerzenie' i 'studia' są teraz osobne; starszy zapis

POZIOM_UCZEN_NA_NAUCZYCIELA = {
    'podstawowka': 'podstawowka',
    'podstawówka': 'podstawowka',
    'srednia podstawa': 'srednia podstawa',
    'srednia rozszerzenie': 'srednia rozszerzenie',
    'studia': 'studia',
}

GODZINY_LEKCJI = [
    (f'{h:02d}:{m:02d}', f'{h:02d}:{m:02d}') for h in range(6, 21) for m in range(0, 60, 5)
]


class FormularzLogowania(AuthenticationForm):
    """Logowanie z polskimi komunikatami."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['username'].widget.attrs.update({
            'placeholder': 'np. j.kowalski',
            'autofocus': True,
        })
        self.fields['password'].widget.attrs.update({
            'placeholder': 'Twoje hasło',
        })

    error_messages = {
        'invalid_login': 'Nieprawidłowa nazwa użytkownika lub hasło.',
        'inactive': 'To konto jest nieaktywne. Skontaktuj się z administratorem.',
    }


class FormularzZmianyHasla(PasswordChangeForm):
    """Zmiana hasła przez zalogowanego pracownika."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        nowe = self.fields['new_password2']
        nowe.help_text = 'Powtórz nowe hasło, żeby wykluczyć literówkę.'


class EmailOpcjonalnyField(forms.EmailField):
    """Pole e-mail, w którym oprócz adresu można wpisać "-" (brak adresu)."""

    def validate(self, value):
        if (value or '').strip() in ('', '-'):
            return
        super().validate(value)

    def run_validators(self, value):
        if (value or '').strip() in ('', '-'):
            return
        super().run_validators(value)


class FormularzUcznia(forms.ModelForm):
    """Formularz dodawania ucznia — pola obowiązkowe z podpowiedziami."""

    auto_wyslij_meet = forms.BooleanField(
        label='wyślij link Meet automatycznie po dodaniu',
        required=False,
        initial=True,
        help_text='Odznacz, jeśli link ma być wysłany później ręcznie.',
    )

    uczen_imie_nazwisko = forms.CharField(
        label='Uczeń — imię i nazwisko',
        max_length=200,
        widget=forms.TextInput(attrs={'placeholder': 'np. Kasia Nowak'}),
    )

    przedmiot = forms.ChoiceField(
        label='przedmiot',
        choices=WYBIERZ_PRZEDMIOT,
    )
    poziom = forms.ChoiceField(
        label='poziom',
        choices=POZIOMY,
    )
    data_pierwszej_lekcji = forms.DateField(
        label='data 1. lekcji',
        widget=forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d'),
    )
    godzina_pierwszej_lekcji = forms.ChoiceField(
        label='godzina 1. lekcji',
        choices=GODZINY_LEKCJI,
    )

    class Meta:
        model = Uczen
        fields = [
            'przedmiot', 'poziom',
            'imie_ucznia', 'nazwisko_rodzica', 'rodzic', 'szkola',
            'telefon_glowny', 'email_glowny',
            'telefon_dodatkowy', 'email_dodatkowy',
            'korepetytor', 'notatka_od_rodzica',
        ]
        widgets = {
            'notatka_od_rodzica': forms.Textarea(attrs={'rows': 4}),
        }
        error_messages = {
            'email_glowny': {'invalid': 'Wpisz poprawny adres e-mail.'},
            'email_dodatkowy': {'invalid': 'Wpisz poprawny adres e-mail.'},
        }

    def __init__(self, *args, przedmiot=None, poziom=None, **kwargs):
        # jedno pole "imię i nazwisko" ucznia; stare osobne POST-y (imie_ucznia + nazwisko_rodzica)
        # scalamy tutaj, zeby dzialaly tak samo jak nowy formularz
        if args and hasattr(args[0], 'get') and hasattr(args[0], 'copy') and not args[0].get('uczen_imie_nazwisko'):
            dane = args[0].copy()
            dane['uczen_imie_nazwisko'] = (
                f"{args[0].get('imie_ucznia') or ''} {args[0].get('nazwisko_rodzica') or ''}"
            ).strip()
            args = (dane,) + args[1:]
        super().__init__(*args, **kwargs)
        # w kalendarzu tylko dzień dzisiejszy i przyszłe (przeszłe są wyszarzone i blokowane)
        self.fields['data_pierwszej_lekcji'].widget.attrs['min'] = date.today().isoformat()
        # przy GET: godzina to sam placeholder (JS wypełni po wyborze daty/przedmiotu/poziomu);
        # przy POST: pełna siatka 5-min — dostępność i tak pilnuje widok (nauczyciel_wolny_o).
        # W EDYCJI (instance) zostawiamy pełną siatkę, żeby pokazać aktualną godzinę ucznia.
        if not self.is_bound and not (self.instance and self.instance.pk):
            self.fields['godzina_pierwszej_lekcji'].choices = [('', '— najpierw data, przedmiot i poziom —')]
        if self.is_bound:
            self.fields['godzina_pierwszej_lekcji'].choices = [
                (f'{h:02d}:{m:02d}', f'{h:02d}:{m:02d}')
                for h in range(24) for m in range(0, 60, 5)
            ]
        nauczyciele = Nauczyciel.objects.none()
        if przedmiot:
            wpisane_przedmioty = PrzedmiotNauczyciela.objects.filter(przedmiot=przedmiot)
            if poziom:
                # nowy poziom używany 1:1; stare wartości przetłumaczone słownikiem
                poziom_nauczyciela = POZIOM_UCZEN_NA_NAUCZYCIELA.get(poziom, poziom)
                wpisane_przedmioty = wpisane_przedmioty.filter(poziom=poziom_nauczyciela)
            nauczyciele = (
                Nauczyciel.objects
                .filter(przedmioty__in=wpisane_przedmioty, aktywny=True)
                .distinct()
                .order_by('nazwisko', 'imie')
            )
        self.fields['korepetytor'] = forms.ChoiceField(
            label='korepetytor',
            choices=[('', '— najpierw wybierz przedmiot i poziom —')]
            + [
                (
                    f'{n.imie} {n.nazwisko}',
                    f'{n.imie} {n.nazwisko} ({n.przedmioty_tekst()})',
                )
                for n in nauczyciele
            ],
        )
        for nazwa, pole in self.fields.items():
            pole.required = True
            pole.widget.attrs['required'] = True
        # imię i nazwisko ucznia wpisuje się w JEDNYM polu uczen_imie_nazwisko (rozdzielane w clean)
        for nazwa in ('imie_ucznia', 'nazwisko_rodzica'):
            self.fields[nazwa].required = False
            self.fields[nazwa].widget.attrs.pop('required', None)
        # pola "na zapas", szkoła i notatka są opcjonalne — bez nich też można dodać ucznia
        for opcjonalne in ('telefon_glowny', 'email_glowny', 'telefon_dodatkowy', 'email_dodatkowy', 'notatka_od_rodzica', 'szkola'):
            if opcjonalne in self.fields:
                self.fields[opcjonalne].required = False
                self.fields[opcjonalne].widget.attrs.pop('required', None)
        # w EDYCJI ucznia data i godzina 1. lekcji nie są wymagane — zostają bez zmian,
        # gdy ich nie podamy (zmiana tylko np. telefonu nie wymaga przepisywania terminu)
        if self.instance and self.instance.pk:
            for pola_terminu in ('data_pierwszej_lekcji', 'godzina_pierwszej_lekcji'):
                self.fields[pola_terminu].required = False
                self.fields[pola_terminu].widget.attrs.pop('required', None)
        # e-mail główny przyjmuje też "-" (brak adresu) — wtedy pomijamy walidację formatu;
        # TextInput (nie type=email), żeby przeglądarka nie blokowała znaku „-”
        pole_email = self.fields['email_glowny']
        self.fields['email_glowny'] = EmailOpcjonalnyField(
            label=pole_email.label,
            required=False,
            help_text=pole_email.help_text,
            error_messages={'invalid': 'Wpisz poprawny adres e-mail.'},
            widget=forms.TextInput(),
        )
        # przełącznik automatycznej wysyłki ma zostać opcjonalny (odznaczony = nie wysyłaj)
        self.fields['auto_wyslij_meet'].required = False
        self.fields['auto_wyslij_meet'].widget.attrs.pop('required', None)

    def clean_telefon_glowny(self):
        wartosc = (self.cleaned_data.get('telefon_glowny') or '').strip()
        return wartosc or '-'

    def clean_email_glowny(self):
        wartosc = (self.cleaned_data.get('email_glowny') or '').strip()
        return wartosc or '-'

    def clean(self):
        dane = super().clean()
        # pola tekstowe nie moga zawierac HTML — obcinamy tagi przy zapisie
        for pole in ('uczen_imie_nazwisko', 'rodzic', 'szkola', 'telefon_glowny', 'email_glowny',
                     'telefon_dodatkowy', 'email_dodatkowy', 'korepetytor', 'notatka_od_rodzica'):
            if dane.get(pole):
                dane[pole] = strip_tags(dane[pole]).strip()
        pelne = (dane.get('uczen_imie_nazwisko') or '').strip()
        if pelne:
            czesci = pelne.split(None, 1)
            dane['imie_ucznia'] = czesci[0]
                        # jedno słowo (np. „H09”) nie dubluje się w nazwisku — zostaje „-”
            dane['nazwisko_rodzica'] = czesci[1] if len(czesci) > 1 else '-'
        if self.instance and self.instance.pk:
            # w edycji skasowane pole „imię i nazwisko” to błąd, nie milczący powrót do starego
            wyslane = self.data.get('uczen_imie_nazwisko') if self.data is not None else None
            if wyslane is not None and not wyslane.strip():
                raise forms.ValidationError('Imię ucznia jest wymagane — nie można zostawić pustego pola.')
            # osobne pola (stary formularz edycji): puste „imię” = wyraźny błąd „Wpisz imię ucznia”
            imie_osobno = self.data.get('imie_ucznia') if self.data is not None else None
            if imie_osobno is not None and not imie_osobno.strip():
                raise forms.ValidationError('Wpisz imię ucznia — nie można zostawić pustego pola.')
            dane['imie_ucznia'] = dane.get('imie_ucznia') or self.instance.imie_ucznia
            dane['nazwisko_rodzica'] = dane.get('nazwisko_rodzica') or self.instance.nazwisko_rodzica
        if not dane.get('imie_ucznia'):
            raise forms.ValidationError('Wpisz imię i nazwisko ucznia (np. Kasia Nowak).')
        data = dane.get('data_pierwszej_lekcji')
        godzina = dane.get('godzina_pierwszej_lekcji')
        if data and data < date.today():
            raise forms.ValidationError(
                'Data 1. lekcji nie może być z przeszłości — wybierz dzień dzisiejszy lub późniejszy.'
            )
        if data and godzina:
            godziny, minuty = godzina.split(':')
            czas = time(int(godziny), int(minuty))
            dane['pierwsza_lekcja'] = timezone.make_aware(datetime.combine(data, czas))
        return dane


class FormularzUstawienPlatnosci(forms.ModelForm):
    """Ustawienia płatności ucznia (etap 4b) — edytuje szef/koordynator na karcie płatności."""

    # pole NIE z modelu — ręczna kwota za resztę miesiąca przy zmianie na płatność okresową
    # (aplikacja niczego nie dolicza automatycznie; puste = nic nie doliczamy)
    reszta_miesiaca = forms.DecimalField(
        label='kwota za resztę miesiąca (zł) — opcjonalnie, tylko przy zmianie na płatność okresową',
        required=False, min_value=0, max_digits=8, decimal_places=2,
        help_text='wpisz kwotę ręcznie albo zostaw puste — zmiana rodzaju dotyczy tylko przyszłości. UWAGA: przy „z góry do 30 czerwca” i płatnościach okresowych aplikacja sama niczego nie dolicza do następnego okresu — liczy się tylko „kwota za okres” (to celowe).',
    )

    def __init__(self, *args, **kwargs):
        if args and hasattr(args[0], 'copy'):
            dane = args[0].copy()
            for nazwa in ('kwota_okresu', 'cena_lekcji', 'cena_dodatkowej', 'reszta_miesiaca'):
                if dane.get(nazwa):
                    dane[nazwa] = norm_kwota_txt(dane[nazwa])
            args = (dane,) + args[1:]
        elif kwargs.get('data') is not None and hasattr(kwargs['data'], 'copy'):
            dane = kwargs['data'].copy()
            for nazwa in ('kwota_okresu', 'cena_lekcji', 'cena_dodatkowej', 'reszta_miesiaca'):
                if dane.get(nazwa):
                    dane[nazwa] = norm_kwota_txt(dane[nazwa])
            kwargs['data'] = dane
        super().__init__(*args, **kwargs)

    class Meta:
        model = UstawieniaPlatnosci
        fields = ['rodzaj', 'kwota_okresu', 'termin_dzien', 'cena_lekcji', 'cena_dodatkowej']
        labels = {
            'rodzaj': 'rodzaj płatności',
            'kwota_okresu': 'kwota za okres (zł)',
            'termin_dzien': 'termin płatności (dzień miesiąca)',
            'cena_lekcji': 'cena lekcji przy płatności „po każdej lekcji” (zł) — podpowiedź',
            'cena_dodatkowej': 'cena dodatkowej lekcji (zł)',
        }
        help_texts = {
            'rodzaj': '„Po każdej lekcji” to domyślne dla nowego ucznia; rodzaj można zmienić w każdej chwili.(zmiana dotyczy tylko przyszłych należności).',
            'kwota_okresu': 'wymagane przy rodzaju innym niż „po każdej lekcji”',
            'termin_dzien': 'np. 10 (zwykle do 10., czasem do 20.)',
        }

    def clean(self):
        dane = super().clean()
        rodzaj = dane.get('rodzaj')
        if rodzaj and rodzaj != 'po_lekcji' and not dane.get('kwota_okresu'):
            raise forms.ValidationError('Podaj kwotę za okres dla wybranego rodzaju płatności.')
        termin = dane.get('termin_dzien')
        if termin is not None and not 1 <= termin <= 31:
            self.add_error('termin_dzien', 'Termin to dzień miesiąca od 1 do 31.')
        # kwoty nie mogą być ujemne (0 dozwolone tylko jako „brak” dla opcjonalnych pól)
        for nazwa in ('kwota_okresu', 'cena_lekcji', 'cena_dodatkowej', 'reszta_miesiaca'):
            wartosc = dane.get(nazwa)
            if wartosc is not None and wartosc < 0:
                self.add_error(nazwa, 'Kwota nie może być ujemna.')
        return dane


class FormularzUstawienProwizji(forms.ModelForm):
    """Stawki prowizji setterów (etap 4d) — edytuje tylko szef w zakładce Ustawienia."""

    def __init__(self, *args, **kwargs):
        if args and hasattr(args[0], 'copy'):
            dane = args[0].copy()
            for nazwa in ('prowizja_pierwsza_lekcja', 'prowizja_fanpage'):
                if dane.get(nazwa):
                    dane[nazwa] = norm_kwota_txt(dane[nazwa])
            args = (dane,) + args[1:]
        elif kwargs.get('data') is not None and hasattr(kwargs['data'], 'copy'):
            dane = kwargs['data'].copy()
            for nazwa in ('prowizja_pierwsza_lekcja', 'prowizja_fanpage'):
                if dane.get(nazwa):
                    dane[nazwa] = norm_kwota_txt(dane[nazwa])
            kwargs['data'] = dane
        super().__init__(*args, **kwargs)

    class Meta:
        model = UstawieniaProwizji
        fields = ['prowizja_pierwsza_lekcja', 'prowizja_fanpage']
        labels = {
            'prowizja_pierwsza_lekcja': 'za ucznia z odbytą 1. lekcją (zł)',
            'prowizja_fanpage': 'za ucznia przerzuconego na fanpage (zł)',
        }
        help_texts = {
            'prowizja_pierwsza_lekcja': 'uczeń liczy się do miesiąca, w którym miał odbytą 1. lekcję (z feedbackiem)',
            'prowizja_fanpage': 'dodatkowo za ucznia przerzuconego na fanpage (checkbox tylko dla szefa)',
        }

    def clean(self):
        dane = super().clean()
        for nazwa in ('prowizja_pierwsza_lekcja', 'prowizja_fanpage'):
            wartosc = dane.get(nazwa)
            if wartosc is not None and wartosc < 0:
                self.add_error(nazwa, 'Kwota nie może być ujemna.')
        return dane


class FormularzUzytkownika(forms.ModelForm):
    """Formularz dodawania nowego użytkownika panelu — rola wybierana na górze.
    Dla nauczyciela: wiersze przedmiot + poziom + stawka."""

    rola = forms.ChoiceField(
        label='rola',
        choices=[
            ('pracownik', 'osoba umawiająca'),
            ('koordynator', 'koordynator (edycja, bez usuwania)'),
            ('nauczyciel', 'korepetytor'),
            ('admin', 'admin (pełny dostęp)'),
        ],
        initial='pracownik',
        help_text='Wybierz, kim jest ta osoba — formularz dostosuje się automatycznie.',
    )
    haslo1 = forms.CharField(
        label='hasło',
        widget=forms.PasswordInput(attrs={'autocomplete': 'new-password'}),
        help_text='Minimum 8 znaków. Nie może być samymi cyframi.',
    )
    haslo2 = forms.CharField(
        label='powtórz hasło',
        widget=forms.PasswordInput(attrs={'autocomplete': 'new-password'}),
        help_text='Powtórz to samo hasło, żeby wykluczyć literówkę.',
    )

    discord_webhook_url = forms.CharField(
        label='webhook kanału Discord (tylko dla roli korepetytor)',
        required=False,
        max_length=500,
        help_text='Opcjonalnie: webhook PRYWATNEGO kanału tego korepetytora '
                  'na Discordzie (Discord: Edytuj kanał > Integracje > Webhooki). '
                  'Na ten kanał będą lecieć powiadomienia o pierwszych lekcjach. '
                  'Pole widzą tylko szef/koordynator - korepetytor nie ma dostępu.',
    )

    def __init__(self, *args, bez_admina=False, **kwargs):
        super().__init__(*args, **kwargs)
        # koordynator nie widzi roli admina na liście
        if bez_admina:
            self.fields['rola'].choices = [
                ('pracownik', 'osoba umawiająca'),
                ('koordynator', 'koordynator (edycja, bez usuwania)'),
                ('nauczyciel', 'korepetytor'),
            ]
        # dla nauczyciela: budujemy wiersze przedmiot+poziom+stawka
        self.wiersze_przedmiotow = []
        if self.is_bound and hasattr(self.data, 'getlist'):
            przedmioty = self.data.getlist('w_przedmiot')
            poziomy = self.data.getlist('w_poziom')
            stawki = [norm_kwota_txt(s) for s in self.data.getlist('w_stawka')]
            for idx, przedmiot in enumerate(przedmioty):
                if not przedmiot:
                    continue
                poziom = poziomy[idx] if idx < len(poziomy) else 'podstawówka'
                stawka = stawki[idx] if idx < len(stawki) else '0'
                self.wiersze_przedmiotow.append({
                    'przedmiot': przedmiot,
                    'poziom': poziom,
                    'stawka': stawka,
                })
        if not self.wiersze_przedmiotow:
            self.wiersze_przedmiotow = [{'przedmiot': '', 'poziom': 'podstawówka', 'stawka': ''}]
        self.fields_przedmioty = list(PRZEDMIOTY)
        self.fields['email'].required = False
        self.fields['first_name'].required = True
        self.fields['first_name'].widget.attrs['required'] = True
        self.fields['last_name'].required = True
        self.fields['last_name'].widget.attrs['required'] = True

    class Meta:
        model = Pracownik
        fields = ['username', 'first_name', 'last_name', 'email', 'telefon']
        help_texts = {
            'username': 'Nazwa do logowania, np. j.kowalski',
            'email': 'Podaj prawdziwy adres e-mail — wysyłamy na niego link Meet, przypomnienia i reset hasła. Puste = tymczasowy login@konta.local.',
        }

    def clean_username(self):
        u = (self.cleaned_data.get('username') or '').strip()
        if not re.fullmatch(r'[a-zA-Z0-9._@+-]+', u):
            raise forms.ValidationError('Login może zawierać tylko litery łacińskie (a-z), cyfry i znaki . _ @ + - (bez polskich znaków).')
        qs = Pracownik.objects.filter(username__iexact=u)
        if self.instance and self.instance.pk:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise forms.ValidationError('Taki login już istnieje (wielkość liter nie ma znaczenia) — wybierz inny.')
        return u

    def clean(self):
        dane = super().clean()
        haslo1 = dane.get('haslo1')
        haslo2 = dane.get('haslo2')
        if haslo1 and haslo2 and haslo1 != haslo2:
            
            raise forms.ValidationError('Hasła nie są identyczne.')
        if haslo1:
            try:
                validate_password(haslo1)
            except ValidationError as e:
                raise forms.ValidationError(list(e.messages))
        webhook = (dane.get('discord_webhook_url') or '').strip()
        ok = webhook == ''
        if webhook:
            ok = webhook.startswith('https://discord.com/api/webhooks/')
            ok = ok or webhook.startswith('https://discordapp.com/api/webhooks/')
        if not ok:
            raise forms.ValidationError(
                'Adres webhooka Discorda wygląda niepoprawnie - skopiuj go z Discorda '
                '(Edytuj kanał > Integracje > Webhooki > Kopiuj adres webhooka).'
            )
        dane['discord_webhook_url'] = webhook
        # e-mail: jeśli podano — zostaje; jeśli nie — automatyczny login@konta.local
        # (reset hasła i powiadomienia działają tylko z prawdziwym adresem)
        if not dane.get('email'):
            dane['email'] = f"{dane.get('username', '')}@konta.local"
        # e-mail musi być unikalny wśród kont panelu (ten sam e-mail na dwóch kontach = błąd)
        if dane.get('email'):
            konta_z_mailem = Pracownik.objects.filter(email__iexact=dane['email'])
            if self.instance and self.instance.pk:
                konta_z_mailem = konta_z_mailem.exclude(pk=self.instance.pk)
            if konta_z_mailem.exists():
                raise forms.ValidationError('Ten adres e-mail jest już przypisany do innego konta użytkownika — podaj inny e-mail.')
                    # korepetytor: nie dublujemy karty nauczyciela po adresie e-mail
        if dane.get('rola') == 'nauczyciel' and dane.get('email'):
            if Nauczyciel.objects.filter(email__iexact=dane['email']).exists():
                raise forms.ValidationError(
                    'Istnieje już karta korepetytora z tym adresem e-mail — podaj inny e-mail albo edytuj istniejące konto.'
                )
        # nauczyciel: walidacja wierszy przedmiotow
        if dane.get('rola') == 'nauczyciel':
            pelne = [w for w in self.wiersze_przedmiotow if w['przedmiot']]
            if not pelne:
                raise forms.ValidationError('Nauczyciel musi mieć min. jeden przedmiot.')
            pary = set()
            for w in pelne:
                try:
                    from decimal import Decimal, InvalidOperation
                    Decimal((w['stawka'] or '0').replace(',', '.'))
                except (InvalidOperation, ValueError):
                    raise forms.ValidationError(f"Stawka dla przedmiotu „{w['przedmiot']}” musi być liczbą (np. 100 lub 99,50).")
                para = (w['przedmiot'], w['poziom'])
                if para in pary:
                    raise forms.ValidationError(
                        f'Przedmiot {w["przedmiot"]} na poziomie {w["poziom"]} jest wpisany dwa razy.'
                    )
                pary.add(para)
                try:
                    stawka = float(w['stawka'].replace(',', '.') or '0')
                    if stawka <= 0:
                        raise ValueError
                except ValueError:
                    raise forms.ValidationError(
                        f'Stawka dla {w["przedmiot"]} ({w["poziom"]}) musi być liczbą większą od 0.'
                    )
                if stawka > 100 and 'potwierdzam_stawka' not in self.data:
                    raise forms.ValidationError(
                        f'Stawka {stawka} zł dla {w["przedmiot"]} wygląda na pomyłkę — zaznacz „Na pewno tyle” i zapisz ponownie.'
                    )
        return dane

    def zapisz(self):
        """Tworzy użytkownika z hasłem, rolą, a dla nauczyciela — przedmiotami ze stawkami.
        Całość w transakcji: przy błędzie w połowie konto NIE zostaje w bazie."""
        with transaction.atomic():
            user = self.save(commit=False)
            rola = self.cleaned_data['rola']
            user.set_password(self.cleaned_data['haslo1'])
            user.is_superuser = rola == 'admin'
            user.is_staff = rola == 'admin'
            user.stanowisko = 'koordynator' if rola == 'koordynator' else ''
            user.save()
            if rola == 'nauczyciel':
                nauczyciel = Nauczyciel.objects.create(
                    imie=user.first_name or user.username,
                    nazwisko=user.last_name or user.username,
                    email=user.email,
                    discord_webhook_url=self.cleaned_data.get('discord_webhook_url') or '',
                )
                user.nauczyciel = nauczyciel
                user.save()
                for w in self.wiersze_przedmiotow:
                    if not w['przedmiot']:
                        continue
                    from decimal import Decimal
                    stawka = Decimal((w['stawka'] or '0').replace(',', '.'))
                    PrzedmiotNauczyciela.objects.update_or_create(
                        nauczyciel=nauczyciel,
                        przedmiot=w['przedmiot'],
                        poziom=w['poziom'],
                        defaults={'stawka': stawka},
                    )
        return user



class FormularzLekcjiCyklicznej(forms.Form):
    """Umawianie lekcji cyklicznej ucznia: dzień tygodnia, godzina i okres."""

    dzien_tygodnia = forms.ChoiceField(
        label='dzień tygodnia',
        choices=[
            (0, 'poniedziałek'), (1, 'wtorek'), (2, 'środa'), (3, 'czwartek'),
            (4, 'piątek'), (5, 'sobota'), (6, 'niedziela'),
        ],
    )
    godzina = forms.ChoiceField(
        label='godzina lekcji',
        choices=[(f'{h:02d}:{m:02d}', f'{h:02d}:{m:02d}') for h in range(6, 24) for m in (0, 30)],
    )
    od_kiedy = forms.DateField(
        label='od dnia',
        widget=forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d'),
    )
    do_kiedy = forms.DateField(
        label='do dnia (np. koniec roku szkolnego)',
        widget=forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d'),
    )
    link_meet = forms.CharField(
        label='link Google Meet',
        help_text='Stały link do spotkań Google Meet (meet.google.com/...). Wpisz raz — będzie ten sam przy każdej lekcji.',
    )


class WierszPrzedmiotu(forms.Form):
    """Jeden wiersz formularza: przedmiot + poziom nauczania."""

    przedmiot = forms.ChoiceField(label='przedmiot', choices=WYBIERZ_PRZEDMIOT)
    poziom = forms.ChoiceField(label='poziom', choices=POZIOMY_NAUCZYCIELA)

class FormularzPrzedmiotuUcznia(forms.Form):
    """Dodatkowy przedmiot ucznia: przedmiot + poziom + korepetytor + data/godzina 1. lekcji.
    Lista korepetytorów budowana w widoku (wg przedmiotu i poziomu)."""

    przedmiot = forms.ChoiceField(
        label='przedmiot',
        choices=WYBIERZ_PRZEDMIOT,
    )
    poziom = forms.ChoiceField(
        label='poziom',
        choices=POZIOMY,
    )
    data_pierwszej_lekcji = forms.DateField(
        label='data 1. lekcji',
        widget=forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d'),
        help_text='Ta lekcja od razu zajmie grafik korepetytora.',
    )
    korepetytor = forms.ChoiceField(
        label='korepetytor',
        choices=[('', '— najpierw wybierz przedmiot i poziom —')],
        help_text='Na liście pojawią się tylko korepetytorzy uczący tego przedmiotu na tym poziomie.',
    )
    godzina_pierwszej_lekcji = forms.ChoiceField(
        label='godzina 1. lekcji',
        choices=GODZINY_LEKCJI,
    )

    def ustaw_korepetytorow(self, przedmiot=None, poziom=None, wybrany=None):
        """Wypełnia listę korepetytorów dla przedmiotu+poziomu (jak w formularzu ucznia)."""
        nauczyciele = Nauczyciel.objects.none()
        if przedmiot:
            wpisane = PrzedmiotNauczyciela.objects.filter(przedmiot=przedmiot)
            if poziom:
                poziom_nauczyciela = POZIOM_UCZEN_NA_NAUCZYCIELA.get(poziom, poziom)
                wpisane = wpisane.filter(poziom=poziom_nauczyciela)
            nauczyciele = (
                Nauczyciel.objects
                .filter(przedmioty__in=wpisane, aktywny=True)
                .distinct()
                .order_by('nazwisko', 'imie')
            )
        wybory = [('', '— wybierz korepetytora —')]
        for n in nauczyciele:
            wybory.append((
                f'{n.imie} {n.nazwisko}',
                f'{n.imie} {n.nazwisko} ({n.przedmioty_tekst()})',
            ))
        self.fields['korepetytor'].choices = wybory
        if wybrany and any(w == wybrany for w, _ in wybory):
            self.fields['korepetytor'].initial = wybrany