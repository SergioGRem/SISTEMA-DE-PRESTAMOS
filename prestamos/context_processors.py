import sys
from django.conf import settings

from django.core.cache import cache

from .models import Configuracion, Prestamo, JornadaCaja, Usuario
from .servicios import hoy


def invalidar_cache_pendientes(agencia_id=None):
    if 'test' in sys.argv:
        return
    claves = ['pend_firma_v1:all']
    if agencia_id:
        claves.append(f'pend_firma_v1:{agencia_id}')
    cache.delete_many(claves)


def sistema(request):
    if not getattr(request, 'user', None) or not request.user.is_authenticated:
        return {}
    config = Configuracion.obtener()
    u = request.user
    pendientes = 0
    if u.es_gerente or u.es_admin:
        usar_cache = 'test' not in sys.argv
        key = f'pend_firma_v1:{"all" if u.es_admin else u.agencia_id}'
        cached = cache.get(key) if usar_cache else None
        if cached is not None:
            pendientes = cached
        else:
            qs = Prestamo.objects.filter(estado=Prestamo.PENDIENTE)
            if not u.es_admin:
                qs = qs.filter(agencia_id=u.agencia_id)
            pendientes = qs.count()
            if usar_cache:
                cache.set(key, pendientes, 60)
    return {
        'config': config,
        'demo_academica': getattr(settings, 'YAPE_DEMO', False),
        'fecha_sistema': hoy(config),
        'caja_propia': u.rol == Usuario.CAJERO and JornadaCaja.objects.filter(
            responsable=u, agencia_id=u.agencia_id, fecha=hoy(config), rendido__isnull=True).exists(),
        'pendientes_firma': pendientes,
    }
