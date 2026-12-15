import io
from datetime import date, timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.test import TestCase, override_settings
from django.urls import reverse
from PIL import Image

from . import servicios as sv
from .forms import ClienteForm, PrestamoForm
from .models import Agencia, Cliente, Configuracion, Pago, Prestamo, Usuario
from .montos import soles_en_letras


def _png_bytes():
    img = Image.new('RGB', (40, 20), color='white')
    buf = io.BytesIO()
    img.save(buf, format='PNG')
    return buf.getvalue()


class MontoEnLetrasTests(TestCase):
    def test_importes_comunes_en_soles(self):
        self.assertEqual(soles_en_letras(Decimal('600.00')), 'SEISCIENTOS Y 00/100 SOLES')
        self.assertEqual(soles_en_letras(Decimal('1.00')), 'UN SOL')
        self.assertEqual(soles_en_letras(Decimal('1234.56')), 'MIL DOSCIENTOS TREINTA Y CUATRO Y 56/100 SOLES')
        self.assertEqual(soles_en_letras(Decimal('21000.00')), 'VEINTIÚN MIL Y 00/100 SOLES')

    def test_redondeo_y_valor_invalido(self):
        self.assertEqual(soles_en_letras(Decimal('9.999')), 'DIEZ Y 00/100 SOLES')
        self.assertEqual(soles_en_letras('texto'), '')


class SistemaPrestamosTests(TestCase):
    @override_settings(ROOT_URLCONF='config.urls')
    def test_imagen_local_privada(self):
        from config.urls import imagen_local
        from django.test import RequestFactory
        from django.contrib.auth.models import AnonymousUser
        from django.http import Http404
        self.config.yape_qr.save('local.png', ContentFile(_png_bytes()))
        request = RequestFactory().get('/')
        request.user = AnonymousUser()
        self.assertEqual(imagen_local(request, self.config.yape_qr.name).status_code, 302)
        request.user = self.cajero_tru
        with self.assertRaises(Http404):
            imagen_local(request, 'capturas/privada.png')
        from contextlib import closing
        with closing(imagen_local(request, self.config.yape_qr.name)) as respuesta:
            self.assertEqual(respuesta.status_code, 200)

    def test_android_demo_un_aviso_un_cobro(self):
        self._caja_de_prueba()
        from django.utils import timezone
        from .models import AvisoYape
        from .views import resumen_pagos

        with self.settings(YAPE_DEMO=True, YAPE_BRIDGE_TOKEN='credencial-de-prueba', YAPE_AGENCIA='TRU'):
            self.config.yape_qr.save('prueba.png', ContentFile(_png_bytes()))
            p = self._prestamo_activo('81000001', '4000', 4, date(2026, 12, 8))
            evento = {'evento': 'a'*64, 'centimos': 100, 'pagador': 'Persona de prueba', 'numero_operacion': '96385274',
                      'instante': int(timezone.now().timestamp()*1000)}
            url = reverse('yape_recibir')
            self.assertEqual(self.client.post(url, evento, content_type='application/json').status_code, 403)
            self.assertEqual(self.client.post(url, dict(evento, centimos=60000), content_type='application/json',
                                              HTTP_AUTHORIZATION='Bearer credencial-de-prueba').status_code, 400)
            for esperado in (201, 200):
                self.assertEqual(self.client.post(url, evento, content_type='application/json',
                    HTTP_AUTHORIZATION='Bearer credencial-de-prueba').status_code, esperado)
            aviso = AvisoYape.objects.get()
            self.client.force_login(self.cajero_tru)
            pantalla = self.client.get(reverse('pago_nuevo', args=[p.pk]))
            self.assertContains(pantalla, 'Ver QR e importe a transferir')
            self.assertNotContains(pantalla, 'Esperando un pago de S/ 1')
            self.assertContains(pantalla, 'Importe recibido por Yape')
            self.assertEqual(len(self.client.get(reverse('yape_pendientes')).json()['avisos']), 1)
            datos = {'medio': 'YAPE', 'monto': '350', 'numero_operacion': '96385274', 'aviso_android': aviso.pk}
            self.assertEqual(self.client.get(reverse('yape_pendientes')).json()['avisos'][0]['numero_operacion'], '96385274')
            self.assertContains(pantalla, 'Esperando Yape')
            url_pago = reverse('pago_nuevo', args=[p.pk])
            self.assertContains(self.client.post(url_pago, datos), 'Debe recibir y verificar')
            datos['verificado_yape'] = 'si'
            self.assertContains(self.client.post(url_pago, dict(datos, aviso_android='')), 'Debe recibir y verificar')
            self.assertContains(self.client.post(url_pago, dict(datos, numero_operacion='7654321')), 'no coincide')
            self.assertFalse(Pago.objects.exists())
            self.assertEqual(self.client.post(reverse('pago_nuevo', args=[p.pk]), datos).status_code, 302)
            pago = Pago.objects.get()
            self.assertEqual(pago.cobrado, Decimal('1.00'))
            self.assertEqual(pago.monto, Decimal('350'))
            self.assertEqual(p.cliente.cupo_disponible, Decimal('6000'))
            self.client.post(reverse('pago_nuevo', args=[p.pk]), datos)
            self.assertEqual(Pago.objects.count(), 1)
            resumen, cajeros = resumen_pagos([pago])
            self.assertEqual((resumen['yape'], resumen['yape_real'], cajeros[0]['total']), (350, 1, 350))
            self.assertContains(self.client.get(reverse('comprobante', args=[pago.pk])), 'Cobro Yape real')
            self.assertEqual(self.client.get(reverse('yape_pendientes')).json()['avisos'], [])

    def test_vistas_de_boleta_y_factura_en_modo_pruebas(self):
        self.admin.firma.save('firma_empresa.png', ContentFile(_png_bytes()), save=True)
        p = self._prestamo_activo('81000011', '1000', 2, sv.hoy())
        pago = sv.registrar_pago(p, Decimal('100'), Pago.EFECTIVO, self.cajero_tru)
        self.client.force_login(self.gerente_tru)
        pagina = self.client.get(reverse('documento_fiscal', args=[pago.pk]))
        self.assertContains(pagina, 'Ver boleta')
        self.assertContains(pagina, 'Ver factura')
        for tipo in ('boleta', 'factura'):
            respuesta = self.client.get(reverse('documento_fiscal', args=[pago.pk]), {'modelo': tipo})
            contenido = respuesta.content
            self.assertEqual(respuesta['Content-Type'], 'application/pdf')
            self.assertTrue(contenido.startswith(b'%PDF'))

    def test_consulta_sunat_ruc20_disponible_para_cajero(self):
        from unittest.mock import patch

        self.client.force_login(self.cajero_tru)
        datos = {'ok': True, 'razon_social': 'EMPRESA DE PRUEBA S.A.C.',
                 'estado': 'ACTIVO', 'condicion': 'HABIDO', 'direccion': 'Av. Ejemplo 123'}
        with patch('prestamos.views.consultar_sunat_ruc', return_value=datos) as consulta:
            respuesta = self.client.get(reverse('api_sunat_ruc'), {'ruc': '20559752216'})
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(respuesta.json()['razon_social'], datos['razon_social'])
        consulta.assert_called_once_with('20559752216')
        invalido = self.client.get(reverse('api_sunat_ruc'), {'ruc': '10413918389'})
        self.assertEqual(invalido.status_code, 400)

    def test_mora_compuesta_acumula_interes_diario_sobre_mora(self):
        from types import SimpleNamespace
        from .servicios import mora_compuesta_acumulada

        cuota = SimpleNamespace(fecha_vencimiento=date(2026, 12, 1), monto=Decimal('100.00'))
        mora = mora_compuesta_acumulada(
            cuota, date(2026, 12, 3), [], [], [], Decimal('1.00'),
        )
        self.assertEqual(mora, Decimal('2.01'))

    def test_clasificacion_judicial_automatica_al_acceder(self):
        from django.core.cache import cache
        from django.http import HttpResponse
        from django.test import RequestFactory
        from unittest.mock import patch
        from .middleware import ClasificacionJudicialAutomaticaMiddleware

        self.admin.firma.save('firma_empresa.png', ContentFile(_png_bytes()), save=True)
        fecha_inicio = sv.hoy() - timedelta(days=400)
        p = self._prestamo_activo('81000012', '1000', 2, fecha_inicio)
        self.assertGreaterEqual(sv.estado_cuenta(p).dias_atraso, 365)
        cache.delete('clasificacion_judicial_automatica:ultima_fecha')
        request = RequestFactory().get('/')
        request.user = self.admin
        with patch('prestamos.middleware.sys.argv', ['manage.py']):
            respuesta = ClasificacionJudicialAutomaticaMiddleware(lambda _: HttpResponse('ok'))(request)
        self.assertEqual(respuesta.status_code, 200)
        p.refresh_from_db()
        self.assertEqual(p.estado, Prestamo.JUDICIAL)

    def test_rebobinar_fecha_de_pruebas_oculta_personas_y_reversa_judicial_automatico(self):
        from .servicios import actualizar_judiciales_automaticos

        self.admin.firma.save('firma_empresa.png', ContentFile(_png_bytes()), save=True)
        cliente = self._cliente('81000013')
        cliente.fecha_sistema = date(2026, 12, 12)
        cliente.save(update_fields=['fecha_sistema'])
        self._cliente('81000014')

        self.client.force_login(self.admin)
        listado = self.client.get(reverse('clientes'))
        self.assertNotContains(listado, '81000013')
        self.assertContains(listado, '81000014')
        self.assertEqual(self.client.get(reverse('cliente_detalle', args=[cliente.pk])).status_code, 404)
        self.assertFalse(self.client.get(reverse('api_cliente_dni'), {'dni': cliente.dni}).json()['encontrado'])

        self.config.fecha_simulada = date(2026, 12, 12)
        self.config.save()
        self.assertContains(self.client.get(reverse('clientes')), '81000013')

        self.config.fecha_simulada = date(2026, 12, 15)
        self.config.save()
        prestamo = self._prestamo_activo('81000015', '1000', 2, date(2025, 11, 1))
        self.assertGreaterEqual(sv.estado_cuenta(prestamo).dias_atraso, 365)
        self.assertEqual(actualizar_judiciales_automaticos(), 1)
        prestamo.refresh_from_db()
        self.assertEqual(prestamo.estado, Prestamo.JUDICIAL)

        self.config.fecha_simulada = date(2025, 11, 30)
        self.config.save()
        self.assertEqual(actualizar_judiciales_automaticos(), 1)
        prestamo.refresh_from_db()
        self.assertEqual(prestamo.estado, Prestamo.ACTIVO)

    def test_terminos_aceptados_usan_fecha_simulada_aunque_prestamo_use_otra_fecha(self):
        from django.utils import timezone
        self.admin.firma.save('firma_empresa.png', ContentFile(_png_bytes()), save=True)
        cliente = self._cliente('81000016')
        prestamo = sv.crear_prestamo(
            cliente, Decimal('1000'), 2, self.cajero_tru, True, date(2026, 12, 1),
        )
        self.assertEqual(timezone.localtime(prestamo.fecha_tyc).date(), self.config.fecha_simulada)

    def setUp(self):
        self.config = Configuracion.obtener()
        self.config.tea = Decimal('30.00')
        self.config.mora_diaria = Decimal('1.00')
        self.config.monto_minimo = Decimal('1000.00')
        self.config.monto_minimo_pruebas = Decimal('1.00')
        self.config.terminos_condiciones = 'Términos de prueba.'
        self.config.yape_numero = '944800123'
        self.config.yape_titular = 'PRESTAMOS COSTA NORTE SAC'
        self.config.modo_pruebas = True
        self.config.fecha_simulada = date(2026, 12, 8)  # Martes 08/12/2026
        self.config.save()

        self.tru = Agencia.objects.create(nombre='Trujillo', codigo='TRU')
        self.piu = Agencia.objects.create(nombre='Piura', codigo='PIU')

        self.admin = Usuario.objects.create_user('admin', password='pw', rol=Usuario.ADMIN, is_staff=True)
        self.gerente_tru = Usuario.objects.create_user('g_tru', password='pw', rol=Usuario.GERENTE, agencia=self.tru)
        self.gerente_tru.firma.save('f1.png', ContentFile(_png_bytes()), save=True)
        self.cajero_tru = Usuario.objects.create_user('c_tru', password='pw', rol=Usuario.CAJERO, agencia=self.tru)

        self.gerente_piu = Usuario.objects.create_user('g_piu', password='pw', rol=Usuario.GERENTE, agencia=self.piu)
        self.gerente_piu.firma.save('f2.png', ContentFile(_png_bytes()), save=True)
        self.cajero_piu = Usuario.objects.create_user('c_piu', password='pw', rol=Usuario.CAJERO, agencia=self.piu)

    def _cliente(self, dni, agencia=None, usuario=None):
        agencia = agencia or self.tru
        usuario = usuario or self.cajero_tru
        return Cliente.objects.create(
            dni=dni, nombres='JUAN', apellido_paterno='PEREZ', apellido_materno='GOMEZ',
            fecha_nacimiento=date(1990, 1, 10), celular='948123456', email=f'{dni}@test.pe',
            direccion='Av. Larco 500', agencia=agencia, registrado_por=usuario,
        )

    def _caja_de_prueba(self, cajero=None):
        from .models import JornadaCaja
        cajero = cajero or self.cajero_tru
        return JornadaCaja.objects.create(agencia=cajero.agencia, fecha=sv.hoy(), responsable=cajero,
                                           inicial=2000, origen='Saldo de prueba')

    def _prestamo_activo(self, dni, monto, plazo, fecha_inicio, agencia=None):
        ag = agencia or self.tru
        caj = self.cajero_tru if ag == self.tru else self.cajero_piu
        ger = self.gerente_tru if ag == self.tru else self.gerente_piu
        cl = self._cliente(dni, ag, caj)
        p = sv.crear_prestamo(cl, Decimal(monto), plazo, caj, True, fecha_inicio)
        return sv.firmar_prestamo(p, ger, historico=True)

    @override_settings(YAPE_DEMO=True, YAPE_AGENCIA='TRU')
    def test_dos_yapes_arqueo_firmado_y_reimpresion(self):
        from django.utils import timezone
        from .models import AvisoYape, JornadaCaja
        self.config.yape_qr.save('qr.png', ContentFile(_png_bytes()))
        self.cajero_tru.firma.save('caja.png', ContentFile(_png_bytes()))
        p, otro = [self._prestamo_activo(dni, '4000', 4, sv.hoy())
                   for dni in ('81000002', '81000003')]
        url = reverse('jornada', args=[self.tru.pk])
        self._abrir_desde_central()
        self.client.force_login(self.gerente_tru)
        self.client.post(url, dict(accion='salida', monto=500, motivo='Tesorería'))
        self.client.force_login(self.cajero_tru)
        ahora = timezone.now()
        a, b, c = [AvisoYape.objects.create(evento=k*64, pagador=nombre, instante=ahora, agencia=self.tru)
                   for k, nombre in [('a', 'Ana'), ('b', 'Luis'), ('c', 'Otro')]]

        def aplicar(prestamo, aviso, op):
            return sv.registrar_pago(prestamo, Decimal('600'), Pago.YAPE, self.cajero_tru,
                                     aviso_id=aviso.pk, numero_operacion=op)

        pago = aplicar(otro, b, '12345678')
        self.assertEqual(AvisoYape.objects.get(pk=b.pk).pago.prestamo_id, otro.pk)
        caja = self.client.get(reverse('caja_diaria'))
        self.assertContains(caja, 'S/ 600.00')
        self.assertEqual(caja.context['resumen']['total'], 600)
        self.assertEqual(caja.context['resumen']['yape_real'], 1)
        self.assertContains(self.client.get(url), 'Cobranza del día · S/ 600.00')
        self.assertEqual(self.client.get(url).context['esperado'], 1500)
        self.assertEqual(self.client.get(reverse('comprobante_pdf', args=[pago.pk])).status_code, 200)
        from .views import token_comprobante
        consulta = reverse('verificar_comprobante', args=[token_comprobante(pago)])
        self.client.logout()
        recibo = self.client.get(consulta)
        self.assertContains(recibo, 'Yape recibido S/ 1.00')
        self.assertContains(recibo, 'préstamo S/ 600.00')
        self.client.force_login(self.cajero_tru)
        aplicar(p, a, '12345679')
        self.assertEqual(self.client.get(reverse('caja_diaria')).context['resumen']['total'], 1200)
        sv.anular_pago(pago, self.gerente_tru, 'Aplicado al préstamo errónea')
        self.assertContains(self.client.get(consulta), 'COMPROBANTE ANULADO')
        with self.assertRaises(ValidationError):
            aplicar(p, b, '12345680')
        with self.assertRaises(ValidationError):
            aplicar(p, c, '12345678')
        sv.registrar_pago(p, Decimal('300'), Pago.EFECTIVO, self.cajero_tru)
        sv.registrar_pago(p, Decimal('100'), Pago.TRANSFERENCIA, self.cajero_tru,
                          numero_operacion='TR-009988', banco='BCP')
        caja = self.client.get(reverse('caja_diaria'))
        r = caja.context['resumen']
        self.assertEqual([r[k] for k in ('total', 'digital', 'yape', 'yape_real', 'yape_real_anulado',
                                         'n_total', 'anulados')], [1000, 700, 600, 2, 1, 3, 1])
        self.assertEqual(caja.context['por_cajero'][0]['total'], 1000)
        self.client.post(url, dict(accion='rendir', monto=1790, unidades_100=17, unidades_10=9,
                                   motivo='Diferencia comprobada'))
        j = JornadaCaja.objects.get()
        self.assertEqual((j.inicial, j.esperado, j.diferencia), (2000, 1800, -10))
        with self.assertRaises(ValidationError):
            sv.registrar_pago(p, Decimal('20'), Pago.EFECTIVO, self.cajero_tru)
        self.client.force_login(self.gerente_tru)
        self.assertEqual(self.client.get(reverse('panel_gerencial')).context['kpis']['recaudado'], 1000)
        self.client.post(url, dict(accion='aprobar'))
        j.refresh_from_db()
        self.assertTrue(j.aprobado and j.firma_caja and bytes(j.acta).startswith(b'%PDF'))
        acta = reverse('acta_pdf', args=[j.pk])
        self.assertEqual(self.client.get(acta).content, bytes(j.acta))
        self.assertEqual(self.client.get(reverse('caja_diaria_pdf')).content, bytes(j.acta))
        from .tesoreria import saldo
        self.assertEqual(saldo(self.tru), 2290)
        self.client.force_login(self.gerente_piu)
        self.assertEqual(self.client.get(acta).status_code, 404)
        self.assertEqual(self.client.get(url).status_code, 404)

    def _abrir_desde_central(self):
        from .tesoreria import emitir, confirmar
        emitir(self.admin, dict(tipo='CAPITAL', monto=5000, referencia='CAP-01', motivo='Aporte'))
        r = emitir(self.admin, dict(tipo='ENVIO', destino=self.tru.pk, monto=2000, referencia='TRU-01', motivo='Remesa'))
        confirmar(r.pk, self.gerente_tru)
        e = emitir(self.gerente_tru, dict(tipo='CAJA', cajero=self.cajero_tru.pk, monto=2000,
                                         referencia='CAJ-01', motivo='Apertura'))
        return confirmar(e.pk, self.cajero_tru).jornada

    def test_remesas_web_control_de_sede_y_referencia(self):
        from .models import Remesa
        from .tesoreria import saldo
        url = reverse('fondos')
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(url), 'Ingreso de capital central')
        capital = dict(accion='emitir', tipo='CAPITAL', monto='5000.00', motivo='Aporte', referencia='CAP-01')
        self.client.post(url, capital)
        self.client.post(url, dict(capital, referencia='cap-01'))
        self.assertEqual(saldo(), 5000)
        orden = dict(capital, tipo='ENVIO', destino=self.tru.pk, referencia='ENV-01')
        self.client.post(url, dict(orden, monto='5000.01'))
        self.assertEqual(Remesa.objects.count(), 1)
        self.client.post(url, orden)
        r = Remesa.objects.get(referencia='ENV-01')
        self.assertEqual((saldo(), saldo(self.tru)), (0, 0))
        self.client.force_login(self.gerente_piu)
        self.assertNotContains(self.client.get(url), r.referencia)
        self.client.post(url, dict(accion='recibir', id=r.pk))
        self.assertEqual(saldo(self.tru), 0)
        self.client.force_login(self.gerente_tru)
        self.assertContains(self.client.get(url), 'Confirmar recepción')
        self.client.post(url, dict(accion='recibir', id=r.pk))
        self.client.post(url, dict(accion='recibir', id=r.pk))
        self.assertEqual(saldo(self.tru), 5000)
        self.client.post(url, dict(orden, destino=self.piu.pk, referencia='PIU-01', monto='800'))
        self.assertEqual((saldo(self.tru), saldo(self.piu)), (4200, 0))
        self.client.force_login(self.gerente_piu)
        self.client.post(url, dict(accion='devolver', id=Remesa.objects.get(referencia='PIU-01').pk))
        self.assertEqual((saldo(self.tru), saldo(self.piu)), (5000, 0))
        self.client.force_login(self.gerente_tru)
        self.client.post(url, dict(orden, destino='', referencia='RET-01', monto='300'))
        self.client.force_login(self.admin)
        self.client.post(url, dict(accion='recibir', id=Remesa.objects.get(referencia='RET-01').pk))
        self.assertEqual((saldo(self.tru), saldo()), (4700, 300))

    def test_saldos_consolidados_se_suman_a_movimientos_nuevos(self):
        from .models import SaldoInicialTesoreria
        from .tesoreria import emitir, confirmar, saldo

        SaldoInicialTesoreria.objects.create(
            codigo='CEN', saldo=Decimal('5000.00'), fecha=self.config.fecha_simulada,
            motivo='Saldo consolidado de apertura', registrado_por=self.admin,
        )
        SaldoInicialTesoreria.objects.create(
            codigo='TRU', agencia=self.tru, saldo=Decimal('2000.00'),
            fecha=self.config.fecha_simulada, registrado_por=self.admin,
        )
        self.assertEqual((saldo(), saldo(self.tru)), (5000, 2000))
        r = emitir(self.admin, dict(
            tipo='ENVIO', destino=self.tru.pk, monto=1000,
            referencia='TRU-BASE-01', motivo='Prueba de saldo consolidado',
        ))
        confirmar(r.pk, self.gerente_tru)
        self.assertEqual((saldo(), saldo(self.tru)), (4000, 3000))

    @override_settings(YAPE_DEMO=True)
    def test_firma_entrega_caja_y_bloqueos(self):
        from .operaciones import efectivo
        from .pdf import pdf_contrato
        cl = self._cliente('81000006')
        p = sv.crear_prestamo(cl, Decimal('1500'), 2, self.cajero_tru, True, requiere_ejemplar=True)
        with self.assertRaises(ValidationError):
            sv.firmar_prestamo(p, self.gerente_tru)
        pdf = pdf_contrato(p)
        firmado = sv.firmar_prestamo(p, self.gerente_tru, pdf)
        self.assertFalse(firmado.cuotas.exists())
        self.assertEqual(firmado.estado, Prestamo.PENDIENTE)
        with self.assertRaises(ValidationError):
            sv.desembolsar(p, self.cajero_tru)
        caja = self._abrir_desde_central()
        with self.assertRaises(ValidationError):
            sv.desembolsar(p, self.cajero_piu)
        self.client.force_login(self.cajero_tru)
        self.assertContains(self.client.get(reverse('prestamo_detalle', args=[p.pk])), 'Confirmar desembolso')
        url = reverse('prestamo_entregar', args=[p.pk])
        self.client.post(url)
        self.client.post(url)
        p.refresh_from_db()
        self.assertEqual((p.estado, p.cuotas.count(), efectivo(caja)), (Prestamo.ACTIVO, 2, 500))
        self.assertEqual(p.ejemplar_firmado, pdf)
        descarga = self.client.get(reverse('contrato_pdf', args=[p.pk]))
        self.assertEqual(descarga.content, pdf)
        self.assertIn('ejemplar_suscrito_', descarga['Content-Disposition'])
        self.assertContains(self.client.get(reverse('prestamo_detalle', args=[p.pk])), 'Descargar contrato firmado')
        self.assertEqual(p.contrato_archivado, firmado.contrato_archivado)
        for tipo in ('solicitud', 'evaluacion', 'desembolso', 'liquidacion', 'origen', 'privacidad', 'resumen'):
            self.assertTrue(self.client.get(reverse('documento', args=[p.pk, tipo])).content.startswith(b'%PDF'))
        self.assertEqual(self.client.get(reverse('documento', args=[p.pk, 'cancelacion'])).status_code, 404)
        otro = sv.crear_prestamo(cl, Decimal('600'), 1, self.cajero_tru, True, requiere_ejemplar=True)
        sv.firmar_prestamo(otro, self.gerente_tru, pdf_contrato(otro))
        with self.assertRaisesMessage(ValidationError, 'Efectivo insuficiente'):
            sv.desembolsar(otro, self.cajero_tru)
        self.assertEqual(efectivo(caja), 500)
        self.assertFalse(otro.cuotas.exists())

    def test_desembolso_pruebas_respeta_fecha_elegida_y_no_toca_caja_real(self):
        from django.utils import timezone
        from .models import Cuota, JornadaCaja, MovimientoCaja
        from .pdf import pdf_contrato
        from .operaciones import efectivo

        self.admin.firma.save('empresa.png', ContentFile(_png_bytes()), save=True)
        fecha_elegida = date(2026, 11, 8)
        caja_real = JornadaCaja.objects.create(
            agencia=self.tru, fecha=timezone.localdate(), responsable=self.cajero_tru,
            inicial=Decimal('2000.00'), origen='Fondo inicial real',
        )
        cliente = self._cliente('81000091')
        p = sv.crear_prestamo(
            cliente, Decimal('1500'), 2, self.cajero_tru, True, fecha_elegida,
            requiere_ejemplar=True,
        )
        ejemplar = pdf_contrato(p)
        sv.firmar_prestamo(p, self.gerente_tru, ejemplar)

        sv.desembolsar(p, self.cajero_tru)

        p.refresh_from_db()
        primera_cuota = Cuota.objects.get(prestamo=p, numero=1)
        self.assertEqual(p.fecha_prestamo, fecha_elegida)
        self.assertEqual(timezone.localtime(p.fecha_tyc).date(), fecha_elegida)
        self.assertEqual(primera_cuota.fecha_vencimiento, fecha_elegida + timedelta(days=30))
        self.assertFalse(MovimientoCaja.objects.filter(jornada=caja_real).exists())
        self.assertEqual(efectivo(caja_real), Decimal('2000.00'))

    def test_fondo_cajero_denominaciones_y_pago_sin_caja(self):
        from .models import JornadaCaja, Remesa
        p = self._prestamo_activo('81000007', '1500', 2, sv.hoy())
        with self.assertRaises(ValidationError):
            sv.registrar_pago(p, Decimal(1), Pago.EFECTIVO, self.cajero_tru)
        self.client.force_login(self.cajero_tru)
        url = reverse('jornada', args=[self.tru.pk])
        self.assertRedirects(self.client.get(reverse('pago_nuevo', args=[p.pk])), reverse('fondos'))
        self.client.post(url, dict(accion='abrir', monto=2000, motivo='Manual'))
        self.assertFalse(JornadaCaja.objects.exists())
        self.client.post(reverse('fondos'), dict(accion='emitir', tipo='CAPITAL', monto=100,
                                                 motivo='Sin permiso', referencia='CAP-02'))
        self.assertFalse(Remesa.objects.exists())
        caja = self._abrir_desde_central()
        self.cajero_tru.firma.save('caja.png', ContentFile(_png_bytes()))
        self.client.post(url, dict(accion='salida', monto=100, motivo='Sin permiso'))
        self.assertFalse(caja.movimientos.exists())
        self.client.post(url, dict(accion='rendir', monto=2000, unidades_100=19))
        self.client.post(url, dict(accion='rendir', monto=1900, unidades_100=19))
        caja.refresh_from_db()
        self.assertIsNone(caja.rendido)
        self.client.post(url, dict(accion='rendir', monto=2000, unidades_100=20))
        caja.refresh_from_db()
        self.assertEqual(caja.diferencia, 0)
        self.assertIsNotNone(caja.rendido)

    @override_settings(YAPE_DEMO=True)
    def test_prepago_parcial_total_reversion_y_tcea(self):
        from .finanzas import liquidacion, tcea
        self._abrir_desde_central()
        p = self._prestamo_activo('81000008', '3000', 6, sv.hoy() - timedelta(days=12))
        original = list(p.cuotas.values_list('interes', 'monto'))
        inicial = sv.estado_cuenta(p).total_adeudado
        self.client.force_login(self.cajero_tru)
        self.assertContains(self.client.get(reverse('pago_nuevo', args=[p.pk])), 'Cancelar hoy')
        url = reverse('api_simular_pago', args=[p.pk])
        sim = self.client.get(url, {'prepago': '1', 'monto': 650}).json()
        pago = sv.registrar_pago(p, Decimal('650'), Pago.EFECTIVO, self.cajero_tru, prepago=True)
        self.assertEqual(sim['ahorro'], f'{pago.ahorro_interes:,.2f}')
        self.assertGreater(pago.ahorro_interes, 0)
        self.assertEqual(pago.capital_pagado + pago.interes_pagado, 650)
        self.assertEqual(pago.saldo_despues, inicial - 650 - pago.ahorro_interes)
        self.assertEqual(sv.estado_cuenta(p).total_adeudado, pago.saldo_despues)
        a_liquidar = liquidacion(sv.estado_cuenta(p))
        self.assertEqual(a_liquidar, p.monto - pago.capital_pagado)
        with self.assertRaises(ValidationError):
            sv.registrar_pago(p, a_liquidar + Decimal('0.01'), Pago.EFECTIVO, self.cajero_tru, prepago=True)
        final = sv.registrar_pago(p, a_liquidar, Pago.EFECTIVO, self.cajero_tru, prepago=True)
        p.refresh_from_db()
        self.assertEqual((p.estado, final.saldo_despues, p.cliente.cupo_disponible), (Prestamo.PAGADO, 0, 10000))
        certificado = reverse('documento', args=[p.pk, 'cancelacion'])
        self.assertTrue(self.client.get(certificado).content.startswith(b'%PDF'))
        self.assertTrue(self.client.get(reverse('cronograma_pdf', args=[p.pk])).content.startswith(b'%PDF'))
        sv.anular_pago(final, self.gerente_tru, 'Corrección de liquidación')
        self.assertEqual(self.client.get(certificado).status_code, 404)
        sv.anular_pago(pago, self.gerente_tru, 'Corrección de prepago')
        self.assertEqual(list(p.cuotas.values_list('interes', 'monto')), original)
        self.assertEqual(sv.estado_cuenta(p).total_adeudado, inicial)
        calendario = sv.generar_cronograma(10000, 30, 12, sv.hoy())
        self.assertAlmostEqual(tcea(10000, sv.hoy(), calendario), Decimal('30'), places=2)

    def test_cobro_historico_no_entra_en_la_nueva_jornada(self):
        from .operaciones import efectivo
        p = self._prestamo_activo('81000009', '1000', 2, sv.hoy())
        sv.registrar_pago(p, 100, Pago.EFECTIVO, self.cajero_tru, historico=True)
        j = self._abrir_desde_central()
        self.assertEqual(efectivo(j), 2000)
        self.client.force_login(self.cajero_tru)
        self.assertEqual(self.client.get(reverse('caja_diaria')).context['resumen']['total'], 0)
        sv.registrar_pago(p, 200, Pago.EFECTIVO, self.cajero_tru)
        self.assertEqual(efectivo(j), 2200)
        self.assertEqual(self.client.get(reverse('caja_diaria')).context['resumen']['total'], 200)
        self.assertEqual(Pago.objects.count(), 2)

    @override_settings(YAPE_DEMO=True)
    def test_documentos_previos_sin_reserva(self):
        self.config.terminos_condiciones = 'Pagadero en cuotas cada 30 días.'
        self.config.dias_entre_cuotas = 30
        self.config.save()
        cliente = self._cliente('81000015')
        self.client.force_login(self.cajero_tru)
        pagina = self.client.get(reverse('prestamo_nuevo'))
        self.assertContains(pagina, 'Ver contrato')
        self.assertContains(pagina, 'mes calendario')
        self.assertNotContains(pagina, 'cada 30 días')
        datos = {'dni': cliente.dni, 'monto': '2000', 'plazo_meses': '6'}
        for tipo in ('contrato', 'resumen', 'cronograma', 'privacidad', 'origen'):
            url = reverse('documento_previo', args=[tipo])
            self.assertEqual(self.client.get(url).status_code, 405)
            resp = self.client.post(url, datos)
            self.assertEqual(resp.status_code, 200, resp.content[:200])
            self.assertTrue(resp.content.startswith(b'%PDF'))
            self.assertIn('no-store', resp['Cache-Control'])
        self.assertFalse(cliente.prestamos.exists())
        self.assertEqual(cliente.cupo_disponible, Decimal('10000'))
        self.assertEqual(self.client.post(url, dict(datos, monto='10001')).status_code, 400)
        self.client.force_login(self.cajero_piu)
        self.assertEqual(self.client.post(url, datos).status_code, 400)
        self.client.force_login(self.cajero_tru)
        self.client.post(reverse('prestamo_nuevo'), datos)
        self.assertFalse(cliente.prestamos.exists())
        self.client.post(reverse('prestamo_nuevo'), dict(datos, tyc='on'))
        self.assertIn('mes calendario', cliente.prestamos.get().tyc_texto)

    @override_settings(YAPE_DEMO=True)
    def test_adjunto_ajeno_y_correccion_sin_nuevo_desembolso(self):
        from .models import AdjuntoObservado
        from .pdf import pdf_contrato
        from django.core.files.uploadedfile import SimpleUploadedFile
        from pypdf import PdfWriter
        cliente = self._cliente('81000042')
        p = sv.crear_prestamo(cliente, Decimal('1500'), 2, self.cajero_tru, True)
        otro = sv.crear_prestamo(cliente, Decimal('1200'), 3, self.cajero_tru, True)
        with self.assertRaises(ValidationError):
            sv.firmar_prestamo(p, self.gerente_tru, pdf_contrato(otro))
        doc = PdfWriter()
        for _ in range(8):
            doc.add_blank_page(width=595, height=842)
        buf = io.BytesIO()
        doc.write(buf)
        ajeno = buf.getvalue()
        with self.assertRaises(ValidationError):
            sv.firmar_prestamo(p, self.gerente_tru, ajeno)
        p = sv.firmar_prestamo(p, self.gerente_tru, pdf_contrato(p))
        Prestamo.objects.filter(pk=p.pk).update(ejemplar_firmado=ajeno)
        with self.assertRaises(ValidationError):
            sv.desembolsar(p, self.cajero_tru)
        self.client.force_login(self.cajero_tru)
        url = reverse('contrato_pdf', args=[p.pk])
        self.assertEqual(self.client.get(url).content, p.contrato_archivado)
        ficha = self.client.get(reverse('prestamo_detalle', args=[p.pk]))
        self.assertContains(ficha, 'Adjunto observado')
        self.assertNotContains(ficha, 'Descargar contrato firmado')
        self.assertNotContains(ficha, 'Confirmar desembolso')
        with self.assertRaises(ValidationError):
            sv.corregir_ejemplar(p, self.gerente_piu, p.ejemplar_firmado)
        self.client.force_login(self.gerente_tru)
        from pypdf import PdfReader
        doc = PdfWriter(clone_from=PdfReader(io.BytesIO(p.contrato_archivado)))
        buf = io.BytesIO()
        doc.write(buf)
        self.client.post(reverse('prestamo_firmar', args=[p.pk]), {
            'corregir': 'si', 'firmas_revisadas': 'si',
            'ejemplar': SimpleUploadedFile('contrato.pdf', buf.getvalue())})
        self.assertEqual(AdjuntoObservado.objects.get(prestamo=p).archivo, ajeno)
        self.assertEqual(self.client.get(url).content, buf.getvalue())
        self.assertEqual(self.client.get(url + '?copia=1').content, p.contrato_archivado)
        p.refresh_from_db()
        self.assertEqual(p.estado, Prestamo.PENDIENTE)
        self.assertFalse(p.cuotas.exists())

    @override_settings(YAPE_DEMO=True)
    def test_pendientes_separados_por_firma_y_sede(self):
        from .pdf import pdf_contrato
        p = sv.crear_prestamo(self._cliente('81000041'), Decimal('1500'), 2, self.cajero_tru, True)
        inicio = reverse('inicio')
        detalle = reverse('prestamo_detalle', args=[p.pk])
        self.client.force_login(self.gerente_tru)
        firmas = self.client.get(inicio, {'estado': 'PENDIENTE'})
        self.assertContains(firmas, p.codigo)
        self.assertEqual(firmas.context['pendientes_firma'], 1)
        self.assertContains(self.client.get(detalle), 'Pendiente de firma')
        sv.firmar_prestamo(p, self.gerente_tru, pdf_contrato(p))
        firmas = self.client.get(inicio, {'estado': 'PENDIENTE'})
        self.assertNotContains(firmas, p.codigo)
        self.assertEqual(firmas.context['pendientes_firma'], 0)
        self.assertEqual(firmas.context['pendientes_desembolso'], 1)
        self.client.force_login(self.cajero_tru)
        portada = self.client.get(inicio)
        self.assertNotContains(portada, p.codigo)
        self.assertContains(portada, 'Por desembolsar')
        lista = self.client.get(inicio, {'estado': 'DESEMBOLSO'})
        self.assertContains(lista, p.codigo)
        self.assertContains(lista, 'Pendiente de desembolso')
        ficha = self.client.get(detalle)
        self.assertContains(ficha, 'Pendiente de desembolso')
        self.assertNotContains(ficha, 'Pendiente de firma')
        self.client.force_login(self.cajero_piu)
        otra = self.client.get(inicio, {'estado': 'DESEMBOLSO'})
        self.assertNotContains(otra, p.codigo)
        self.assertEqual(otra.context['pendientes_desembolso'], 0)

    @override_settings(YAPE_DEMO=True)
    def test_mutuo_castillo_respeta_modelo_y_separa_anexos(self):
        from pypdf import PdfReader
        from .mutuo import PLANTILLA, MODELO_PRIVADO
        from unittest.mock import patch
        from .pdf import pdf_contrato
        cliente = self._cliente('81000030')
        p = sv.crear_prestamo(cliente, Decimal('5000'), 5, self.cajero_tru, True, sv.hoy())
        with patch('prestamos.mutuo.MODELO_PRIVADO', PLANTILLA):
            copia = PdfReader(io.BytesIO(pdf_contrato(p)))
        base = PdfReader(PLANTILLA)
        self.assertEqual(len(copia.pages), 3)
        for i, pg in enumerate(copia.pages):
            self.assertIn(' '.join(base.pages[i].extract_text().split()), ' '.join(pg.extract_text().split()))
            self.assertEqual(len(pg.images), 0)
        uno = copia.pages[0].extract_text()
        self.assertIn('10190981245', uno)
        self.assertIn('Edward Fernando Castillo Robles', uno)
        self.assertIn(cliente.nombre_completo, uno)
        self.assertIn(p.codigo, uno)
        self.assertIn(cliente.dni, copia.pages[2].extract_text())
        if MODELO_PRIVADO.is_file():
            con_firma = PdfReader(io.BytesIO(pdf_contrato(p)))
            pagina = con_firma.pages[2]
            self.assertEqual(len(pagina.images), 1)
            self.assertEqual(pagina.images[0].data, PdfReader(MODELO_PRIVADO).pages[2].images[0].data)
            self.assertIn('FIRMA PREIMPRESA DEL PRESTAMISTA', pagina.extract_text())
            self.assertIn(cliente.dni, pagina.extract_text())
            p.refresh_from_db()
            self.assertFalse(p.fecha_firma or p.ejemplar_firmado)
        self.client.force_login(self.cajero_tru)
        detalle = self.client.get(reverse('prestamo_detalle', args=[p.pk]))
        for n in (1, 2, 4, 5):
            self.assertContains(detalle, f'Anexo {n} ·')
        self.assertNotContains(detalle, 'Anexo 3 ·')
        self.assertTrue(self.client.get(reverse('cronograma_pdf', args=[p.pk])).content.startswith(b'%PDF'))

    @override_settings(YAPE_DEMO=True)
    def test_revision_anterior_no_duplica_prestamo(self):
        from pypdf import PdfReader
        from .models import Bitacora
        cliente = self._cliente('81000031')
        p = sv.crear_prestamo(cliente, Decimal('5000'), 5, self.cajero_tru, True, sv.hoy())
        original = 'Préstamos Costa Norte S.A.C. | RUC 20601234568 | Trujillo'
        Prestamo.objects.filter(pk=p.pk).update(empresa_snapshot=original)
        p.refresh_from_db()
        previo = p.fecha_tyc
        url = reverse('revisar_empresa', args=[p.pk])
        self.client.force_login(self.cajero_piu)
        self.assertEqual(self.client.post(url, {'aceptacion': 'si'}).status_code, 404)
        self.client.force_login(self.cajero_tru)
        self.assertContains(self.client.get(reverse('prestamo_detalle', args=[p.pk])), 'Registrar nueva aceptación')
        pdf = self.client.get(reverse('contrato_pdf', args=[p.pk])).content
        self.assertIn('10190981245', PdfReader(io.BytesIO(pdf)).pages[0].extract_text())
        with self.assertRaises(ValidationError):
            sv.firmar_prestamo(p, self.gerente_tru, pdf)
        self.client.post(url, {})
        p.refresh_from_db()
        self.assertEqual((p.empresa_snapshot, p.fecha_tyc), (original, previo))
        for _ in range(2):
            self.client.post(url, {'aceptacion': 'si'})
        p.refresh_from_db()
        self.assertIn('Préstamos Castillo', p.empresa_snapshot)
        self.assertEqual(cliente.prestamos.count(), 1)
        self.assertEqual(cliente.cupo_disponible, Decimal('5000'))
        self.assertEqual(Bitacora.objects.filter(accion='REVISION_PRESTAMISTA').count(), 1)
        self.assertFalse(p.fecha_firma)

    def test_intersede_caja_y_gerencia(self):
        p = self._prestamo_activo('81000019', '2000', 6, sv.hoy(), self.piu)
        self.client.force_login(self.cajero_tru)
        detalle = reverse('prestamo_detalle', args=[p.pk])
        self.assertNotContains(self.client.get(detalle), reverse('pago_nuevo', args=[p.pk]))
        j = self._caja_de_prueba()
        self.assertContains(self.client.get(detalle), reverse('pago_nuevo', args=[p.pk]))
        pago = sv.registrar_pago(p, Decimal('150'), Pago.EFECTIVO, self.cajero_tru)
        self.assertEqual(pago.jornada_id, j.pk)
        self.assertEqual(pago.agencia, self.tru)
        self.assertEqual(pago.prestamo.agencia, self.piu)
        resp = self.client.get(reverse('caja_diaria'))
        self.assertContains(resp, 'Caja abierta')
        self.assertEqual(resp.context['esperado'], Decimal('2150'))
        self.assertContains(self.client.get(reverse('comprobante', args=[pago.pk])), 'Préstamo de Piura')
        self.client.force_login(self.gerente_tru)
        panel = self.client.get(reverse('panel_gerencial'))
        self.assertContains(panel, 'Préstamo de <strong>Piura</strong>')
        self.assertEqual(panel.context['kpis']['recaudado'], Decimal('150'))
        self.client.force_login(self.gerente_piu)
        self.assertEqual(self.client.get(reverse('panel_gerencial')).context['kpis']['recaudado'], 0)

    def test_cliente_y_caja_sin_apertura(self):
        c = self._cliente('81000025')
        self.client.force_login(self.cajero_tru)
        self.assertContains(self.client.get(reverse('cliente_editar', args=[c.pk])), 'Cupo disponible')
        self.assertContains(self.client.get(reverse('cliente_nuevo')), 'Margen mensual')
        self.assertContains(self.client.get(reverse('caja_diaria')), 'Sin apertura')
        self._caja_de_prueba()
        self.assertContains(self.client.get(reverse('jornada', args=[self.tru.pk])), 'data-esperado="2000.00"')

    def test_firma_equipo_dibujo_y_archivo(self):
        import base64
        from django.core.files.uploadedfile import SimpleUploadedFile
        from PIL import ImageDraw
        self.client.force_login(self.gerente_tru)
        url = reverse('firma_equipo', args=[self.cajero_tru.pk])
        pagina = self.client.get(url)
        self.assertContains(pagina, 'id="canvas-firma"')
        self.assertContains(pagina, 'name="firma_base64"')
        self.assertContains(pagina, 'name="firma"')
        dibujo = Image.new('RGB', (600, 230), 'white')
        ImageDraw.Draw(dibujo).line([(20, 150), (70, 40), (120, 150)], fill='navy', width=4)
        buf = io.BytesIO()
        dibujo.save(buf, 'PNG')
        uri = 'data:image/png;base64,' + base64.b64encode(buf.getvalue()).decode()
        self.assertRedirects(self.client.post(url, {'firma_base64': uri}), reverse('equipo'))
        self.cajero_tru.refresh_from_db()
        with self.cajero_tru.firma.open('rb') as archivo:
            self.assertLess(Image.open(archivo).convert('L').getpixel((45, 95)), 120)
        archivo = SimpleUploadedFile('firma.png', _png_bytes(), content_type='image/png')
        self.assertRedirects(self.client.post(url, {'firma': archivo}), reverse('equipo'))
        self.cajero_tru.refresh_from_db()
        self.assertEqual(self.cajero_tru.firma.width, 40)

    def test_privacidad_intersede_y_firmas(self):
        self._caja_de_prueba()
        p = self._prestamo_activo('81000010', '2000', 4, sv.hoy())
        pago = sv.registrar_pago(p, 100, Pago.EFECTIVO, self.cajero_tru)
        self.client.force_login(self.gerente_piu)
        self.assertContains(self.client.get(reverse('inicio'), {'q': p.codigo}), p.codigo)
        for vista, pk in [('cliente_detalle', p.cliente_id), ('comprobante', pago.pk),
                          ('comprobante_pdf', pago.pk), ('qr_recibo', pago.pk), ('cronograma_pdf', p.pk)]:
            self.assertEqual(self.client.get(reverse(vista, args=[pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse('contrato_pdf', args=[p.pk])).status_code, 403)
        self.assertEqual(self.client.get(reverse('firma_equipo', args=[self.cajero_tru.pk])).status_code, 404)
        self.assertRedirects(self.client.get(reverse('mi_firma')), reverse('inicio'))
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(reverse('firma_equipo', args=[self.gerente_tru.pk])).status_code, 200)
        self.assertEqual(self.client.get(reverse('firma_equipo', args=[self.cajero_tru.pk])).status_code, 404)

    @override_settings(YAPE_DEMO=True)
    def test_gestiones_correo_aislado_y_expediente(self):
        from django.core import mail
        from .models import Gestion
        self._caja_de_prueba()
        p = self._prestamo_activo('81000011', '2000', 4, sv.hoy())
        pago = sv.registrar_pago(p, 100, Pago.EFECTIVO, self.cajero_tru)
        self.client.force_login(self.cajero_tru)
        recibo = self.client.get(reverse('comprobante', args=[pago.pk]))
        self.assertNotContains(recibo, 'Verificar correo y adjuntos')
        self.assertNotContains(recibo, 'Sin envío externo')
        self.assertNotContains(recibo, reverse('correo_demo', args=[pago.pk]))
        self.client.post(reverse('correo_demo', args=[pago.pk]))
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(len(mail.outbox[0].attachments), 2)
        self.assertEqual(mail.outbox[0].to, ['cliente@example.invalid'])
        url = reverse('gestiones')
        self.assertContains(self.client.get(url), 'Atención y seguimiento')
        self.client.post(url, dict(tipo='RECLAMO', agencia=self.piu.pk, referencia='Prueba',
                                   detalle='Revisar el recibo', vencimiento='2026-12-14'))
        g = Gestion.objects.get()
        self.assertEqual(g.agencia_id, self.tru.pk)
        ficha = reverse('gestion_ficha', args=[g.pk])
        self.assertTrue(self.client.get(ficha).content.startswith(b'%PDF'))
        self.client.force_login(self.gerente_piu)
        self.assertEqual(self.client.get(ficha).status_code, 404)
        self.client.force_login(self.gerente_tru)
        self.client.post(ficha, dict(respuesta='Verificación realizada en ventanilla'))
        self.client.post(ficha, dict(respuesta='No sobrescribir la respuesta'))
        g.refresh_from_db()
        self.assertEqual(g.respuesta, 'Verificación realizada en ventanilla')
        fiscal = reverse('documento_fiscal', args=[pago.pk])
        self.assertContains(self.client.get(fiscal), 'Descargar borrador XML')
        archivo = self.client.get(fiscal, {'borrador': '1'})
        self.assertContains(archivo, 'validezFiscal="NINGUNA"')
        self.assertNotContains(archivo, p.cliente.dni)

    def test_mora_con_abono_de_prueba_e_interes_pendiente(self):
        self._caja_de_prueba()
        p = self._prestamo_activo('81000012', '3000', 3, date(2026, 11, 3))
        vencida = p.cuotas.first()
        self.assertEqual(sv.estado_cuenta(p).mora_pendiente, sv.r2(vencida.monto * Decimal('.05')))
        pago = sv.registrar_pago(p, 200, Pago.EFECTIVO, self.cajero_tru)
        self.assertTrue(pago.congela_mora)
        self.assertEqual(sv.estado_cuenta(p, date(2026, 12, 31)).mora_pendiente, 0)
        saldo = vencida.monto - (Decimal(200) - pago.mora_pagada)
        self.assertEqual(sv.estado_cuenta(p, date(2027, 1, 1)).mora_pendiente, sv.r2(saldo * Decimal('.01')))
        sv.anular_pago(pago, self.gerente_tru, 'Corrección del abono')
        self.assertEqual(sv.estado_cuenta(p, date(2026, 12, 9)).mora_pendiente, sv.r2(vencida.monto * Decimal('.06')))

    def test_cupo_reserva_pago_final_y_anulacion(self):
        self._caja_de_prueba()
        p = self._prestamo_activo('81000004', '4000', 2, sv.hoy())
        sv.crear_prestamo(p.cliente, Decimal('2000'), 2, self.cajero_tru, True)
        self.assertEqual(p.cliente.cupo_disponible, 4000)
        sv.registrar_pago(p, p.cuotas.first().monto, Pago.EFECTIVO, self.cajero_tru)
        self.assertEqual(p.cliente.cupo_disponible, 4000)
        pago = sv.registrar_pago(p, sv.estado_cuenta(p).total_adeudado, Pago.TRANSFERENCIA,
                                 self.cajero_tru, banco='BCP', numero_operacion='BCP123456')
        self.assertEqual(p.cliente.cupo_disponible, 8000)
        sv.anular_pago(pago, self.gerente_tru, 'Reversión de cuota final')
        self.assertEqual(p.cliente.cupo_disponible, 4000)

    def test_fin_mes_calendario_e_historico(self):
        for anio, dia in [(2027, 28), (2028, 29)]:
            inicio = date(anio, 1, 31)
            args = (Decimal('4000'), Decimal('30'), 2, inicio)
            filas = sv.generar_cronograma(*args, mensual=True)
            self.assertEqual([f['fecha_vencimiento'] for f in filas],
                             [date(anio, 2, dia), date(anio, 3, 31)])
            self.assertEqual(sv.generar_cronograma(*args)[0]['fecha_vencimiento'], inicio + timedelta(days=30))

    def test_inicio_no_extiende_mes_por_semana_compartida(self):
        self.config.fecha_simulada = date(2026, 12, 31)
        self.config.save()
        p = self._prestamo_activo('81000005', '1000', 1, date(2026, 11, 2))
        # Simula un calendario histórico con carencia hasta enero.
        p.cuotas.update(fecha_vencimiento=date(2027, 1, 2))
        self.client.force_login(self.cajero_tru)
        self.assertNotContains(self.client.get(reverse('inicio')), p.codigo)
        self.assertContains(self.client.get(reverse('inicio'), {'q': p.codigo}), p.codigo)

    def test_cronograma_historico_y_metodo_frances(self):
        cl = self._cliente('10000001')
        p = sv.crear_prestamo(cl, Decimal('1000'), 3, self.cajero_tru, True, date(2026, 12, 8))
        self.assertEqual(p.cuotas.count(), 0)
        sv.firmar_prestamo(p, self.gerente_tru, historico=True)
        cuotas = list(p.cuotas.all())
        self.assertEqual(len(cuotas), 3)
        self.assertEqual(sum(c.capital for c in cuotas), Decimal('1000.00'))
        self.assertEqual(cuotas[0].fecha_vencimiento, date(2027, 1, 7))  # 30 días exactos

    def test_doble_dni_bloqueado_y_prestamos_dentro_del_cupo(self):
        cl = self._cliente('20000002')
        form_dup = ClienteForm(data={
            'dni': '20000002', 'nombres': 'Pedro', 'apellido_paterno': 'Silva', 'apellido_materno': 'Rios',
            'fecha_nacimiento': '1992-05-05', 'celular': '948999888', 'email': '',
            'direccion': 'Calle Real 123', 'agencia': self.tru.pk,
        }, usuario=self.cajero_tru)
        self.assertFalse(form_dup.is_valid())
        self.assertIn('dni', form_dup.errors)

        sv.crear_prestamo(cl, Decimal('1500'), 6, self.cajero_tru, True)
        sv.crear_prestamo(cl, Decimal('1000'), 2, self.cajero_tru, True)
        self.assertEqual(cl.cupo_disponible, Decimal('7500'))

    def test_validaciones_modo_normal_vs_pruebas(self):
        cl = self._cliente('30000003')
        self.config.modo_pruebas = False
        self.config.save()

        f_bajo = PrestamoForm(data={'dni': cl.dni, 'monto': '500', 'plazo_meses': 3, 'tyc': True},
                              usuario=self.cajero_tru)
        self.assertFalse(f_bajo.is_valid())
        self.assertIn('monto', f_bajo.errors)

        f_plazo = PrestamoForm(data={'dni': cl.dni, 'monto': '1500', 'plazo_meses': 61, 'tyc': True},
                               usuario=self.cajero_tru)
        self.assertFalse(f_plazo.is_valid())

        self.config.modo_pruebas = True
        self.config.save()
        f_sol = PrestamoForm(data={'dni': cl.dni, 'monto': '1', 'plazo_meses': 1, 'tyc': True},
                             usuario=self.cajero_tru)
        self.assertTrue(f_sol.is_valid())

    def test_mora_1_porciento_congelacion_mes_y_reinicio_mes_siguiente(self):
        # Préstamo firmado el 05/11/2026 -> Cuota 1 vence el 05/12/2026
        p = self._prestamo_activo('40000004', '1000', 2, date(2026, 11, 5))
        cuota1 = p.cuotas.get(numero=1)
        self.assertEqual(cuota1.fecha_vencimiento, date(2026, 12, 5))

        # Al 08/12/2026: 3 días de atraso -> 3% de cuota1.monto
        self.config.fecha_simulada = date(2026, 12, 8)
        self.config.save()
        ec_08 = sv.estado_cuenta(p)
        esperada_3d = sv.r2(cuota1.monto * Decimal('0.03'))
        self.assertEqual(ec_08.mora_pendiente, esperada_3d)

        # El 10/12/2026 (5 días de mora) el cliente amortiza S/ 200
        self.config.fecha_simulada = date(2026, 12, 10)
        self.config.save()
        mora_5d = sv.r2(cuota1.monto * Decimal('0.05'))
        self._caja_de_prueba()
        pago = sv.registrar_pago(p, Decimal('200.00'), Pago.EFECTIVO, self.cajero_tru, Decimal('200.00'))
        self.assertTrue(pago.congela_mora)
        self.assertEqual(pago.mora_pagada, mora_5d)

        # El 25/12/2026 (mismo mes): la mora está detenida -> mora pendiente = 0
        self.config.fecha_simulada = date(2026, 12, 25)
        self.config.save()
        ec_25 = sv.estado_cuenta(p)
        self.assertEqual(ec_25.cuotas[0].mora_pendiente, Decimal('0.00'))

        # El 03/01/2027 (mes siguiente, 3 días de enero): vuelve a correr 1% diario sobre el saldo de cuota 1
        self.config.fecha_simulada = date(2027, 1, 3)
        self.config.save()
        ec_ene = sv.estado_cuenta(p)
        saldo_cuota1 = ec_ene.cuotas[0].pendiente
        self.assertEqual(ec_ene.cuotas[0].mora_pendiente, sv.r2(saldo_cuota1 * Decimal('0.03')))

    @override_settings(YAPE_DEMO=False)  # Flujo ordinario sin puente Android
    def test_colores_y_cambio_a_negro_al_pagar(self):
        self._caja_de_prueba()
        hoy = date(2026, 12, 8)  # Martes
        p_rojo = self._prestamo_activo('50000001', '1000', 2, hoy - timedelta(days=33))   # venció hace 3 días
        p_amar = self._prestamo_activo('50000002', '1000', 2, hoy - timedelta(days=30))   # vence hoy
        p_verd = self._prestamo_activo('50000003', '1000', 2, hoy - timedelta(days=28))   # vence jueves (esta semana)

        self.assertEqual(sv.estado_cuenta(p_rojo, hoy).color, 'rojo')
        self.assertEqual(sv.estado_cuenta(p_amar, hoy).color, 'amarillo')
        self.assertEqual(sv.estado_cuenta(p_verd, hoy).color, 'verde')
        self.client.force_login(self.cajero_tru)
        listado = self.client.get(reverse('inicio'))
        for clase in ('fila-roja', 'fila-amarilla', 'fila-verde'):
            self.assertContains(listado, f'class="{clase}"')

        # Al pagar la cuota de hoy, el color cambia a negro
        cuota_hoy = p_amar.cuotas.first()
        sv.registrar_pago(p_amar, cuota_hoy.monto, Pago.YAPE, self.cajero_tru, numero_operacion='84512369')
        self.assertEqual(sv.estado_cuenta(p_amar, hoy).color, 'negro')
        self.assertContains(self.client.get(reverse('inicio')), 'class="fila-negra"')

        # Número de operación Yape duplicado debe fallar
        with self.assertRaises(ValidationError):
            sv.registrar_pago(p_verd, Decimal('100'), Pago.YAPE, self.cajero_tru, numero_operacion='84512369')

    def test_visibilidad_lista_inicial_vs_busqueda(self):
        self._caja_de_prueba()
        hoy = date(2026, 12, 8)
        p_vig = self._prestamo_activo('60000001', '1000', 3, hoy - timedelta(days=20))    # vence 18/12 (mes actual)
        p_mor = self._prestamo_activo('60000002', '1000', 3, hoy - timedelta(days=95))    # moroso
        p_pag = self._prestamo_activo('60000003', '1000', 1, hoy - timedelta(days=30))    # pagado
        ec_pag = sv.estado_cuenta(p_pag, hoy)
        sv.registrar_pago(p_pag, ec_pag.total_adeudado, Pago.EFECTIVO, self.cajero_tru)

        p_jud = self._prestamo_activo('60000004', '1000', 3, hoy - timedelta(days=130))   # judicial
        sv.enviar_a_judicial(p_jud, self.gerente_tru, 'Incumplimiento mayor a 90 días.')

        p_otra = self._prestamo_activo('60000005', '1000', 3, hoy - timedelta(days=35), agencia=self.piu)

        self.client.force_login(self.cajero_tru)
        resp = self.client.get(reverse('inicio'))
        codigos = [ec.prestamo.codigo for ec in resp.context['pagina']]
        self.assertIn(p_vig.codigo, codigos)
        self.assertIn(p_mor.codigo, codigos)
        self.assertNotIn(p_pag.codigo, codigos)
        self.assertNotIn(p_jud.codigo, codigos)
        self.assertNotIn(p_otra.codigo, codigos)

        # Al buscar explícitamente aparecen pagados, judiciales y de otras agencias
        self.assertContains(self.client.get(reverse('inicio'), {'q': '60000003'}), p_pag.codigo)
        self.assertContains(self.client.get(reverse('inicio'), {'q': '60000004'}), p_jud.codigo)
        self.assertContains(self.client.get(reverse('inicio'), {'q': '60000005'}), p_otra.codigo)

        # Comprobante PDF, Contrato PDF y Excel responden 200
        pago = p_pag.pagos.first()
        self.assertEqual(self.client.get(reverse('comprobante_pdf', args=[pago.pk])).status_code, 200)
        self.assertEqual(self.client.get(reverse('contrato_pdf', args=[p_vig.pk])).status_code, 200)
        self.assertEqual(self.client.get(reverse('cronograma_pdf', args=[p_vig.pk])).status_code, 200)
        self.assertEqual(self.client.get(reverse('exportar_excel')).status_code, 200)

    def test_permisos_entre_agencias_y_roles(self):
        cl_tru = self._cliente('70000001', self.tru, self.cajero_tru)
        p_tru = sv.crear_prestamo(cl_tru, Decimal('2000'), 4, self.cajero_tru, True)

        # Cajero no puede firmar ni entrar a modo pruebas
        with self.assertRaises(ValidationError):
            sv.firmar_prestamo(p_tru, self.cajero_tru)
        self.client.force_login(self.cajero_tru)
        self.assertEqual(self.client.get(reverse('modo_pruebas')).status_code, 302)

        # Gerente de Piura NO puede firmar un préstamo de Trujillo
        with self.assertRaises(ValidationError):
            sv.firmar_prestamo(p_tru, self.gerente_piu)

        # Cajero de Piura NO puede editar cliente de Trujillo
        self.client.force_login(self.cajero_piu)
        resp_edit = self.client.post(reverse('cliente_editar', args=[cl_tru.pk]), {'nombres': 'HACK'})
        self.assertEqual(resp_edit.status_code, 302)
        cl_tru.refresh_from_db()
        self.assertEqual(cl_tru.nombres, 'JUAN')

    def test_transferencia_normalizacion_y_pdf_con_caracteres_especiales(self):
        self._caja_de_prueba()
        cl = self._cliente('80000001')
        cl.direccion = 'Av. Grau & Bolognesi <Interior 2>'
        cl.save()
        p = sv.crear_prestamo(cl, Decimal('1200'), 2, self.cajero_tru, True, date(2026, 11, 8))
        sv.firmar_prestamo(p, self.gerente_tru, historico=True)

        pago = sv.registrar_pago(p, Decimal('300'), Pago.TRANSFERENCIA, self.cajero_tru,
                                 numero_operacion='TR-009988', banco='bcp')
        self.assertEqual(pago.banco, 'BCP')
        with self.assertRaises(ValidationError):
            sv.registrar_pago(p, Decimal('100'), Pago.TRANSFERENCIA, self.cajero_tru,
                              numero_operacion='TR-009988', banco=' BCP ')

        # PDF no debe romperse con '&' o '<' en dirección/empresa
        self.client.force_login(self.cajero_tru)
        self.assertEqual(self.client.get(reverse('contrato_pdf', args=[p.pk])).status_code, 200)
        self.assertEqual(self.client.get(reverse('comprobante_pdf', args=[pago.pk])).status_code, 200)

    def test_judicial_bloqueado_antes_de_90_dias_en_modo_normal_y_notificaciones(self):
        hoy = date(2026, 12, 8)
        p_reciente = self._prestamo_activo('90000001', '1500', 3, hoy - timedelta(days=40))  # 10 días de atraso
        self.config.modo_pruebas = False
        self.config.save()

        # En modo normal, con 10 días de mora (< 90), no se puede enviar a judicial
        with self.assertRaises(ValidationError):
            sv.enviar_a_judicial(p_reciente, self.gerente_tru, 'Intento prematuro de judicial.')

        # Notificaciones: préstamo cuya cuota vence en 3 días (dias_aviso_previo = 3)
        self.config.modo_pruebas = True
        self.config.fecha_simulada = hoy
        self.config.save()
        self._prestamo_activo('90000002', '1500', 3, hoy - timedelta(days=27))  # cuota 1 vence hoy + 3 días
        n1 = sv.generar_notificaciones(hoy, enviar_correo=True)
        n2 = sv.generar_notificaciones(hoy, enviar_correo=True)  # idempotente
        self.assertGreaterEqual(n1, 1)
        self.assertEqual(n2, 0)

    def test_parser_supabase_database_url(self):
        import dj_database_url
        url = 'postgresql://postgres.ref123:ClaveSegura@aws-0-sa-east-1.pooler.supabase.com:6543/postgres'
        parsed = dj_database_url.parse(url, conn_max_age=0, ssl_require=True)
        self.assertEqual(parsed['ENGINE'], 'django.db.backends.postgresql')
        self.assertEqual(parsed['PORT'], 6543)
        self.assertEqual(parsed['OPTIONS']['sslmode'], 'require')

    @override_settings(YAPE_DEMO=False)  # Reutilización tras anular solo en el flujo ordinario
    def test_fase1_anulacion_pago_reversion_y_qr_publico_y_caja(self):
        self._caja_de_prueba()
        from .views import token_comprobante

        hoy = date(2026, 12, 8)
        p = self._prestamo_activo('81000001', '1000', 1, hoy - timedelta(days=30))
        ec_ini = sv.estado_cuenta(p, hoy)
        total = ec_ini.total_adeudado

        pago = sv.registrar_pago(p, total, Pago.YAPE, self.cajero_tru, numero_operacion='96385274')
        p.refresh_from_db()
        self.assertEqual(p.estado, Prestamo.PAGADO)

        # Verificación pública por QR: vigente
        tok = token_comprobante(pago)
        resp_qr_ok = self.client.get(reverse('verificar_comprobante', args=[tok]))
        self.assertContains(resp_qr_ok, 'COMPROBANTE AUTÉNTICO Y VIGENTE')
        self.assertContains(self.client.get(reverse('verificar_comprobante', args=['token-falso'])),
                            'CÓDIGO INVÁLIDO')

        # Cajero o gerente de otra sede NO pueden anular
        with self.assertRaises(ValidationError):
            sv.anular_pago(pago, self.cajero_tru, 'Error de digitación en monto.')
        with self.assertRaises(ValidationError):
            sv.anular_pago(pago, self.gerente_piu, 'Intento desde otra sede.')

        # Gerente de Trujillo anula el pago -> préstamo vuelve a ACTIVO, saldo vuelve y operación Yape se libera
        sv.anular_pago(pago, self.gerente_tru, 'Error de préstamo seleccionado en ventanilla.')
        p.refresh_from_db()
        self.assertEqual(p.estado, Prestamo.ACTIVO)
        self.assertEqual(sv.estado_cuenta(p, hoy).total_adeudado, total)
        self.assertContains(self.client.get(reverse('verificar_comprobante', args=[tok])), 'COMPROBANTE ANULADO')

        # El N° de operación 96385274 ahora puede reutilizarse en un pago válido
        nuevo = sv.registrar_pago(p, Decimal('100'), Pago.YAPE, self.cajero_tru, numero_operacion='96385274')
        self.assertFalse(nuevo.anulado)

        # Vista de caja diaria y PDF de cierre responden 200 y cuadran los S/ 100 vigentes
        self.client.force_login(self.gerente_tru)
        r_caja = self.client.get(reverse('caja_diaria'))
        self.assertEqual(r_caja.status_code, 200)
        self.assertEqual(r_caja.context['resumen']['total'], Decimal('100.00'))
        self.assertEqual(r_caja.context['resumen']['anulados'], 1)
        self.assertEqual(self.client.get(reverse('caja_diaria_pdf')).status_code, 200)

    def test_fase2_apis_ventanilla_panel_gerencial_y_usuarios(self):
        cl = self._cliente('82000002', self.tru, self.cajero_tru)
        self.client.force_login(self.cajero_tru)

        r_dni = self.client.get(reverse('api_cliente_dni'), {'dni': '82000002'}).json()
        self.assertTrue(r_dni['encontrado'])
        self.assertTrue(r_dni['habilitado'])

        r_est = self.client.get(reverse('api_cuota_estimada'), {'monto': '2000', 'plazo': '6'}).json()
        self.assertTrue(r_est['ok'])
        self.assertEqual(Prestamo.objects.count(), 0)  # No crea préstamo ni cronograma

        # Panel gerencial accesible a gerente y admin, bloqueado a cajero
        self.assertEqual(self.client.get(reverse('panel_gerencial')).status_code, 302)
        self.client.force_login(self.gerente_tru)
        self.assertEqual(self.client.get(reverse('panel_gerencial')).status_code, 200)

        # Gestión de personal solo admin
        self.assertEqual(self.client.get(reverse('usuarios_lista')).status_code, 302)
        self.client.force_login(self.admin)
        resp_new_u = self.client.post(reverse('usuario_nuevo'), {
            'username': 'cajero_nuevo', 'first_name': 'Luis', 'last_name': 'Diaz',
            'email': 'luis@empresa.pe', 'rol': Usuario.CAJERO, 'agencia': self.tru.pk,
            'is_active': True, 'password': 'claveSegura123',
        })
        self.assertEqual(resp_new_u.status_code, 302)
        self.assertTrue(Usuario.objects.filter(username='cajero_nuevo').exists())

    def test_fase3_bitacora_bloqueo_login_imagen_y_healthcheck(self):
        from django.core.cache import cache
        from .models import Bitacora

        cache.clear()
        self._prestamo_activo('83000003', '1200', 3, date(2026, 12, 8))
        self.assertTrue(Bitacora.objects.filter(accion='PRESTAMO_CREADO').exists())
        self.assertTrue(Bitacora.objects.filter(accion='PRESTAMO_FIRMADO').exists())

        # Bloqueo tras 5 intentos fallidos de login
        for _ in range(5):
            self.client.post(reverse('login'), {'username': 'c_tru', 'password': 'mal'})
        # El 6to intento, incluso con contraseña correcta, debe quedar bloqueado temporalmente
        resp_bloq = self.client.post(reverse('login'), {'username': 'c_tru', 'password': 'pw'}, follow=True)
        self.assertContains(resp_bloq, 'bloqueada temporalmente')
        cache.clear()

        # Healthcheck y vista de bitácora
        self.assertEqual(self.client.get(reverse('healthcheck')).json()['status'], 'ok')
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(reverse('bitacora_lista')).status_code, 200)

    def test_fase4_adaptador_reniec_y_tarea_diaria_con_backup(self):
        import tempfile
        from pathlib import Path
        from django.core.management import call_command

        self._prestamo_activo('84000004', '1500', 3, date(2026, 12, 8) - timedelta(days=27))
        self.client.force_login(self.cajero_tru)
        # DNI ya existente se detecta en api_reniec_dni
        r_dup = self.client.get(reverse('api_reniec_dni'), {'dni': '84000004'}).json()
        self.assertTrue(r_dup['ya_registrado'])
        # DNI nuevo sin token opera limpio sin romperse
        with self.settings(RENIEC_API_TOKEN=''):
            r_new = self.client.get(reverse('api_reniec_dni'), {'dni': '84000099'}).json()
            self.assertFalse(r_new['ya_registrado'])
            self.assertFalse(r_new['disponible'])

        with tempfile.TemporaryDirectory() as tmpdir:
            call_command('tarea_diaria', backup_dir=tmpdir)
            archivos = list(Path(tmpdir).glob('respaldo_prestamos_*.json'))
            self.assertEqual(len(archivos), 1)

    def test_auditoria_5_agencias_y_cierre_con_mora_exacta(self):
        # Verifica las 5 agencias oficiales tras inicializar_sistema
        from django.core.management import call_command

        call_command('inicializar_sistema')
        nombres = set(Agencia.objects.values_list('nombre', flat=True))
        self.assertEqual(nombres, {'Chimbote', 'Trujillo', 'Chiclayo', 'Tumbes', 'Piura'})

        # Verifica que una cuota con mora solo se marca pagada cuando cubre capital + interés + mora
        tru = Agencia.objects.get(codigo='TRU')
        g = Usuario.objects.get(username='gerente_trujillo')
        c = Usuario.objects.get(username='cajero_trujillo')
        cl = self._cliente('95000005', tru, c)
        hoy = date(2026, 12, 8)
        self.config.modo_pruebas = True
        self.config.fecha_simulada = hoy
        self.config.save()

        p = sv.crear_prestamo(cl, Decimal('1000'), 1, c, True, hoy - timedelta(days=35))  # 5 días de mora
        sv.firmar_prestamo(p, g, historico=True)
        cuota = p.cuotas.first()
        # Si paga solo el monto de la cuota (sin la mora), aún queda saldo por los 5 días de mora -> sigue ACTIVO y rojo
        self._caja_de_prueba(c)
        sv.registrar_pago(p, cuota.monto, Pago.EFECTIVO, c)
        p.refresh_from_db()
        self.assertEqual(p.estado, Prestamo.ACTIVO)
        ec_parcial = sv.estado_cuenta(p, hoy)
        self.assertGreater(ec_parcial.total_adeudado, Decimal('0.00'))

        # Al pagar el saldo restante, recién pasa a PAGADO y color negro
        sv.registrar_pago(p, ec_parcial.total_adeudado, Pago.EFECTIVO, c)
        p.refresh_from_db()
        self.assertEqual(p.estado, Prestamo.PAGADO)
        self.assertEqual(sv.estado_cuenta(p, hoy).color, 'negro')

    def test_validaciones_a_full_datos_trampa_cliente_y_ruc(self):
        from .forms import ConfiguracionEmpresaForm, UsuarioSedeForm

        # 1. Nombres basura ('A', 'AAAA'), DNI secuencia ('12345678'), celular falso ('999999999'), dirección números ('123456')
        f_trampa = ClienteForm(data={
            'dni': '12345678', 'nombres': 'AAAA', 'apellido_paterno': 'X', 'apellido_materno': 'BBBB',
            'fecha_nacimiento': '1990-05-05', 'celular': '999999999', 'email': '',
            'direccion': '12345678', 'agencia': self.tru.pk,
        }, usuario=self.cajero_tru)
        self.assertFalse(f_trampa.is_valid())
        for campo in ('dni', 'nombres', 'apellido_paterno', 'apellido_materno', 'celular', 'direccion'):
            self.assertIn(campo, f_trampa.errors)

        # 2. Celular y correo duplicados en otro cliente + conflicto empleado
        self.cajero_tru.email = 'empleado@empresa.pe'
        self.cajero_tru.save()
        cl1 = self._cliente('71234501')
        cl1.celular = '948765432'
        cl1.email = 'unico@cliente.pe'
        cl1.save()

        f_dup_contacto = ClienteForm(data={
            'dni': '71234502', 'nombres': 'MARCO', 'apellido_paterno': 'DIAZ', 'apellido_materno': 'LUNA',
            'fecha_nacimiento': '1991-03-10', 'celular': '948765432', 'email': 'unico@cliente.pe',
            'direccion': 'Av. America Sur 410', 'agencia': self.tru.pk,
        }, usuario=self.cajero_tru)
        self.assertFalse(f_dup_contacto.is_valid())
        self.assertIn('celular', f_dup_contacto.errors)
        self.assertIn('email', f_dup_contacto.errors)

        f_emp_mail = ClienteForm(data={
            'dni': '71234503', 'nombres': 'MARCO', 'apellido_paterno': 'DIAZ', 'apellido_materno': 'LUNA',
            'fecha_nacimiento': '1991-03-10', 'celular': '948654321', 'email': 'empleado@empresa.pe',
            'direccion': 'Av. America Sur 410', 'agencia': self.tru.pk,
        }, usuario=self.cajero_tru)
        self.assertFalse(f_emp_mail.is_valid())
        self.assertIn('email', f_emp_mail.errors)

        # 3. Inmutabilidad de DNI si el cliente ya tiene préstamos
        sv.crear_prestamo(cl1, Decimal('1000'), 2, self.cajero_tru, True)
        f_edit_dni = ClienteForm(data={
            'dni': '79999991', 'nombres': 'JUAN', 'apellido_paterno': 'PEREZ', 'apellido_materno': 'GOMEZ',
            'fecha_nacimiento': '1990-01-10', 'celular': '948765432', 'email': 'unico@cliente.pe',
            'direccion': 'Av. Larco 500', 'agencia': self.tru.pk,
        }, instance=cl1, usuario=self.cajero_tru)
        self.assertTrue(f_edit_dni.is_valid())
        self.assertEqual(f_edit_dni.cleaned_data['dni'], '71234501')

        # 4. RUC SUNAT Módulo 11 inválido vs válido + protección de último Admin activo
        f_ruc_mal = ConfiguracionEmpresaForm(data={
            'nombre_empresa': 'Empresa X', 'ruc': '20601234567',  # dígito verificador incorrecto (es 8)
            'direccion_empresa': 'Av. Larco 123', 'tea': '30', 'mora_diaria': '1',
            'monto_minimo': '1000', 'monto_maximo': '50000', 'plazo_minimo': 1, 'plazo_maximo': 60,
            'dias_entre_cuotas': 30, 'edad_minima': 18, 'edad_maxima': 75,
            'dias_para_judicial': 90, 'dias_aviso_previo': 3, 'terminos_condiciones': 'TyC',
        }, instance=self.config)
        self.assertFalse(f_ruc_mal.is_valid())
        self.assertIn('ruc', f_ruc_mal.errors)

        f_auto_baja = UsuarioSedeForm(data={
            'username': 'admin', 'first_name': 'Admin', 'last_name': 'Uno',
            'email': '', 'rol': Usuario.CAJERO, 'agencia': self.tru.pk, 'is_active': False,
        }, instance=self.admin, editor=self.admin)
        self.assertFalse(f_auto_baja.is_valid())
        self.assertIn('is_active', f_auto_baja.errors)
        self.assertIn('rol', f_auto_baja.errors)

    def test_nombre_comercial_independiente_del_titular(self):
        from django.forms.models import model_to_dict
        from .forms import ConfiguracionEmpresaForm
        self.client.force_login(self.admin)
        url = reverse('configuracion_empresa')
        datos = model_to_dict(self.config, fields=ConfiguracionEmpresaForm.Meta.fields, exclude=['yape_qr'])
        datos.update(nombre_empresa='Préstamos Castillo', razon_social='Titular de prueba')
        self.assertEqual(self.client.post(url, datos).status_code, 302)
        self.config.refresh_from_db()
        self.assertEqual(self.config.nombre_empresa, 'Préstamos Castillo')
        self.assertEqual(self.config.razon_social, 'Titular de prueba')
        self.assertNotContains(self.client.get(url), "getElementById('id_nombre_empresa').value")

    def test_validaciones_a_full_riesgo_prestamo_y_caja(self):
        self._caja_de_prueba()
        hoy = date(2026, 12, 8)
        # 1. Edad + Plazo supera edad máxima (74 años + 36 meses = 77 > 75) en modo normal
        cl_mayor = Cliente.objects.create(
            dni='72345601', nombres='ROBERTO', apellido_paterno='SALAS', apellido_materno='VERA',
            fecha_nacimiento=date(1952, 6, 1), celular='948321654', email='mayor@test.pe',
            direccion='Jr. Pizarro 320', agencia=self.tru, registrado_por=self.cajero_tru,
        )
        self.config.modo_pruebas = False
        self.config.monto_maximo = Decimal('50000.00')
        self.config.save()

        f_edad_plazo = PrestamoForm(data={
            'dni': cl_mayor.dni, 'monto': '2000', 'plazo_meses': 36, 'tyc': True,
        }, usuario=self.cajero_tru)
        self.assertFalse(f_edad_plazo.is_valid())
        self.assertIn('plazo_meses', f_edad_plazo.errors)

        # Monto por encima del tope máximo (S/ 50,000) bloqueado en modo normal
        f_tope = PrestamoForm(data={
            'dni': cl_mayor.dni, 'monto': '80000', 'plazo_meses': 6, 'tyc': True,
        }, usuario=self.cajero_tru)
        self.assertFalse(f_tope.is_valid())
        self.assertIn('monto', f_tope.errors)

        # 2. Antecedente judicial bloquea nuevos préstamos aunque haya pagado después (en modo normal)
        self.config.modo_pruebas = True
        self.config.fecha_simulada = hoy
        self.config.save()
        p_jud = self._prestamo_activo('72345602', '1000', 1, hoy - timedelta(days=130))
        sv.enviar_a_judicial(p_jud, self.gerente_tru, 'Deuda en cobranza judicial.')
        ec_jud = sv.estado_cuenta(p_jud, hoy)
        sv.registrar_pago(p_jud, ec_jud.total_adeudado, Pago.TRANSFERENCIA, self.cajero_tru,
                          numero_operacion='BCP987654', banco='BCP')
        self.config.modo_pruebas = False
        self.config.save()
        with self.assertRaises(ValidationError):
            sv.crear_prestamo(p_jud.cliente, Decimal('1500'), 3, self.cajero_tru, True)

        # 3. Validaciones de Caja: Yape con letras ('ok'), vuelto absurdo (> S/ 200), banco fuera de catálogo y doble clic
        self.config.modo_pruebas = True
        self.config.save()
        p_caja = self._prestamo_activo('72345603', '2000', 4, hoy - timedelta(days=30))

        with self.assertRaises(ValidationError):  # Yape no numérico o corto
            sv.registrar_pago(p_caja, Decimal('100'), Pago.YAPE, self.cajero_tru, numero_operacion='yape12')
        with self.assertRaises(ValidationError):  # Vuelto > S/ 200 (error de digitación)
            sv.registrar_pago(p_caja, Decimal('100'), Pago.EFECTIVO, self.cajero_tru, monto_recibido=Decimal('1000'))
        with self.assertRaises(ValidationError):  # Banco inventado
            sv.registrar_pago(p_caja, Decimal('100'), Pago.TRANSFERENCIA, self.cajero_tru,
                              numero_operacion='OP987654', banco='BANCO FANTASMA')

        # Doble envío idéntico en menos de 5 segundos bloqueado por idempotencia
        sv.registrar_pago(p_caja, Decimal('120'), Pago.EFECTIVO, self.cajero_tru, monto_recibido=Decimal('150'))
        with self.assertRaises(ValidationError):
            sv.registrar_pago(p_caja, Decimal('120'), Pago.EFECTIVO, self.cajero_tru, monto_recibido=Decimal('150'))

    def test_vulnerabilidades_spoofing_ip_idor_excel_injection_y_constraint_bd(self):
        from django.core.cache import cache
        from django.db import IntegrityError, transaction
        from .views import _celda_segura_excel

        # 1. Anti-Formula Injection en Excel
        self.assertEqual(_celda_segura_excel('=CMD|" /C calc"!A0'), "'=CMD|\" /C calc\"!A0")
        self.assertEqual(_celda_segura_excel('+SUM(1,1)'), "'+SUM(1,1)")
        self.assertEqual(_celda_segura_excel('CARLOS PEREZ'), 'CARLOS PEREZ')

        # 2. Anti-IP Spoofing en X-Forwarded-For: rotar cabeceras falsas NO evade el bloqueo de cuenta
        cache.clear()
        for i in range(5):
            self.client.post(reverse('login'), {'username': 'c_tru', 'password': 'mal'},
                             HTTP_X_FORWARDED_FOR=f'10.0.0.{i}')
        resp_spoof = self.client.post(reverse('login'), {'username': 'c_tru', 'password': 'pw'},
                                      HTTP_X_FORWARDED_FOR='198.51.100.99', follow=True)
        self.assertContains(resp_spoof, 'bloqueada temporalmente')
        cache.clear()

        # 3. IDOR entre agencias sobre solicitudes pendientes (no desembolsadas) + contrato PDF
        cl_tru = self._cliente('76543201', self.tru, self.cajero_tru)
        p_pend = sv.crear_prestamo(cl_tru, Decimal('1500'), 3, self.cajero_tru, True)
        self.client.force_login(self.cajero_piu)
        self.assertEqual(self.client.get(reverse('prestamo_detalle', args=[p_pend.pk])).status_code, 302)
        self.assertEqual(self.client.get(reverse('contrato_pdf', args=[p_pend.pk])).status_code, 403)

        # El servicio serializa la reserva y rechaza el exceso acumulado.
        with self.assertRaises(ValidationError):
            sv.crear_prestamo(cl_tru, Decimal('8500.01'), 2, self.cajero_tru, True)

    @override_settings(YAPE_DEMO=False)  # Captura de una operación ordinaria
    def test_inmutabilidad_contrato_tyc_firma_y_congelamiento_con_pago_parcial_mora(self):
        # 1. Si mañana cambian los TyC globales o la firma del gerente, el contrato histórico conserva los originales
        self.config.terminos_condiciones = 'CLAUSULA ORIGINAL V1'
        self.config.save()
        hoy = date(2026, 12, 8)
        p = self._prestamo_activo('76543202', '1000', 2, date(2026, 11, 1))
        self.assertEqual(p.tyc_texto, 'CLAUSULA ORIGINAL V1')
        self.assertTrue(bool(p.firma_snapshot))

        self.config.terminos_condiciones = 'CLAUSULA NUEVA V2'
        self.config.save()
        self.assertEqual(p.tyc_texto, 'CLAUSULA ORIGINAL V1')

        # 2. Amortización pequeña (que solo alcanza a cubrir parte de la mora) también detiene la mora ese mes
        # Cuota 1 venció el 01/12/2026. Al 10/12 tiene 9 días de mora (~S/ 46). Paga solo S/ 20.
        self.config.fecha_simulada = date(2026, 12, 10)
        self.config.save()
        ec_10 = sv.estado_cuenta(p)
        mora_al_10 = ec_10.mora_pendiente
        self._caja_de_prueba()
        pago_chico = sv.registrar_pago(p, Decimal('20.00'), Pago.EFECTIVO, self.cajero_tru)
        self.assertTrue(pago_chico.congela_mora)

        # Al 28/12 (mismo mes): la mora NO aumentó más allá de lo que quedaba el día 10 (mora_al_10 - 20)
        self.config.fecha_simulada = date(2026, 12, 28)
        self.config.save()
        ec_28 = sv.estado_cuenta(p)
        self.assertEqual(ec_28.cuotas[0].mora_pendiente, mora_al_10 - Decimal('20.00'))

        # Captura protegida por autenticación
        self._caja_de_prueba()
        pago_cap = sv.registrar_pago(p, Decimal('50.00'), Pago.YAPE, self.cajero_tru,
                                     numero_operacion='74185296', captura=ContentFile(_png_bytes(), name='cap.png'))
        self.client.logout()
        self.assertEqual(self.client.get(reverse('pago_captura', args=[pago_cap.pk])).status_code, 302)
        self.client.force_login(self.cajero_tru)
        self.assertEqual(self.client.get(reverse('pago_captura', args=[pago_cap.pk])).status_code, 200)

    def test_senior_digito_verificador_reniec_firma_canvas_y_simulador_pago(self):
        import base64
        from .validadores import calcular_digito_verificador_dni, validar_digito_verificador_dni

        # 1. Algoritmo oficial Módulo 11 de RENIEC para dígito verificador del DNI
        dv_num, dv_let = calcular_digito_verificador_dni('46027897')
        self.assertEqual( validar_digito_verificador_dni('46027897', dv_num), dv_num)
        self.assertEqual(validar_digito_verificador_dni('46027897', dv_let), dv_let)
        dv_incorrecto = '9' if dv_num != '9' else '8'
        with self.assertRaises(ValidationError):
            validar_digito_verificador_dni('46027897', dv_incorrecto)

        # En modo normal, el dígito verificador es genuinamente opcional si se deja vacío,
        # pero si se ingresa uno erróneo lo rechaza y si se ingresa el correcto lo acepta.
        self.config.modo_pruebas = False
        self.config.save()
        f_sin_dv = ClienteForm(data={
            'dni': '46027897', 'digito_verificador': '', 'nombres': 'ERACLEO JUAN',
            'apellido_paterno': 'HUAMANI', 'apellido_materno': 'MENDOZA',
            'fecha_nacimiento': '1990-04-12', 'celular': '948741258', 'email': '',
            'direccion': 'Av. Espana 1420', 'agencia': self.tru.pk,
        }, usuario=self.cajero_tru)
        self.assertTrue(f_sin_dv.is_valid())

        f_mal_dv = ClienteForm(data={
            'dni': '46027897', 'digito_verificador': dv_incorrecto, 'nombres': 'ERACLEO JUAN',
            'apellido_paterno': 'HUAMANI', 'apellido_materno': 'MENDOZA',
            'fecha_nacimiento': '1990-04-12', 'celular': '948741259', 'email': '',
            'direccion': 'Av. Espana 1420', 'agencia': self.tru.pk,
        }, usuario=self.cajero_tru)
        self.assertFalse(f_mal_dv.is_valid())
        self.assertIn('digito_verificador', f_mal_dv.errors)

        f_con_dv = ClienteForm(data={
            'dni': '46027897', 'digito_verificador': dv_num, 'nombres': 'ERACLEO JUAN',
            'apellido_paterno': 'HUAMANI', 'apellido_materno': 'MENDOZA',
            'fecha_nacimiento': '1990-04-12', 'celular': '948741250', 'email': '',
            'direccion': 'Av. Espana 1420', 'agencia': self.tru.pk,
        }, usuario=self.cajero_tru)
        self.assertTrue(f_con_dv.is_valid())

        # 2. Firma digital dibujada en Canvas (Base64 PNG) guardada por el gerente
        self.config.modo_pruebas = True
        self.config.save()
        b64_uri = 'data:image/png;base64,' + base64.b64encode(_png_bytes()).decode('ascii')
        self.client.force_login(self.gerente_tru)
        resp_firma = self.client.post(reverse('mi_firma'), {'firma_base64': b64_uri})
        self.assertEqual(resp_firma.status_code, 302)

        # 3. Simulador de imputación de pago en vivo (Mora -> Interés -> Capital)
        hoy = date(2026, 12, 8)
        self.config.fecha_simulada = hoy
        self.config.save()
        p_mora = self._prestamo_activo('77889901', '1000', 2, hoy - timedelta(days=35))
        self.client.force_login(self.cajero_tru)
        sim = self.client.get(reverse('api_simular_pago', args=[p_mora.pk]), {'monto': '200'}).json()
        self.assertTrue(sim['ok'])
        self.assertTrue(sim['congela_mora'])
        self.assertFalse(sim['cancela_prestamo'])
        self.assertGreater(Decimal(sim['mora'].replace(',', '')), Decimal('0'))






