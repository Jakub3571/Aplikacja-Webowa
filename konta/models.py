"""Modele aplikacji konta."""

from datetime import date

from django.contrib.auth.models import AbstractUser
from django.db import models
from django.utils import timezone

PRZEDMIOTY = [
    ('matematyka', 'matematyka'),
    ('fizyka', 'fizyka'),
    ('angielski', 'angielski'),
    ('chemia', 'chemia'),
    ('biologia', 'biologia'),
    ('geografia', 'geografia'),
    ('polski', 'polski'),
    ('historia', 'historia'),
    ('niemiecki', 'język niemiecki'),
    ('hiszpanski', 'język hiszpański'),
    ('francuski', 'język francuski'),
    ('informatyka', 'informatyka'),
    ('filozofia', 'filozofia'),
    ('wos', 'WOS'),
    ('przyroda', 'przyroda'),
    ('programowanie', 'programowanie'),
]


class Pracownik(AbstractUser):
    """Rozszerzenie standardowego użytkownika Django o dane pracownika."""

    stanowisko = models.CharField('stanowisko', max_length=100, blank=True)
    telefon = models.CharField('telefon', max_length=20, blank=True)
    nauczyciel = models.ForeignKey(
        'Nauczyciel',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='konto',
        verbose_name='nauczyciel',
    )
    utworzyl = models.ForeignKey(
        'self',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='utworzone_konta',
        verbose_name='konto założył',
    )

    class Meta:
        verbose_name = 'pracownik'
        verbose_name_plural = 'pracownicy'

    def __str__(self):
        return f'{self.get_full_name() or self.username}'
    
class Zgloszenie(models.Model):
    """Zażalenie/pomysł wysłane przyciskiem ✉ (prawy dolny róg) — ląduje w zakładce Zgłoszenia."""
    KATEGORIE = (('aplikacja', 'aplikacja'), ('zajęcia', 'zajęcia'), ('pracownik', 'pracownik'), ('pomysły', 'pomysły'))
    autor = models.ForeignKey(Pracownik, on_delete=models.CASCADE, related_name='zgloszenia', verbose_name='autor')
    kategoria = models.CharField('kategoria', max_length=20, choices=KATEGORIE)
    tresc = models.TextField('treść')
    strona = models.CharField('strona', max_length=200, blank=True)
    utworzone = models.DateTimeField('utworzone', auto_now_add=True)
    zrealizowane = models.BooleanField('zrealizowane', default=False)
    zrealizowane_kiedy = models.DateTimeField('zrealizowane kiedy', null=True, blank=True)
    zrealizowane_przez = models.ForeignKey(Pracownik, on_delete=models.SET_NULL, null=True, blank=True, related_name='zrealizowane_zgloszenia', verbose_name='zrealizowane przez')
    # dane strukturalne akcji (dla zgłoszeń kategorii 'zajęcia') — pozwalają
    # koordynatorowi/szefowi ZATWIERDZIĆ zgłoszenie automatycznie (weszło do kalendarzy):
    # {'akcja': 'odwolaj_lekcje'|'przesun_lekcje'|'usun_zakres'|'usun_caly_zakres'|'wyczysc_dzien',
    #  'nauczyciel_id': ..., 'dzien': 'YYYY-MM-DD', 'od': 'HH:MM', 'do': 'HH:MM',
    #  'lekcja_id': ..., 'uczen_id': ..., 'uczen': '...'}
    dane = models.JSONField('dane akcji', default=dict, blank=True)

    class Meta:
        verbose_name = 'zgłoszenie'
        verbose_name_plural = 'zgłoszenia'
        ordering = ['-utworzone']

    def __str__(self):
        return f'[{self.kategoria}] {self.tresc[:40]}'

class Uczen(models.Model):
    """Karta ucznia z danymi lekcji, kontaktu do rodzica i notatkami."""

    pierwsza_lekcja = models.DateTimeField('data i godzina 1. lekcji')
    zajecia_cykliczne = models.BooleanField('zajęcia cykliczne', default=False)
    przedmiot = models.CharField('przedmiot', max_length=100)
    poziom = models.CharField('poziom', max_length=50)
    szkola = models.CharField('szkoła', max_length=150)
    imie_ucznia = models.CharField('imię ucznia', max_length=100)
    nazwisko_rodzica = models.CharField('nazwisko (rodzica)', max_length=100)
    rodzic = models.CharField('rodzic (imię i nazwisko)', max_length=150)
    telefon_glowny = models.CharField('telefon główny', max_length=20, blank=True)
    email_glowny = models.CharField('email główny', max_length=254, blank=True)
    telefon_dodatkowy = models.CharField('telefon dodatkowy', max_length=20)
    email_dodatkowy = models.EmailField('email dodatkowy', blank=True)
    korepetytor = models.CharField('korepetytor', max_length=150)
    notatka_od_rodzica = models.TextField('notatka od rodzica', blank=True)
    kto_umowil = models.CharField('kto umówił', max_length=150)
    umowil = models.ForeignKey(
        'Pracownik',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='umowieni_uczniowie',
        verbose_name='pracownik, który umówił',
    )
    link_meet = models.CharField('stały link Google Meet', max_length=200, blank=True)
    zaplacone = models.BooleanField('zapłacone', default=False)
    na_fanpage = models.BooleanField('przerzucony na fanpage (tylko szef może zaznaczyć)', default=False)
    # ustawiane, gdy uczeń trafia do wysłanego/pobranego raportu płatności —
    # wtedy znika z kafelka „Zapłacone”, NIE wraca do nieopłaconych, tylko do historii
    rozliczono_kiedy = models.DateTimeField('rozliczono w raporcie', null=True, blank=True)
    zakonczona = models.BooleanField('współpraca zakończona (archiwum)', default=False)
    zawieszona = models.BooleanField('współpraca zawieszona (np. na wakacje)', default=False)
    zawieszono_kiedy = models.DateTimeField('zawieszono kiedy', null=True, blank=True)
    POWODY_ARCHIWUM = (
        ('cena', 'cena'),
        ('korepetytor', 'nie pasował korepetytor'),
        ('cel', 'cel osiągnięty (np. zdany egzamin)'),
        ('brak_czasu', 'brak czasu'),
        ('inne', 'inne'),
    )
    powod_archiwum = models.CharField('powód archiwizacji', max_length=30, choices=POWODY_ARCHIWUM, blank=True, default='')
    powod_archiwum_inne = models.TextField('powód — dopisek (inne)', blank=True, default='')
    zakonczona_kiedy = models.DateTimeField('zakończono kiedy', null=True, blank=True)
    wersja_edycji = models.PositiveIntegerField('wersja edycji', default=0)
    dodano = models.DateTimeField('data dodania', auto_now_add=True)

    class Meta:
        verbose_name = 'uczeń'
        verbose_name_plural = 'uczniowie'
        ordering = ['-pierwsza_lekcja']

    def __str__(self):
        return f'{self.imie_ucznia} {self.nazwisko_rodzica} — {self.przedmiot}'

    # NOWOŚĆ: wypisuje wszystkie przedmioty ucznia (główny + dodatkowe),
    # np. 'matematyka (Anna), fizyka (Tomasz)'
    def przedmioty_tekst(self):
        wpisy = [f'{self.przedmiot} ({self.korepetytor})']
        for k in self.przedmioty_ucznia.all():
            wpisy.append(f'{k.przedmiot} ({k.korepetytor})')
        return ', '.join(wpisy)

    def przedmioty_z_poziomami(self):
        """Przedmioty ucznia z POZIOMEM (nie z nazwą korepetytora),
        np. 'matematyka (podstawówka), fizyka (średnia rozszerzenie)'."""
        wpisy = [f'{self.przedmiot} ({self.poziom})']
        for k in self.przedmioty_ucznia.all():
            wpisy.append(f'{k.przedmiot} ({k.poziom})')
        return ', '.join(wpisy)


# NOWOŚĆ: karta przedmiotu ucznia — pozwala jednemu uczniowi uczyć się
# kilku przedmiotów u różnych korepetytorów (np. matematyka + fizyka).
# Główny przedmiot (pola 'przedmiot'/'poziom'/'korepetytor' w karcie ucznia)
# zostaje bez zmian — ta tabela przechowuje tylko PRZEDMIOTY DODATKOWE.
class PrzedmiotUcznia(models.Model):
    """Dodatkowy przedmiot ucznia z przypisanym korepetytorem."""

    uczen = models.ForeignKey(
        Uczen,
        on_delete=models.CASCADE,
        related_name='przedmioty_ucznia',
        verbose_name='uczeń',
    )
    przedmiot = models.CharField('przedmiot', max_length=100, choices=PRZEDMIOTY)
    poziom = models.CharField('poziom', max_length=50)
    korepetytor = models.CharField('korepetytor', max_length=150)
    link_meet = models.CharField('link Google Meet', max_length=200, blank=True)
    dodano = models.DateTimeField('data dodania', auto_now_add=True)

    class Meta:
        verbose_name = 'przedmiot ucznia'
        verbose_name_plural = 'przedmioty ucznia'
        ordering = ['przedmiot']
        constraints = [
            models.UniqueConstraint(
                fields=['uczen', 'przedmiot', 'poziom'],
                name='unikalny_przedmiot_poziom_ucznia',
            ),
        ]

    def __str__(self):
        return f'{self.uczen.imie_ucznia} {self.uczen.nazwisko_rodzica} — {self.przedmiot} ({self.korepetytor})'


POZIOMY_NAUCZYCIELA = [
    ('podstawowka', 'podstawówka'),
    ('srednia podstawa', 'średnia podstawa'),
    ('srednia rozszerzenie', 'średnia rozszerzenie'),
    ('studia', 'studia'),

]


class Nauczyciel(models.Model):
    """Karta nauczyciela/korepetytora."""

    imie = models.CharField('imię', max_length=100)
    nazwisko = models.CharField('nazwisko', max_length=100)
    email = models.EmailField('email')
    stawka = models.DecimalField('stawka', max_digits=6, decimal_places=2, default=0)
    ma_umowe = models.BooleanField('ma umowę', default=False)
    aktywny = models.BooleanField('aktywny (współpracuje)', default=True)
    przerwa = models.PositiveIntegerField(
        'przerwa między zajęciami (minuty)',
        default=5,
        help_text='Ile minut przerwy nauczyciel potrzebuje między zajęciami (minimum 5).',
    )
    dyspozycyjnosc_uzupelniona = models.BooleanField('dyspozycyjność uzupełniona', default=False)
    link_meet = models.CharField(
        'stały link Google Meet',
        max_length=200,
        blank=True,
        help_text='Twój osobisty link do spotkań — używany dla wszystkich Twoich uczniów.',
    )
    discord_webhook_url = models.CharField(
        'webhook prywatnego kanału Discord (tylko szef/koordynator)',
        max_length=500,
        blank=True,
        default='',
        help_text=(
            'Webhook kanału Discord tego korepetytora '
            '(Discord: Edytuj kanał > Integracje > Webhooki > Kopiuj adres webhooka). '
            'Na ten kanał lecą powiadomienia o pierwszych lekcjach. '
            'Pole edytowalne tylko przez szefa/koordynatora (Użytkownicy / admin). '
            'Puste = powiadomienia idą na kanał globalny (zmienna DISCORD_WEBHOOK_URL).'
        ),
    )
    discord_id = models.CharField(
        'ID użytkownika Discord',
        max_length=32,
        blank=True,
        default='',
        help_text='Twoje ID z Discorda (tryb deweloperski → PPM na sobie → „Kopiuj ID”) — dostajesz na nie powiadomienie o pierwszej lekcji.',
    )
    dodano = models.DateTimeField('data dodania', auto_now_add=True)

    class Meta:
        verbose_name = 'nauczyciel'
        verbose_name_plural = 'nauczyciele'
        ordering = ['nazwisko']

    def __str__(self):
        return f'{self.imie} {self.nazwisko}'

    def przedmioty_tekst(self):
        """Wypisuje wszystkie przedmioty nauczyciela z poziomami, np. 'matematyka (podstawa)'."""
        wpisy = [f'{p.przedmiot} ({p.poziom})' for p in self.przedmioty.all()]
        return ', '.join(wpisy) if wpisy else '—'

    def stawka_dla(self, przedmiot, poziom_ucznia):
        """Stawka dla przedmiotu i poziomu ucznia (z kart przedmiotów);
        jeśli nie znajdzie, fallback do ogólnej stawki nauczyciela.
        Porównujemy poziomy bez polskich znaków (karty zapisywane są bez nich)."""
        def bez_polskich(tekst):
            return (tekst or '').strip().lower().replace('ś', 's').replace('ż', 'z').replace('ź', 'z').replace('ć', 'c').replace('ń', 'n').replace('ó', 'o').replace('ł', 'l').replace('ą', 'a').replace('ę', 'e')
        szukany = bez_polskich(poziom_ucznia)
        for p in self.przedmioty.all():
            if p.przedmiot == przedmiot and bez_polskich(p.poziom) == szukany:
                return p.stawka
        return self.stawka


class PrzedmiotNauczyciela(models.Model):
    """Przedmiot, którego uczy nauczyciel, wraz z poziomem nauczania."""

    nauczyciel = models.ForeignKey(
        Nauczyciel,
        on_delete=models.CASCADE,
        related_name='przedmioty',
        verbose_name='nauczyciel',
    )
    przedmiot = models.CharField('przedmiot', max_length=100, choices=PRZEDMIOTY)
    poziom = models.CharField('poziom', max_length=50, choices=POZIOMY_NAUCZYCIELA)
    stawka = models.DecimalField(
        'stawka za godzinę (zł)',
        max_digits=6,
        decimal_places=2,
        default=0,
        help_text='Individualna stawka za ten przedmiot i poziom.',
    )

    class Meta:
        verbose_name = 'przedmiot nauczyciela'
        verbose_name_plural = 'przedmioty nauczycieli'
        ordering = ['przedmiot', 'poziom']
        constraints = [
            models.UniqueConstraint(
                fields=['nauczyciel', 'przedmiot', 'poziom'],
                name='unikalny_przedmiot_poziom_nauczyciela',
            ),
        ]

    def __str__(self):
        return f'{self.nauczyciel}: {self.przedmiot} ({self.poziom})'


class Dostepnosc(models.Model):
    """Termin, w którym nauczyciel może przyjąć ucznia."""

    nauczyciel = models.ForeignKey(
        Nauczyciel,
        on_delete=models.CASCADE,
        related_name='dostepnosci',
        verbose_name='nauczyciel',
    )
    data_od = models.DateField('data od', default=date(2026, 1, 1))
    data_do = models.DateField('data do', default=date(2026, 1, 1))
    godzina_od = models.TimeField('godzina od')
    godzina_do = models.TimeField('godzina do')
    cykliczny = models.BooleanField('powtarzany co tydzień (🔁)', default=False)
    cykliczny_okres = models.PositiveSmallIntegerField('okres cykliczności', default=1, choices=((1, 'co tydzień'), (2, 'co 2 tygodnie')))

    class Meta:
        verbose_name = 'dostępność'
        verbose_name_plural = 'dostępności'
        ordering = ['data_od', 'godzina_od']

    def __str__(self):
        if self.data_od == self.data_do:
            return f'{self.nauczyciel}: {self.data_od:%d.%m.%Y} {self.godzina_od:%H:%M}–{self.godzina_do:%H:%M}'
        return f'{self.nauczyciel}: {self.data_od:%d.%m.%Y}–{self.data_do:%d.%m.%Y} {self.godzina_od:%H:%M}–{self.godzina_do:%H:%M}'


class PrzerwaDnia(models.Model):
    """Przerwa między zajęciami przypisana do konkretnego dnia nauczyciela."""

    nauczyciel = models.ForeignKey(
        Nauczyciel,
        on_delete=models.CASCADE,
        related_name='przerwy',
        verbose_name='nauczyciel',
    )
    data = models.DateField('data', default=date(2026, 1, 1))
    minuty = models.PositiveIntegerField('przerwa (minuty)', default=0)

    class Meta:
        verbose_name = 'przerwa dnia'
        verbose_name_plural = 'przerwy dni'
        ordering = ['data']
        constraints = [
            models.UniqueConstraint(
                fields=['nauczyciel', 'data'],
                name='unikalna_przerwa_nauczyciel_dzien',
            ),
        ]

    def __str__(self):
        return f'{self.nauczyciel}: {self.data:%d.%m.%Y} — przerwa {self.minuty} min'


class RaportPlatnosci(models.Model):
    """Archiwum raportu płatności wysyłanego e-mailem."""

    zawartosc = models.TextField('zawartość raportu')
    email_odbiorcy = models.EmailField('email odbiorcy')
    wyslal = models.CharField('wysłał', max_length=150)
    wyslano = models.DateTimeField('data wysłania', auto_now_add=True)

    class Meta:
        verbose_name = 'raport płatności'
        verbose_name_plural = 'raporty płatności'
        ordering = ['-wyslano']

    def __str__(self):
        return f'Raport z {self.wyslano:%d.%m.%Y %H:%M} — {self.email_odbiorcy}'

class HistoriaZmian(models.Model):
    """Log audytowy: kto, kiedy i co zmienił w panelu (płatności, uczniowie, lekcje, zgłoszenia)."""

    AKCJE = (
        ('zaplacono', 'oznaczono jako zapłacone'),
        ('odznaczono_zaplacone', 'cofnięto status opłacone'),
        ('zaplacono_czesciowo', 'wpłata częściowa'),
        ('wplata', 'dodano wpłatę'),
        ('zmiana_kwoty', 'zmiana kwoty'),
        ('dodatkowa_lekcja', 'dodatkowa lekcja'),
        ('edycja_ucznia', 'edycja danych ucznia'),
        ('usunieto_ucznia', 'usunięcie ucznia'),
        ('odwolano_lekcje', 'odwołanie lekcji'),
        ('zakonczono_wspolprace', 'zakończenie współpracy (archiwum)'),
        ('przywrocono_ucznia', 'przywrócenie ucznia z archiwum'),
        ('zawieszono', 'zawieszenie współpracy'),
        ('wznowiono', 'wznowienie współpracy'),
        ('zmiana_platnosci', 'zmiana ustawień płatności'),
        ('import_bankowy', 'import wpłat z banku'),
        ('przypisano_wplate', 'przypisanie wpłaty do ucznia'),
        ('podzielono_wplate', 'podział wpłaty między uczniów'),
        ('zgloszenie', 'nowe zgłoszenie'),
        ('zmiana_fanpage', 'zmiana statusu fanpage'),
        ('zmiana_ustawien', 'zmiana ustawień (stawki prowizji)'),
        ('wyslano_raport_rozliczen', 'wysłanie raportu rozliczeń'),
        ('dodano_ucznia', 'dodanie ucznia'),
        ('dodano_uzytkownika', 'dodanie użytkownika panelu'),
        ('feedback_lekcji', 'feedback po lekcji (formularz korepetytora)'),
        ('lekcja_odbyla_setter', 'potwierdzenie „odbyła się” przez settera'),
        ('checkbox_lekcji', 'zmiana checkboxa przy lekcji'),
        ('przywrocono_lekcje', 'przywrócenie lekcji'),
        ('przesunieto_lekcje', 'przesunięcie lekcji'),
        ('cofnieto_wplate', 'cofnięcie wpłaty'),
    )

    kto = models.ForeignKey(
        'Pracownik', on_delete=models.SET_NULL, null=True,
        related_name='zmiany', verbose_name='kto',
    )
    kiedy = models.DateTimeField('kiedy', auto_now_add=True)
    akcja = models.CharField('akcja', max_length=30, choices=AKCJE)
    opis = models.TextField('opis')
    uczen = models.ForeignKey(
        'Uczen', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='historia', verbose_name='uczeń',
    )

    class Meta:
        verbose_name = 'wpis historii zmian'
        verbose_name_plural = 'historia zmian'
        ordering = ['-kiedy']

    def __str__(self):
        return f'{self.kiedy:%d.%m.%Y %H:%M} — {self.kto} — {self.get_akcja_display()}'


class UstawieniaPlatnosci(models.Model):
    """Ustawienia płatności ucznia: rodzaj, kwota za okres, termin, ceny lekcji."""

    RODZAJE = (
        ('po_lekcji', 'po każdej lekcji'),
        ('miesieczna', 'miesięczna'),
        ('dwumiesieczna', 'co 2 miesiące'),
        ('kwartalna', 'kwartalna'),
        ('do_30_czerwca', 'z góry do końca roku szkolnego (30 czerwca)'),
    )

    uczen = models.OneToOneField(
        Uczen, on_delete=models.CASCADE, related_name='ustawienia_platnosci', verbose_name='uczeń',
    )
    rodzaj = models.CharField('rodzaj płatności', max_length=20, choices=RODZAJE, default='po_lekcji')
    kwota_okresu = models.DecimalField(
        'kwota za okres (zł)', max_digits=8, decimal_places=2, null=True, blank=True,
    )
    termin_dzien = models.PositiveSmallIntegerField('termin płatności (dzień miesiąca)', default=10)
    cena_lekcji = models.DecimalField('cena lekcji (zł)', max_digits=8, decimal_places=2, default=90)
    cena_dodatkowej = models.DecimalField(
        'cena dodatkowej lekcji (zł)', max_digits=8, decimal_places=2, default=90,
    )
    okresy_start = models.DateField(
        'okresy liczone od (1. dzień miesiąca)', null=True, blank=True,
        help_text='ustawiane automatycznie przy przejściu na płatność okresową w środku miesiąca',
    )
    zmieniono_kiedy = models.DateTimeField('zmieniono kiedy', auto_now=True)

    class Meta:
        verbose_name = 'ustawienia płatności'
        verbose_name_plural = 'ustawienia płatności'

    def __str__(self):
        return f'{self.uczen} — {self.get_rodzaj_display()}'


class Naleznosc(models.Model):
    """Należność zapamiętana w bazie (dodatkowa lekcja, proporcja przy zmianie rodzaju, ręczna).
    Należności „po lekcji” i okresowe są liczone dynamicznie w konta/platnosci.py."""

    ZRODLA = (
        ('przejscie', 'przejście na płatność okresową (reszta miesiąca)'),
        ('dodatkowa', 'dodatkowa lekcja'),
        ('reczna', 'ręczna'),
    )

    uczen = models.ForeignKey(
        Uczen, on_delete=models.CASCADE, related_name='naleznosci', verbose_name='uczeń',
    )
    kwota = models.DecimalField('kwota (zł)', max_digits=8, decimal_places=2)
    termin = models.DateField('termin płatności')
    opis = models.CharField('opis', max_length=200, blank=True)
    zrodlo = models.CharField('źródło', max_length=20, choices=ZRODLA, default='reczna')
    aktywna = models.BooleanField('aktywna', default=True)
    utworzona = models.DateTimeField('utworzona', auto_now_add=True)

    class Meta:
        verbose_name = 'należność'
        verbose_name_plural = 'należności'
        ordering = ['termin']

    def __str__(self):
        return f'{self.uczen} — {self.kwota} zł do {self.termin:%d.%m.%Y}'


class Wplata(models.Model):
    """Wpłata od rodzica (ręczna albo z importu bankowego; uczeń może być puste = nieprzypisana)."""

    uczen = models.ForeignKey(
        Uczen, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='wplaty', verbose_name='uczeń',
    )
    kwota = models.DecimalField('kwota (zł)', max_digits=8, decimal_places=2)
    data_wplywu = models.DateField('data wpływu', default=timezone.localdate)
    tytul = models.CharField('tytuł przelewu', max_length=300, blank=True)
    nadawca = models.CharField('nadawca', max_length=200, blank=True)
    utworzona = models.DateTimeField('utworzona', auto_now_add=True)
    import_hash = models.CharField('hash wiersza importu CSV', max_length=64, blank=True, db_index=True)
    rozdzielona = models.BooleanField('rozdzielona między kilku uczniów', default=False)

    class Meta:
        verbose_name = 'wpłata'
        verbose_name_plural = 'wpłaty'
        ordering = ['-data_wplywu', '-id']

    def __str__(self):
        return f'{self.kwota} zł — {self.uczen or "nieprzypisana"} ({self.data_wplywu:%d.%m.%Y})'


class Nadawca(models.Model):
    """Zapamiętany nadawca przelewu → uczeń (pierwsza wpłata przypisana ręcznie, dalej samo)."""

    nazwa = models.CharField('nadawca (jak w banku)', max_length=200)
    nazwa_norm = models.CharField('nadawca znormalizowany', max_length=200, unique=True)
    uczen = models.ForeignKey(Uczen, on_delete=models.CASCADE, related_name='nadawcy', verbose_name='uczeń')
    utworzona = models.DateTimeField('utworzona', auto_now_add=True)

    class Meta:
        verbose_name = 'nadawca'
        verbose_name_plural = 'nadawcy'
        ordering = ['nazwa']

    def __str__(self):
        return f'{self.nazwa} → {self.uczen}'


class UstawieniaProwizji(models.Model):
    """Stawki prowizji dla osób umawiających (setterów) — edytowalne tylko przez szefa
    w zakładce Ustawienia."""

    prowizja_pierwsza_lekcja = models.DecimalField(
        'za ucznia z odbytą 1. lekcją (zł)', max_digits=6, decimal_places=2, default=50,
    )
    prowizja_fanpage = models.DecimalField(
        'za ucznia przerzuconego na fanpage (zł)', max_digits=6, decimal_places=2, default=10,
    )
    zmieniono_kiedy = models.DateTimeField('zmieniono kiedy', auto_now=True)

    class Meta:
        verbose_name = 'ustawienia prowizji'
        verbose_name_plural = 'ustawienia prowizji'

    def __str__(self):
        return f'1. lekcja: {self.prowizja_pierwsza_lekcja} zł, fanpage: {self.prowizja_fanpage} zł'


class StawkiProwizjiMiesiaca(models.Model):
    """Zamrożone stawki prowizji dla miesiąca — raport za zamknięty miesiąc
    liczy się zawsze ze stawki obowiązującej wtedy (a nie z obecnych ustawień)."""

    rok = models.PositiveIntegerField('rok')
    miesiac = models.PositiveSmallIntegerField('miesiąc')
    prowizja_pierwsza_lekcja = models.DecimalField(
        'za ucznia z odbytą 1. lekcją (zł)', max_digits=6, decimal_places=2,
    )
    prowizja_fanpage = models.DecimalField(
        'za ucznia przerzuconego na fanpage (zł)', max_digits=6, decimal_places=2,
    )
    zamknieto_kiedy = models.DateTimeField('zamknięto kiedy', auto_now_add=True)

    class Meta:
        verbose_name = 'stawki prowizji miesiąca'
        verbose_name_plural = 'stawki prowizji miesięcy'
        constraints = [
            models.UniqueConstraint(fields=['rok', 'miesiac'], name='unikalne_stawki_miesiaca'),
        ]
        ordering = ['-rok', '-miesiac']

    def __str__(self):
        return f'{self.miesiac:02d}.{self.rok}: 1. lekcja {self.prowizja_pierwsza_lekcja} zł, fanpage {self.prowizja_fanpage} zł'


class Lekcja(models.Model):
    """Pojedyncza lekcja ucznia zapisana w kalendarzu lekcji."""

    uczen = models.ForeignKey(
        Uczen,
        on_delete=models.CASCADE,
        related_name='lekcje',
        verbose_name='uczeń',
    )
    # NOWOŚĆ: przedmiot tej lekcji. Puste (null) = główny przedmiot ucznia
    # (zachowanie jak dotychczas — wszystkie istniejące lekcje zostają przy
    # głównym przedmiocie i nic się dla nich nie zmienia).
    przedmiot_karta = models.ForeignKey(
        'PrzedmiotUcznia',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='lekcje',
        verbose_name='przedmiot (dodatkowy)',
    )
    data = models.DateTimeField('data i godzina lekcji')
    dodano = models.DateTimeField('data dodania', auto_now_add=True)
    odwolana = models.BooleanField('zajęcia odwołane', default=False)
    # snapshot stawki z dnia utworzenia lekcji — zmiana stawki K nie zmienia wypłaty wstecz
    stawka = models.DecimalField('stawka za tę lekcję (zł)', max_digits=6, decimal_places=2, null=True, blank=True)

    class Meta:
        verbose_name = 'lekcja'
        verbose_name_plural = 'lekcje'
        ordering = ['data']
        constraints = [
            models.UniqueConstraint(fields=['uczen', 'data'], name='unikalna_lekcja_uczen_data'),
        ]

    def __str__(self):
        return f'{self.uczen}: {self.data:%d.%m.%Y %H:%M}'

class OcenaLekcji(models.Model):
    """Formularz korepetytora wypełniany PO lekcji. Odpowiedzi zapisują się przy
    lekcji — każda w osobnym polu (pod przyszłe podsumowania nauki co 2–3 miesiące).
    Odpowiedź na pyt. 1 (odbyla_sie) steruje etapem ucznia u settera.
    Checkboxy (wrazenia_zebrane / oplacona / kolejna_umowiona / na_fanpage)
    odhacza ręcznie setter w etapie „Odbyła się”."""

    POWODY_NIEODBYCIA = [
        ('uczen_nie_przyszedl', 'uczeń nie przyszedł'),
        ('odwolal_rodzic', 'odwołał rodzic'),
        ('odwolal_korepetytor', 'odwołał korepetytor'),
        ('przelozona', 'przełożona'),
    ]

    lekcja = models.OneToOneField(
        Lekcja, on_delete=models.CASCADE, related_name='ocena', verbose_name='lekcja',
    )
    odbyla_sie = models.BooleanField('czy lekcja się odbyła?', null=True, blank=True)
    powod_nieodbycia = models.CharField(
        'powód (gdy nie odbyła się)', max_length=32, choices=POWODY_NIEODBYCIA, blank=True,
    )
    temat = models.TextField('temat: co dokładnie dzisiaj przerobiliście?', blank=True)
    skupienie = models.PositiveSmallIntegerField('skupienie (1–5)', null=True, blank=True)
    skupienie_wyjasnienie = models.TextField('co dokładnie się działo? (przy skupieniu poniżej 4)', blank=True)
    dobrze_poszlo = models.TextField('co dzisiaj dobrze poszło?', blank=True)
    nie_poszlo = models.TextField('co dzisiaj nie poszło?', blank=True)
    zadanie_domowe = models.TextField('zadanie domowe („-” jeśli nie było)', blank=True)
    wrazenia_zebrane = models.BooleanField('zebrane wrażenia od rodzica', default=False)
    oplacona = models.BooleanField('opłacona', default=False)
    kolejna_umowiona = models.BooleanField('umówiona kolejna lekcja / stały termin', default=False)
    na_fanpage = models.BooleanField('przerzucony na fanpage', default=False)
    wypelnil = models.ForeignKey(
        'Pracownik', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='oceny_lekcji', verbose_name='kto wypełnił formularz',
    )
    wypelniono = models.DateTimeField('data wypełnienia', auto_now_add=True)

    class Meta:
        verbose_name = 'ocena lekcji'
        verbose_name_plural = 'oceny lekcji'

    def __str__(self):
        stan = 'odbyła się' if self.odbyla_sie else ('nie odbyła się' if self.odbyla_sie is False else '—')
        return f'{self.lekcja} — {stan}'


class PrzypomnienieLekcji(models.Model):
    """Znacznik: dla tej lekcji wysłano już przypomnienie (jedno na lekcję)."""

    lekcja = models.ForeignKey('Lekcja', on_delete=models.CASCADE, related_name='przypomnienia')
    wyslano = models.DateTimeField('wysłano', auto_now_add=True)

    class Meta:
        verbose_name = 'przypomnienie lekcji'
        verbose_name_plural = 'przypomnienia lekcji'
        unique_together = [('lekcja',)]



class PrzypomnienieDzienne(models.Model):
    """Znacznik zbiorczego przypomnienia „jutro” — jedna wiadomość na osobę na dzień
    (uczeń/rodzic albo nauczyciel), żeby CRON nie wysłał drugi raz tego samego dnia."""

    typ = models.CharField('typ', max_length=20)  # 'uczen' albo 'nauczyciel'
    ref_id = models.PositiveIntegerField('id osoby')
    data = models.DateField('dzień zajęć')
    wyslano = models.DateTimeField('wysłano', auto_now_add=True)

    class Meta:
        verbose_name = 'przypomnienie dzienne'
        verbose_name_plural = 'przypomnienia dzienne'
        unique_together = [('typ', 'ref_id', 'data')]

    def __str__(self):
        return f'{self.typ} #{self.ref_id} na {self.data:%d.%m.%Y}'


class DecyzjaUprawnienia(models.Model):
    """Punkt kontrolny (idea jak w Agent Defender): każda wrażliwa akcja jest
    sprawdzana PRZED wykonaniem — decyzja i jej powód zostają zapisane (log)."""

    DOZWOL = 'dozwol'
    ODRZUC = 'odrzuc'
    DO_ZATWIERDZENIA = 'do_zatwierdzenia'
    DECYZJE = (
        (DOZWOL, 'dozwolona'),
        (ODRZUC, 'odrzucona'),
        (DO_ZATWIERDZENIA, 'do zatwierdzenia'),
    )

    uzytkownik = models.ForeignKey(
        Pracownik, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='decyzje_uprawnien', verbose_name='kto próbował',
    )
    akcja = models.CharField('akcja', max_length=100)
    decyzja = models.CharField('decyzja', max_length=20, choices=DECYZJE)
    powod = models.TextField('powód', blank=True)
    szczegoly = models.TextField('szczegóły', blank=True)
    ip = models.GenericIPAddressField('adres IP', null=True, blank=True)
    user_agent = models.CharField('user-agent', max_length=300, blank=True)
    utworzone = models.DateTimeField('kiedy', auto_now_add=True)

    class Meta:
        verbose_name = 'decyzja uprawnienia'
        verbose_name_plural = 'decyzje uprawnień'
        ordering = ['-utworzone']

    def __str__(self):
        return f'{self.akcja}: {self.decyzja} ({self.uzytkownik})'