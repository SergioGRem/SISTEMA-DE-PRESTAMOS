"""Generación de PDFs: contrato, cronograma y comprobante de pago."""
import io
from zoneinfo import ZoneInfo
from xml.sax.saxutils import escape

import qrcode
from django.conf import settings
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (Image, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle)

from .models import Configuracion

ESTILOS = getSampleStyleSheet()
NORMAL = ParagraphStyle('n', parent=ESTILOS['Normal'], fontSize=9, leading=12)
CENTRO = ParagraphStyle('c', parent=NORMAL, alignment=TA_CENTER)
TITULO = ParagraphStyle('t', parent=ESTILOS['Title'], fontSize=14, spaceAfter=6)
SUB = ParagraphStyle('s', parent=ESTILOS['Heading3'], fontSize=10, spaceBefore=6, spaceAfter=4)


def _soles(v):
    return f'S/ {v:,.2f}'


def _fecha(d):
    return d.strftime('%d/%m/%Y') if d else '-'


def _tabla(datos, anchos, cabecera=True):
    t = Table(datos, colWidths=anchos, repeatRows=1 if cabecera else 0)
    estilo = [
        ('FONTSIZE', (0, 0), (-1, -1), 8),
        ('FONTNAME',(0,0),(-1,-1),'Helvetica'),
        ('ROWBACKGROUNDS',(0,1),(-1,-1),[colors.white,colors.HexColor('#F1F6F5')]),
        ('LINEBELOW', (0, 0), (-1, -1), 0.3, colors.HexColor('#B8C7C7')),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
    ]
    if cabecera:
        estilo += [('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#214E52')),
                   ('TEXTCOLOR', (0, 0), (-1, 0), colors.white)]
    t.setStyle(TableStyle(estilo))
    return t


def _encabezado(config, titulo):
    return [
        *([Paragraph('<b>DEMOSTRACIÓN ACADÉMICA · EMPRESA FICTICIA</b>', CENTRO)]
          if getattr(settings, 'YAPE_DEMO', False) else []),
        Paragraph(f'<b>{escape(config.nombre_empresa)}</b>', CENTRO),
        Paragraph(f'RUC {escape(config.ruc)} - {escape(config.direccion_empresa)}', CENTRO),
        Spacer(1, 4 * mm),
        Paragraph(escape(titulo), TITULO),
    ]


def _construir(elementos, pagesize=A4, margen=15 * mm):
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=pagesize, leftMargin=margen, rightMargin=margen,
                            topMargin=margen, bottomMargin=margen)
    doc.build(elementos)
    return buf.getvalue()


def pdf_contrato(prestamo):
    from .expediente import Expediente
    return Expediente(prestamo, 'contrato').generar()


def pdf_cronograma(prestamo):
    from .expediente import Expediente
    return Expediente(prestamo, 'cronograma').generar()


def _qr_imagen(texto, tam):
    img = qrcode.make(texto, box_size=4, border=4)
    buf = io.BytesIO()
    img.save(buf, format='PNG')
    buf.seek(0)
    return Image(buf, width=tam, height=tam)


def pdf_comprobante(pago, url_verificacion=''):
    """Ticket de 80 mm de ancho."""
    config = Configuracion.obtener()
    p = pago.prestamo
    ancho = 80 * mm
    chico = ParagraphStyle('ch', parent=NORMAL, fontSize=8, leading=10)
    chico_c = ParagraphStyle('chc', parent=chico, alignment=TA_CENTER)
    el = [
        Paragraph(f'<b>{escape(config.nombre_empresa)}</b>', chico_c),
        Paragraph(f'RUC {escape(config.ruc)}', chico_c),
        Paragraph(f'Cobro en {escape(pago.agencia.nombre)} · {escape(pago.agencia.direccion)}', chico_c),
        Paragraph(f'Sede del préstamo: {escape(pago.prestamo.agencia.nombre)}', chico_c),
        Spacer(1, 2 * mm),
        Paragraph(f'<b>CONSTANCIA DE COBRANZA</b><br/>{escape(pago.numero_comprobante)}', chico_c),
        Spacer(1, 2 * mm),
    ]
    if pago.anulado:
        el.append(Paragraph('<b>*** COMPROBANTE ANULADO ***</b>', chico_c))
        el.append(Spacer(1, 2 * mm))
    el += [
        Paragraph(f'Fecha: {_fecha(pago.fecha)} &nbsp; Registro: {pago.fecha_hora_registro:%d/%m/%Y %H:%M}', chico),
        Paragraph(f'Cliente: {escape(p.cliente.nombre_completo)}', chico),
        Paragraph(f'{p.cliente.tipo_documento}: {escape(p.cliente.documento)} &nbsp; Préstamo: {escape(p.codigo)}', chico),
        Spacer(1, 2 * mm),
    ]
    filas = [['Cuota', 'Mora', 'Interés', 'Capital', 'Total']]
    for d in pago.detalles.select_related('cuota'):
        filas.append([d.cuota.numero, f'{d.mora:.2f}', f'{d.interes:.2f}', f'{d.capital:.2f}', f'{d.total:.2f}'])
    t = Table(filas, colWidths=[10 * mm, 13 * mm, 14 * mm, 14 * mm, 15 * mm])
    t.setStyle(TableStyle([('FONTSIZE', (0, 0), (-1, -1), 7), ('ALIGN', (1, 0), (-1, -1), 'RIGHT'),
                           ('LINEBELOW', (0, 0), (-1, 0), 0.5, colors.black)]))
    el.append(t)
    el.append(Spacer(1, 2 * mm))
    lineas = [f'<b>TOTAL PAGADO: {_soles(pago.monto)}</b>', f'Medio de pago: {pago.get_medio_display()}']
    if pago.importe_real_demo:
        lineas[0] = f'<b>DEMOSTRACIÓN · Yape real: {_soles(pago.cobrado)}</b>'
        lineas.append(f'Aplicado a cartera académica: {_soles(pago.monto)}')
    if pago.prepago:
        lineas.append(f'Prepago · Interés descontado: {_soles(pago.ahorro_interes)}')
    if pago.medio == 'EFECTIVO':
        lineas += [f'Recibido: {_soles(pago.monto_recibido or 0)}', f'Vuelto: {_soles(pago.vuelto or 0)}']
    else:
        if pago.banco:
            lineas.append(f'Banco: {escape(pago.banco)}')
        lineas.append(f'N° operación: {escape(pago.numero_operacion)}')
    lineas.append(f'Saldo pendiente: {_soles(pago.saldo_despues)}')
    if pago.anulado:
        lineas.append(f'<b>ANULADO:</b> {escape(pago.motivo_anulacion)}')
    elif p.estado == 'PAGADO' and pago.saldo_despues <= 0:
        lineas.append('<b>PRÉSTAMO CANCELADO</b>')
    for ln in lineas:
        el.append(Paragraph(ln, chico))
    el.append(Paragraph(f'Atendido por: {escape(str(pago.usuario))}', chico))
    el.append(Spacer(1, 2 * mm))
    if url_verificacion:
        el.append(_qr_imagen(url_verificacion, 32 * mm))
    el.append(Paragraph('Conserve este comprobante. Gracias por su pago.', chico_c))
    alto = (134 + 6 * len(filas)) * mm
    return _construir(el, pagesize=(ancho, alto), margen=4 * mm)


def pdf_cierre_caja(fecha, agencia, resumen, por_cajero, pagos, emitido_por, jornada=None, firma_gerente=None):
    """Reporte oficial de Arqueo / Cierre de Caja Diario en formato A4."""
    config = Configuracion.obtener()
    nombre_sede = agencia.nombre if agencia else 'CONSOLIDADO TODAS LAS AGENCIAS'
    el = _encabezado(config, f'ARQUEO / CIERRE DE CAJA DIARIO - {nombre_sede}')
    el.append(Paragraph(f'Fecha de caja: <b>{_fecha(fecha)}</b> &nbsp; | &nbsp; Emitido por: <b>{escape(str(emitido_por))}</b>', CENTRO))
    el.append(Spacer(1, 4 * mm))

    if jornada:
        el.append(Paragraph('Acta de arqueo aprobada · '+str(jornada.pk), SUB))
        el.append(_tabla([['Fondo inicial','Esperado','Contado','Diferencia'],
                          [_soles(jornada.inicial),_soles(jornada.esperado),_soles(jornada.contado),_soles(jornada.diferencia)]],[43*mm]*4))
        el.append(Paragraph('Origen del fondo: '+escape(jornada.origen),NORMAL))
        if jornada.desglose:
            el.append(Paragraph('Conteo · ' + ' / '.join(
                f'{n} × S/ {v}' for v, n in jornada.desglose.items()), NORMAL))
        if jornada.observacion:
            el.append(Paragraph('Observación · ' + escape(jornada.observacion), NORMAL))
        for mov in jornada.movimientos.all():
            el.append(Paragraph(escape(mov.motivo)+' · '+_soles(mov.monto), NORMAL))
    if resumen['demo']:
        el.append(Paragraph('Arqueo académico · Importes aplicados a los préstamos', SUB))
        el.append(Paragraph(
            f"Yape real registrado por separado: {_soles(resumen['yape_real'])}. "
            f"De ese importe, {_soles(resumen['yape_real_anulado'])} corresponde a aplicaciones anuladas. "
            "La anulación académica no acredita una devolución.", NORMAL))
    el.append(Paragraph('Resumen por medio de pago (pagos vigentes)', SUB))
    el.append(_tabla([
        ['Medio de pago', 'Operaciones', 'Monto recaudado'],
        ['Efectivo en ventanilla', resumen['n_efectivo'], _soles(resumen['efectivo'])],
        ['Yape académico' if resumen['demo'] else 'Yape', resumen['n_yape'], _soles(resumen['yape'])],
        ['Transferencia bancaria', resumen['n_transferencia'], _soles(resumen['transferencia'])],
        ['TOTAL RECAUDADO', resumen['n_total'], _soles(resumen['total'])],
    ], [70 * mm, 40 * mm, 60 * mm]))

    el.append(Paragraph('Recaudación por cajero', SUB))
    filas_caj = [['Cajero / Usuario', 'Efectivo', 'Yape', 'Transferencia', 'Total']]
    for r in por_cajero:
        filas_caj.append([r['usuario'], _soles(r['efectivo']), _soles(r['yape']),
                          _soles(r['transferencia']), _soles(r['total'])])
    if len(filas_caj) == 1:
        filas_caj.append(['Sin movimientos', '-', '-', '-', _soles(0)])
    el.append(_tabla(filas_caj, [60 * mm, 27 * mm, 27 * mm, 28 * mm, 28 * mm]))

    el.append(Paragraph('Detalle de comprobantes del día', SUB))
    filas_det = [['Comprobante', 'Préstamo', 'Cliente', 'Medio / Op.', 'Cajero', 'Estado', 'Monto']]
    for pg in pagos:
        op = pg.get_medio_display() + (f' ({pg.numero_operacion})' if pg.numero_operacion else '')
        filas_det.append([
            pg.numero_comprobante, pg.prestamo.codigo, pg.prestamo.cliente.nombre_completo[:26],
            op, str(pg.usuario)[:18], 'ANULADO' if pg.anulado else 'VIGENTE', _soles(pg.monto),
        ])
    if len(filas_det) == 1:
        filas_det.append(['-', '-', 'Sin pagos registrados en la fecha', '-', '-', '-', _soles(0)])
    el.append(_tabla(filas_det, [26 * mm, 22 * mm, 44 * mm, 30 * mm, 22 * mm, 16 * mm, 20 * mm]))

    el.append(Spacer(1, 14 * mm))
    if jornada:
        firmantes = [[Image(io.BytesIO(bytes(jornada.firma_caja)),width=40*mm,height=18*mm,kind='proportional'),
                      Image(io.BytesIO(firma_gerente),width=40*mm,height=18*mm,kind='proportional')],
                     [str(jornada.responsable), str(jornada.gerente)],
                     ['Responsable · '+jornada.rendido.astimezone(ZoneInfo('America/Lima')).strftime('%d/%m/%Y %H:%M'),
                      'Gerencia · '+jornada.aprobado.astimezone(ZoneInfo('America/Lima')).strftime('%d/%m/%Y %H:%M')]]
        el.append(_tabla(firmantes,[85*mm,85*mm],cabecera=False))
        return _construir(el)
    firmas = Table([
        ['______________________________', '______________________________'],
        ['Firma Cajero Responsable', 'V°B° Gerente de Agencia'],
    ], colWidths=[90 * mm, 90 * mm])
    firmas.setStyle(TableStyle([('ALIGN', (0, 0), (-1, -1), 'CENTER'), ('FONTSIZE', (0, 0), (-1, -1), 8)]))
    el.append(firmas)
    return _construir(el)

