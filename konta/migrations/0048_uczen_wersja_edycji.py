from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('konta', '0047_backfill_lekcja_stawka'),
    ]

    operations = [
        migrations.AddField(
            model_name='uczen',
            name='wersja_edycji',
            field=models.PositiveIntegerField(default=0, verbose_name='wersja edycji'),
        ),
    ]