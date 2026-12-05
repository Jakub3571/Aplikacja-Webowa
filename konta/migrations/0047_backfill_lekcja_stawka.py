from django.db import migrations


def backfill_stawki(apps, schema_editor):
    """Lekcje utworzone przed migracją 0045 mają stawka=NULL i rozliczają się
    po BIEŻĄCEJ stawce K (przeliczanie wstecz). Uzupełniamy snapshot bieżącą
    stawką korepetytora — od tej chwili stawka lekcji jest zamrożona."""
    Lekcja = apps.get_model('konta', 'Lekcja')
    Nauczyciel = apps.get_model('konta', 'Nauczyciel')
    PrzedmiotNauczyciela = apps.get_model('konta', 'PrzedmiotNauczyciela')
    for l in Lekcja.objects.filter(stawka__isnull=True).select_related('uczen', 'przedmiot_karta'):
        u = l.uczen
        n = None
        if u.korepetytor and ' ' in u.korepetytor:
            imie, nazwisko = u.korepetytor.split(' ', 1)
            n = Nauczyciel.objects.filter(imie__iexact=imie.strip(), nazwisko__iexact=nazwisko.strip()).first()
        if n is None and l.przedmiot_karta_id:
            n = l.przedmiot_karta.nauczyciel
        if n is None:
            continue
        przedmiot = l.przedmiot_karta.przedmiot if l.przedmiot_karta_id else u.przedmiot
        poziom = l.przedmiot_karta.poziom if l.przedmiot_karta_id else u.poziom
        p = PrzedmiotNauczyciela.objects.filter(nauczyciel=n, przedmiot=przedmiot, poziom=poziom).first()
        l.stawka = p.stawka if p else n.stawka
        l.save(update_fields=['stawka'])


class Migration(migrations.Migration):

    dependencies = [
        ('konta', '0046_unique_lekcja_dostepnosc'),
    ]

    operations = [
        migrations.RunPython(backfill_stawki, migrations.RunPython.noop),
    ]