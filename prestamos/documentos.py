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
from .pdf import _construir, _encabezado, _fecha, _soles, NORMAL, SUB


DOCUMENTOS = {
    'solicitud': 'Solicitud de préstamo',
    'evaluacion': 'Evaluación económica declarada',
    'resumen': 'Anexo 1 · Hoja resumen del crédito',
    'cronograma': 'Anexo 2 · Cronograma de pagos',
    'desembolso': 'Anexo 3 · Constancia de desembolso',
    'privacidad': 'Anexo 4 · Información sobre datos personales',
    'origen': 'Anexo 5 · Declaración de origen de fondos',
    'liquidacion': 'Liquidación a la fecha',
    'cancelacion': 'Constancia de no adeudo del préstamo',
}


def condiciones(p):
    inicio = p.fecha_prestamo or p.fecha_solicitada or servicios.hoy()
    plan = servicios.generar_cronograma(p.monto, p.tea, p.plazo_meses, inicio,
                                        p.dias_entre_cuotas, mensual=p.mes_calendario)
    return inicio, plan, finanzas.tcea(p.monto, inicio, plan)


def vista_previa(form, tipo):
    from .expediente import Expediente
    config = form.config
    datos = form.cleaned_data
    p = Prestamo(
        cliente=form.cliente, agencia=form.cliente.agencia, codigo='BORRADOR',
        monto=datos['monto'], plazo_meses=datos['plazo_meses'], tea=config.tea,
        mora_diaria=config.mora_diaria, dias_entre_cuotas=config.dias_entre_cuotas,
        mes_calendario=config.dias_entre_cuotas == 30, tyc_texto=config.condiciones_vigentes,
        fecha_solicitada=datos.get('fecha_prestamo') or servicios.hoy(config),
    )
    if tipo in ('privacidad', 'origen'):
        return crear(p, tipo)
    return Expediente(p, tipo).generar()


def crear(p, tipo):
    if tipo in ('resumen', 'cronograma'):
        from .expediente import Expediente
        return Expediente(p, tipo).generar()
    c = p.cliente
    config = Configuracion.obtener()
    identidad = servicios.empresa_documental(p)
    if identidad.count(' | ') >= 2:
        from copy import copy
        config = copy(config)
        config.nombre_empresa, config.ruc, config.direccion_empresa = identidad.split(' | ', 2)
        config.ruc = config.ruc.removeprefix('RUC ').strip()
    el = _encabezado(config, DOCUMENTOS[tipo])
    def texto(valor):
        el.append(Paragraph(escape(str(valor)), NORMAL))
        el.append(Spacer(1, 2 * mm))

    texto(f'{p.codigo} · {p.agencia} · Emitido al {_fecha(servicios.hoy())}')
    if tipo in ('privacidad', 'origen', 'desembolso'):
        texto('Documento complementario del ejercicio académico. No modifica las cláusulas del contrato de mutuo.')
    texto(f'{c.nombre_completo} · {c.tipo_documento} {c.documento}')
    if c.empresa:
        texto(f'Representación · {c.nombres} {c.apellido_paterno} {c.apellido_materno} · DNI {c.dni_representante}')
        texto(f'Facultades declaradas · {c.poderes or "Por verificar"}')
    if tipo in ('solicitud', 'evaluacion'):
        base, plan, tasa = condiciones(p)
        total = sum(f['monto'] for f in plan)
        texto(f'Capital {_soles(p.monto)} · {p.plazo_meses} cuotas · Fecha base {_fecha(base)}')
        texto(f'TEA fija {p.tea}% · TCEA estimada {tasa}% · Primera cuota {_soles(plan[0]["monto"])}')
        texto(f'Intereses {_soles(total - p.monto)} · Total programado {_soles(total)}')
        texto('Simulación en soles sin seguros, comisiones ni gastos. TCEA según fechas efectivas y base anual de 360 días.')
        if tipo == 'evaluacion':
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
    from .expediente import firmas
    el.append(firmas(p))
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
