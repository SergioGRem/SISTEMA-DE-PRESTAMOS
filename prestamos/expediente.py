"""Documentos A4 del expediente de crédito. No persisten ni modifican la solicitud."""
import io
from xml.sax.saxutils import escape
from zoneinfo import ZoneInfo

from django.conf import settings
from reportlab.lib.colors import HexColor, white
from reportlab.lib.enums import TA_CENTER, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import Image, KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from .models import Configuracion
from .servicios import empresa_documental, estado_cuenta

AZUL = HexColor('#122E48')
VERDE = HexColor('#00695F')
MENTA = HexColor('#E4F4EF')
TINTA = HexColor('#22394D')
GRIS = HexColor('#486176')
LINEA = HexColor('#D3DFE6')
NIEVE = HexColor('#F2F6F9')
ANCHO = 504
MARGEN = (A4[0] - ANCHO) / 2
TITULOS = {'contrato': 'Contrato de mutuo dinerario', 'resumen': 'Anexo 1 · Hoja resumen del crédito',
           'cronograma': 'Anexo 2 · Cronograma de pagos'}


def par(texto, tam=10, color=TINTA, fuente='Helvetica', alineacion=0, interlinea=None):
    estilo = ParagraphStyle('texto', fontName=fuente, fontSize=tam, leading=interlinea or tam*1.35,
                            textColor=color, alignment=alineacion, splitLongWords=True)
    return Paragraph(escape(str(texto)), estilo)


def fuerte(texto, tam=10, color=AZUL, alineacion=0):
    return par(texto, tam, color, 'Helvetica-Bold', alineacion)


def tabla(filas, anchos, estilos=(), cabecera=0, alturas=None):
    t = Table(filas, colWidths=anchos, rowHeights=alturas, repeatRows=cabecera, hAlign='LEFT')
    t.setStyle(TableStyle([
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('LEFTPADDING', (0, 0), (-1, -1), 8), ('RIGHTPADDING', (0, 0), (-1, -1), 8),
        ('TOPPADDING', (0, 0), (-1, -1), 6), ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
        *estilos]))
    return t


def fecha(valor):
    return valor.strftime('%d/%m/%Y')


def soles(valor):
    return f'S/ {valor:,.2f}'


def seccion(titulo):
    t = tabla([[fuerte(titulo.upper(), 9, VERDE)]], [ANCHO], [
        ('LINEBELOW', (0, 0), (-1, -1), .7, LINEA), ('LEFTPADDING', (0, 0), (-1, -1), 0)])
    t.spaceBefore, t.spaceAfter = 7, 3
    return t


def ficha(*pares):
    return tabla([[par(k, 9, GRIS), par(v or 'Por completar', 9.5)] for k, v in pares], [125, 379], [
        ('BACKGROUND', (0, 0), (0, -1), NIEVE), ('LINEBELOW', (0, 0), (-1, -1), .45, LINEA),
        ('TOPPADDING', (0, 0), (-1, -1), 4), ('BOTTOMPADDING', (0, 0), (-1, -1), 4)])


def indicadores(*pares):
    return tabla([[ [fuerte(k.upper(), 8, GRIS), Spacer(1, 3),
                     fuerte(v, 15, VERDE if i == 2 else AZUL)] for i, (k, v) in enumerate(pares)]],
                 [168]*3, [('BACKGROUND', (0, 0), (-1, -1), NIEVE),
                           ('BACKGROUND', (2, 0), (2, 0), MENTA),
                           ('INNERGRID', (0, 0), (-1, -1), 2, white),
                           ('TOPPADDING', (0, 0), (-1, -1), 10), ('BOTTOMPADDING', (0, 0), (-1, -1), 10)])


def clausula(n, titulo, cuerpo):
    return KeepTogether([Spacer(1, 8), tabla([[
        fuerte(f'{n:02}', 11, VERDE), [fuerte(titulo, 11), Spacer(1, 3), par(cuerpo, 10, interlinea=13)]
    ]], [30, 474], [('VALIGN', (0, 0), (-1, -1), 'TOP'),
                    ('LINEBEFORE', (1, 0), (1, 0), 1.2, LINEA),
                    ('LEFTPADDING', (0, 0), (0, 0), 0), ('RIGHTPADDING', (1, 0), (1, 0), 0),
                    ('TOPPADDING', (0, 0), (-1, -1), 0), ('BOTTOMPADDING', (0, 0), (-1, -1), 1)])])


def hora(valor):
    return valor.astimezone(ZoneInfo('America/Lima')).strftime('%d/%m/%Y a las %H:%M')


def firmas(p, contrato=False):
    c = p.cliente
    nombre = f'{c.nombres} {c.apellido_paterno} {c.apellido_materno}' if c.empresa else c.nombre_completo
    doc = c.dni_representante if c.empresa else c.dni
    g = p.gerente_firmante
    imagen = ''
    if p.firma_snapshot:
        try:
            with p.firma_snapshot.open('rb') as f:
                imagen = Image(io.BytesIO(f.read()), width=134, height=44, kind='proportional')
        except OSError:
            imagen = par('Consultar el ejemplar suscrito', 8, GRIS)
    izq = [fuerte('Firma del representante' if c.empresa else 'Firma del cliente', 9),
           par(nombre, 8.5), par(f'DNI {doc}', 8, GRIS)]
    der = [fuerte('Firma de la empresa', 9), par(str(g or 'Gerente de agencia'), 8.5),
           par(f'Agencia {p.agencia}', 8, GRIS)]
    return tabla([['', '', '', '', imagen], [izq, '', par('Huella', 8, GRIS, alineacion=TA_CENTER), '', der]],
                 [190, 16, 64, 38, 196], [
                     ('BOX', (2, 0), (2, 0), .7, GRIS), ('ALIGN', (4, 0), (4, 0), 'CENTER'),
                     ('LINEABOVE', (0, 1), (0, 1), .7, AZUL), ('LINEABOVE', (4, 1), (4, 1), .7, AZUL),
                     ('VALIGN', (0, 1), (-1, 1), 'TOP'), ('LEFTPADDING', (0, 0), (-1, -1), 0),
                     ('RIGHTPADDING', (0, 0), (-1, -1), 0)], alturas=[60, None])


class Expediente:
    def __init__(self, p, tipo):
        from .documentos import condiciones
        self.p, self.tipo = p, tipo
        self.config = Configuracion.obtener()
        identidad = empresa_documental(p)
        self.empresa, self.ruc, self.direccion = (identidad.split(' | ', 2)
            if identidad.count(' | ') >= 2 else
            (self.config.nombre_empresa, self.config.ruc, self.config.direccion_empresa))
        self.ruc = self.ruc.removeprefix('RUC ').strip()
        self.base, self.plan, self.tcea = condiciones(p)
        self.total = sum(f['monto'] for f in self.plan)
        self.frecuencia = 'Mensual por mes calendario' if p.mes_calendario else f'Cada {p.dias_entre_cuotas} días'
        if p.mora_compuesta:
            self.mora = (f'La mora compuesta se calcula al {p.mora_diaria}% diario sobre el saldo vencido de la cuota más '
                         'la mora acumulada pendiente, desde el día siguiente al vencimiento. Al amortizar deuda vencida, '
                         'la mora se suspende desde el día siguiente al abono hasta fin de mes y se reanuda el primer día '
                         'del mes siguiente sobre el saldo pendiente.')
        else:
            self.mora = (f'La mora se calcula al {p.mora_diaria}% diario sobre el saldo vencido de la cuota '
                         'desde el día siguiente al vencimiento. Al amortizar deuda vencida, la mora se suspende desde '
                         'el día siguiente al abono hasta fin de mes y se reanuda el primer día del mes siguiente sobre '
                         'el saldo pendiente.')
        self.demo = getattr(settings, 'YAPE_DEMO', False)
        self.estado = ('BORRADOR' if not p.pk else 'RECHAZADO' if p.estado == p.RECHAZADO else
                       'PENDIENTE DE FIRMA DEL CLIENTE' if p.estado == p.PENDIENTE and not p.ejemplar_firmado else
                       'PENDIENTE DE DESEMBOLSO' if p.estado == p.PENDIENTE else 'EXPEDIENTE')
        self.titulo = TITULOS[tipo]

    def pagina(self, canvas, doc):
        canvas.saveState()
        canvas.translate(MARGEN, 0)
        canvas.setFillColor(AZUL)
        canvas.rect(0, 782, 33, 33, fill=1, stroke=0)
        canvas.setStrokeColor(white)
        canvas.setLineWidth(1.6)
        for x in (9, 16.5, 24):
            canvas.line(x, 790, x, 801)
        canvas.lines([(5, 803, 16.5, 809), (16.5, 809, 28, 803), (5, 787, 28, 787)])
        def linea(texto, x, y, ancho, tam, fuente='Helvetica', color=AZUL, derecha=False):
            canvas.setFillColor(color)
            canvas.setFont(fuente, min(tam, ancho / max(canvas.stringWidth(texto, fuente, 1), 1)))
            (canvas.drawRightString if derecha else canvas.drawString)(x, y, texto)
        linea(self.empresa, 43, 801, 310, 13, 'Helvetica-Bold')
        linea(f'RUC {self.ruc}   /   Agencia {self.p.agencia}', 43, 786, 310, 9, color=GRIS)
        linea(self.estado, ANCHO, 802, 138, 9, 'Helvetica-Bold', VERDE, True)
        linea(f'N.º {self.p.codigo}' if self.p.pk else 'N.º __________________', ANCHO, 786, 135, 9, derecha=True)
        canvas.setStrokeColor(VERDE)
        canvas.line(0, 771, ANCHO, 771)
        canvas.setStrokeColor(LINEA)
        canvas.setLineWidth(.7)
        canvas.line(0, 51, ANCHO, 51)
        linea(self.titulo, 0, 35, 250, 8.5, 'Helvetica-Bold')
        linea('Documento informativo  /  Sin valor comercial' if self.demo else self.direccion,
              0, 22, 390, 8, color=GRIS)
        linea(f'Página {doc.page:02}', ANCHO, 30, 95, 9, 'Helvetica-Bold', VERDE, True)
        canvas.restoreState()

    def cabecera(self, nombre, subtitulo):
        return [par(nombre, 24, AZUL, 'Times-Bold'), par(subtitulo, 9.5, GRIS), Spacer(1, 14)]

    def titular(self, incluir_poderes=False):
        c = self.p.cliente
        datos = [('Titular', c.nombre_completo), (c.tipo_documento, c.documento)]
        if c.empresa:
            datos += [('Representante', f'{c.nombres} {c.apellido_paterno} {c.apellido_materno} · DNI {c.dni_representante}'),
                     ]
            if incluir_poderes:
                datos.append(('Facultades', c.poderes))
        return datos

    def importes(self):
        return indicadores(('Capital', soles(self.p.monto)), ('Intereses', soles(self.total-self.p.monto)),
                           ('Total programado', soles(self.total)))

    def pagos(self):
        texto = 'Se acepta efectivo en las agencias, transferencia bancaria y Yape. Conserve el comprobante de cada pago.'
        if self.demo:
            texto += ' Verifique el importe a transferir junto al QR. El comprobante distingue el abono recibido del importe aplicado al préstamo.'
        return texto

    def contrato(self):
        p, c = self.p, self.p.cliente
        gerente = str(p.gerente_firmante or '________________________________')
        el = self.cabecera(self.titulo, f'Contrato privado en soles   /   {p.agencia}   /   Fecha base {fecha(self.base)}')
        el += [self.importes(), seccion('Identificación de las partes'),
               ficha(('Empresa prestamista', f'{self.empresa} · RUC {self.ruc}'),
                     ('Domicilio', self.direccion), ('Representada por', gerente),
                     ('Oficina y partida registral', '__________________________    Asiento de poderes __________'),
                     ('Escritura de constitución', 'Fecha ____ / ____ / ________     Registro de la empresa __________________'),
                     *self.titular(incluir_poderes=True), ('Domicilio del cliente', c.direccion),
                     ('Contacto', f'{c.celular}   /   {c.email or "Sin correo declarado"}')),
               clausula(1, 'Otorgantes', 'La empresa y el cliente identificados en esta página celebran el presente contrato privado de mutuo dinerario. '
                        'La persona que actúe en representación de una parte debe sustentar sus facultades. '
                        'La escritura de constitución y la inscripción de la prestamista se consignan según la documentación verificada.'),
               clausula(2, 'Objeto del contrato', f'La empresa concede al cliente {soles(p.monto)} en moneda nacional. '
                        f'El cliente se obliga a devolver el capital y los intereses en {p.plazo_meses} cuotas. '
                        'La hoja resumen y el cronograma forman parte del acuerdo.'),
               clausula(3, 'Modalidad de desembolso', f'El cajero de {p.agencia} registra la entrega presencial en efectivo después de la aprobación. '
                        'La constancia de desembolso acredita la entrega y determina el inicio del cronograma. '
                        'La firma previa no acredita que el cliente haya recibido el dinero.'),
               clausula(4, 'Intereses y aplicación de los abonos', f'La tasa efectiva anual fija (TEA) es {p.tea}%. '
                        f'La tasa de costo efectivo anual (TCEA) estimada es {self.tcea}%, calculada con las fechas de pago sobre una base de 360 días, sin seguros, gastos ni comisiones. '
                        'Los pagos cubren primero las cuotas más antiguas y, dentro de cada cuota, la mora, el interés y el capital.'),
               PageBreak()]
        el += self.cabecera('Condiciones del mutuo', 'Obligaciones de las partes, medios de pago y atención al cliente')
        el += [clausula(5, 'Modificaciones contractuales', 'La empresa comunica por escrito toda propuesta y su efecto sobre el costo del crédito. '
                        'Los cambios requieren acuerdo expreso de ambas partes y un nuevo cronograma si afectan los vencimientos o importes.'),
               clausula(6, 'Reutilización de capital y ampliaciones', 'El cupo conjunto por titular es S/ 10,000.00. Cada solicitud pendiente y cada crédito vigente o judicial reserva el capital inicial. '
                        'El rechazo o la cancelación total libera esa reserva. Toda ampliación requiere una nueva evaluación.'),
               clausula(7, 'Comunicaciones', 'El cliente comunica los cambios de domicilio y contacto a su agencia. Puede solicitar copias en Atención. '
                        'Los recordatorios de vencimiento se envían por los canales habilitados.'),
               clausula(8, 'Plazo y medios de pago', f'{p.plazo_meses} cuotas. Frecuencia {self.frecuencia.lower()}. '
                        f'Primer vencimiento el {fecha(self.plan[0]["fecha_vencimiento"])} y último el {fecha(self.plan[-1]["fecha_vencimiento"])}. '
                        + self.pagos() + ' La sede receptora coteja la operación antes de registrarla.'),
               clausula(9, 'Origen del dinero', f'Origen de ingresos declarado por el cliente · {c.origen_ingresos or "Pendiente de declaración"}. '
                        'El cliente sustenta la procedencia de sus fondos para la prevención del lavado de activos y del financiamiento del terrorismo.'),
               clausula(10, 'Modalidad de contratación', 'Las partes celebran un mutuo directo con desembolso en agencia. '
                        'Esta modalidad no incluye un pagaré en blanco, una garantía adicional ni autorización de intermediación o traspaso de la deuda.'),
               clausula(11, 'Incumplimiento y resolución', 'El cliente puede solicitar la liquidación total. Ante incumplimiento, la empresa comunica el saldo y revisa el caso antes de resolver el contrato. '
                        'El estado judicial indica seguimiento interno. No acredita el inicio de un proceso.'),
               clausula(12, 'Protección de datos personales', 'La empresa usa los datos para administrar el crédito. El titular puede solicitar acceso, rectificación, cancelación u oposición en su agencia (Ley N.º 29733). '
                        'La aceptación del crédito no autoriza publicidad.'),
               clausula(13, 'Competencia territorial', f'Las partes señalan {p.agencia} como lugar de celebración. Las controversias se remiten a la autoridad competente conforme a las reglas aplicables, sin limitar los canales de reclamo del cliente.'),
               PageBreak()]
        el += self.cabecera('Condiciones particulares', 'Acuerdos de pago y constancia de conformidad')
        el += [ficha(('Frecuencia', self.frecuencia), ('Primera y última cuota',
                      f'{soles(self.plan[0]["monto"])}   /   {soles(self.plan[-1]["monto"])}'),
                     ('Mora sobre saldo vencido', f'{p.mora_diaria}% diario')),
               seccion('Reglas de pago'), par(self.mora), Spacer(1, 7),
               par('El adelanto cubre cuotas del cronograma. El prepago cubre lo exigible y el interés devengado, reduce el capital desde los últimos vencimientos y descuenta el interés futuro correspondiente sin penalidad.'),
               seccion('Términos presentados al cliente')]
        for linea in (p.tyc_texto or self.config.condiciones_vigentes).splitlines():
            if linea.strip():
                el.extend([par(linea.strip(), 9.4), Spacer(1, 4)])
        cierre = [seccion('Conformidad de las partes')]
        if p.fecha_tyc:
            cierre.append(par(f'Aceptación de condiciones registrada el {hora(p.fecha_tyc)}.', 9, GRIS))
        if p.fecha_firma:
            cierre.append(par(f'Ejemplar suscrito por el cliente recibido el {hora(p.fecha_firma)}.', 9, GRIS))
        cierre += [par('Las partes revisan el contrato, la hoja resumen y el cronograma antes de suscribir dos ejemplares, uno para cada parte.', 9.5),
                   Spacer(1, 10), fuerte(f'{p.agencia}, ______ de ________________________ de 20______', 9),
                   Spacer(1, 12), firmas(p, True)]
        el.append(KeepTogether(cierre))
        return el

    def resumen(self):
        p = self.p
        a, b = self.plan[0], self.plan[-1]
        el = self.cabecera(self.titulo, f'Crédito en soles   /   Fecha base {fecha(self.base)}   /   {p.plazo_meses} cuotas')
        el += [self.importes(), seccion('Titular y condiciones del crédito'),
               ficha(*self.titular(), ('Periodicidad', self.frecuencia),
                     ('Primera cuota', f'{soles(a["monto"])}    ·    {fecha(a["fecha_vencimiento"])}'),
                     ('Última cuota', f'{soles(b["monto"])}    ·    {fecha(b["fecha_vencimiento"])}')),
               seccion('Costo del financiamiento'),
               ficha(('TEA fija', f'{p.tea}%    ·    Tasa efectiva anual'),
                     ('TCEA estimada', f'{self.tcea}%    ·    Costo efectivo anual según fechas de pago, base 360'),
                     ('Otros cargos', 'S/ 0.00    ·    Sin comisiones, seguros ni gastos')),
               seccion('Pagos y vencimientos'), par(self.pagos(), 9.5), Spacer(1, 5),
               par(self.mora, 9.5), Spacer(1, 5),
               par('El adelanto cubre cuotas programadas. El prepago reduce el capital y el interés futuro tras cubrir lo exigible y el interés devengado, sin penalidad.', 9.5),
               KeepTogether([seccion('Recepción de la hoja resumen'),
                             par('El total corresponde al plan original sin atrasos ni prepagos. Revise el cronograma antes de firmar.', 9, GRIS),
                             Spacer(1, 7), firmas(p)])]
        return el

    def cronograma(self):
        p = self.p
        ajustado = p.pk and p.pagos.filter(prepago=True, anulado=False).exists()
        if ajustado:
            datos = [(i.cuota.numero, i.cuota.fecha_vencimiento, i.capital_pendiente,
                      i.interes_pendiente) for i in estado_cuenta(p).cuotas]
        elif p.pk and p.cuotas.exists():
            datos = [(i.numero, i.fecha_vencimiento, i.capital, i.interes) for i in p.cuotas.all()]
        else:
            datos = [(i['numero'], i['fecha_vencimiento'], i['capital'], i['interes']) for i in self.plan]
        saldo = capital = sum(f[2] for f in datos)
        interes = sum(f[3] for f in datos)
        el = self.cabecera(self.titulo if not ajustado else 'Anexo 2 · Cronograma después del prepago',
                            f'{self.frecuencia}   /   Fecha base {fecha(self.base)}   /   Importes en soles')
        el += [ficha(*self.titular(), ('Condiciones', f'{p.plazo_meses} cuotas    ·    TEA {p.tea}%    ·    TCEA inicial estimada {self.tcea}%')),
               Spacer(1, 12), indicadores(('Capital pendiente' if ajustado else 'Capital', soles(capital)),
               ('Interés pendiente' if ajustado else 'Intereses', soles(interes)),
               ('Saldo sin mora' if ajustado else 'Total programado', soles(capital+interes))),
               seccion('Saldos pendientes por cuota' if ajustado else 'Distribución de las cuotas')]
        encabezados = ['N.º', 'Vencimiento', 'Saldo inicial', 'Capital', 'Interés', 'Cuota', 'Saldo final']
        filas = [[fuerte(k, 8.5, white, TA_RIGHT if i > 1 else 0) for i, k in enumerate(encabezados)]]
        for n, venc, cap, inte in datos:
            filas.append([fuerte(n, 9), par(fecha(venc), 9),
                          par(f'{saldo:,.2f}', 9, alineacion=TA_RIGHT),
                          par(f'{cap:,.2f}', 9, alineacion=TA_RIGHT),
                          par(f'{inte:,.2f}', 9, alineacion=TA_RIGHT),
                          fuerte(f'{cap+inte:,.2f}', 9, VERDE, TA_RIGHT),
                          par(f'{saldo-cap:,.2f}', 9, alineacion=TA_RIGHT)])
            saldo -= cap
        filas.append([fuerte('TOTAL', 9), '', '', *[fuerte(f'{v:,.2f}', 9, AZUL, TA_RIGHT)
                      for v in (capital, interes, capital+interes)], ''])
        el += [tabla(filas, [33, 84, 82, 75, 65, 81, 84], [
            ('BACKGROUND', (0, 0), (-1, 0), AZUL), ('ROWBACKGROUNDS', (0, 1), (-1, -2), [white, NIEVE]),
            ('SPAN', (0, -1), (1, -1)), ('BACKGROUND', (0, -1), (-1, -1), MENTA),
            ('LINEABOVE', (0, -1), (-1, -1), 1, VERDE), ('NOSPLIT', (0, -2), (-1, -1)),
            ('TOPPADDING', (0, 0), (-1, -1), 8 if len(datos) <= 8 else 5),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 8 if len(datos) <= 8 else 5)], 1)]
        nota = ('Los importes pendientes descuentan abonos y prepagos registrados. La mora se muestra aparte en el estado de cuenta.' if ajustado else
                'Cada cuota suma capital e interés. El saldo final indica el capital que queda tras cada vencimiento. La última cuota puede variar por redondeo.')
        el += [KeepTogether([seccion('Lectura del cronograma'), par(nota, 9.5),
                             Spacer(1, 5), par('Fechas propuestas sujetas a confirmación en el desembolso.' if p.estado == p.PENDIENTE else
                             'Consulte los comprobantes para verificar los pagos efectuados.', 9.5, GRIS)])]
        if len(datos) <= 6 and not ajustado:
            el.append(KeepTogether([seccion('Recepción del cronograma'), Spacer(1, 8), firmas(p)]))
        return el

    def generar(self):
        if self.tipo == 'contrato' and self.ruc == '10190981245':
            from .mutuo import contrato_castillo
            return contrato_castillo(self.p)
        buf = io.BytesIO()
        doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=MARGEN-6, rightMargin=MARGEN-6,
                                topMargin=81, bottomMargin=56, author=self.empresa,
                                title=f'{self.titulo} - {self.p.codigo}', subject=self.estado)
        contenido = {'contrato': self.contrato, 'resumen': self.resumen, 'cronograma': self.cronograma}
        doc.build(contenido[self.tipo](), onFirstPage=self.pagina, onLaterPages=self.pagina)
        return buf.getvalue()
