"""Fondos en efectivo de tesorería, bóvedas de sede y entregas a caja."""
from decimal import Decimal

from django import forms
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q, Sum
from django.shortcuts import redirect, render
from django.utils import timezone

from .auditoria import registrar_evento
from .models import (Agencia, Configuracion, JornadaCaja, MovimientoCaja, Remesa,
                     SaldoInicialTesoreria, Usuario)
from .permisos import rol_requerido


def total(qs, campo='monto'):
    return qs.aggregate(valor=Sum(campo, default=Decimal('0.00')))['valor']


def saldo(sede=None):
    """Los envíos en tránsito ya salieron del origen. Solo se acredita al confirmar."""
    entradas = Remesa.objects.filter(tipo='ENVIO', destino=sede, estado='RECIBIDA')
    salidas = Remesa.objects.filter(tipo__in=['ENVIO', 'CAJA'], origen=sede).exclude(estado='DEVUELTA')
    neto = total(entradas) - total(salidas)
    if sede is None:
        inicial = SaldoInicialTesoreria.objects.filter(codigo='CEN').values_list('saldo', flat=True).first() or Decimal('0.00')
        return inicial + neto + total(Remesa.objects.filter(tipo='CAPITAL', estado='RECIBIDA'))
    inicial = SaldoInicialTesoreria.objects.filter(agencia=sede).values_list('saldo', flat=True).first() or Decimal('0.00')
    # Solo las jornadas con entrega trazable participan en la tesorería nueva.
    cajas = JornadaCaja.objects.filter(agencia=sede, remesa__estado='RECIBIDA')
    ajustes = MovimientoCaja.objects.filter(jornada__in=cajas, prestamo__isnull=True)
    return inicial + neto + total(cajas.filter(aprobado__isnull=False), 'contado') - total(ajustes)


def bloquear(sede):
    if sede is None:
        Configuracion.obtener()
        Configuracion.objects.select_for_update().get(pk=1)
    else:
        Agencia.objects.select_for_update().get(pk=sede.pk)


def es_destinatario(r, u):
    if u.pk == r.emisor_id or r.estado != 'PENDIENTE':
        return False
    if r.tipo == 'CAJA':
        return u.pk == r.cajero_id and u.agencia_id == r.origen_id and u.rol == Usuario.CAJERO
    if r.destino_id is None:
        return u.es_admin
    return u.es_gerente and u.agencia_id == r.destino_id


class OrdenForm(forms.Form):
    tipo = forms.ChoiceField(choices=Remesa.TIPOS)
    destino = forms.ModelChoiceField(queryset=Agencia.objects.all(), required=False)
    cajero = forms.ModelChoiceField(queryset=Usuario.objects.filter(is_active=True, rol=Usuario.CAJERO),
                                    required=False)
    monto = forms.DecimalField(max_digits=12, decimal_places=2, min_value=Decimal('0.01'))
    referencia = forms.RegexField(r'^[a-zA-Z0-9][a-zA-Z0-9._/-]{2,59}$', max_length=60)
    motivo = forms.CharField(max_length=180)


@transaction.atomic
def emitir(u, datos):
    if not u.es_admin and not (u.es_gerente and u.agencia_id):
        raise ValidationError('Se requiere un gerente con sede o el administrador.')
    form = OrdenForm(datos)
    if not form.is_valid():
        raise ValidationError('Revise el tipo, importe, motivo y referencia de 3 a 60 caracteres sin espacios.')
    d = form.cleaned_data
    tipo, destino, cajero = d['tipo'], d['destino'], d['cajero']
    origen = None if u.es_admin else u.agencia
    bloquear(origen)
    fecha = timezone.localdate()
    if tipo == 'CAPITAL':
        if not u.es_admin or destino or cajero:
            raise ValidationError('Solo la central registra capital externo.')
    elif tipo == 'ENVIO':
        if origen == destino or cajero:
            raise ValidationError('Seleccione un destino diferente al origen.')
    else:
        if not origen or destino or not cajero or cajero.agencia_id != origen.pk or cajero.pk == u.pk:
            raise ValidationError('El gerente debe seleccionar un cajero activo de su sede.')
        if Remesa.objects.filter(origen=origen, tipo='CAJA', estado='PENDIENTE').exists():
            raise ValidationError('Hay una entrega de fondos pendiente de recepción por el cajero.')
        jornada_hoy = JornadaCaja.objects.filter(agencia=origen, fecha=fecha).first()
        if jornada_hoy:
            if jornada_hoy.contado is None:
                raise ValidationError(
                    'La caja de hoy ya está abierta. Para agregar efectivo, registre una entrada en Caja diaria.'
                )
            raise ValidationError(
                'La caja de hoy ya fue rendida. No se puede abrir una segunda jornada en la misma sede y fecha.'
            )
        jornada_pendiente = JornadaCaja.objects.filter(
            agencia=origen, aprobado__isnull=True
        ).order_by('-fecha').first()
        if jornada_pendiente:
            raise ValidationError(
                f'La caja del {jornada_pendiente.fecha:%d/%m/%Y} sigue sin cerrar o aprobar. '
                'Complete su rendición antes de abrir otra.'
            )
    if tipo != 'CAPITAL' and d['monto'] > saldo(origen):
        raise ValidationError('El importe supera el efectivo disponible en origen.')
    d['referencia'] = d['referencia'].upper()
    if Remesa.objects.filter(referencia=d['referencia']).exists():
        raise ValidationError('Esa referencia ya fue registrada.')
    r = Remesa.objects.create(**d, fecha=fecha, emisor=u, origen=origen,
                               estado='RECIBIDA' if tipo == 'CAPITAL' else 'PENDIENTE')
    evento(r, u, 'EMITIR')
    return r


def evento(r, u, accion):
    registrar_evento('FONDOS_' + accion, usuario=u, agencia=u.agencia or r.destino,
                     entidad='Remesa', referencia=r.referencia,
                     detalle=f'{r.tipo} · {r.estado} · S/ {r.monto} · {r.motivo}')


@transaction.atomic
def confirmar(pk, u, devolver=False):
    r = Remesa.objects.select_for_update().get(pk=pk)
    if not es_destinatario(r, u):
        raise ValidationError('La orden no está pendiente de su recepción.')
    bloquear(r.origen if devolver or r.tipo == 'CAJA' else r.destino)
    if r.tipo == 'CAJA' and not devolver:
        fecha = timezone.localdate()
        if r.fecha != fecha:
            raise ValidationError('La entrega es de otra fecha. Devuélvala y solicite una nueva.')
        if JornadaCaja.objects.filter(agencia=r.origen).filter(Q(fecha=fecha) | Q(aprobado__isnull=True)).exists():
            raise ValidationError('Existe otra jornada para esta sede.')
        r.jornada = JornadaCaja.objects.create(agencia=r.origen, fecha=fecha, inicial=r.monto,
                                               origen=f'Entrega {r.referencia} de {r.emisor}'[:180],
                                               responsable=u)
    r.estado = 'DEVUELTA' if devolver else 'RECIBIDA'
    r.receptor, r.confirmado = u, timezone.now()
    r.save()
    evento(r, u, r.estado)
    return r


@rol_requerido(Usuario.GERENTE, Usuario.CAJERO)
def fondos(request):
    from django.db import IntegrityError
    from django.http import Http404
    u = request.user
    if not u.es_admin and not u.agencia_id:
        raise Http404
    if request.method == 'POST':
        if Configuracion.obtener().modo_pruebas:
            messages.error(request, 'Tesorería y fondos reales están en solo lectura durante las pruebas.')
            return redirect('fondos')
        accion = request.POST.get('accion')
        try:
            if accion == 'emitir':
                r = emitir(u, request.POST)
            elif accion in ('recibir', 'devolver') and request.POST.get('id', '').isascii() and request.POST['id'].isdigit():
                r = confirmar(int(request.POST['id']), u, accion == 'devolver')
            else:
                raise ValidationError('Orden no válida.')
        except (ValidationError, Remesa.DoesNotExist, IntegrityError, OverflowError, ValueError) as exc:
            messages.error(request, exc.messages[0] if isinstance(exc, ValidationError)
                           else 'Revise la referencia y el estado de la orden.')
        else:
            messages.success(request, f'Operación registrada · {r.get_estado_display()}')
            if r.jornada_id:
                return redirect('jornada', r.origen_id)
        return redirect('fondos')
    sedes = Agencia.objects.all()
    qs = Remesa.objects.select_related('emisor', 'receptor', 'origen', 'destino', 'cajero')
    if not u.es_admin:
        qs = qs.filter(Q(origen=u.agencia) | Q(destino=u.agencia)) if u.es_gerente else qs.filter(cajero=u)
    pendientes = list(qs.filter(estado='PENDIENTE'))
    for r in pendientes:
        r.puede_recibir = es_destinatario(r, u)
    cuentas = []
    if u.es_admin:
        cuentas = [('Central', saldo())] + [(a.nombre, saldo(a)) for a in sedes]
    elif u.es_gerente:
        cuentas = [(u.agencia.nombre, saldo(u.agencia))]
    from django.core.paginator import Paginator
    return render(request, 'prestamos/fondos.html', {
        'cuentas': cuentas, 'sedes': sedes.exclude(pk=u.agencia_id) if not u.es_admin else sedes,
        'pendientes': pendientes, 'transito': sum((r.monto for r in pendientes), Decimal(0)),
        'historial': Paginator(qs.exclude(estado='PENDIENTE'), 25).get_page(request.GET.get('page')),
        'cajeros': Usuario.objects.filter(agencia=u.agencia, rol=Usuario.CAJERO, is_active=True),
    })
