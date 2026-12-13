"""Documentos académicos. No emiten comprobantes electrónicos ni certifican firmas."""
from xml.sax.saxutils import escape

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, Spacer

from . import finanzas, servicios
from .models import Configuracion, Prestamo
from .pdf import _construir, _encabezado, _fecha, _soles, _tabla, NORMAL, SUB


DOCUMENTOS = {
    'solicitud': 'Solicitud de préstamo',
    'evaluacion': 'Evaluación económica declarada',
    'resumen': 'Hoja resumen del crédito',
    'origen': 'Declaración de origen de fondos',
    'privacidad': 'Información sobre datos personales',
    'desembolso': 'Constancia de entrega',
    'liquidacion': 'Liquidación a la fecha',
    'cancelacion': 'Constancia de no adeudo del préstamo',
}


def condiciones(p):
    inicio = p.fecha_prestamo or p.fecha_solicitada or servicios.hoy()
    plan = servicios.generar_cronograma(p.monto, p.tea, p.plazo_meses, inicio,
                                        p.dias_entre_cuotas, mensual=p.mes_calendario)
    return inicio, plan, finanzas.tcea(p.monto, inicio, plan)


def vista_previa(form, tipo):
    from .pdf import pdf_contrato
    config = form.config
    datos = form.cleaned_data
    p = Prestamo(
        cliente=form.cliente, agencia=form.cliente.agencia, codigo='BORRADOR',
        monto=datos['monto'], plazo_meses=datos['plazo_meses'], tea=config.tea,
        mora_diaria=config.mora_diaria, dias_entre_cuotas=config.dias_entre_cuotas,
        mes_calendario=config.dias_entre_cuotas == 30, tyc_texto=config.condiciones_vigentes,
        fecha_solicitada=datos.get('fecha_prestamo') or servicios.hoy(config),
    )
    if tipo == 'contrato':
        return pdf_contrato(p)
    if tipo == 'resumen':
        return crear(p, tipo)
    inicio, plan, tasa = condiciones(p)
    el = _encabezado(config, 'CRONOGRAMA PRELIMINAR · BORRADOR')
    el.append(Paragraph(escape(f'{p.cliente.nombre_completo} · {p.cliente.documento} · {p.agencia}'), SUB))
    el.append(Paragraph(f'Fecha base {_fecha(inicio)} · TEA {p.tea}% · TCEA estimada {tasa}% · Base 360 sin gastos adicionales.', NORMAL))
    el.append(Paragraph('Las fechas se confirman al desembolsar. Esta proyección no reserva cupo.', NORMAL))
    el.append(Spacer(1, 4 * mm))
    filas = [['N°', 'Vencimiento', 'Saldo inicial', 'Capital', 'Interés', 'Cuota']]
    for f in plan:
        filas.append([f['numero'], _fecha(f['fecha_vencimiento']), _soles(f['saldo_inicial']),
                      _soles(f['capital']), _soles(f['interes']), _soles(f['monto'])])
    filas.append(['', 'Total', '', _soles(p.monto), _soles(sum(f['interes'] for f in plan)),
                  _soles(sum(f['monto'] for f in plan))])
    el.append(_tabla(filas, [12*mm, 32*mm, 34*mm, 33*mm, 31*mm, 34*mm]))
    return _construir(el)


def crear(p, tipo):
    c = p.cliente
    el = _encabezado(Configuracion.obtener(), DOCUMENTOS[tipo])
    def texto(valor):
        el.append(Paragraph(escape(str(valor)), NORMAL))
        el.append(Spacer(1, 2 * mm))

    texto(f'{p.codigo} · {p.agencia} · Emitido al {_fecha(servicios.hoy())}')
    texto(f'{c.nombre_completo} · {c.tipo_documento} {c.documento}')
    if c.empresa:
        texto(f'Representación · {c.nombres} {c.apellido_paterno} {c.apellido_materno} · DNI {c.dni_representante}')
        texto(f'Facultades declaradas · {c.poderes or "Por verificar"}')
    if tipo in ('resumen', 'solicitud', 'evaluacion'):
        base, plan, tasa = condiciones(p)
        total = sum(f['monto'] for f in plan)
        texto(f'Capital {_soles(p.monto)} · {p.plazo_meses} cuotas · Fecha base {_fecha(base)}')
        texto(f'TEA fija {p.tea}% · TCEA estimada {tasa}% · Primera cuota {_soles(plan[0]["monto"])}')
        texto(f'Intereses {_soles(total - p.monto)} · Total programado {_soles(total)}')
        texto('Simulación en soles sin seguros, comisiones ni gastos. TCEA según fechas efectivas y base anual de 360 días.')
        if tipo == 'resumen':
            texto(f'Mora académica {p.mora_diaria}% diario sobre cuota vencida pendiente. El abono suspende la mora del préstamo desde el día siguiente hasta fin de mes.')
            texto('El adelanto cubre cuotas programadas. El prepago cubre lo exigible e interés devengado y reduce capital desde el último vencimiento, sin penalidad en esta simulación.')
            texto('Plan original estimado antes de prepagos. La entrega se documenta por separado. Conserve el contrato y su copia del cronograma.')
            filas = [['N°', 'Vencimiento', 'Capital', 'Interés', 'Cuota']]
            for f in plan:
                filas.append([f['numero'], _fecha(f['fecha_vencimiento']), _soles(f['capital']),
                              _soles(f['interes']), _soles(f['monto'])])
            el.append(_tabla(filas, [14*mm, 38*mm, 40*mm, 40*mm, 40*mm]))
        elif tipo == 'evaluacion':
            texto(f'Actividad · {c.actividad or "Por declarar"}')
            texto(f'Origen · {c.origen_ingresos or "Por declarar"}')
            if c.margen is not None:
                texto(f'Ingresos {_soles(c.ingresos)} · Gastos y otras deudas {_soles(c.gastos)}')
                texto(f'Margen antes de esta cuota {_soles(c.margen)} · Después de la primera cuota {_soles(c.margen - plan[0]["monto"])}')
            else:
                texto('Faltan ingresos o gastos. No se ha estimado el margen.')
            texto(f'Cupo ocupado hoy {_soles(c.cupo_ocupado)} · Disponible {_soles(c.cupo_disponible)}')
            texto('Verificar sustentos, compromisos y representación. La evaluación requiere revisión humana.')
        else:
            texto(f'Registrada por {p.registrado_por} el {_fecha(p.fecha_registro)}. Estado actual · {p.get_estado_display()}')
            texto('Destino solicitado del crédito _________________________________________')
    elif tipo == 'origen':
        texto(f'Declaro como actividad económica {c.actividad or "________________________"}')
        texto(f'Procedencia declarada de los recursos · {c.origen_ingresos or "________________________"}')
        texto('Documentos de sustento ____________________________________________')
        texto('Declaro que los datos proporcionados son veraces y que puedo justificar su procedencia.')
    elif tipo == 'privacidad':
        texto('Modelo de información para clase. Usar exclusivamente datos ficticios en la cartera.')
        texto('Finalidades · evaluar la solicitud, documentar el préstamo, cobrar cuotas y atender solicitudes. Solo personal autorizado debe acceder a los datos necesarios para su función.')
        texto('El ensayo de Yape emplea nombre y hora del movimiento. Coordinar con el participante y evitar mostrar sus datos a terceros.')
        texto('Antes de uso real, completar identidad y contacto del responsable, base jurídica, destinatarios, transferencias, conservación, consecuencias de no aportar datos y canal de derechos.')
        texto('Puede solicitar acceso, rectificación, cancelación u oposición. La firma acredita entrega informativa y no autoriza publicidad.')
    elif tipo == 'desembolso':
        if not hasattr(p, 'desembolso'):
            raise Http404
        mov = p.desembolso
        texto(f'Efectivo académico entregado {_soles(-mov.monto)} · Movimiento {mov.pk} · Jornada {mov.jornada_id}')
        texto(f'Cajero {mov.usuario} · Fecha de caja {_fecha(mov.jornada.fecha)} · Fecha contractual {_fecha(p.fecha_prestamo)}')
        texto('El titular deja constancia de la recepción simulada del capital.')
    elif tipo == 'liquidacion':
        if p.estado not in (Prestamo.ACTIVO, Prestamo.JUDICIAL):
            raise Http404
        ec = servicios.estado_cuenta(p)
        liquidar = finanzas.liquidacion(ec)
        texto(f'Capital pendiente {_soles(sum(i.capital_pendiente for i in ec.cuotas))} · Mora {_soles(ec.mora_pendiente)}')
        texto(f'Exigible hoy con mora {_soles(ec.a_pagar_hoy)} · Interés del periodo en curso {_soles(finanzas.devengado(ec))}')
        texto(f'Saldo programado {_soles(ec.total_adeudado)} · Interés futuro descontado {_soles(ec.total_adeudado - liquidar)}')
        el.append(Paragraph(f'Liquidación académica de hoy · {_soles(liquidar)}', SUB))
        texto('Interés del periodo prorrateado por días transcurridos. Esta cotización no acredita un pago.')
    elif tipo == 'cancelacion':
        if p.estado != Prestamo.PAGADO or servicios.estado_cuenta(p).total_adeudado:
            raise Http404
        texto('Según la cartera académica, el préstamo identificado en esta constancia tiene saldo cero a la fecha indicada. El documento se refiere únicamente a esta operación.')
        texto('Verificar vigencia ante una eventual anulación del último pago.')
    el.append(Spacer(1, 10*mm))
    texto('______________________________                         ______________________________')
    texto('Titular o representante                                                Responsable de la sede')
    return _construir(el)


@login_required
def documento(request, pk, tipo):
    if tipo not in DOCUMENTOS or not getattr(settings, 'YAPE_DEMO', False):
        raise Http404
    p = get_object_or_404(Prestamo.objects.select_related('cliente', 'agencia'), pk=pk)
    if not request.user.es_admin and p.agencia_id != request.user.agencia_id:
        raise Http404
    resp = HttpResponse(crear(p, tipo), content_type='application/pdf')
    resp['Content-Disposition'] = f'inline; filename="{tipo}-{p.codigo}.pdf"'
    resp['Cache-Control'] = 'private, no-store'
    return resp
