from decimal import Decimal
from io import BytesIO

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
from .models import Agencia, JornadaCaja, MovimientoCaja, Pago, Usuario
from .permisos import rol_requerido
from .servicios import hoy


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


def efectivo(jornada):
    pagos = Pago.objects.filter(agencia=jornada.agencia, fecha=jornada.fecha, medio=Pago.EFECTIVO, anulado=False)
    ingresos = sum((p.monto for p in pagos),Decimal('0'))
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
    pagos = list(Pago.objects.filter(agencia=jornada.agencia,fecha=jornada.fecha).select_related(
        'usuario','prestamo__cliente').order_by('fecha_hora_registro'))
    resumen,cajeros = resumen_pagos(pagos)
    return pdf_cierre_caja(jornada.fecha,jornada.agencia,resumen,cajeros,pagos,gerente,
                           jornada=jornada, firma_gerente=imagen_firma(gerente))


@login_required
def jornada(request, agencia_id):
    u = request.user
    ag = get_object_or_404(Agencia,pk=agencia_id)
    if not u.es_admin and u.agencia_id != ag.pk:
        raise Http404
    fecha = hoy()
    if request.method == 'POST':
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
                if accion == 'abrir' and not j and monto > 0 and motivo:
                    j = JornadaCaja.objects.create(agencia=ag,fecha=fecha,inicial=monto,origen=motivo,responsable=u)
                elif not j:
                    raise ValidationError('La apertura requiere un fondo positivo y su origen.')
                elif accion in ('entrada','salida') and j.contado is None and monto > 0 and motivo:
                    if accion == 'salida' and monto > efectivo(j):
                        raise ValidationError('El retiro supera el efectivo disponible.')
                    MovimientoCaja.objects.create(jornada=j,usuario=u,motivo=motivo,monto=monto if accion=='entrada' else -monto)
                elif accion == 'rendir' and j.contado is None and u.pk==j.responsable_id:
                    j.firma_caja = imagen_firma(u)
                    j.esperado = efectivo(j)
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
        return redirect('jornada',ag.pk)
    j = JornadaCaja.objects.filter(agencia=ag,fecha=fecha).first()
    from .views import resumen_pagos
    pagos = Pago.objects.filter(agencia=ag, fecha=fecha).select_related('usuario')
    resumen, _ = resumen_pagos(pagos)
    return render(request, 'prestamos/jornada.html', {
        'ag': ag, 'j': j, 'fecha': fecha, 'resumen': resumen,
        'esperado': (j.esperado if j.rendido else efectivo(j)) if j else None,
    })


@login_required
def acta_pdf(request,pk):
    j=get_object_or_404(JornadaCaja,pk=pk,aprobado__isnull=False)
    if not request.user.es_admin and request.user.agencia_id!=j.agencia_id:
        raise Http404
    return HttpResponse(bytes(j.acta),content_type='application/pdf')
