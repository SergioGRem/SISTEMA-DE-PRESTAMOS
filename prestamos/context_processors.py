from django.conf import settings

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
        firmas=Count('pk', filter=Q(fecha_firma__isnull=True)),
        desembolsos=Count('pk', filter=Q(fecha_firma__isnull=False)),
    )
    return {
        'config': config,
        'demo_academica': getattr(settings, 'YAPE_DEMO', False),
        'fecha_sistema': hoy(config),
        'caja_propia': u.rol == Usuario.CAJERO and JornadaCaja.objects.filter(
            responsable=u, agencia_id=u.agencia_id, fecha=hoy(config), rendido__isnull=True).exists(),
        'pendientes_firma': pendientes['firmas'] if u.es_gerente or u.es_admin else 0,
        'pendientes_desembolso': pendientes['desembolsos'],
    }
