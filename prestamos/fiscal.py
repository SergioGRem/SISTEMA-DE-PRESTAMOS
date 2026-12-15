"""Archivo de boletas y facturas emitidas en el SEE. La constancia interna sigue independiente."""
import re
from decimal import Decimal, InvalidOperation
from xml.etree import ElementTree as ET

from django.conf import settings
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render

from .auditoria import registrar_evento
from .models import Configuracion, DocumentoFiscal, Pago, Usuario
from .permisos import rol_requerido
from .pdf import pdf_modelo_cpe

B = '{urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2}'
A = '{urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2}'
INVOICE = '{urn:oasis:names:specification:ubl:schema:xsd:Invoice-2}Invoice'


def borrador(pago):
    """Ejercicio de conciliación sin datos de identificación ni valores fiscales."""
    factura = pago.prestamo.cliente.tipo_documento == 'RUC'
    serie = 'FDEM' if factura else 'BDEM'
    raiz = ET.Element('SimulacionPrestamosCastillo', validezFiscal='NINGUNA', moneda='PEN')
    ET.SubElement(raiz, 'Operacion', referencia=pago.numero_comprobante,
                  fecha=pago.fecha.isoformat(), estado='ANULADA' if pago.anulado else 'VIGENTE')
    ET.SubElement(raiz, 'DocumentoIlustrativo', clase='Factura' if factura else 'Boleta',
                  referencia=f'{serie}-{pago.pk:08d}')
    if pago.anulado:
        ET.SubElement(raiz, 'Revision', motivo='Evaluar nota de crédito si existe emisión previa')
    for nombre in ('capital_pagado', 'interes_pagado', 'mora_pagada', 'monto', 'importe_real_demo'):
        valor = getattr(pago, nombre)
        if valor is not None:
            ET.SubElement(raiz, nombre).text = str(valor)
    ET.SubElement(raiz, 'TratamientoTributario').text = 'Pendiente de revisión contable'
    return ET.tostring(raiz, encoding='utf-8', xml_declaration=True)

def leer_xml(raw, pago):
    if len(raw)>2_000_000 or b'<!' in raw.replace(b'\x00',b'').upper():
        raise ValidationError('XML inválido o demasiado grande.')
    try:
        root=ET.fromstring(raw)
        tipo=root.findtext(B+'InvoiceTypeCode')
        doc=root.findtext(B+'ID','')
        emisor=root.findtext(A+'AccountingSupplierParty/'+A+'Party/'+A+'PartyIdentification/'+B+'ID','')
        receptor=root.findtext(A+'AccountingCustomerParty/'+A+'Party/'+A+'PartyIdentification/'+B+'ID','')
        moneda=root.findtext(B+'DocumentCurrencyCode')
        monto=Decimal(root.findtext(A+'LegalMonetaryTotal/'+B+'PayableAmount',''))
    except (ET.ParseError,InvalidOperation,ValueError) as exc:
        raise ValidationError('No se pudo leer el comprobante UBL.') from exc
    prefijo={'03':'B','01':'F'}.get(tipo)
    if (root.tag!=INVOICE or not prefijo or not re.fullmatch(prefijo+r'[A-Z0-9]{3}-[0-9]{1,8}',doc)
            or moneda!='PEN' or not monto.is_finite() or not 0<monto<=pago.cobrado
            or emisor!=Configuracion.obtener().ruc or receptor not in (pago.prestamo.cliente.documento,pago.prestamo.cliente.dni)):
        raise ValidationError('Verifique tipo, serie, moneda, emisor, cliente e importe respecto del cobro.')
    return {'emisor':emisor,'numero':doc,'tipo':tipo,'importe':monto,'xml':raw}

@rol_requerido(Usuario.GERENTE)
def documento(request,pk):
    pago=get_object_or_404(Pago.objects.select_related('prestamo__cliente'),pk=pk)
    if not request.user.es_admin and request.user.agencia_id!=pago.agencia_id:
        raise Http404
    fiscal=DocumentoFiscal.objects.filter(pago=pago).first()
    if fiscal and request.GET.get('xml')=='1':
        resp=HttpResponse(bytes(fiscal.xml),content_type='application/xml')
        resp['Content-Disposition']=f'attachment; filename="{fiscal.numero}.xml"'
        return resp
    demo = getattr(settings, 'YAPE_DEMO', False) or Configuracion.obtener().modo_pruebas
    modelo = (request.GET.get('modelo') or '').strip().lower()
    if demo and request.method == 'GET' and modelo in ('boleta', 'factura'):
        from .views import enlace_recibo
        datos = pdf_modelo_cpe(pago, modelo, enlace_recibo(request, pago))
        resp = HttpResponse(datos, content_type='application/pdf')
        resp['Content-Disposition'] = f'inline; filename="{modelo.upper()}-{pago.numero_comprobante}.pdf"'
        resp['Cache-Control'] = 'private, no-store'
        return resp
    if demo and request.method == 'GET' and request.GET.get('borrador') == '1':
        return HttpResponse(borrador(pago), content_type='application/xml',
                            headers={'Content-Disposition': f'attachment; filename="SIMULACION-{pago.pk}.xml"',
                                     'Cache-Control': 'no-store'})
    if request.method=='POST':
        try:
            if demo or pago.importe_real_demo or pago.anulado or fiscal:
                raise ValidationError('Este cobro no admite registrar un nuevo documento tributario.')
            archivo=request.FILES.get('xml')
            if not archivo or archivo.size>2_000_000 or request.POST.get('cotejado')!='si':
                raise ValidationError('Adjunte el XML y confirme el cotejo en SUNAT.')
            datos=leer_xml(archivo.read(),pago)
            with transaction.atomic():
                DocumentoFiscal.objects.create(pago=pago,usuario=request.user,**datos)
                registrar_evento('CPE_ARCHIVADO',entidad='Pago',referencia=pago.numero_comprobante,detalle=datos['numero'],request=request)
            return redirect('documento_fiscal',pk)
        except (ValidationError,IntegrityError) as exc:
            messages.error(request,' '.join(exc.messages) if isinstance(exc,ValidationError) else 'El comprobante ya está registrado.')
    return render(request,'prestamos/fiscal.html',{'pago':pago,'fiscal':fiscal,'demo':demo})
