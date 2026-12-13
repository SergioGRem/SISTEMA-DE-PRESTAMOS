from django.db import migrations, models


def restaurar_nombre_comercial(apps, schema_editor):
    Configuracion = apps.get_model('prestamos', 'Configuracion')
    Configuracion.objects.using(schema_editor.connection.alias).filter(pk=1).update(
        razon_social=models.Case(
            models.When(razon_social='', then=models.F('nombre_empresa')),
            default=models.F('razon_social'),
            output_field=models.CharField(max_length=250),
        ),
        nombre_empresa='Préstamos Castillo',
    )


class Migration(migrations.Migration):
    dependencies = [('prestamos', '0016_aviso_operacion')]

    operations = [migrations.RunPython(restaurar_nombre_comercial, migrations.RunPython.noop)]
