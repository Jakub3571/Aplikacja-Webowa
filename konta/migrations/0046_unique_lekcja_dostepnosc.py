from django.db import migrations, models


def usun_duplikaty_lekcji(apps, schema_editor):
    """Przed unique na (uczen, data): zostawiamy najstarszy rekord, duplikaty kasujemy."""
    Lekcja = apps.get_model('konta', 'Lekcja')
    widziane = set()
    for l in Lekcja.objects.order_by('uczen_id', 'data', 'id'):
        klucz = (l.uczen_id, l.data)
        if klucz in widziane:
            l.delete()
        else:
            widziane.add(klucz)


class Migration(migrations.Migration):

    dependencies = [
        ('konta', '0045_lekcja_stawka'),
    ]

    operations = [
        migrations.RunPython(usun_duplikaty_lekcji, migrations.RunPython.noop),
        migrations.AddConstraint(
            model_name='lekcja',
            constraint=models.UniqueConstraint(fields=('uczen', 'data'), name='unikalna_lekcja_uczen_data'),
        ),
    ]