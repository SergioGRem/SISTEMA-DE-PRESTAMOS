from django.conf import settings
from django.core.mail import send_mail
from django.db import transaction
from .models import Notificacion, Configuracion

def enviar_pendientes(agencia=None):
    """Vuelve a intentar fallos previos incluso al cambiar de día."""
    if settings.EMAIL_BACKEND in ('django.core.mail.backends.console.EmailBackend','django.core.mail.backends.dummy.EmailBackend'):
        return
    nombre = Configuracion.obtener().nombre_empresa
    ids = Notificacion.objects.filter(enviado_email=False).exclude(
        cuota__prestamo__cliente__email='').values_list('pk', flat=True).order_by('pk')
    if agencia is not None:
        ids = ids.filter(cuota__prestamo__agencia=agencia)
    for pk in list(ids):
        with transaction.atomic():
            aviso = Notificacion.objects.select_for_update().select_related('cuota__prestamo__cliente').get(pk=pk)
            if aviso.enviado_email or aviso.cuota.pagada:
                continue
            from .servicios import hoy, estado_cuenta, mensaje_cuota
            prestamo = aviso.cuota.prestamo
            if prestamo.estado != prestamo.ACTIVO or aviso.fecha > hoy():
                continue
            if aviso.fecha != hoy() and aviso.tipo != Notificacion.VENCIDO:
                # Un recordatorio antiguo con «hoy» o una fecha futura ya no es vigente.
                continue
            if Notificacion.objects.filter(cuota=aviso.cuota, fecha__gt=aviso.fecha, fecha__lte=hoy()).exists():
                continue
            info = next(i for i in estado_cuenta(prestamo).cuotas if i.cuota.pk == aviso.cuota_id)
            if info.total_pendiente <= 0 or (aviso.tipo == Notificacion.VENCIDO and info.estado != 'VENCIDA'):
                continue
            aviso.mensaje = mensaje_cuota(aviso.cuota, info.total_pendiente, aviso.tipo, Configuracion.obtener())
            try:
                entregado = send_mail(f'{nombre} - Recordatorio de pago',aviso.mensaje,
                                      None,[aviso.cuota.prestamo.cliente.email],fail_silently=False)
                aviso.enviado_email = entregado == 1
                aviso.ultimo_error_email = '' if entregado else 'El transporte no aceptó el envío.'
            except (OSError, ValueError) as exc:
                aviso.ultimo_error_email = type(exc).__name__
            aviso.save(update_fields=['mensaje','enviado_email','ultimo_error_email'])
