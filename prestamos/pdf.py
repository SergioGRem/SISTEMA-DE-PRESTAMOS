"""Generación de PDFs: contrato, cronograma y comprobante de pago."""
import io
from zoneinfo import ZoneInfo
from xml.sax.saxutils import escape

import qrcode
from django.conf import settings
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (Image, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle)

from .models import Configuracion
from .servicios import estado_cuenta

ESTILOS = getSampleStyleSheet()
NORMAL = ParagraphStyle('n', parent=ESTILOS['Normal'], fontSize=9, leading=12)
JUST = ParagraphStyle('j', parent=NORMAL, alignment=TA_JUSTIFY)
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


def _tabla_cronograma(prestamo):
    filas = [['N°', 'Vencimiento', 'Saldo capital', 'Capital', 'Interés', 'Cuota']]
    for c in prestamo.cuotas.all():
        filas.append([c.numero, _fecha(c.fecha_vencimiento), _soles(c.saldo_inicial),
                      _soles(c.capital), _soles(c.interes), _soles(c.monto)])
    t = _tabla(filas, [12 * mm, 28 * mm, 34 * mm, 30 * mm, 30 * mm, 30 * mm])
    t.setStyle(TableStyle([('ALIGN', (2, 1), (-1, -1), 'RIGHT')]))
    return t


def _datos_prestamo(prestamo):
    c = prestamo.cliente
    cuota = prestamo.cuota_fija
    fecha = prestamo.fecha_prestamo or prestamo.fecha_solicitada
    if prestamo.estado == prestamo.PENDIENTE:
        from .documentos import condiciones
        fecha, plan, _ = condiciones(prestamo)
        cuota = plan[0]['monto']
        total_int = sum(f['interes'] for f in plan)
    else:
        total_int = sum(x.interes for x in prestamo.cuotas.all()) if cuota is not None else None
    def celda(valor):
        return Paragraph(escape(str(valor)), ParagraphStyle('dato', parent=NORMAL, fontSize=8, leading=10))
    return _tabla([
        ['Cliente', celda(c.nombre_completo), c.tipo_documento, c.documento],
        ['Dirección', celda(c.direccion), 'Celular', c.celular],
        ['Préstamo', prestamo.codigo, 'Agencia', prestamo.agencia.nombre],
        ['Monto', _soles(prestamo.monto), 'Fecha base', _fecha(fecha)],
        ['Plazo', (f'{prestamo.plazo_meses} cuotas mensuales' if prestamo.mes_calendario else f'{prestamo.plazo_meses} cuotas cada {prestamo.dias_entre_cuotas} días'),
         'TEA', f'{prestamo.tea}%'],
        ['Primera cuota', _soles(cuota) if cuota is not None else 'Ver cronograma', 'Total intereses', _soles(total_int) if total_int is not None else 'Ver cronograma'],
        ['Mora', f'{prestamo.mora_diaria}% diario sobre lo vencido', '', ''],
    ], [25 * mm, 70 * mm, 28 * mm, 57 * mm], cabecera=False)


def pdf_contrato(prestamo):
    config = Configuracion.obtener()
    c = prestamo.cliente
    titulo = f'CONTRATO DE MUTUO DINERARIO N° {prestamo.codigo}' if prestamo.pk else 'CONTRATO DE MUTUO DINERARIO · BORRADOR'
    el = _encabezado(config, titulo)
    if not prestamo.pk:
        el.append(Paragraph('Vista previa sin aceptación, firma ni desembolso. Verifique los datos y las fechas antes de registrar la solicitud.', SUB))
    el.append(Paragraph(
        f'Conste por el presente documento el contrato de préstamo que celebran, de una parte, '
        f'<b>{escape(config.nombre_empresa)}</b>, con RUC {escape(config.ruc)}, a través de su agencia '
        f'<b>{escape(prestamo.agencia.nombre)}</b>, representada por su gerente '
        f'<b>{escape(str(prestamo.gerente_firmante or "________________"))}</b>, a quien se denominará LA EMPRESA; '
        f'y de la otra parte <b>{escape(c.nombre_completo)}</b>, con {c.tipo_documento} <b>{escape(c.documento)}</b>, '
        f'{("representada por " + escape(c.nombres + " " + c.apellido_paterno + " " + c.apellido_materno) + ", DNI " + c.dni_representante + ", ") if c.dni_representante else ""}'
        f'con domicilio en {escape(c.direccion)}, a quien se denominará EL CLIENTE, '
        f'en los términos siguientes:', JUST))
    el.append(Paragraph('Condiciones del préstamo', SUB))
    el.append(_datos_prestamo(prestamo))
    if getattr(settings, 'YAPE_DEMO', False):
        from .documentos import condiciones
        base, plan, tasa = condiciones(prestamo)
        total = sum(f['monto'] for f in plan)
        el.append(Paragraph(
            f'Fecha base {_fecha(base)} · TCEA estimada {tasa}% · Total programado {_soles(total)}. '
            'Flujos en soles, base 360, sin seguros, comisiones ni gastos. Revisar la hoja resumen antes de firmar.', NORMAL))
        el.append(Paragraph('Condiciones específicas del ejercicio académico', SUB))
        for texto in (
            'La firma documenta la aprobación. La entrega simulada se acredita por constancia independiente y activa el cronograma. Cada parte conserva un ejemplar.',
            'El límite conjunto es S/ 10 000 por titular. Cada préstamo pendiente, activo o judicial reserva todo su importe hasta su rechazo o cancelación total.',
            'La imputación sigue el orden de vencimiento y cubre mora, interés y capital. La tasa de mora es un supuesto didáctico. El abono vencido suspende la mora desde el día siguiente hasta fin de mes.',
            'El adelanto paga cuotas programadas. El prepago a capital cubre lo exigible y el interés devengado, reduce el plazo y descuenta intereses futuros sin penalidad.',
            'Se admiten efectivo, transferencia y Yape académicos. En Yape solo se recibe S/ 1 real por operación. La aplicación académica se muestra por separado y no acredita una deuda real.',
            'Las condiciones se conservan con el expediente. Revisar los datos de contacto, el origen declarado de los recursos y la información de privacidad. No se suscribe pagaré ni se autoriza intermediación en esta simulación.',
        ):
            el.append(Paragraph(texto, JUST))
    el.append(Paragraph('Términos y Condiciones', SUB))
    texto_tyc = prestamo.tyc_texto or config.terminos_condiciones or ''
    for parrafo in texto_tyc.split('\n'):
        if parrafo.strip():
            el.append(Paragraph(escape(parrafo.strip()), JUST))
    if prestamo.fecha_tyc:
        el.append(Spacer(1, 2 * mm))
        el.append(Paragraph(
            f'EL CLIENTE aceptó los Términos y Condiciones el {prestamo.fecha_tyc:%d/%m/%Y %H:%M}.', NORMAL))
    if prestamo.pk and prestamo.cuotas.exists():
        el.append(Paragraph('Cronograma de pagos', SUB))
        el.append(_tabla_cronograma(prestamo))

    if prestamo.estado == prestamo.PENDIENTE:
        from .servicios import generar_cronograma, hoy
        base = prestamo.fecha_solicitada or hoy()
        el.append(Paragraph('Cronograma propuesto al '+_fecha(base)+' · revisar al suscribir', SUB))
        filas = [['Cuota','Vencimiento','Capital','Interés','Total']]
        for fila in generar_cronograma(prestamo.monto,prestamo.tea,prestamo.plazo_meses,base,
                                       prestamo.dias_entre_cuotas,mensual=prestamo.mes_calendario):
            filas.append([fila['numero'],_fecha(fila['fecha_vencimiento']),_soles(fila['capital']),_soles(fila['interes']),_soles(fila['monto'])])
        el.append(_tabla(filas,[17*mm,38*mm,38*mm,38*mm,38*mm]))
    el.append(Spacer(1, 12 * mm))
    firma_gerente = ''
    g = prestamo.gerente_firmante
    archivo_firma = prestamo.firma_snapshot if prestamo.firma_snapshot else (g.firma if g and g.firma else None)
    if archivo_firma:
        try:
            archivo_firma.open('rb')
            firma_bytes = io.BytesIO(archivo_firma.read())
            archivo_firma.close()
            firma_gerente = Image(firma_bytes, width=45 * mm, height=18 * mm, kind='proportional')
        except Exception:
            firma_gerente = ''
    firmas = Table([
        [firma_gerente, ''],
        ['______________________________', '______________________________'],
        [f'{g or "Gerente"}', c.nombre_completo],
        [f'Gerente - Agencia {prestamo.agencia.nombre}', f'{c.tipo_documento} {c.documento}'],
        [config.nombre_empresa, 'EL CLIENTE'],
    ], colWidths=[90 * mm, 90 * mm])
    firmas.setStyle(TableStyle([('ALIGN', (0, 0), (-1, -1), 'CENTER'),
                                ('FONTSIZE', (0, 0), (-1, -1), 8),
                                ('VALIGN', (0, 0), (-1, 0), 'BOTTOM')]))
    el.append(firmas)
    if prestamo.fecha_firma:
        el.append(Spacer(1, 3 * mm))
        el.append(Paragraph(f'Firmado por gerente el {prestamo.fecha_firma:%d/%m/%Y %H:%M}.', CENTRO))
    return _construir(el)


def pdf_cronograma(prestamo):
    config = Configuracion.obtener()
    el = _encabezado(config, f'CRONOGRAMA DE PAGOS - {prestamo.codigo}')
    el.append(_datos_prestamo(prestamo))
    el.append(Spacer(1, 4 * mm))
    if prestamo.pagos.filter(prepago=True, anulado=False).exists():
        el.append(Paragraph('Saldo pendiente después de prepagos · Sin mora', SUB))
        filas = [['N°', 'Vencimiento', 'Capital', 'Interés', 'Cuota pendiente']]
        for i in estado_cuenta(prestamo).cuotas:
            filas.append([i.cuota.numero, _fecha(i.cuota.fecha_vencimiento), _soles(i.capital_pendiente),
                          _soles(i.interes_pendiente), _soles(i.pendiente)])
        el.append(_tabla(filas, [12*mm, 38*mm, 40*mm, 40*mm, 42*mm]))
    else:
        el.append(_tabla_cronograma(prestamo))
    el.append(Spacer(1, 4 * mm))
    el.append(Paragraph(
        f'Las cuotas no pagadas a su vencimiento generan mora de {prestamo.mora_diaria}% diario sobre el '
        f'monto vencido. Medios de pago: efectivo en agencia, Yape y transferencia bancaria.', JUST))
    return _construir(el)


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

