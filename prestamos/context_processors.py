from django.conf import settings
from django.utils import timezone

from django.db.models import Count, Q

from .models import Configuracion, Prestamo, JornadaCaja, Usuario
from .servicios import hoy


def sistema(request):
    if not getattr(request, 'user', None) or not request.user.is_authenticated:
        return {}
    config = Configuracion.obtener()
    u = request.user
    qs = Prestamo.objects.filter(estado=Prestamo.PENDIENTE)
    if not u.es_admin:
        qs = qs.filter(agencia_id=u.agencia_id)
    pendientes = qs.aggregate(
        contratos=Count('pk', filter=Q(ejemplar_firmado__isnull=True, firma_snapshot__isnull=False)),
        desembolsos=Count('pk', filter=Q(fecha_firma__isnull=False, ejemplar_firmado__isnull=False)),
    )
    return {
        'config': config,
        'demo_academica': getattr(settings, 'YAPE_DEMO', False),
        'fecha_sistema': hoy(config),
        'fecha_caja_real': timezone.localdate(),
        'caja_propia': u.rol == Usuario.CAJERO and (
            config.modo_pruebas or JornadaCaja.objects.filter(
                responsable=u, agencia_id=u.agencia_id, fecha=timezone.localdate(), rendido__isnull=True
            ).exists()
        ),
        'pendientes_contrato': pendientes['contratos'] if u.rol == Usuario.CAJERO else 0,
        'pendientes_desembolso': pendientes['desembolsos'],
    }
