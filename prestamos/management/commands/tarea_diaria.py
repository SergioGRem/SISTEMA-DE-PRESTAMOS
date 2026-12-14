import json
from pathlib import Path

from django.core import serializers
from django.core.management.base import BaseCommand

from prestamos import servicios as sv
from prestamos.auditoria import registrar_evento
from prestamos.models import Agencia, Cliente, Cuota, DetallePago, Notificacion, Pago, Prestamo


class Command(BaseCommand):
    help = 'Tarea diaria: clasificación judicial automática al cumplir 367 días de mora, avisos y respaldo opcional.'

    def add_arguments(self, parser):
        parser.add_argument('--backup-dir', type=str, default='',
                            help='Carpeta opcional donde guardar un respaldo JSON fechado de la cartera.')
        parser.add_argument('--sin-correo', action='store_true',
                            help='Genera los avisos en el sistema sin enviar correos SMTP.')

    def handle(self, *args, **options):
        fecha = sv.hoy()
        judiciales = sv.actualizar_judiciales_automaticos(fecha=fecha)
        creadas = sv.generar_notificaciones(fecha=fecha, enviar_correo=not options['sin_correo'])
        detalle = (f'Fecha={fecha:%Y-%m-%d}, judiciales_automaticos={judiciales}, '
                   f'avisos_nuevos={creadas}')

        backup_dir = (options['backup_dir'] or '').strip()
        if backup_dir:
            carpeta = Path(backup_dir)
            carpeta.mkdir(parents=True, exist_ok=True)
            destino = carpeta / f'respaldo_prestamos_{fecha:%Y%m%d}.json'
            objetos = []
            for modelo in (Agencia, Cliente, Prestamo, Cuota, Pago, DetallePago, Notificacion):
                objetos.extend(modelo.objects.all())
            datos_raw = json.loads(serializers.serialize('json', objetos))
            destino.write_text(json.dumps(datos_raw, ensure_ascii=False, indent=2), encoding='utf-8')
            detalle += f', backup={destino.name}'
            self.stdout.write(self.style.SUCCESS(f'Respaldo guardado en {destino}'))

        registrar_evento('TAREA_DIARIA', entidad='Sistema', referencia=str(fecha), detalle=detalle)
        self.stdout.write(self.style.SUCCESS(f'Tarea diaria completada ({detalle}).'))

