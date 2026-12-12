import os

from .models import Bitacora


def obtener_ip(request):
    """Obtiene la IP real del cliente. Solo confía en X-Forwarded-For cuando TRUST_X_FORWARDED_FOR=1
    (detrás de un proxy/balanceador confiable en producción) para evitar falsificación de IP."""
    if not request:
        return ''
    if os.environ.get('TRUST_X_FORWARDED_FOR', '0') == '1':
        xff = request.META.get('HTTP_X_FORWARDED_FOR')
        if xff:
            return xff.split(',')[0].strip()[:45]
    return (request.META.get('REMOTE_ADDR') or '')[:45]


def registrar_evento(accion, usuario=None, agencia=None, entidad='', referencia='', detalle='', request=None):
    if request and usuario is None and getattr(request, 'user', None) and request.user.is_authenticated:
        usuario = request.user
    if agencia is None and usuario is not None:
        agencia = getattr(usuario, 'agencia', None)
    return Bitacora.objects.create(
        usuario=usuario,
        agencia=agencia,
        accion=accion,
        entidad=entidad,
        referencia=str(referencia)[:60],
        detalle=detalle,
        ip=obtener_ip(request),
    )
