from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('prestamos', '0017_restaurar_nombre_comercial')]

    operations = [
        migrations.AlterField(
            model_name='prestamo',
            name='estado',
            field=models.CharField(
                choices=[
                    ('PENDIENTE', 'Pendiente de firma del cliente'),
                    ('ACTIVO', 'Vigente'),
                    ('PAGADO', 'Pagado'),
                    ('JUDICIAL', 'Judicial'),
                    ('RECHAZADO', 'Rechazado'),
                ],
                default='PENDIENTE',
                max_length=10,
            ),
        ),
        migrations.AlterField(
            model_name='prestamo',
            name='fecha_prestamo',
            field=models.DateField(
                blank=True,
                help_text='Fecha de entrega efectiva del dinero.',
                null=True,
            ),
        ),
        migrations.AlterField(
            model_name='prestamo',
            name='gerente_firmante',
            field=models.ForeignKey(
                blank=True,
                help_text='Representante cuya firma autorizada aparece en el contrato.',
                null=True,
                on_delete=models.PROTECT,
                related_name='prestamos_firmados',
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AlterField(
            model_name='prestamo',
            name='fecha_firma',
            field=models.DateTimeField(
                blank=True,
                help_text='Fecha en que el cajero registra el ejemplar suscrito por el cliente.',
                null=True,
            ),
        ),
        migrations.AlterField(
            model_name='prestamo',
            name='firma_snapshot',
            field=models.ImageField(
                blank=True,
                help_text='Copia congelada de la firma autorizada de la empresa incorporada al contrato.',
                null=True,
                upload_to='firmas_contratos/',
            ),
        ),
    ]
