from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('prestamos', '0018_flujo_firma_cliente')]

    operations = [
        migrations.AddField(
            model_name='pago',
            name='modo_pruebas',
            field=models.BooleanField(
                default=False,
                help_text='El cobro pertenece al flujo de pruebas y no forma parte del arqueo de efectivo real.',
            ),
        ),
    ]
