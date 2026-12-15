"""Tareas de cartera que deben ejecutarse aunque no haya un despliegue nuevo."""

import logging
import sys

from django.core.cache import cache

logger = logging.getLogger('prestamos')


class ClasificacionJudicialAutomaticaMiddleware:
    """Al primer acceso autenticado del día, actualiza préstamos con mora de 365 días.

    El comando de tarea_diaria sigue disponible para el cron de producción. Este
    respaldo evita que la regla dependa únicamente de volver a desplegar Render.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if ('test' not in sys.argv and request.method in ('GET', 'HEAD')
                and getattr(getattr(request, 'user', None), 'is_authenticated', False)):
            from .servicios import hoy, actualizar_judiciales_automaticos
            from .models import Configuracion
            fecha = hoy()
            llave = 'clasificacion_judicial_automatica:ultima_fecha'
            clave_fecha = f'{Configuracion.obtener().modo_pruebas}:{fecha.isoformat()}'
            if cache.get(llave) != clave_fecha:
                cache.set(llave, clave_fecha, timeout=60 * 60 * 24 * 400)
                try:
                    actualizar_judiciales_automaticos(fecha=fecha)
                except Exception:
                    cache.delete(llave)
                    logger.exception('Falló la clasificación judicial automática del %s.', fecha)
        return self.get_response(request)
