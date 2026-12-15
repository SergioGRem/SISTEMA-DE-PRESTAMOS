import io
from datetime import date, timedelta
from decimal import Decimal
from urllib.parse import quote

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import views as auth_views
from django.contrib.auth.decorators import login_required
from django.core import signing
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import connection
from django.db.models import Count, Q, Sum
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from . import servicios as sv
from . import finanzas
from .mutuo import adjunto_observado
from .auditoria import obtener_ip, registrar_evento
from .forms import (BuscarForm, ClienteForm, ConfiguracionEmpresaForm, FirmaForm, ModoPruebasForm,
                    documento_canonico, MotivoForm, PagoForm, PrestamoForm, UsuarioSedeForm)
from .integraciones import consultar_reniec_dni, consultar_sunat_ruc
from .models import Agencia, Bitacora, Cliente, Configuracion, Notificacion, Pago, Prestamo, Usuario
from .pdf import pdf_cierre_caja, pdf_comprobante, pdf_contrato, pdf_cronograma
from .permisos import rol_requerido, solo_admin

COMPROBANTE_SIGN_SALT = 'prestamos.comprobante.qr'


def exigir_sede(usuario, *sedes):
    if not usuario.es_admin and (not usuario.agencia_id or usuario.agencia_id not in sedes):
        raise Http404


def token_comprobante(pago):
    return signing.dumps({'pk': pago.pk, 'num': pago.numero_comprobante}, salt=COMPROBANTE_SIGN_SALT)

def enlace_recibo(request, pago):
    ruta = reverse('verificar_comprobante', args=[token_comprobante(pago)])
    base = getattr(settings, 'PUBLIC_BASE_URL', '').rstrip('/')
    return base + ruta if base else request.build_absolute_uri(ruta)


@login_required
def qr_recibo(request, pk):
    import qrcode
    pago = get_object_or_404(Pago, pk=pk)
    exigir_sede(request.user, pago.agencia_id, pago.prestamo.agencia_id)
    data = io.BytesIO()
    qrcode.make(enlace_recibo(request, pago), border=4).save(data, format='PNG')
    return HttpResponse(data.getvalue(), content_type='image/png')


ORDEN_COLOR = {'rojo': 0, 'amarillo': 1, 'verde': 2, '': 3, 'negro': 4}


def _qs_base():
    return (Prestamo.objects.select_related('cliente', 'agencia')
            .prefetch_related('pagos', 'cuotas__detalles'))


def _excluir_futuros_en_pruebas(qs, fecha):
    if not Configuracion.obtener().modo_pruebas:
        return qs
    return qs.exclude(
        Q(fecha_prestamo__gt=fecha)
        | (Q(fecha_prestamo__isnull=True) & Q(fecha_solicitada__gt=fecha))
    ).exclude(cliente__fecha_sistema__gt=fecha)


def _clientes_visibles_en_fecha(qs, fecha):
    if Configuracion.obtener().modo_pruebas:
        return qs.filter(Q(fecha_sistema__isnull=True) | Q(fecha_sistema__lte=fecha))
    return qs


def _error(request, e):
    for m in (e.messages if hasattr(e, 'messages') else [str(e)]):
        messages.error(request, m)


def _mensaje_error(e):
    return ' '.join(e.messages) if hasattr(e, 'messages') else str(e)


# ---------------------------------------------------------------- lista principal

def filtrar_prestamos(request):
    """Aplica las reglas de visibilidad de la lista principal.

    Por defecto: préstamos de la agencia del usuario, vigentes en el mes actual + morosos.
    Pagados, judiciales y otras agencias solo aparecen si se buscan/filtran.
    Devuelve (lista de EstadoCuenta, form).
    """
    u = request.user
    fecha = sv.hoy()
    form = BuscarForm(request.GET or None, usuario=u)
    form.is_valid()
    datos = getattr(form, 'cleaned_data', {}) or {}
    q = (datos.get('q') or '').strip()
    estado = datos.get('estado') or ''
    agencia = datos.get('agencia')

    qs = _excluir_futuros_en_pruebas(_qs_base(), fecha)
    if not u.es_admin:
        qs = qs.filter(Q(agencia_id=u.agencia_id) | Q(estado__in=[Prestamo.ACTIVO, Prestamo.PAGADO, Prestamo.JUDICIAL]))
    if agencia:
        qs = qs.filter(agencia=agencia)
    elif not q and not u.es_admin:
        qs = qs.filter(agencia_id=u.agencia_id)

    if q:
        qs = qs.filter(Q(cliente__dni__icontains=q) | Q(cliente__ruc_personal__icontains=q) | Q(cliente__razon_social__icontains=q) | Q(codigo__icontains=q)
                       | Q(cliente__nombres__icontains=q) | Q(cliente__apellido_paterno__icontains=q)
                       | Q(cliente__apellido_materno__icontains=q))
        if not estado:
            estado = 'TODOS'

    inicio_mes = fecha.replace(day=1)
    fin_mes = sv.fin_de_mes(fecha)
    vencida = Q(cuotas__fecha_vencimiento__lt=fecha, cuotas__fecha_pago_total__isnull=True)

    if estado == '':
        qs = qs.filter(estado=Prestamo.ACTIVO).filter(
            Q(cuotas__fecha_vencimiento__range=(inicio_mes, fin_mes))
            | Q(fecha_prestamo__range=(inicio_mes, fin_mes))
            | vencida
        ).distinct()
    elif estado == 'MOROSO':
        qs = qs.filter(estado=Prestamo.ACTIVO).filter(vencida).distinct()
    elif estado in ('PENDIENTE', 'DESEMBOLSO'):
        qs = qs.filter(estado=Prestamo.PENDIENTE)
        qs = qs.filter(ejemplar_firmado__isnull=(estado == 'PENDIENTE'))
    elif estado != 'TODOS':
        qs = qs.filter(estado=estado)

    lista = []
    for p in qs:
        ec = sv.estado_cuenta(p, fecha)
        if estado == 'MOROSO' and not ec.es_moroso:
            continue
        lista.append(ec)
    lista.sort(key=lambda ec: (
        ORDEN_COLOR.get(ec.color, 3),
        ec.proxima.cuota.fecha_vencimiento if ec.proxima else fecha + timedelta(days=99999),
    ))
    return lista, form


@login_required
def inicio(request):
    lista, form = filtrar_prestamos(request)
    pagina = Paginator(lista, 50).get_page(request.GET.get('page'))
    resumen = {
        'total': len(lista),
        'morosos': sum(1 for ec in lista if ec.color == 'rojo'),
        'hoy': sum(1 for ec in lista if ec.color == 'amarillo'),
        'semana': sum(1 for ec in lista if ec.color == 'verde'),
    }
    params = request.GET.copy()
    params.pop('page', None)
    return render(request, 'prestamos/inicio.html', {
        'pagina': pagina, 'form': form, 'resumen': resumen, 'params': params.urlencode(),
    })


def _celda_segura_excel(valor):
    """Previene Formula Injection (CSV/Excel Injection: =, +, -, @) al abrir en Excel."""
    if isinstance(valor, str) and valor and valor[0] in ('=', '+', '-', '@', '\t', '\r'):
        return "'" + valor
    return valor


@login_required
def exportar_excel(request):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill

    lista, _ = filtrar_prestamos(request)
    wb = Workbook()
    ws = wb.active
    ws.title = 'Préstamos'
    cab = ['Código', 'Agencia', 'DNI / RUC', 'Cliente', 'Celular', 'Fecha préstamo', 'Monto', 'TEA %',
           'Plazo', 'Cuota', 'Cuotas pagadas', 'Próximo vencimiento', 'Deuda vencida', 'Mora',
           'Saldo total', 'Días atraso', 'Estado']
    ws.append(cab)
    for c in ws[1]:
        c.font = Font(bold=True, color='FFFFFF')
        c.fill = PatternFill('solid', fgColor='214E52')
    rellenos = {'rojo': 'F8D7DA', 'amarillo': 'FFF3CD', 'verde': 'D1E7DD'}
    for ec in lista:
        p = ec.prestamo
        if not request.user.es_admin and request.user.agencia_id != p.agencia_id:
            continue
        ws.append([
            _celda_segura_excel(p.codigo), _celda_segura_excel(p.agencia.nombre),
            _celda_segura_excel(p.cliente.documento), _celda_segura_excel(p.cliente.nombre_completo),
            _celda_segura_excel(p.cliente.celular),
            p.fecha_prestamo, float(p.monto), float(p.tea), p.plazo_meses, float(p.cuota_fija or 0),
            f'{ec.cuotas_pagadas}/{len(ec.cuotas)}',
            ec.proxima.cuota.fecha_vencimiento if ec.proxima else None,
            float(ec.deuda_vencida), float(ec.mora_pendiente), float(ec.total_adeudado),
            ec.dias_atraso, _celda_segura_excel(ec.estado_texto),
        ])
        if ec.color in rellenos:
            for c in ws[ws.max_row]:
                c.fill = PatternFill('solid', fgColor=rellenos[ec.color])
    for col in ('F', 'L'):
        for c in ws[col][1:]:
            c.number_format = 'DD/MM/YYYY'
    for i, ancho in enumerate([14, 12, 10, 35, 11, 13, 11, 7, 6, 10, 9, 13, 12, 10, 12, 8, 12], 1):
        ws.column_dimensions[ws.cell(1, i).column_letter].width = ancho
    buf = io.BytesIO()
    wb.save(buf)
    resp = HttpResponse(buf.getvalue(),
                        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    resp['Content-Disposition'] = f'attachment; filename="prestamos_{sv.hoy():%Y%m%d}.xlsx"'
    return resp


# ---------------------------------------------------------------- clientes

@login_required
def clientes(request):
    q = request.GET.get('q', '').strip()
    qs = _clientes_visibles_en_fecha(Cliente.objects.select_related('agencia'), sv.hoy())
    if q:
        qs = qs.filter(Q(dni__icontains=q) | Q(ruc_personal__icontains=q) | Q(razon_social__icontains=q) | Q(nombres__icontains=q)
                       | Q(apellido_paterno__icontains=q) | Q(apellido_materno__icontains=q))
    elif not request.user.es_admin:
        qs = qs.filter(agencia_id=request.user.agencia_id)
    pagina = Paginator(qs, 50).get_page(request.GET.get('page'))
    return render(request, 'prestamos/clientes.html', {'pagina': pagina, 'q': q})


@login_required
def cliente_nuevo(request):
    if not request.user.es_admin and not request.user.agencia_id:
        messages.error(request, 'Su usuario no tiene agencia asignada.')
        return redirect('inicio')
    form = ClienteForm(request.POST or None, usuario=request.user)
    if request.method == 'POST' and form.is_valid():
        cliente = form.save(commit=False)
        if not request.user.es_admin:
            cliente.agencia_id = request.user.agencia_id
        cliente.registrado_por = request.user
        cliente.fecha_sistema = sv.hoy()
        cliente.save()
        registrar_evento('CLIENTE_CREADO', entidad='Cliente', referencia=cliente.dni,
                         detalle=cliente.nombre_completo, request=request)
        messages.success(request, f'Cliente {cliente.nombre_completo} registrado.')
        return redirect('cliente_detalle', cliente.pk)
    return render(request, 'prestamos/cliente_form.html', {'form': form, 'titulo': 'Nuevo cliente'})


@login_required
def cliente_editar(request, pk):
    cliente = get_object_or_404(
        _clientes_visibles_en_fecha(Cliente.objects.all(), sv.hoy()), pk=pk,
    )
    if not request.user.es_admin and cliente.agencia_id != request.user.agencia_id:
        messages.error(request, 'Solo la agencia del cliente puede editar sus datos.')
        return redirect('cliente_detalle', pk)
    form = ClienteForm(request.POST or None, instance=cliente, usuario=request.user)
    if request.method == 'POST' and form.is_valid():
        form.save()
        registrar_evento('CLIENTE_EDITADO', entidad='Cliente', referencia=cliente.dni,
                         detalle=cliente.nombre_completo, request=request)
        messages.success(request, 'Datos actualizados.')
        return redirect('cliente_detalle', pk)
    return render(request, 'prestamos/cliente_form.html', {'form': form, 'titulo': 'Editar cliente'})


@login_required
def cliente_detalle(request, pk):
    cliente = get_object_or_404(
        _clientes_visibles_en_fecha(Cliente.objects.select_related('agencia'), sv.hoy()), pk=pk,
    )
    exigir_sede(request.user, cliente.agencia_id)
    prestamos = _excluir_futuros_en_pruebas(cliente.prestamos.all(), sv.hoy())
    antecedente_judicial = prestamos.filter(fecha_judicial__isnull=False).exists()
    config = Configuracion.obtener()
    bloqueo_judicial = antecedente_judicial and not config.modo_pruebas
    puede_prestar = (cliente.cupo_disponible > 0
                     and (request.user.es_admin or cliente.agencia_id == request.user.agencia_id)
                     and not bloqueo_judicial)
    return render(request, 'prestamos/cliente_detalle.html', {
        'cliente': cliente, 'prestamos': prestamos, 'puede_prestar': puede_prestar,
        'antecedente_judicial': antecedente_judicial, 'config': config,
        'edad': sv.calcular_edad(cliente.fecha_nacimiento, sv.hoy()),
    })


# ---------------------------------------------------------------- préstamos

@login_required
def documento_previo(request, tipo):
    from .documentos import vista_previa
    from django.http import Http404, HttpResponseNotAllowed
    if tipo not in ('contrato', 'resumen', 'cronograma', 'privacidad', 'origen'):
        raise Http404
    if request.method != 'POST':
        return HttpResponseNotAllowed(['POST'])
    form = PrestamoForm(request.POST, usuario=request.user)
    form.fields.pop('tyc')
    if not form.is_valid():
        return JsonResponse({'errores': list(form.errors.values())}, status=400)
    resp = HttpResponse(vista_previa(form, tipo), content_type='application/pdf')
    resp['Content-Disposition'] = f'inline; filename="{tipo}-preliminar.pdf"'
    resp['Cache-Control'] = 'private, no-store'
    return resp


@login_required
def prestamo_nuevo(request):
    inicial = {'dni': request.GET.get('dni', '')}
    form = PrestamoForm(request.POST or None, usuario=request.user, initial=inicial)
    if request.method == 'POST' and form.is_valid():
        d = form.cleaned_data
        try:
            p = sv.crear_prestamo(form.cliente, d['monto'], d['plazo_meses'], request.user, d['tyc'],
                                  d.get('fecha_prestamo'), requiere_ejemplar=True)
        except ValidationError as e:
            _error(request, e)
        else:
            messages.success(request, f'Préstamo {p.codigo} registrado. Imprima el contrato, recoja la firma '
                                  'del cliente y cargue el ejemplar para habilitar el desembolso.')
            return redirect('prestamo_detalle', p.pk)
    return render(request, 'prestamos/prestamo_form.html', {'form': form})


@login_required
def prestamo_detalle(request, pk):
    p = get_object_or_404(_excluir_futuros_en_pruebas(_qs_base(), sv.hoy()), pk=pk)
    u = request.user
    if p.estado in (Prestamo.PENDIENTE, Prestamo.RECHAZADO) and not u.es_admin and p.agencia_id != u.agencia_id:
        messages.error(request, 'Las solicitudes no desembolsadas o rechazadas son privadas de su agencia.')
        return redirect('inicio')
    ec = sv.estado_cuenta(p) if p.cuotas.all() else None
    es_gerente_agencia = u.es_gerente and u.agencia_id == p.agencia_id
    wa = ''
    local = u.es_admin or u.agencia_id == p.agencia_id
    documentos = {}
    if local and getattr(settings, 'YAPE_DEMO', False):
        from .documentos import DOCUMENTOS
        documentos = DOCUMENTOS.copy()
        if p.estado == Prestamo.RECHAZADO:
            documentos.pop('cronograma')
        if not hasattr(p, 'desembolso'):
            documentos.pop('desembolso')
        if p.estado != Prestamo.PAGADO:
            documentos.pop('cancelacion')
        if p.estado not in (Prestamo.ACTIVO, Prestamo.JUDICIAL):
            documentos.pop('liquidacion')
    if ec and ec.proxima and local:
        info = ec.proxima
        tipo = (Notificacion.VENCIDO if info.estado == 'VENCIDA'
                else Notificacion.HOY if info.estado == 'HOY' else Notificacion.PREVIO)
        msg = sv.mensaje_cuota(info.cuota, info.total_pendiente, tipo, Configuracion.obtener())
        wa = f'https://wa.me/51{p.cliente.celular}?text={quote(msg)}'
    observado = local and adjunto_observado(p)
    revision_empresa = sv.requiere_revision_empresa(p)
    return render(request, 'prestamos/prestamo_detalle.html', {
        'observado': observado,
        'puede_corregir': observado and p.fecha_firma and p.registrado_por_id != u.pk and (es_gerente_agencia or u.es_admin),
        'p': p, 'ec': ec, 'local': local, 'documentos': documentos,
        'revision_empresa': revision_empresa,
        'pagos': p.pagos.select_related('usuario', 'agencia') if local else p.pagos.filter(agencia_id=u.agencia_id),
        'puede_subir_ejemplar': (not revision_empresa and not observado and p.estado == Prestamo.PENDIENTE
                                 and not p.ejemplar_firmado and p.firma_snapshot
                                 and u.rol == Usuario.CAJERO and u.agencia_id == p.agencia_id),
        'puede_generar_contrato': (not revision_empresa and p.estado == Prestamo.PENDIENTE
                                   and not p.contrato_archivado and u.rol == Usuario.CAJERO
                                   and u.agencia_id == p.agencia_id),
        'puede_entregar': (not observado and p.estado == Prestamo.PENDIENTE and p.fecha_firma
                           and p.ejemplar_firmado and u.rol == Usuario.CAJERO
                           and u.agencia_id == p.agencia_id),
        'puede_rechazar': p.estado == Prestamo.PENDIENTE and (es_gerente_agencia or u.es_admin),
        'puede_judicial': ec is not None and (es_gerente_agencia or u.es_admin)
        and sv.puede_enviar_judicial(ec),
        'puede_pagar': p.estado in (Prestamo.ACTIVO, Prestamo.JUDICIAL),
        'whatsapp': wa,
    })


@require_POST
@rol_requerido(Usuario.GERENTE)
def prestamo_firmar(request, pk):
    p = get_object_or_404(Prestamo, pk=pk)
    try:
        archivo = request.FILES.get('ejemplar')
        if archivo and archivo.size > 8*1024*1024:
            raise ValidationError('El ejemplar firmado supera 8 MB.')
        if request.POST.get('firmas_revisadas') != 'si':
            raise ValidationError('Confirme la revisión de las firmas del cliente y del prestamista.')
        datos = archivo.read() if archivo else None
        if request.POST.get('corregir') == 'si':
            sv.corregir_ejemplar(p, request.user, datos)
            messages.success(request, 'Ejemplar actualizado. Se conservó el adjunto anterior en el expediente.')
        else:
            raise ValidationError('La firma de la empresa ya está incorporada. El cajero debe cargar el ejemplar firmado por el cliente.')
    except ValidationError as e:
        _error(request, e)
    return redirect('prestamo_detalle', pk)


@require_POST
@rol_requerido(Usuario.CAJERO)
def prestamo_subir_ejemplar(request, pk):
    p = get_object_or_404(Prestamo, pk=pk, agencia_id=request.user.agencia_id)
    archivo = request.FILES.get('ejemplar')
    try:
        if not archivo:
            raise ValidationError('Seleccione el PDF del contrato firmado por el cliente.')
        if archivo.size > 8 * 1024 * 1024:
            raise ValidationError('El ejemplar firmado supera 8 MB.')
        if request.POST.get('firmas_revisadas') != 'si':
            raise ValidationError('Confirme que el contrato corresponde a este préstamo y que la firma del cliente es legible.')
        sv.registrar_ejemplar_cliente(p, request.user, archivo.read())
        messages.success(request, 'Contrato firmado por el cliente y adjuntado al expediente. Ya puede registrar el desembolso.')
    except ValidationError as e:
        _error(request, e)
    return redirect('prestamo_detalle', pk)


@require_POST
@rol_requerido(Usuario.CAJERO)
def prestamo_firma_cliente_pantalla(request, pk):
    p = get_object_or_404(Prestamo, pk=pk, agencia_id=request.user.agencia_id)
    try:
        if request.POST.get('consentimiento_firma') != 'si':
            raise ValidationError('Confirme que el cliente revisó el contrato y realizó su firma en pantalla.')
        form = FirmaForm(request.POST)
        if not form.is_valid():
            raise ValidationError('Dibuje la firma del cliente antes de continuar.')
        archivo = form.cleaned_data['archivo_final']
        archivo.seek(0)
        sv.registrar_firma_cliente_en_pantalla(p, request.user, archivo.read(), request=request)
        messages.success(request, 'Firma del cliente registrada en el ejemplar. Ya puede continuar con el desembolso.')
    except ValidationError as e:
        _error(request, e)
    return redirect('prestamo_detalle', pk)


@require_POST
@rol_requerido(Usuario.CAJERO)
def prestamo_entregar(request, pk):
    p = get_object_or_404(Prestamo, pk=pk, agencia_id=request.user.agencia_id)
    try:
        sv.desembolsar(p, request.user)
        messages.success(request, 'Desembolso registrado. Se activó el préstamo y se generó el cronograma.')
    except ValidationError as e:
        _error(request, e)
    return redirect('prestamo_detalle', pk)


@rol_requerido(Usuario.GERENTE)
def prestamo_rechazar(request, pk):
    p = get_object_or_404(Prestamo, pk=pk)
    form = MotivoForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        try:
            sv.rechazar_prestamo(p, request.user, form.cleaned_data['motivo'])
            messages.success(request, 'Préstamo rechazado.')
            return redirect('prestamo_detalle', pk)
        except ValidationError as e:
            _error(request, e)
    return render(request, 'prestamos/motivo.html', {
        'form': form, 'p': p, 'titulo': f'Rechazar préstamo {p.codigo}', 'boton': 'Rechazar',
    })


@rol_requerido(Usuario.GERENTE)
def prestamo_judicial(request, pk):
    p = get_object_or_404(_qs_base(), pk=pk)
    form = MotivoForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        try:
            sv.enviar_a_judicial(p, request.user, form.cleaned_data['motivo'])
            messages.success(request, f'Préstamo {p.codigo} clasificado para cobranza judicial interna.')
            return redirect('prestamo_detalle', pk)
        except ValidationError as e:
            _error(request, e)
    return render(request, 'prestamos/motivo.html', {
        'form': form, 'p': p, 'ec': sv.estado_cuenta(p),
        'titulo': f'Clasificar para cobranza judicial: {p.codigo}', 'boton': 'Clasificar préstamo',
    })


@login_required
@require_POST
def revisar_empresa(request, pk):
    from django.db import transaction
    from django.utils import timezone
    with transaction.atomic():
        p = get_object_or_404(Prestamo.objects.select_for_update(), pk=pk)
        exigir_sede(request.user, p.agencia_id)
        if not sv.requiere_revision_empresa(p) or request.POST.get('aceptacion') != 'si':
            messages.error(request, 'Revise el estado de la solicitud y la aceptación del cliente.')
        else:
            anterior = p.empresa_snapshot
            fecha_anterior = p.fecha_tyc
            p.empresa_snapshot = sv.empresa_documental(p)
            p.fecha_tyc = sv.fecha_hora_sistema()
            p.tyc_aceptado = True
            p.save(update_fields=['empresa_snapshot', 'fecha_tyc', 'tyc_aceptado'])
            registrar_evento('REVISION_PRESTAMISTA', agencia=p.agencia, entidad='Prestamo',
                             referencia=p.codigo, request=request,
                             detalle=f'Aceptación previa {fecha_anterior} · {anterior}. Nueva aceptación {p.fecha_tyc} · {p.empresa_snapshot}')
            messages.success(request, 'Aceptación actualizada. La solicitud conserva su número y su cupo.')
    return redirect('prestamo_detalle', p.pk)


@login_required
def contrato_pdf(request, pk):
    p = get_object_or_404(Prestamo.objects.select_related('cliente', 'agencia', 'gerente_firmante'), pk=pk)
    if not request.user.es_admin and p.agencia_id != request.user.agencia_id:
        return error_403(request)
    if (p.estado == Prestamo.PENDIENTE and not p.contrato_archivado
            and not p.ejemplar_firmado and not sv.requiere_revision_empresa(p)):
        try:
            p = sv.preparar_contrato_empresa(p, actor=request.user)
        except ValidationError as e:
            _error(request, e)
            return redirect('prestamo_detalle', pk)
    if p.ejemplar_firmado and not adjunto_observado(p) and request.GET.get('copia') != '1':
        resp = HttpResponse(bytes(p.ejemplar_firmado), content_type='application/octet-stream')
        resp['Cache-Control'] = 'private, no-store'
        resp['Content-Disposition'] = f'attachment; filename="ejemplar_suscrito_{p.codigo}.pdf"'
        return resp
    resp = HttpResponse(bytes(p.contrato_archivado) if p.contrato_archivado else pdf_contrato(p), content_type='application/pdf')
    resp['Cache-Control'] = 'private, no-store'
    resp['Content-Disposition'] = f'inline; filename="contrato_{p.codigo}.pdf"'
    return resp


@login_required
def cronograma_pdf(request, pk):
    p = get_object_or_404(Prestamo.objects.select_related('cliente', 'agencia'), pk=pk)
    exigir_sede(request.user, p.agencia_id)
    if not p.cuotas.exists() and p.estado != Prestamo.PENDIENTE:
        messages.error(request, 'Este préstamo no tiene cronograma disponible.')
        return redirect('prestamo_detalle', pk)
    resp = HttpResponse(pdf_cronograma(p), content_type='application/pdf')
    resp['Content-Disposition'] = f'inline; filename="cronograma_{p.codigo}.pdf"'
    return resp


# ---------------------------------------------------------------- pagos

@login_required
def pago_nuevo(request, pk):
    p = get_object_or_404(_excluir_futuros_en_pruebas(_qs_base(), sv.hoy()), pk=pk)
    from .models import JornadaCaja
    config = Configuracion.obtener()
    if not config.modo_pruebas and (not request.user.agencia_id or not JornadaCaja.objects.filter(
            agencia_id=request.user.agencia_id, fecha=sv.hoy(), responsable=request.user, rendido__isnull=True).exists()):
        messages.error(request, 'Antes de solicitar el pago, el cajero responsable debe recibir su fondo y abrir la caja.')
        return redirect('fondos')
    if p.estado not in (Prestamo.ACTIVO, Prestamo.JUDICIAL):
        messages.error(request, 'Este préstamo no admite pagos.')
        return redirect('prestamo_detalle', pk)
    ec = sv.estado_cuenta(p)
    sugerido = ec.a_pagar_hoy or (ec.proxima.total_pendiente if ec.proxima else None)
    form = PagoForm(request.POST or None, request.FILES or None, total_adeudado=ec.total_adeudado,
                    usuario=request.user, initial={'monto': sugerido, 'medio': Pago.EFECTIVO})
    if request.method == 'POST' and form.is_valid():
        d = form.cleaned_data
        try:
            pago = sv.registrar_pago(p, d['monto'], d['medio'], request.user,
                                     monto_recibido=d.get('monto_recibido'),
                                     numero_operacion=d.get('numero_operacion', ''),
                                     banco=d.get('banco', ''), captura=d.get('captura'),
                                     aviso_id=d.get('aviso_android'), prepago=d['prepago'])
        except ValidationError as e:
            form.add_error(None, _mensaje_error(e))
        else:
            messages.success(request, f'Pago registrado. Comprobante {pago.numero_comprobante}.')
            return redirect('comprobante', pago.pk)
    from .yape import cobro_yape_un_sol, puente_habilitado
    return render(request, 'prestamos/pago_form.html', {
        'p': p, 'ec': ec, 'form': form, 'yape_demo': getattr(settings, 'YAPE_DEMO', False),
        'yape_bridge_enabled': puente_habilitado(), 'yape_un_sol': cobro_yape_un_sol(),
        'liquidacion': finanzas.liquidacion(ec),
    })


@login_required
def comprobante(request, pk):
    pago = get_object_or_404(Pago.objects.select_related('prestamo__cliente', 'agencia', 'usuario', 'anulado_por'), pk=pk)
    exigir_sede(request.user, pago.agencia_id, pago.prestamo.agencia_id)
    c = pago.prestamo.cliente
    u = request.user
    ultimo_vigente = pago.prestamo.pagos.filter(anulado=False).order_by('-fecha', '-id').first()
    es_gerente_sede = u.es_gerente and (u.agencia_id == pago.agencia_id or u.agencia_id == pago.prestamo.agencia_id)
    puede_anular = (not pago.anulado and ultimo_vigente and ultimo_vigente.pk == pago.pk
                    and (u.es_admin or es_gerente_sede))
    url_verif = enlace_recibo(request, pago)
    importe_recibido = pago.efectivo_neto if pago.medio == Pago.EFECTIVO else pago.monto
    msg = (f'{pago.emisor["nombre_empresa"]}: pago registrado. Constancia {pago.numero_comprobante}, '
           f'S/ {importe_recibido} recibido ({pago.get_medio_display()}); '
           f'S/ {pago.monto} aplicado al préstamo el {pago.fecha:%d/%m/%Y}. '
           f'Saldo pendiente: S/ {pago.saldo_despues}. Verifique: {url_verif}')
    if pago.importe_real_demo:
        msg = (f'Constancia de referencia {pago.numero_comprobante}. Yape recibido S/ {pago.cobrado}. '
               f'Importe aplicado al préstamo S/ {pago.monto}. {url_verif}')
    return render(request, 'prestamos/comprobante.html', {
        'pago': pago, 'detalles': pago.detalles.select_related('cuota'),
        'whatsapp': f'https://wa.me/51{c.celular}?text={quote(msg)}',
        'puede_anular': puede_anular, 'url_verificacion': url_verif,
    })


@login_required
def comprobante_pdf(request, pk):
    pago = get_object_or_404(Pago.objects.select_related('prestamo__cliente', 'agencia', 'usuario'), pk=pk)
    exigir_sede(request.user, pago.agencia_id, pago.prestamo.agencia_id)
    url = enlace_recibo(request, pago)
    resp = HttpResponse(pdf_comprobante(pago, url), content_type='application/pdf')
    resp['Content-Disposition'] = f'inline; filename="{pago.numero_comprobante}.pdf"'
    return resp


@login_required
def pago_captura(request, pk):
    """Entrega protegida de la captura de pago: solo personal autenticado de la empresa."""
    pago = get_object_or_404(Pago, pk=pk)
    exigir_sede(request.user, pago.agencia_id, pago.prestamo.agencia_id)
    if not pago.captura:
        return error_404(request)
    pago.captura.open('rb')
    contenido = pago.captura.read()
    pago.captura.close()
    resp = HttpResponse(contenido, content_type='image/png')
    resp['Content-Disposition'] = f'inline; filename="captura_{pago.numero_comprobante}.png"'
    resp['X-Content-Type-Options'] = 'nosniff'
    return resp


def verificar_comprobante(request, token):
    """Página pública firmada criptográficamente (desde el QR del ticket) para validar autenticidad."""
    pago = None
    valido = False
    try:
        datos = signing.loads(token, salt=COMPROBANTE_SIGN_SALT)
        pago = Pago.objects.select_related('prestamo__cliente', 'agencia', 'usuario', 'anulado_por').get(
            pk=datos['pk'], numero_comprobante=datos['num'],
        )
        valido = True
    except Exception:
        valido = False
    return render(request, 'prestamos/verificar_comprobante.html', {
        'valido': valido, 'pago': pago, 'config': pago.emisor if pago else Configuracion.obtener(),
    })


@rol_requerido(Usuario.GERENTE)
def pago_anular(request, pk):
    pago = get_object_or_404(Pago.objects.select_related('prestamo__cliente', 'agencia'), pk=pk)
    form = MotivoForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        try:
            sv.anular_pago(pago, request.user, form.cleaned_data['motivo'])
            messages.warning(request, f'Comprobante {pago.numero_comprobante} anulado y saldos revertidos.')
            return redirect('comprobante', pago.pk)
        except ValidationError as e:
            _error(request, e)
    return render(request, 'prestamos/motivo.html', {
        'form': form, 'p': pago.prestamo,
        'titulo': f'Anular comprobante {pago.numero_comprobante} (S/ {pago.monto})',
        'boton': 'Confirmar anulación',
    })


def _datos_caja(request):
    u = request.user
    fecha_str = request.GET.get('fecha', '')
    try:
        fecha = date.fromisoformat(fecha_str) if fecha_str else timezone.localdate()
    except ValueError:
        fecha = timezone.localdate()

    agencia = None
    if u.es_admin:
        ag_id = request.GET.get('agencia', '')
        if ag_id.isdigit():
            agencia = Agencia.objects.filter(pk=int(ag_id)).first()
    else:
        agencia = u.agencia
        if not agencia:
            raise Http404

    qs = Pago.objects.filter(fecha=fecha, modo_pruebas=False).select_related(
        'prestamo__cliente', 'prestamo__agencia', 'usuario', 'agencia'
    ).order_by('fecha_hora_registro')
    if agencia:
        qs = qs.filter(agencia=agencia)
    from .models import Remesa
    con_entrega = Remesa.objects.filter(jornada__fecha=fecha, estado='RECIBIDA').values('origen_id')
    qs = qs.exclude(jornada__isnull=True, agencia_id__in=con_entrega)
    pagos = list(qs)
    resumen,cajeros = resumen_pagos(pagos)
    return fecha, agencia, resumen, cajeros, pagos


def resumen_pagos(qs):
    """La anulación revierte la imputación, sin presumir un reembolso de Yape."""
    qs = list(qs)
    vigentes = [p for p in qs if not p.anulado]
    ef = sum((p.efectivo_neto for p in vigentes if p.medio == Pago.EFECTIVO), Decimal('0.00'))
    redondeo = sum((p.redondeo_efectivo for p in vigentes if p.medio == Pago.EFECTIVO), Decimal('0.00'))
    yp = sum((p.monto for p in vigentes if p.medio == Pago.YAPE), Decimal('0.00'))
    reales = [p for p in qs if p.medio == Pago.YAPE and p.importe_real_demo is not None]
    tr = sum((p.monto for p in vigentes if p.medio == Pago.TRANSFERENCIA), Decimal('0.00'))
    resumen = {
        'efectivo': ef, 'redondeo_efectivo': redondeo,
        'n_efectivo': sum(1 for p in vigentes if p.medio == Pago.EFECTIVO),
        'demo': bool(reales) or getattr(settings, 'YAPE_DEMO', False),
        'yape_real': sum((p.cobrado for p in reales), Decimal('0.00')),
        'yape_real_anulado': sum((p.cobrado for p in reales if p.anulado), Decimal('0.00')),
        'yape': yp, 'n_yape': sum(1 for p in vigentes if p.medio == Pago.YAPE),
        'transferencia': tr, 'n_transferencia': sum(1 for p in vigentes if p.medio == Pago.TRANSFERENCIA),
        'digital': yp + tr, 'n_digital': sum(1 for p in vigentes if p.medio in (Pago.YAPE, Pago.TRANSFERENCIA)),
        'total': ef + yp + tr, 'n_total': len(vigentes),
        'anulados': len(qs) - len(vigentes),
    }
    mapa_cajeros = {}
    for p in vigentes:
        uid = p.usuario_id
        if uid not in mapa_cajeros:
            mapa_cajeros[uid] = {
                'usuario': str(p.usuario), 'efectivo': Decimal('0.00'),
                'yape': Decimal('0.00'), 'transferencia': Decimal('0.00'), 'total': Decimal('0.00'),
            }
        clave = p.medio.lower()
        recaudado = p.efectivo_neto if p.medio == Pago.EFECTIVO else p.monto
        mapa_cajeros[uid][clave] += recaudado
        mapa_cajeros[uid]['total'] += recaudado
    return resumen, list(mapa_cajeros.values())


@login_required
def caja_diaria(request):
    from .models import JornadaCaja
    from .operaciones import efectivo
    fecha, agencia, resumen, por_cajero, pagos = _datos_caja(request)
    j = JornadaCaja.objects.filter(agencia=agencia, fecha=fecha).select_related('responsable').first() if agencia else None
    return render(request, 'prestamos/caja_diaria.html', {
        'j': j, 'esperado': (j.esperado if j.rendido else efectivo(j)) if j else None,
        'fecha': fecha, 'agencia_sel': agencia, 'agencias': Agencia.objects.all(),
        'resumen': resumen, 'por_cajero': por_cajero, 'pagos': pagos,
    })


@login_required
def caja_diaria_pdf(request):
    fecha, agencia, resumen, por_cajero, pagos = _datos_caja(request)
    from .models import JornadaCaja
    cierre = JornadaCaja.objects.filter(agencia=agencia,fecha=fecha,aprobado__isnull=False).first() if agencia else None
    if cierre:
        from .operaciones import acta_firmada
        data = acta_firmada(cierre)
    else:
        data = pdf_cierre_caja(fecha, agencia, resumen, por_cajero, pagos, request.user)
    resp = HttpResponse(data, content_type='application/pdf')
    cod = agencia.codigo if agencia else 'GLOBAL'
    resp['Content-Disposition'] = f'inline; filename="cierre_caja_{cod}_{fecha:%Y%m%d}.pdf"'
    return resp


# ---------------------------------------------------------------- avisos / notificaciones

@login_required
def avisos(request):
    u = request.user
    fecha = sv.hoy()
    limite = fecha + timedelta(days=7)
    qs = _qs_base().filter(estado=Prestamo.ACTIVO,
                           cuotas__fecha_vencimiento__lte=limite,
                           cuotas__fecha_pago_total__isnull=True).distinct()
    if not u.es_admin:
        qs = qs.filter(agencia_id=u.agencia_id)
    config = Configuracion.obtener()
    filas = []
    for p in qs:
        ec = sv.estado_cuenta(p, fecha)
        for info in ec.cuotas:
            if info.estado == 'PAGADA' or info.cuota.fecha_vencimiento > limite:
                continue
            tipo = (Notificacion.VENCIDO if info.estado == 'VENCIDA'
                    else Notificacion.HOY if info.estado == 'HOY' else Notificacion.PREVIO)
            msg = sv.mensaje_cuota(info.cuota, info.total_pendiente, tipo, config)
            filas.append({'info': info, 'p': p,
                          'whatsapp': f'https://wa.me/51{p.cliente.celular}?text={quote(msg)}'})
    filas.sort(key=lambda f: f['info'].cuota.fecha_vencimiento)
    notifs = Notificacion.objects.select_related('cuota__prestamo__cliente')
    if not u.es_admin:
        notifs = notifs.filter(cuota__prestamo__agencia_id=u.agencia_id)
    return render(request, 'prestamos/avisos.html', {'filas': filas, 'notificaciones': notifs[:50]})


@require_POST
@rol_requerido(Usuario.GERENTE)
def avisos_generar(request):
    if not request.user.es_admin and not request.user.agencia_id:
        raise Http404
    n = sv.generar_notificaciones(agencia=None if request.user.es_admin else request.user.agencia)
    nota = 'Correo en memoria.' if getattr(settings, 'YAPE_DEMO', False) else 'Revise el estado de envío.'
    messages.success(request, f'Se generaron {n} avisos nuevos. {nota}')
    return redirect('avisos')


# ---------------------------------------------------------------- configuración

@solo_admin
def modo_pruebas(request):
    config = Configuracion.obtener()
    form = ModoPruebasForm(request.POST or None, instance=config)
    if request.method == 'POST' and form.is_valid():
        c = form.save(commit=False)
        if not c.modo_pruebas:
            c.fecha_simulada = None
        c.save()
        registrar_evento('MODO_PRUEBAS', entidad='Configuracion', referencia='pruebas',
                         detalle=f'activo={c.modo_pruebas}, fecha_simulada={c.fecha_simulada}', request=request)
        messages.success(request, 'Configuración de pruebas actualizada.')
        return redirect('modo_pruebas')
    return render(request, 'prestamos/modo_pruebas.html', {'form': form})


@solo_admin
def mi_firma(request):
    form = FirmaForm(request.POST or None, request.FILES or None)
    if request.method == 'POST' and form.is_valid():
        request.user.firma = form.cleaned_data['archivo_final']
        request.user.save(update_fields=['firma'])
        registrar_evento('FIRMA_ACTUALIZADA', entidad='Usuario', referencia=request.user.username,
                         detalle='Imagen de firma registrada/actualizada.', request=request)
        messages.success(request, 'Imagen de firma registrada.')
        return redirect('mi_firma')
    return render(request, 'prestamos/mi_firma.html', {'form': form})


# ---------------------------------------------------------------- fase 2: ventanilla ágil y gerencia

@login_required
def api_cliente_dni(request):
    """Valida en vivo el DNI en el formulario de préstamo: agencia, existencia y si tiene deuda abierta."""
    dni = (request.GET.get('dni') or '').strip()
    try:
        dni = documento_canonico(dni)
    except ValidationError:
        return JsonResponse({'encontrado': False})
    try:
        cl = _clientes_visibles_en_fecha(
            Cliente.objects.select_related('agencia'), sv.hoy(),
        ).get(dni=dni)
    except Cliente.DoesNotExist:
        return JsonResponse({'encontrado': False, 'mensaje': 'DNI no registrado. Cree el cliente primero.'})
    u = request.user
    otra_agencia = not u.es_admin and cl.agencia_id != u.agencia_id
    disponible = cl.cupo_disponible
    config = Configuracion.obtener()
    antecedente_judicial = (not config.modo_pruebas
                            and cl.prestamos.filter(fecha_judicial__isnull=False).exists())
    conflicto_empleado = bool(u.email and cl.email and u.email.lower() == cl.email.lower())
    habilitado = not otra_agencia and disponible > 0 and not antecedente_judicial and not conflicto_empleado
    if otra_agencia:
        motivo = f'Pertenece a la agencia {cl.agencia.nombre} (solo esa sede puede prestarle).'
    elif conflicto_empleado:
        motivo = 'Conflicto de interés: el cliente coincide con el correo del usuario actual.'
    elif disponible <= 0:
        motivo = 'Cupo de S/ 10 000 agotado.'
    elif antecedente_judicial:
        motivo = 'Bloqueado por antecedente de cobranza judicial interna en la empresa.'
    else:
        motivo = f'Cupo disponible: S/ {disponible:,.2f}.'
    return JsonResponse({
        'encontrado': True,
        'nombre': cl.nombre_completo,
        'agencia': cl.agencia.nombre,
        'habilitado': habilitado,
        'limite': str(min(disponible, config.limite_solicitud)) if habilitado else '0',
        'mensaje': motivo,
    })


@login_required
def api_cuota_estimada(request):
    """Calcula la cuota fija referencial en pantalla (sin crear préstamo ni cronograma en BD)."""
    config = Configuracion.obtener()
    try:
        monto = Decimal(request.GET.get('monto') or '0')
        plazo = int(request.GET.get('plazo') or '0')
    except Exception:
        return JsonResponse({'ok': False})
    if not monto.is_finite() or not config.monto_minimo_vigente <= monto <= config.limite_solicitud or not (config.plazo_minimo <= plazo <= config.plazo_maximo):
        return JsonResponse({'ok': False})
    inicio = sv.hoy(config)
    if config.modo_pruebas and request.GET.get('fecha'):
        try:
            inicio = date.fromisoformat(request.GET['fecha'])
        except ValueError:
            return JsonResponse({'ok': False})
        if inicio.year < 1990 or inicio > sv.hoy(config):
            return JsonResponse({'ok': False})
    filas = sv.generar_cronograma(monto, config.tea, plazo, inicio, config.dias_entre_cuotas)
    cuota = filas[0]['monto']
    total_intereses = sum((f['interes'] for f in filas), Decimal('0.00'))
    return JsonResponse({
        'ok': True,
        'cuota': f'{cuota:,.2f}',
        'primera': filas[0]['fecha_vencimiento'].strftime('%d/%m/%Y'),
        'ultima': filas[-1]['fecha_vencimiento'].strftime('%d/%m/%Y'),
        'tcea': str(finanzas.tcea(monto, inicio, filas)),
        'total_intereses': f'{total_intereses:,.2f}',
        'total_pagar': f'{(monto + total_intereses):,.2f}',
    })


@rol_requerido(Usuario.GERENTE)
def panel_gerencial(request):
    from .tesoreria import saldo
    u = request.user
    fecha = sv.hoy()
    agencias_qs = Agencia.objects.all() if u.es_admin else Agencia.objects.filter(pk=u.agencia_id)
    prestamos = list(_qs_base().filter(agencia__in=agencias_qs, estado__in=(Prestamo.ACTIVO, Prestamo.PAGADO, Prestamo.JUDICIAL)))
    pagos_vig = Pago.objects.filter(anulado=False, agencia__in=agencias_qs)

    por_agencia = {
        ag.id: {
            'agencia': ag, 'activos': 0, 'morosos': 0, 'judiciales': 0, 'pagados': 0,
            'colocado': Decimal('0.00'), 'saldo_cartera': Decimal('0.00'),
            'vencido': Decimal('0.00'), 'mora_pendiente': Decimal('0.00'),
            'recaudado': Decimal('0.00'), 'interes_mora_cobrado': Decimal('0.00'),
            'capital_recuperado': Decimal('0.00'), 'mora_cobrada': Decimal('0.00'),
            'interes_cobrado': Decimal('0.00'), 'boveda': saldo(ag),
        }
        for ag in agencias_qs
    }
    for pg in pagos_vig:
        fila = por_agencia.get(pg.agencia_id)
        if fila:
            fila['recaudado'] += pg.monto
            fila['capital_recuperado'] += pg.capital_pagado
            fila['mora_cobrada'] += pg.mora_pagada
            fila['interes_cobrado'] += pg.interes_pagado
            fila['interes_mora_cobrado'] += pg.interes_pagado + pg.mora_pagada

    for p in prestamos:
        fila = por_agencia[p.agencia_id]
        fila['colocado'] += p.monto
        if p.estado == Prestamo.PAGADO:
            fila['pagados'] += 1
            continue
        ec = sv.estado_cuenta(p, fecha)
        fila['saldo_cartera'] += ec.saldo_cuotas
        fila['vencido'] += ec.deuda_vencida
        fila['mora_pendiente'] += ec.mora_pendiente
        if p.estado == Prestamo.JUDICIAL:
            fila['judiciales'] += 1
        else:
            fila['activos'] += 1
            if ec.es_moroso:
                fila['morosos'] += 1

    filas = list(por_agencia.values())
    for f in filas:
        denom = f['activos'] + f['judiciales']
        f['tasa_morosidad'] = round(((f['morosos'] + f['judiciales']) / denom) * 100, 1) if denom else 0.0

    global_kpis = {
        'colocado': sum((f['colocado'] for f in filas), Decimal('0.00')),
        'saldo_cartera': sum((f['saldo_cartera'] for f in filas), Decimal('0.00')),
        'vencido': sum((f['vencido'] for f in filas), Decimal('0.00')),
        'mora_pendiente': sum((f['mora_pendiente'] for f in filas), Decimal('0.00')),
        'recaudado': sum((f['recaudado'] for f in filas), Decimal('0.00')),
        'interes_mora_cobrado': sum((f['interes_mora_cobrado'] for f in filas), Decimal('0.00')),
        'activos': sum(f['activos'] for f in filas),
        'morosos': sum(f['morosos'] for f in filas),
        'judiciales': sum(f['judiciales'] for f in filas),
        'pagados': sum(f['pagados'] for f in filas),
    }
    for clave in ('capital_recuperado', 'mora_cobrada', 'interes_cobrado', 'boveda'):
        global_kpis[clave] = sum((f[clave] for f in filas), Decimal('0.00'))
    from django.db.models import F, Count, Sum
    intersede = (pagos_vig.exclude(agencia_id=F('prestamo__agencia_id'))
                 .values('agencia__nombre', 'prestamo__agencia__nombre')
                 .annotate(operaciones=Count('id'), total=Sum('monto'))
                 .order_by('agencia__nombre', 'prestamo__agencia__nombre'))
    return render(request, 'prestamos/panel_gerencial.html', {
        'intersede': intersede,
        'filas': filas, 'kpis': global_kpis, 'demo': getattr(settings, 'YAPE_DEMO', False),
    })


@solo_admin
def usuarios_lista(request):
    usuarios = Usuario.objects.select_related('agencia').order_by('agencia__nombre', 'rol', 'username')
    return render(request, 'prestamos/usuarios.html', {'usuarios': usuarios})


@solo_admin
def usuario_nuevo(request):
    form = UsuarioSedeForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        u = form.save(commit=False)
        u.is_staff = u.rol == Usuario.ADMIN
        u.set_password(form.cleaned_data['password'])
        u.save()
        registrar_evento('USUARIO_CREADO', entidad='Usuario', referencia=u.username,
                         detalle=f'Rol {u.rol}, agencia {u.agencia}', request=request)
        messages.success(request, f'Usuario {u.username} creado.')
        return redirect('usuarios_lista')
    return render(request, 'prestamos/usuario_form.html', {'form': form, 'titulo': 'Nuevo usuario de empresa / sede'})


@solo_admin
def usuario_editar(request, pk):
    u_obj = get_object_or_404(Usuario, pk=pk)
    form = UsuarioSedeForm(request.POST or None, instance=u_obj, editor=request.user)
    if request.method == 'POST' and form.is_valid():
        u = form.save(commit=False)
        u.is_staff = u.rol == Usuario.ADMIN
        pw = form.cleaned_data.get('password')
        if pw:
            u.set_password(pw)
        u.save()
        registrar_evento('USUARIO_EDITADO', entidad='Usuario', referencia=u.username,
                         detalle=f'Rol {u.rol}, activo={u.is_active}, cambio_clave={bool(pw)}', request=request)
        messages.success(request, f'Usuario {u.username} actualizado.')
        return redirect('usuarios_lista')
    return render(request, 'prestamos/usuario_form.html', {'form': form, 'titulo': f'Editar usuario: {u_obj.username}'})


@solo_admin
def configuracion_empresa(request):
    config = Configuracion.obtener()
    form = ConfiguracionEmpresaForm(request.POST or None, request.FILES or None, instance=config)
    if request.method == 'POST' and form.is_valid():
        c = form.save()
        registrar_evento('CONFIG_EMPRESA', entidad='Configuracion', referencia=c.ruc,
                         detalle=f'{c.nombre_empresa}, TEA={c.tea}%, Yape={c.yape_numero}', request=request)
        messages.success(request, 'Configuración de empresa, reglas y Yape actualizada.')
        return redirect('configuracion_empresa')
    return render(request, 'prestamos/configuracion_empresa.html', {'form': form})


# ---------------------------------------------------------------- fase 3: seguridad y auditoría

MAX_LOGIN_INTENTOS = 5
MAX_LOGIN_POR_IP = 15
BLOQUEO_SEGUNDOS = 300  # 5 minutos


class LoginSeguroView(auth_views.LoginView):
    template_name = 'prestamos/login.html'

    def _claves(self):
        ip = obtener_ip(self.request)
        user = (self.request.POST.get('username') or '').strip().lower()
        return f'login_fail_user:{user}', f'login_fail_ip:{ip}'

    def post(self, request, *args, **kwargs):
        k_user, k_ip = self._claves()
        if cache.get(k_user, 0) >= MAX_LOGIN_INTENTOS or cache.get(k_ip, 0) >= MAX_LOGIN_POR_IP:
            messages.error(request, 'Cuenta o conexión bloqueada temporalmente por 5 minutos debido a múltiples intentos fallidos.')
            return self.render_to_response(self.get_context_data())
        return super().post(request, *args, **kwargs)

    def form_valid(self, form):
        k_user, _ = self._claves()
        cache.delete(k_user)
        resp = super().form_valid(form)
        registrar_evento('LOGIN_OK', usuario=self.request.user, entidad='Sesion',
                         referencia=self.request.user.username, request=self.request)
        return resp

    def form_invalid(self, form):
        k_user, k_ip = self._claves()
        intentos_u = cache.get(k_user, 0) + 1
        intentos_ip = cache.get(k_ip, 0) + 1
        cache.set(k_user, intentos_u, BLOQUEO_SEGUNDOS)
        cache.set(k_ip, intentos_ip, BLOQUEO_SEGUNDOS)
        registrar_evento('LOGIN_FALLIDO', entidad='Sesion',
                         referencia=(self.request.POST.get('username') or '')[:40],
                         detalle=f'Intento usuario {intentos_u}/{MAX_LOGIN_INTENTOS}, IP {intentos_ip}/{MAX_LOGIN_POR_IP}',
                         request=self.request)
        return super().form_invalid(form)


@solo_admin
def bitacora_lista(request):
    q = (request.GET.get('q') or '').strip()
    accion = (request.GET.get('accion') or '').strip()
    qs = Bitacora.objects.select_related('usuario', 'agencia')
    if q:
        qs = qs.filter(Q(referencia__icontains=q) | Q(detalle__icontains=q) | Q(usuario__username__icontains=q))
    if accion:
        qs = qs.filter(accion=accion)
    acciones = Bitacora.objects.values_list('accion', flat=True).distinct().order_by('accion')
    pagina = Paginator(qs, 50).get_page(request.GET.get('page'))
    return render(request, 'prestamos/bitacora.html', {
        'pagina': pagina, 'q': q, 'accion_sel': accion, 'acciones': acciones,
    })


def healthcheck(request):
    """Endpoint ligero de monitoreo para Render / Railway / balanceadores."""
    with connection.cursor() as cur:
        cur.execute('SELECT 1')
        cur.fetchone()
    return JsonResponse({'status': 'ok', 'fecha_sistema': str(sv.hoy())})


@login_required
def api_reniec_dni(request):
    documento = (request.GET.get('dni') or '').strip()
    try:
        dni = documento_canonico(documento)
    except ValidationError as e:
        return JsonResponse({'ok': False, 'ya_registrado': False, 'mensaje': e.messages[0]})
    if len(dni) != 8:
        return JsonResponse({
            'ok': False, 'ya_registrado': False,
            'mensaje': 'La consulta automática acepta DNI o RUC de persona natural iniciado en 10.',
        })
    existente = _clientes_visibles_en_fecha(
        Cliente.objects.select_related('agencia'), sv.hoy(),
    ).filter(dni=dni).first()
    if existente:
        return JsonResponse({
            'ya_registrado': True,
            'mensaje': f'Este DNI ya está registrado: {existente.nombre_completo} (Agencia {existente.agencia.nombre}).',
        })
    res = consultar_reniec_dni(dni)
    res['ya_registrado'] = False
    return JsonResponse(res)


@login_required
def api_sunat_ruc(request):
    ruc = (request.GET.get('ruc') or '').strip()
    if not ruc.startswith('20'):
        return JsonResponse({'ok': False, 'mensaje': 'Ingrese el RUC de una empresa iniciado en 20.'}, status=400)
    return JsonResponse(consultar_sunat_ruc(ruc))


@login_required
def api_simular_pago(request, pk):
    """Calcula en tiempo real el desglose exacto (Mora -> Interés -> Capital) de un monto antes de cobrar."""
    p = get_object_or_404(_qs_base(), pk=pk)
    try:
        monto = sv.r2(Decimal(request.GET.get('monto') or '0'))
    except Exception:
        return JsonResponse({'ok': False})
    ec = sv.estado_cuenta(p)
    prepago = request.GET.get('prepago') == '1' and getattr(settings, 'YAPE_DEMO', False)
    try:
        lineas, ahorro = finanzas.distribuir(ec, monto, prepago)
    except ValidationError as e:
        return JsonResponse({'ok': False, 'mensaje': _mensaje_error(e),
                             'excede': monto.is_finite() and monto > ec.total_adeudado})
    tot_mora = tot_int = tot_cap = Decimal('0.00')
    congela = False
    cuotas_tocadas = []
    for info, a_mora, a_int, a_cap, nuevo in lineas:
        abono = a_mora + a_int + a_cap
        if not abono:
            continue
        congela |= info.estado == 'VENCIDA'
        cuotas_tocadas.append({
            'numero': info.cuota.numero, 'abono': f'{abono:,.2f}',
            'liquidada': info.total_pendiente - abono - (info.cuota.interes - nuevo) <= 0,
        })
        tot_mora += a_mora
        tot_int += a_int
        tot_cap += a_cap
    saldo_despues = ec.total_adeudado - monto - ahorro
    return JsonResponse({
        'ok': True, 'ahorro': f'{ahorro:,.2f}',
        'mora': f'{tot_mora:,.2f}',
        'interes': f'{tot_int:,.2f}',
        'capital': f'{tot_cap:,.2f}',
        'saldo_despues': f'{saldo_despues:,.2f}',
        'congela_mora': congela,
        'cancela_prestamo': saldo_despues <= Decimal('0.00'),
        'cuotas': cuotas_tocadas,
    })


def error_403(request, exception=None):
    return render(request, 'prestamos/error.html', {
        'codigo': 403, 'titulo': 'Acceso restringido',
        'mensaje': 'No cuenta con permisos para acceder a esta sección.',
    }, status=403)


def error_404(request, exception=None):
    return render(request, 'prestamos/error.html', {
        'codigo': 404, 'titulo': 'Página no encontrada',
        'mensaje': 'El recurso solicitado no existe o fue movido.',
    }, status=404)


def error_500(request):
    return render(request, 'prestamos/error.html', {
        'codigo': 500, 'titulo': 'Error interno del servidor',
        'mensaje': 'Ocurrió un inconveniente inesperado. Intente nuevamente.',
    }, status=500)

