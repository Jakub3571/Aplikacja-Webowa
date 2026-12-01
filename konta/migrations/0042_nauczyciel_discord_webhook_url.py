from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('konta', '0041_uczen_powod_archiwum'),
    ]

    operations = [
        migrations.AddField(
            model_name='nauczyciel',
            name='discord_webhook_url',
            field=models.CharField(
                blank=True,
                default='',
                max_length=500,
                verbose_name='webhook prywatnego kanału Discord (tylko szef/koordynator)',
                help_text=(
                    'Webhook kanału Discord tego korepetytora '
                    '(Discord: Edytuj kanał > Integracje > Webhooki > Kopiuj adres webhooka). '
                    'Na ten kanał lecą powiadomienia o pierwszych lekcjach. '
                    'Pole edytowalne tylko przez szefa/koordynatora (Użytkownicy / admin). '
                    'Puste = powiadomienia idą na kanał globalny (zmienna DISCORD_WEBHOOK_URL).'
                ),
            ),
        ),
    ]