"""Generación de PDFs: contrato, cronograma y comprobante de pago."""
import io
from decimal import Decimal
from zoneinfo import ZoneInfo
from xml.sax.saxutils import escape

import qrcode
from django.conf import settings
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (Image, KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle)

from .models import Configuracion
from .montos import soles_en_letras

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
        *([Paragraph('<b>DOCUMENTO DE REFERENCIA · SIN VALOR COMERCIAL</b>', CENTRO)]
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
    """Constancia interna de cobranza en formato térmico de 80 mm."""
    emisor = pago.emisor
    p = pago.prestamo
    ancho = 80 * mm
    chico = ParagraphStyle('ch', parent=NORMAL, fontSize=8, leading=10)
    chico_c = ParagraphStyle('chc', parent=chico, alignment=TA_CENTER)
    el = [
        Paragraph(f'<b>{escape(emisor["nombre_empresa"])}</b>', chico_c),
        Paragraph(f'RUC {escape(emisor["ruc"])}', chico_c),
        Paragraph(escape(emisor.get('direccion', '')), chico_c),
        Paragraph(f'Punto de cobranza: {escape(pago.agencia.nombre)} · {escape(pago.agencia.direccion)}', chico_c),
        Spacer(1, 2 * mm),
        Paragraph(f'<b>RECIBO DE PAGO DE PRÉSTAMO</b><br/>N.º interno {escape(pago.numero_comprobante)}', chico_c),
        Paragraph('Documento interno · No es una boleta ni factura electrónica de SUNAT', chico_c),
        Spacer(1, 2 * mm),
    ]
    if pago.anulado:
        el.append(Paragraph('<b>*** COMPROBANTE ANULADO ***</b>', chico_c))
        el.append(Spacer(1, 2 * mm))
    el += [
        Paragraph(f'Emisión: {_fecha(pago.fecha)} {pago.fecha_hora_registro:%H:%M:%S}', chico),
        Paragraph(f'Cliente: {escape(p.cliente.nombre_completo)}', chico),
        Paragraph(f'{p.cliente.tipo_documento}: {escape(p.cliente.documento)}', chico),
        Paragraph(f'Dirección: {escape(p.cliente.direccion)}', chico),
        Paragraph(f'Préstamo: {escape(p.codigo)} · Agencia: {escape(p.agencia.nombre)}', chico),
        Paragraph('Concepto: Abono a préstamo', chico),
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
    etiqueta_total = ('Importe aplicado al préstamo'
                      if pago.medio == 'EFECTIVO' or pago.importe_real_demo else 'Total recibido')
    lineas = [f'<b>{etiqueta_total}: {_soles(pago.monto)}</b>',
              f'Son: {escape(soles_en_letras(pago.monto))}',
              f'Medio de pago: {pago.get_medio_display()}']
    if pago.prepago:
        lineas.append(f'Prepago · Interés descontado: {_soles(pago.ahorro_interes)}')
    if pago.medio == 'EFECTIVO':
        lineas += [f'Efectivo recibido: {_soles(pago.efectivo_neto)}']
        if pago.redondeo_efectivo > 0:
            lineas.append(f'Redondeo a favor del cliente: {_soles(pago.redondeo_efectivo)}')
        if pago.monto_recibido is not None:
            lineas += [f'Entregó: {_soles(pago.monto_recibido)}', f'Vuelto: {_soles(pago.vuelto or 0)}']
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
        el.append(Paragraph('QR de verificación interna. No es el QR tributario de SUNAT.', chico_c))
    el.append(Paragraph('Esta constancia no reemplaza el comprobante tributario que corresponda.', chico_c))
    alto = (134 + 6 * len(filas)) * mm
    return _construir(el, pagesize=(ancho, alto), margen=4 * mm)


def pdf_modelo_cpe(pago, tipo, url_verificacion=''):
    """Representación térmica de boleta/factura asociada al pago del préstamo."""
    if tipo not in ('boleta', 'factura'):
        raise ValueError('Tipo de comprobante de muestra inválido.')
    emisor = pago.emisor
    cliente = pago.prestamo.cliente
    ancho = 80 * mm
    mono = ParagraphStyle('modelo_mono', parent=NORMAL, fontName='Courier', fontSize=7.2, leading=9)
    mono_c = ParagraphStyle('modelo_mono_c', parent=mono, alignment=TA_CENTER)
    mono_r = ParagraphStyle('modelo_mono_r', parent=mono, alignment=2)
    titulo = 'BOLETA DE VENTA' if tipo == 'boleta' else 'FACTURA'
    clase = 'DNI' if tipo == 'boleta' else 'RUC'
    doc_cliente = cliente.dni if tipo == 'boleta' else (cliente.documento if cliente.tipo_documento == 'RUC' else '')
    nombre = cliente.nombre_completo
    if tipo == 'factura' and cliente.tipo_documento != 'RUC':
        nombre = ''
    el = [
        Paragraph(f'<b>{escape(emisor["nombre_empresa"])}</b>', mono_c),
        Paragraph(f'RUC {escape(emisor["ruc"])}', mono_c),
        Paragraph(escape(emisor.get('direccion', '')), mono_c),
        Paragraph(f'{escape(pago.agencia.nombre)} · {escape(pago.agencia.direccion)}', mono_c),
        Spacer(1, 2 * mm),
        Paragraph(f'<b>{titulo}</b>', mono_c),
        Paragraph(f'Referencia de pago: {escape(pago.numero_comprobante)}', mono_c),
        Spacer(1, 2 * mm),
        Paragraph(f'F. emisión: {pago.fecha:%d/%m/%Y} {pago.fecha_hora_registro:%H:%M}', mono),
        Paragraph(f'Cliente: {escape(nombre)}', mono),
        Paragraph(f'{clase}: {escape(doc_cliente or "No registrado")}', mono),
        Paragraph(f'Dirección: {escape(cliente.direccion or "—")}', mono),
        Paragraph(f'Préstamo: {escape(pago.prestamo.codigo)}', mono),
        Paragraph('-' * 48, mono_c),
        Paragraph('<b>DETALLE DEL PAGO</b>', mono),
    ]
    detalles = list(pago.detalles.select_related('cuota').all())
    if detalles:
        for d in detalles:
            el.append(Paragraph(
                f'Cuota {d.cuota.numero}: capital {_soles(d.capital)} · interés {_soles(d.interes)} · mora {_soles(d.mora)}',
                mono,
            ))
    else:
        el.append(Paragraph('Abono a préstamo', mono))
    el.extend([
        Paragraph('-' * 48, mono_c),
        Paragraph(f'Capital abonado: {escape(_soles(pago.capital_pagado))}', mono_r),
        Paragraph(f'Interés: {escape(_soles(pago.interes_pagado))}', mono_r),
        Paragraph(f'Mora: {escape(_soles(pago.mora_pagada))}', mono_r),
        Paragraph(f'<b>TOTAL APLICADO: {escape(_soles(pago.monto))}</b>', mono_r),
        Paragraph(f'Son: {escape(soles_en_letras(pago.monto))}', mono),
        Paragraph(f'Medio de pago: {escape(pago.get_medio_display())}', mono),
        Paragraph(f'Atendido por: {escape(str(pago.usuario))}', mono),
    ])
    if pago.numero_operacion:
        el.append(Paragraph(f'N.º de operación: {escape(pago.numero_operacion)}', mono))
    if pago.anulado:
        el.append(Paragraph('<b>PAGO ANULADO EN EL SISTEMA</b>', mono_c))
    if url_verificacion:
        el.extend([Spacer(1, 2 * mm), _qr_imagen(url_verificacion, 27 * mm),
                   Paragraph('QR de consulta interna del pago', mono_c)])
    alto = (100 + 5 * len(detalles)) * mm
    return _construir(el, pagesize=(ancho, alto), margen=4 * mm)


def pdf_cierre_caja(fecha, agencia, resumen, por_cajero, pagos, emitido_por, jornada=None,
                    firma_empresa=None, firmante_empresa=None):
    """Arqueo diario con resumen financiero y firmas legibles para archivo e impresión."""
    config = Configuracion.obtener()
    nombre_sede = agencia.nombre if agencia else 'CONSOLIDADO TODAS LAS AGENCIAS'
    el = _encabezado(config, 'ACTA DE ARQUEO Y CIERRE DE CAJA' if jornada else 'REPORTE DIARIO DE CAJA')
    el.append(Paragraph(f'<b>{escape(nombre_sede)}</b> &nbsp; · &nbsp; {_fecha(fecha)}', CENTRO))
    el.append(Paragraph(f'Emitido por {escape(str(emitido_por))}', CENTRO))
    el.append(Spacer(1, 5 * mm))

    if jornada:
        verde = colors.HexColor('#176B48')
        claro = colors.HexColor('#EAF5EF')
        meta = Table([
            [Paragraph('<b>ACTA Nº</b>', NORMAL), str(jornada.pk),
             Paragraph('<b>ESTADO</b>', NORMAL), Paragraph('<font color="#176B48"><b>CIERRE APROBADO</b></font>', NORMAL)],
            [Paragraph('<b>RESPONSABLE</b>', NORMAL), escape(str(jornada.responsable)),
             Paragraph('<b>GERENCIA</b>', NORMAL), escape(str(jornada.gerente or '—'))],
        ], colWidths=[31*mm, 59*mm, 28*mm, 62*mm])
        meta.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#F4F7FA')),
            ('BOX', (0, 0), (-1, -1), .7, colors.HexColor('#CFD8E3')),
            ('INNERGRID', (0, 0), (-1, -1), .35, colors.HexColor('#D7DEE7')),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('LEFTPADDING', (0, 0), (-1, -1), 7), ('RIGHTPADDING', (0, 0), (-1, -1), 7),
            ('TOPPADDING', (0, 0), (-1, -1), 7), ('BOTTOMPADDING', (0, 0), (-1, -1), 7),
        ]))
        el.append(meta)
        el.append(Spacer(1, 4 * mm))
        el.append(Paragraph('CUADRE DE EFECTIVO', SUB))
        cuadre = Table([
            ['Fondo inicial', 'Esperado al cierre', 'Conteo físico', 'Diferencia'],
            [_soles(jornada.inicial), _soles(jornada.esperado), _soles(jornada.contado), _soles(jornada.diferencia)],
        ], colWidths=[45*mm]*4, rowHeights=[8*mm, 13*mm])
        cuadre.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#20334D')),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
            ('BACKGROUND', (0, 1), (-1, 1), claro),
            ('TEXTCOLOR', (3, 1), (3, 1), verde if jornada.diferencia == 0 else colors.HexColor('#B42318')),
            ('FONTNAME', (0, 1), (-1, 1), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, 0), 8), ('FONTSIZE', (0, 1), (-1, 1), 11),
            ('ALIGN', (0, 0), (-1, -1), 'CENTER'), ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('BOX', (0, 0), (-1, -1), .7, colors.HexColor('#CFD8E3')),
            ('INNERGRID', (0, 0), (-1, -1), .35, colors.HexColor('#CFD8E3')),
        ]))
        el.append(cuadre)
        el.append(Spacer(1, 3 * mm))
        el.append(Paragraph('<b>Procedencia del fondo:</b> ' + escape(jornada.origen), NORMAL))
        if jornada.desglose:
            filas_conteo = [['Denominación', 'Unidades', 'Subtotal']]
            for valor, unidades in jornada.desglose.items():
                filas_conteo.append([f'S/ {valor}', unidades, _soles(Decimal(valor) * unidades)])
            el.append(Paragraph('Conteo por denominación', SUB))
            el.append(_tabla(filas_conteo, [55*mm, 45*mm, 55*mm]))
        if jornada.observacion:
            el.append(Paragraph('<b>Observación:</b> ' + escape(jornada.observacion), NORMAL))
        movimientos = list(jornada.movimientos.select_related('usuario').all())
        if movimientos:
            el.append(Paragraph('Movimientos de caja', SUB))
            filas_mov = [['Movimiento', 'Registrado por', 'Importe']]
            filas_mov.extend([[escape(m.motivo), escape(str(m.usuario)), _soles(m.monto)] for m in movimientos])
            el.append(_tabla(filas_mov, [88*mm, 48*mm, 44*mm]))
        el.append(Spacer(1, 3 * mm))
    if resumen['demo']:
        el.append(Paragraph('Importes aplicados a préstamos', SUB))
        el.append(Paragraph(
            f"Yape real registrado por separado: {_soles(resumen['yape_real'])}. "
            f"De ese importe, {_soles(resumen['yape_real_anulado'])} corresponde a aplicaciones anuladas. "
            "La anulación del registro no acredita la devolución del dinero.", NORMAL))
    el.append(Paragraph('RESUMEN POR MEDIO DE PAGO', SUB))
    el.append(_tabla([
        ['Medio de pago', 'Operaciones', 'Monto recaudado'],
        ['Efectivo en ventanilla', resumen['n_efectivo'], _soles(resumen['efectivo'])],
        ['Redondeo a favor de clientes', '', _soles(resumen.get('redondeo_efectivo', 0))],
        ['Yape', resumen['n_yape'], _soles(resumen['yape'])],
        ['Transferencia bancaria', resumen['n_transferencia'], _soles(resumen['transferencia'])],
        ['TOTAL RECAUDADO', resumen['n_total'], _soles(resumen['total'])],
    ], [70 * mm, 40 * mm, 60 * mm]))

    el.append(Paragraph('RECAUDACIÓN POR CAJERO', SUB))
    filas_caj = [['Cajero / Usuario', 'Efectivo', 'Yape', 'Transferencia', 'Total']]
    for r in por_cajero:
        filas_caj.append([r['usuario'], _soles(r['efectivo']), _soles(r['yape']),
                          _soles(r['transferencia']), _soles(r['total'])])
    if len(filas_caj) == 1:
        filas_caj.append(['Sin movimientos', '-', '-', '-', _soles(0)])
    el.append(_tabla(filas_caj, [60 * mm, 27 * mm, 27 * mm, 28 * mm, 28 * mm]))

    el.append(Paragraph('DETALLE DE COMPROBANTES', SUB))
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

    if jornada:
        el.append(Spacer(1, 6 * mm))
        el.append(Paragraph('FIRMAS DE RESPONSABILIDAD', SUB))
        hora_caja = jornada.rendido.astimezone(ZoneInfo('America/Lima')).strftime('%d/%m/%Y %H:%M')
        firma_caja = (Image(io.BytesIO(bytes(jornada.firma_caja)), width=48*mm, height=18*mm, kind='proportional')
                      if jornada.firma_caja else Paragraph('Firma no disponible', CENTRO))
        firma_empresa_img = (Image(io.BytesIO(firma_empresa), width=48*mm, height=18*mm, kind='proportional')
                             if firma_empresa else Paragraph('Firma no disponible', CENTRO))

        def bloque_firma(rol, firma, persona, leyenda):
            bloque = Table([
                [Paragraph(f'<b>{rol}</b>', CENTRO)], [firma],
                [Paragraph(f'<b>{escape(str(persona))}</b>', CENTRO)],
                [Paragraph(leyenda, CENTRO)],
            ], colWidths=[85*mm], rowHeights=[8*mm, 23*mm, 8*mm, 8*mm])
            bloque.setStyle(TableStyle([
                ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#20334D')),
                ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
                ('BACKGROUND', (0, 1), (-1, -1), colors.HexColor('#F8FAFC')),
                ('BOX', (0, 0), (-1, -1), .7, colors.HexColor('#CFD8E3')),
                ('LINEABOVE', (0, 2), (-1, 2), .6, colors.HexColor('#78909C')),
                ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                ('LEFTPADDING', (0, 0), (-1, -1), 6), ('RIGHTPADDING', (0, 0), (-1, -1), 6),
            ]))
            return bloque

        firmas = Table([[
            bloque_firma('CAJERO RESPONSABLE', firma_caja, jornada.responsable,
                         f'Firma registrada · {hora_caja}'),
            bloque_firma('REPRESENTANTE AUTORIZADO DE LA EMPRESA', firma_empresa_img,
                         firmante_empresa or '—', 'Firma autorizada de la empresa'),
        ]], colWidths=[90*mm, 90*mm])
        firmas.setStyle(TableStyle([
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('LEFTPADDING', (0, 0), (-1, -1), 2), ('RIGHTPADDING', (0, 0), (-1, -1), 2),
        ]))
        el.append(KeepTogether([firmas]))
        return _construir(el)
    firmas = Table([
        ['______________________________', '______________________________'],
        ['Firma Cajero Responsable', 'V°B° Gerente de Agencia'],
    ], colWidths=[90 * mm, 90 * mm])
    firmas.setStyle(TableStyle([('ALIGN', (0, 0), (-1, -1), 'CENTER'), ('FONTSIZE', (0, 0), (-1, -1), 8)]))
    el.append(firmas)
    return _construir(el)

