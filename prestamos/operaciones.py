from decimal import Decimal
from io import BytesIO
import logging

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST
from reportlab.lib.utils import ImageReader

from .auditoria import registrar_evento
from .forms import FirmaForm
from .models import Agencia, Configuracion, JornadaCaja, MovimientoCaja, Pago, Usuario
from .permisos import rol_requerido

DENOMINACIONES = ('200', '100', '50', '20', '10', '5', '2', '1', '0.50', '0.20', '0.10')
logger = logging.getLogger(__name__)


def conteo(datos):
    cantidades = {}
    for valor in DENOMINACIONES:
        n = datos.get('unidades_' + valor) or '0'
        if not n.isascii() or not n.isdigit() or len(n) > 7:
            raise ValidationError('Revise las cantidades de billetes y monedas.')
        if int(n):
            cantidades[valor] = int(n)
    return cantidades, sum((Decimal(v) * n for v, n in cantidades.items()), Decimal('0.00'))


@rol_requerido(Usuario.GERENTE)
def equipo(request, pk=None):
    u = request.user
    lista = Usuario.objects.filter(rol=Usuario.GERENTE) if u.es_admin else Usuario.objects.filter(rol=Usuario.CAJERO, agencia_id=u.agencia_id)
    if not u.es_admin and not u.agencia_id:
        raise Http404
    persona = get_object_or_404(lista, pk=pk) if pk else None
    form = FirmaForm(request.POST or None, request.FILES or None)
    if persona and request.method == 'POST' and form.is_valid():
        persona.firma = form.cleaned_data['archivo_final']
        persona.save(update_fields=['firma'])
        registrar_evento('FIRMA_PERSONAL', entidad='Usuario', referencia=str(persona.pk), detalle='Imagen registrada con autorización del titular.', request=request)
        messages.success(request, 'Se guardó la firma del trabajador.')
        return redirect('equipo')
    return render(request,'prestamos/equipo.html',{'equipo':lista.select_related('agencia'), 'persona':persona, 'form':form})


class ImporteForm(forms.Form):
    monto = forms.DecimalField(min_value=Decimal('0'), max_digits=12, decimal_places=2)
    motivo = forms.CharField(max_length=180, required=False)


def cobros(jornada):
    if hasattr(jornada, 'remesa'):
        return jornada.cobros.filter(modo_pruebas=False)
    return Pago.objects.filter(agencia=jornada.agencia, fecha=jornada.fecha, modo_pruebas=False)


def efectivo(jornada):
    pagos = cobros(jornada).filter(medio=Pago.EFECTIVO, anulado=False)
    ingresos = sum((p.efectivo_neto for p in pagos),Decimal('0'))
    ajustes = sum((m.monto for m in jornada.movimientos.all()),Decimal('0'))
    return jornada.inicial + ingresos + ajustes


def imagen_firma(usuario):
    if not usuario.firma:
        raise ValidationError('Primero registre su firma con el responsable de personal.')
    try:
        with usuario.firma.open('rb') as f:
            datos = f.read()
        ImageReader(BytesIO(datos)).getSize()
        return datos
    except Exception as exc:
        raise ValidationError('La firma registrada no se pudo leer.') from exc


def acta(jornada, gerente):
    from .pdf import pdf_cierre_caja
    from .views import resumen_pagos
    from .servicios import _firmante_empresa_autorizado
    firmante_empresa = _firmante_empresa_autorizado()
    pagos = list(cobros(jornada).select_related(
        'usuario','prestamo__cliente').filter(
            fecha_hora_registro__lte=jornada.aprobado
        ).order_by('fecha_hora_registro'))
    resumen,cajeros = resumen_pagos(pagos)
    return pdf_cierre_caja(
        jornada.fecha, jornada.agencia, resumen, cajeros, pagos, gerente,
        jornada=jornada, firma_empresa=imagen_firma(firmante_empresa),
        firmante_empresa=firmante_empresa,
    )


@transaction.atomic
def acta_firmada(jornada):
    """Reemite una sola vez los cierres antiguos con la firma oficial de la empresa."""
    from pypdf import PdfReader

    # Bloquea solo la fila de caja: gerente es nullable y PostgreSQL no permite
    # bloquear la tabla del lado opcional de un LEFT JOIN select_related.
    jornada = JornadaCaja.objects.select_for_update().get(pk=jornada.pk)
    data = bytes(jornada.acta or b'')
    try:
        texto = '\n'.join(p.extract_text() or '' for p in PdfReader(BytesIO(data)).pages)
    except Exception:
        texto = ''
    if 'GERENCIA DE SEDE' not in texto:
        return data

    try:
        data = acta(jornada, jornada.gerente)
    except Exception:
        logger.exception('Error reemitiendo acta de caja id=%s', jornada.pk)
        raise
    jornada.acta = data
    jornada.save(update_fields=['acta'])
    registrar_evento(
        'CAJA_ACTA_REEMITIDA',
        usuario=jornada.gerente, agencia=jornada.agencia,
        entidad='Caja', referencia=str(jornada.pk),
        detalle='Acta reemitida con la firma autorizada de la empresa.',
    )
    return data


@login_required
def jornada(request, agencia_id):
    u = request.user
    ag = get_object_or_404(Agencia,pk=agencia_id)
    if not u.es_admin and u.agencia_id != ag.pk:
        raise Http404
    # La caja física siempre trabaja con la fecha real, incluso con fecha simulada activa.
    fecha = timezone.localdate()
    if request.method == 'POST':
        if Configuracion.obtener().modo_pruebas:
            messages.error(request, 'La caja física está en modo de solo consulta durante las pruebas. Desactive el modo pruebas para operar efectivo real.')
            return redirect('jornada', ag.pk)
        try:
            with transaction.atomic():
                Agencia.objects.select_for_update().get(pk=ag.pk)
                j = JornadaCaja.objects.select_for_update().filter(agencia=ag,fecha=fecha).first()
                accion = request.POST.get('accion','')
                form = ImporteForm(request.POST)
                if accion != 'aprobar':
                    if not form.is_valid():
                        raise ValidationError('Ingrese un importe válido con hasta dos decimales.')
                    monto = form.cleaned_data['monto']
                    motivo = form.cleaned_data['motivo']
                if not j:
                    raise ValidationError('Reciba la entrega del gerente en Tesorería para abrir la caja.')
                elif accion in ('entrada','salida') and j.contado is None and monto > 0 and motivo:
                    from .tesoreria import saldo
                    if not (u.es_admin or u.es_gerente):
                        raise ValidationError('El movimiento requiere autorización de gerencia.')
                    if accion == 'entrada' and monto > saldo(ag):
                        raise ValidationError('La sede no tiene efectivo suficiente.')
                    if accion == 'salida' and monto > efectivo(j):
                        raise ValidationError('El retiro supera el efectivo disponible.')
                    MovimientoCaja.objects.create(jornada=j,usuario=u,motivo=motivo,monto=monto if accion=='entrada' else -monto)
                elif accion == 'rendir' and j.contado is None and u.pk==j.responsable_id:
                    j.firma_caja = imagen_firma(u)
                    j.esperado = efectivo(j)
                    j.desglose, suma = conteo(request.POST)
                    if suma != monto:
                        raise ValidationError('El conteo por denominaciones no coincide con el importe.')
                    j.observacion = motivo
                    if monto != j.esperado and len(motivo) < 10:
                        raise ValidationError('Justifique la diferencia con al menos 10 caracteres.')
                    j.contado = monto
                    j.rendido = timezone.now()
                    j.save()
                elif accion == 'aprobar' and j.contado is not None and not j.aprobado and (u.es_admin or u.es_gerente) and u.pk!=j.responsable_id:
                    j.aprobado = timezone.now()
                    j.gerente = u
                    j.acta = acta(j,u)
                    j.save()
                else:
                    raise ValidationError('Revise el estado de caja, el responsable, el importe y el motivo.')
                registrar_evento('CAJA_'+accion.upper(),entidad='Caja',referencia=str(j.pk),detalle=str(fecha),request=request)
            messages.success(request,'Operación de caja registrada.')
        except ValidationError as exc:
            messages.error(request,' '.join(exc.messages))
        except Exception:
            logger.exception(
                'Error procesando caja agencia=%s fecha=%s accion=%s usuario=%s',
                ag.pk, fecha, request.POST.get('accion', ''), u.pk,
            )
            messages.error(
                request,
                'No se pudo completar la operación de caja. No se guardaron cambios; '
                'el error quedó registrado para revisión. Intente nuevamente más tarde.',
            )
        return redirect('jornada',ag.pk)
    j = JornadaCaja.objects.filter(agencia=ag,fecha=fecha).first()
    from .views import resumen_pagos
    pagos = (cobros(j) if j else Pago.objects.none()).select_related('usuario')
    resumen, _ = resumen_pagos(pagos)
    return render(request, 'prestamos/jornada.html', {
        'ag': ag, 'j': j, 'fecha': fecha, 'resumen': resumen, 'denominaciones': DENOMINACIONES,
        'esperado': (j.esperado if j.rendido else efectivo(j)) if j else None,
    })


@login_required
def acta_pdf(request,pk):
    j=get_object_or_404(JornadaCaja,pk=pk,aprobado__isnull=False)
    if not request.user.es_admin and request.user.agencia_id!=j.agencia_id:
        raise Http404
    return HttpResponse(acta_firmada(j),content_type='application/pdf')
