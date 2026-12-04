from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('konta', '0044_stawkiprowizjimiesiaca'),
    ]

    operations = [
        migrations.AddField(
            model_name='lekcja',
            name='stawka',
            field=models.DecimalField(blank=True, decimal_places=2, max_digits=6, null=True, verbose_name='stawka za tę lekcję (zł)'),
        ),
    ]