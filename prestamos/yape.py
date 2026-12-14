"""Avisos informativos del Android vinculado. Solo el cajero puede imputar un cobro."""
import json
import re
import secrets
from datetime import timedelta, datetime, timezone as tz

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from .models import Agencia, AvisoYape

def puente_habilitado():
    """El receptor público solo se activa con token fuerte; demo conserva su flujo local."""
    if getattr(settings, 'YAPE_DEMO', False):
        return True
    token = getattr(settings, 'YAPE_BRIDGE_TOKEN', '')
    return (getattr(settings, 'YAPE_ANDROID_BRIDGE_ENABLED', False)
            and getattr(settings, 'YAPE_COBRO_UN_SOL', False)
            and isinstance(token, str) and len(token) >= 32
            and bool(getattr(settings, 'YAPE_AGENCIA', '')))


def cobro_yape_un_sol():
    """Modo académico: registrar S/ 1 recibido y aplicar el importe acordado al préstamo."""
    return (getattr(settings, 'YAPE_DEMO', False)
            or getattr(settings, 'YAPE_COBRO_UN_SOL', False))


@csrf_exempt
@require_POST
def recibir(request):
    if not puente_habilitado():
        return JsonResponse({}, status=404)
    clave = getattr(settings, 'YAPE_BRIDGE_TOKEN', '')
    if not clave or not secrets.compare_digest(request.headers.get('Authorization', '').encode(), ('Bearer ' + clave).encode()):
        return JsonResponse({}, status=403)
    longitud = request.META.get('CONTENT_LENGTH') or ''
    if request.content_type != 'application/json' or not longitud.isdigit() or int(longitud) > 2048:
        return JsonResponse({}, status=400)
    try:
        datos = json.loads(request.body)
        evento = datos['evento']
        nombre = datos['pagador']
        operacion = datos.get('numero_operacion', '')
        if not isinstance(operacion, str) or not re.fullmatch('[0-9]{6,12}', operacion) or len(set(operacion)) == 1:
            operacion = ''
        fecha = datetime.fromtimestamp(int(datos['instante']) / 1000, tz=tz.utc)
        if (not re.fullmatch('[0-9a-f]{64}', evento) or datos['centimos'] != 100
                or not isinstance(nombre, str) or not 1 <= len(nombre.strip()) <= 80
                or not timezone.now() - timedelta(hours=24) <= fecha <= timezone.now() + timedelta(minutes=2)):
            raise ValueError
    except (KeyError, ValueError, TypeError, OverflowError, OSError):
        return JsonResponse({'error': 'Aviso inválido o vencido.'}, status=400)
    agencia = Agencia.objects.filter(codigo=settings.YAPE_AGENCIA).first()
    if not agencia:
        return JsonResponse({'error': 'Sede pendiente de configuración.'}, status=409)
    _, nuevo = AvisoYape.objects.get_or_create(evento=evento, defaults={
        'agencia': agencia, 'pagador': nombre.strip(), 'instante': fecha, 'numero_operacion': operacion})
    return JsonResponse({'recibido': True}, status=201 if nuevo else 200)

@login_required
@require_GET
def pendientes(request):
    if not puente_habilitado():
        return JsonResponse({}, status=404)
    avisos = AvisoYape.objects.filter(pago__isnull=True, instante__gte=timezone.now()-timedelta(hours=24),
                                      agencia__codigo=settings.YAPE_AGENCIA)
    if not request.user.es_admin:
        avisos = avisos.filter(agencia_id=request.user.agencia_id)
    datos = list(avisos.order_by('-instante', '-pk').values('id','pagador','instante','numero_operacion')[:80])
    respuesta = JsonResponse({'avisos': datos})
    respuesta['Cache-Control'] = 'no-store'
    return respuesta
