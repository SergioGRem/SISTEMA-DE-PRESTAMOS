"""Contrato de mutuo y registro de sus ejemplares suscritos."""
import hashlib
import io
import re
import unicodedata
from pathlib import Path

from django.core.exceptions import ValidationError
from pypdf import PdfReader, PdfWriter
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen.canvas import Canvas

from .servicios import hoy

PLANTILLA = Path(__file__).with_name('plantillas') / 'mutuo_castillo.pdf'
HUELLA = 'c729e93ed215761212899d58667d9c86a32bd33e591c2fdfbfe8bb0cf74c4aa7'
MODELO_PRIVADO = Path(__file__).resolve().parent.parent / 'Contrato.pdf'
HUELLA_PRIVADA = 'd7ed5ef98dc56e1d1ec723fccc2d9f99e7ed4a6c3c6f95b00694817036a24ff6'
MESES = 'enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre'.split()


def validar_ejemplar(p, archivo):
    """Comprueba la correspondencia documental. Las firmas se revisan manualmente."""
    if not archivo or len(archivo) > 8 * 1024 * 1024 or not archivo.startswith(b'%PDF-') or b'%%EOF' not in archivo[-1024:]:
        raise ValidationError('Adjunte el contrato completo en PDF de hasta 8 MB.')
    castillo = 'RUC 10190981245' in p.empresa_snapshot
    try:
        pdf = PdfReader(io.BytesIO(archivo))
        if pdf.is_encrypted:
            raise ValidationError('Adjunte un PDF sin contraseña.')
        if castillo and len(pdf.pages) != 3:
            raise ValidationError('El contrato de Préstamos Castillo debe contener exactamente tres páginas.')
        paginas = [' '.join(unicodedata.normalize('NFKC', pg.extract_text() or '').upper().split())
                   for pg in pdf.pages]
    except ValidationError:
        raise
    except Exception as exc:
        raise ValidationError('No se pudo leer el PDF. Revise el archivo adjunto.') from exc
    if castillo and len(pdf.pages) == 3 and all(getattr(pg, 'images', []) for pg in pdf.pages):
        # Los ejemplares fotografiados o escaneados se aceptan tras la confirmación visual del cajero.
        return
    if not paginas or not any(paginas):
        raise ValidationError('El PDF debe tener texto legible o ser un escaneo completo de las tres páginas.')
    if castillo and ('CONTRATO DE MUTUO DINERARIO' not in paginas[0] or
                     'CLÁUSULA SEXTA' not in paginas[1] or 'GERENTE GENERAL' not in paginas[2]):
        raise ValidationError('Revise el contenido y el orden de las tres páginas del contrato.')
    if not re.search(r'(?<!\w)' + re.escape(p.codigo.upper()) + r'(?!\w)', paginas[0]):
        raise ValidationError(f'El archivo debe corresponder al préstamo {p.codigo}.')


def adjunto_observado(p):
    if not p.ejemplar_firmado:
        return False
    try:
        validar_ejemplar(p, bytes(p.ejemplar_firmado))
    except ValidationError:
        return True
    return False


def incorporar_firma_cliente(contrato, firma_png):
    """Inserta el trazo del cliente en el espacio de firma del ejemplar, sin tocar el contrato archivado."""
    try:
        lector = PdfReader(io.BytesIO(contrato))
        if lector.is_encrypted or len(lector.pages) != 3:
            raise ValidationError('El contrato archivado no tiene el formato esperado.')
        pagina = lector.pages[2]
        ancho = float(pagina.mediabox.width)
        alto = float(pagina.mediabox.height)
        sello = io.BytesIO()
        canvas = Canvas(sello, pagesize=(ancho, alto))
        imagen = ImageReader(io.BytesIO(firma_png))
        canvas.drawImage(imagen, ancho * .143, alto * .19, width=ancho * .245, height=alto * .057,
                         preserveAspectRatio=True, anchor='c', mask='auto')
        canvas.save()
        salida = PdfWriter(clone_from=lector)
        salida.pages[2].merge_page(PdfReader(sello).pages[0])
        resultado = io.BytesIO()
        salida.write(resultado)
        return resultado.getvalue()
    except ValidationError:
        raise
    except Exception as exc:
        raise ValidationError('No se pudo incorporar la firma capturada al contrato.') from exc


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
    etiqueta = 'BORRADOR' if not p.pk else 'COPIA SIN FIRMAS'
    if p.pk and p.firma_snapshot:
        etiqueta = 'FIRMA DE LA EMPRESA'
    elif p.pk and p.estado == p.PENDIENTE and MODELO_PRIVADO.is_file():
        original = MODELO_PRIVADO.read_bytes()
        if hashlib.sha256(original).hexdigest() == HUELLA_PRIVADA:
            doc = PdfReader(io.BytesIO(original))
            etiqueta = 'FIRMA DE LA EMPRESA'
    salida = PdfWriter(clone_from=doc)
    if p.pk and p.firma_snapshot:
        try:
            with p.firma_snapshot.open('rb') as archivo_firma:
                imagen_firma = ImageReader(io.BytesIO(archivo_firma.read()))
            firma_pdf = io.BytesIO()
            firma_canvas = Canvas(firma_pdf, pagesize=(596, 842))
            firma_canvas.drawImage(imagen_firma, 345, 161, width=150, height=48,
                                  preserveAspectRatio=True, anchor='c', mask='auto')
            firma_canvas.save()
            salida.pages[2].merge_page(PdfReader(firma_pdf).pages[0])
        except Exception as exc:
            raise ValidationError('No se pudo incorporar la firma autorizada de la empresa al contrato.') from exc
    datos = io.BytesIO()
    hoja = Canvas(datos, pagesize=(596, 842))

    for pagina in range(3):
        hoja.setFont('Helvetica-Bold', 8)
        hoja.setFillColorRGB(.18, .27, .35)
        hoja.drawString(85, 802, 'PRÉSTAMOS CASTILLO   /   ' + etiqueta)
        hoja.drawRightString(511, 802, 'NO ACREDITA DESEMBOLSO')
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
    for pg, capa in zip(salida.pages, campos.pages, strict=True):
        pg.merge_page(capa)
    salida.add_metadata({'/Title': f'Contrato de mutuo dinerario · {p.codigo}', '/Author': 'Préstamos Castillo'})
    archivo = io.BytesIO()
    salida.write(archivo)
    return archivo.getvalue()
