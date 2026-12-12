import io
from datetime import date, timedelta
from decimal import Decimal

import qrcode
from django.conf import settings
from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand
from django.db import connection
from PIL import Image, ImageDraw

from prestamos import servicios as sv
from prestamos.models import Agencia, Cliente, Configuracion, Pago, Prestamo, Usuario

TYC_DEFAULT = """1. OBJETO: LA EMPRESA otorga a EL CLIENTE un préstamo personal en soles sujeto a una Tasa Efectiva Anual (TEA) del 30%, pagadero en los vencimientos indicados según el cronograma que se emite al desembolso.
2. CRONOGRAMA: El cronograma de pagos forma parte integrante de este contrato y entra en vigencia únicamente cuando el préstamo es firmado por el gerente de agencia y desembolsado.
3. MORA: El incumplimiento de pago en la fecha de vencimiento genera automáticamente una penalidad por mora del 1% diario sobre el saldo vencido de la cuota. Si EL CLIENTE amortiza parcialmente la deuda vencida, el cobro de la mora se suspende durante el resto de ese mes calendario, reanudándose el primer día del mes siguiente sobre el saldo insoluto.
4. MEDIOS DE PAGO: Los pagos pueden efectuarse en efectivo en ventanilla, mediante Yape al código QR oficial de LA EMPRESA o por transferencia bancaria, entregándose el comprobante respectivo.
5. PROCESO JUDICIAL: Superados los 90 días de atraso, LA EMPRESA queda facultada a dar por vencidos todos los plazos e iniciar el proceso judicial de cobranza correspondiente.
6. VERACIDAD DE DATOS: EL CLIENTE declara bajo juramento que los datos consignados son verdaderos y acepta recibir notificaciones de vencimiento y cobranza."""


def _imagen_firma(texto):
    img = Image.new('RGB', (320, 110), color='white')
    draw = ImageDraw.Draw(img)
    draw.line([(25, 80), (295, 80)], fill='#333333', width=1)
    draw.line([(40, 65), (95, 30), (140, 72), (200, 28), (260, 60)], fill='#0b3d91', width=3)
    draw.text((60, 85), texto, fill='#222222')
    buf = io.BytesIO()
    img.save(buf, format='PNG')
    return ContentFile(buf.getvalue(), name=f'firma_{texto.lower().replace(" ", "_")}.png')


def _imagen_qr_yape(numero, titular):
    qr = qrcode.make(f'YAPE|{numero}|{titular}', box_size=6, border=2)
    buf = io.BytesIO()
    qr.save(buf, format='PNG')
    return ContentFile(buf.getvalue(), name='yape_qr_empresa.png')


class Command(BaseCommand):
    help = 'Inicializa configuración, 5 agencias Costa Norte, usuarios por rol y opcionalmente datos demo.'

    def add_arguments(self, parser):
        parser.add_argument('--demo', action='store_true', help='Crea clientes y préstamos de ejemplo.')

    def handle(self, *args, **options):
        config = Configuracion.obtener()
        config.nombre_empresa = 'Préstamos Costa Norte S.A.C.'
        config.ruc = '20601234568'
        config.direccion_empresa = 'Av. España 1240, Trujillo - La Libertad'
        config.tea = Decimal('30.00')
        config.mora_diaria = Decimal('1.00')
        config.monto_minimo = Decimal('1000.00')
        config.monto_minimo_pruebas = Decimal('1.00')
        config.plazo_minimo = 1
        config.plazo_maximo = 60
        config.dias_entre_cuotas = 30
        if not getattr(settings, 'YAPE_DEMO', False) and not config.yape_numero:
            config.yape_numero = '944800123'
            config.yape_titular = 'PRESTAMOS COSTA NORTE SAC'
        config.cuentas_bancarias = (
            'BCP Soles: 570-2489102-0-45  |  CCI: 00257000248910204512\n'
            'BBVA Soles: 0011-0245-0100045812  |  CCI: 01124500010004581295\n'
            'Interbank Soles: 600-3004125890  |  CCI: 00360000300412589031'
        )
        config.terminos_condiciones = TYC_DEFAULT
        if not getattr(settings, 'YAPE_DEMO', False) and not config.yape_qr:
            config.yape_qr.save('yape_qr_empresa.png', _imagen_qr_yape(config.yape_numero, config.yape_titular),
                                save=False)
        config.save()

        agencias_data = [
            ('Chimbote', 'CHI', 'Jr. Bolognesi 412, Chimbote', '043-321450'),
            ('Trujillo', 'TRU', 'Av. España 1240, Trujillo', '044-245890'),
            ('Chiclayo', 'CHX', 'Av. Balta 895, Chiclayo', '074-238110'),
            ('Tumbes', 'TUM', 'Calle Bolívar 230, Tumbes', '072-523400'),
            ('Piura', 'PIU', 'Av. Grau 640, Piura', '073-304920'),
        ]
        agencias = {}
        for nombre, codigo, direccion, telefono in agencias_data:
            ag, _ = Agencia.objects.update_or_create(
                codigo=codigo,
                defaults={'nombre': nombre, 'direccion': direccion, 'telefono': telefono},
            )
            agencias[codigo] = ag

        admin_user, creado = Usuario.objects.get_or_create(
            username='admin',
            defaults={
                'first_name': 'Administrador',
                'last_name': 'General',
                'rol': Usuario.ADMIN,
                'is_staff': True,
                'is_superuser': True,
            },
        )
        if creado:
            admin_user.set_password('admin123')
            admin_user.save()

        gerentes = {}
        cajeros = {}
        for codigo, ag in agencias.items():
            slug = ag.nombre.lower()
            g_user, g_new = Usuario.objects.get_or_create(
                username=f'gerente_{slug}',
                defaults={
                    'first_name': 'Gerente',
                    'last_name': ag.nombre,
                    'rol': Usuario.GERENTE,
                    'agencia': ag,
                },
            )
            if g_new:
                g_user.set_password('prestamos123')
            if not g_user.firma:
                g_user.firma.save(f'firma_{slug}.png', _imagen_firma(f'Gerente {ag.nombre}'), save=False)
            g_user.save()
            gerentes[codigo] = g_user

            c_user, c_new = Usuario.objects.get_or_create(
                username=f'cajero_{slug}',
                defaults={
                    'first_name': 'Cajero',
                    'last_name': ag.nombre,
                    'rol': Usuario.CAJERO,
                    'agencia': ag,
                },
            )
            if c_new:
                c_user.set_password('prestamos123')
                c_user.save()
            cajeros[codigo] = c_user

        self._proteger_rls_postgresql()
        self.stdout.write(self.style.SUCCESS('Agencias y usuarios base listos (admin/admin123, gerente_<sede>/prestamos123, cajero_<sede>/prestamos123).'))

        if options['demo']:
            self._crear_demo(config, agencias, gerentes, cajeros)

    def _proteger_rls_postgresql(self):
        """En PostgreSQL/Supabase activa RLS en todas las tablas de `public` para bloquear la API pública PostgREST."""
        if connection.vendor != 'postgresql':
            return
        with connection.cursor() as cur:
            cur.execute("SELECT rolbypassrls FROM pg_roles WHERE rolname = current_user")
            fila = cur.fetchone()
            if fila and fila[0]:
                cur.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public' AND rowsecurity = false")
                for (tabla,) in cur.fetchall():
                    cur.execute(f'ALTER TABLE public."{tabla}" ENABLE ROW LEVEL SECURITY;')

    def _crear_demo(self, config, agencias, gerentes, cajeros):
        if Prestamo.objects.exists():
            self.stdout.write(self.style.WARNING('Ya existen préstamos; se omite carga demo para no duplicar.'))
            return

        estaba_pruebas = config.modo_pruebas
        config.modo_pruebas = True
        config.save()

        fecha_hoy = sv.hoy(config)
        tru = agencias['TRU']
        piu = agencias['PIU']
        g_tru, c_tru = gerentes['TRU'], cajeros['TRU']
        g_piu, c_piu = gerentes['PIU'], cajeros['PIU']

        def nuevo_cliente(dni, nom, pat, mat, cel, ag, user):
            cl, _ = Cliente.objects.get_or_create(
                dni=dni,
                defaults={
                    'nombres': nom, 'apellido_paterno': pat, 'apellido_materno': mat,
                    'fecha_nacimiento': date(1988, 5, 14), 'celular': cel,
                    'email': f'{dni}@correo.pe', 'direccion': f'Av. Principal 123 - {ag.nombre}',
                    'agencia': ag, 'registrado_por': user,
                },
            )
            return cl

        # 1. Moroso en Trujillo (rojo): cuota vencida hace 12 días
        cl1 = nuevo_cliente('41258963', 'CARLOS ALBERTO', 'RODRIGUEZ', 'MENDOZA', '948112233', tru, c_tru)
        p1 = sv.crear_prestamo(cl1, Decimal('2000'), 6, c_tru, True, fecha_hoy - timedelta(days=42))
        sv.firmar_prestamo(p1, g_tru, historico=True)

        # 2. Vence HOY en Trujillo (amarillo)
        cl2 = nuevo_cliente('42896541', 'MARIA ELENA', 'SANCHEZ', 'PAREDES', '948223344', tru, c_tru)
        p2 = sv.crear_prestamo(cl2, Decimal('1500'), 3, c_tru, True, fecha_hoy - timedelta(days=30))
        sv.firmar_prestamo(p2, g_tru, historico=True)

        # 3. Vence en la semana actual o próximo en Trujillo (verde / vigente mes)
        _, domingo = sv.semana(fecha_hoy)
        dias_dentro_semana = min(2, (domingo - fecha_hoy).days)
        if dias_dentro_semana >= 1:
            cl3 = nuevo_cliente('43987412', 'JOSE LUIS', 'CASTILLO', 'VERA', '948334455', tru, c_tru)
            p3 = sv.crear_prestamo(cl3, Decimal('3000'), 12, c_tru, True,
                                   fecha_hoy - timedelta(days=30 - dias_dentro_semana))
            sv.firmar_prestamo(p3, g_tru, historico=True)

        # 4. Cuota del mes ya pagada en Trujillo (negro)
        cl4 = nuevo_cliente('44563218', 'ANA LUCIA', 'HUAMAN', 'QUISPE', '948445566', tru, c_tru)
        p4 = sv.crear_prestamo(cl4, Decimal('1200'), 4, c_tru, True, fecha_hoy - timedelta(days=29))
        sv.firmar_prestamo(p4, g_tru, historico=True)
        c1_p4 = p4.cuotas.first()
        sv.registrar_pago(p4, c1_p4.monto, Pago.EFECTIVO, c_tru, monto_recibido=c1_p4.monto, historico=True)

        # 5. Pagado en su totalidad en Trujillo (oculto por defecto, visible al buscar)
        cl5 = nuevo_cliente('45632179', 'PEDRO PABLO', 'TORRES', 'DIAZ', '948556677', tru, c_tru)
        p5 = sv.crear_prestamo(cl5, Decimal('1000'), 1, c_tru, True, fecha_hoy - timedelta(days=30))
        sv.firmar_prestamo(p5, g_tru, historico=True)
        ec5 = sv.estado_cuenta(p5, fecha_hoy)
        sv.registrar_pago(p5, ec5.total_adeudado, Pago.EFECTIVO, c_tru, monto_recibido=ec5.total_adeudado, historico=True)

        # 6. Judicial en Trujillo (>90 días de atraso, oculto por defecto)
        cl6 = nuevo_cliente('46789123', 'JORGE ENRIQUE', 'VARGAS', 'SALAZAR', '948667788', tru, c_tru)
        p6 = sv.crear_prestamo(cl6, Decimal('4000'), 12, c_tru, True, fecha_hoy - timedelta(days=140))
        sv.firmar_prestamo(p6, g_tru, historico=True)
        sv.enviar_a_judicial(p6, g_tru, 'Más de 90 días de incumplimiento sin respuesta a requerimientos.')

        # 7. Préstamo de otra agencia (Piura - oculto para Trujillo a menos que lo busque)
        cl7 = nuevo_cliente('47891234', 'ROSA MARIA', 'CHAVEZ', 'CORDOVA', '973112233', piu, c_piu)
        p7 = sv.crear_prestamo(cl7, Decimal('2500'), 6, c_piu, True, fecha_hoy - timedelta(days=35))
        sv.firmar_prestamo(p7, g_piu, historico=True)

        config.modo_pruebas = estaba_pruebas or getattr(settings, 'YAPE_DEMO', False)
        config.save()
        self.stdout.write(self.style.SUCCESS('Datos demo creados en Trujillo y Piura.'))
