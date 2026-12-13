"""Copias del formulario del docente. Nunca usar el ejemplar firmado como plantilla."""
import hashlib
import io
from pathlib import Path

from django.core.exceptions import ValidationError
from pypdf import PdfReader, PdfWriter
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen.canvas import Canvas

from .servicios import hoy

PLANTILLA = Path(__file__).with_name('plantillas') / 'mutuo_castillo.pdf'
HUELLA = 'c729e93ed215761212899d58667d9c86a32bd33e591c2fdfbfe8bb0cf74c4aa7'
MESES = 'enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre'.split()


def contrato_castillo(p):
    base = PLANTILLA.read_bytes()
    if hashlib.sha256(base).hexdigest() != HUELLA:
        raise ValidationError('La plantilla sin firma no coincide con el modelo de Préstamos Castillo.')
    doc = PdfReader(io.BytesIO(base))
    fecha = p.fecha_solicitada or p.fecha_prestamo or hoy()
    cliente = p.cliente
    dni = cliente.dni_representante if cliente.empresa else cliente.dni
    identidad = f'{cliente.nombre_completo}, con {cliente.tipo_documento} {cliente.documento}.'
    if cliente.empresa:
        identidad += f' Representante {cliente.nombres} {cliente.apellido_paterno} {cliente.apellido_materno}, DNI {dni}.'
    etiqueta = 'BORRADOR' if not p.pk else 'COPIA PARA REVISIÓN'
    datos = io.BytesIO()
    hoja = Canvas(datos, pagesize=(596, 842))

    for pagina in range(3):
        hoja.setFont('Helvetica-Bold', 8)
        hoja.setFillColorRGB(.18, .27, .35)
        hoja.drawString(85, 802, 'USO ACADÉMICO   /   ' + etiqueta)
        hoja.drawRightString(511, 802, 'SIN FIRMA   /   NO ACREDITA DESEMBOLSO')
        hoja.setFillColorRGB(0, 0, 0)
        if pagina == 0:
            if p.pk:
                hoja.setFont('Helvetica-Bold', 9)
                hoja.drawCentredString(377, 761, p.codigo)
            texto = ' '.join(identidad.split())
            for tam in (9.3, 9, 8.5, 8, 7.5, 7):
                lineas = ['']
                for palabra in texto.split():
                    candidato = (lineas[-1] + ' ' + palabra).strip()
                    if stringWidth(candidato, 'Helvetica', tam) > 425:
                        lineas.append(palabra)
                    else:
                        lineas[-1] = candidato
                if len(lineas) <= 2 and all(stringWidth(s, 'Helvetica', tam) <= 425 for s in lineas):
                    break
            else:
                # Los nombres extensos se conservan completos en la hoja resumen.
                lineas = [f'Titular del {cliente.tipo_documento} {cliente.documento}, identificado en el anexo 1.']
            hoja.setFont('Helvetica', tam)
            for i, linea in enumerate(lineas):
                hoja.drawString(85.5, 684 - 10*i, linea)
        if pagina == 2:
            hoja.setFont('Helvetica', 9)
            hoja.drawCentredString(381, 249, str(fecha.day))
            hoja.drawCentredString(441, 249, MESES[fecha.month-1])
            hoja.drawCentredString(498, 249, str(fecha.year)[-2:])
            hoja.drawString(94, 125, dni)
        hoja.showPage()
    hoja.save()
    campos = PdfReader(datos)
    salida = PdfWriter()
    for pg, capa in zip(doc.pages, campos.pages, strict=True):
        salida.add_page(pg).merge_page(capa)
    salida.add_metadata({'/Title': f'Contrato de mutuo dinerario · {p.codigo}', '/Author': 'Préstamos Castillo'})
    archivo = io.BytesIO()
    salida.write(archivo)
    return archivo.getvalue()
