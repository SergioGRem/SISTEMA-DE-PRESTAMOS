from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('prestamos', '0020_pago_redondeo_efectivo'),
    ]

    operations = [
        migrations.AddField(
            model_name='prestamo',
            name='mora_compuesta',
            field=models.BooleanField(
                default=False,
                help_text='Snapshot de la regla de mora. Los préstamos antiguos conservan su cálculo original.',
            ),
        ),
    ]
