from decimal import Decimal
import sys

from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.core.cache import cache
from django.core.validators import MinValueValidator, RegexValidator
from django.db import models
from django.db.models import Q
from django.utils import timezone

dni_validator = RegexValidator(r'^\d{8}$', 'El DNI debe tener exactamente 8 dígitos.')
celular_validator = RegexValidator(r'^9\d{8}$', 'El celular debe tener 9 dígitos y empezar con 9.')
nombre_validator = RegexValidator(
    r"^[A-Za-zÁÉÍÓÚÜÑáéíóúüñ' ]+$", 'Solo se permiten letras y espacios.'
)


class Configuracion(models.Model):
    """Parámetros generales de la empresa. Siempre existe un único registro (pk=1)."""

    nombre_empresa = models.CharField(max_length=150, default='Préstamos Castillo')
    razon_social = models.CharField('Razón social o titular del RUC', max_length=250, blank=True, default='')
    ruc = models.CharField(max_length=11, default='10190981245')
    direccion_empresa = models.CharField(max_length=200, default='Trujillo, La Libertad')

    tea = models.DecimalField('TEA (%)', max_digits=6, decimal_places=2, default=Decimal('30.00'))
    mora_diaria = models.DecimalField('Mora diaria (%)', max_digits=5, decimal_places=2, default=Decimal('1.00'))
    monto_minimo = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('1000.00'))
    monto_maximo = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True, default=Decimal('50000.00'),
        help_text='Tope máximo por préstamo en modo normal (vacío = sin máximo).',
    )
    monto_minimo_pruebas = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('1.00'))
    plazo_minimo = models.PositiveIntegerField('Plazo mínimo (meses)', default=1)
    plazo_maximo = models.PositiveIntegerField('Plazo máximo (meses)', default=60)
    dias_entre_cuotas = models.PositiveIntegerField(default=30)
    edad_minima = models.PositiveIntegerField(default=18)
    edad_maxima = models.PositiveIntegerField(default=75)
    dias_para_judicial = models.PositiveIntegerField(
        default=90, help_text='Días de atraso a partir de los cuales el gerente puede enviar a judicial.'
    )
    dias_aviso_previo = models.PositiveIntegerField(
        default=3, help_text='Días antes del vencimiento en que se envía el recordatorio.'
    )

    yape_numero = models.CharField(max_length=9, blank=True, default='')
    yape_titular = models.CharField(max_length=150, blank=True, default='')
    yape_qr = models.ImageField(upload_to='yape/', blank=True, null=True,
                                help_text='Imagen del QR de Yape de la empresa.')
    cuentas_bancarias = models.TextField(blank=True, default='', help_text='Una cuenta por línea.')

    terminos_condiciones = models.TextField(default='')

    modo_pruebas = models.BooleanField(default=False)
    fecha_simulada = models.DateField(null=True, blank=True,
                                      help_text='Solo en modo pruebas: reemplaza la fecha de hoy.')

    class Meta:
        verbose_name = 'Configuración'
        verbose_name_plural = 'Configuración'

    def __str__(self):
        return self.nombre_empresa

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)
        if 'test' not in sys.argv:
            cache.set('config_singleton_v1', self, 300)

    @classmethod
    def obtener(cls):
        if 'test' not in sys.argv:
            cached = cache.get('config_singleton_v1')
            if cached is not None:
                return cached
        obj, _ = cls.objects.get_or_create(pk=1)
        if 'test' not in sys.argv:
            cache.set('config_singleton_v1', obj, 300)
        return obj

    @property
    def limite_solicitud(self):
        limite = Decimal('10000.00')
        return min(limite, self.monto_maximo) if self.monto_maximo and not self.modo_pruebas else limite

    @property
    def condiciones_vigentes(self):
        return self.terminos_condiciones

    @property
    def monto_minimo_vigente(self):
        return self.monto_minimo_pruebas if self.modo_pruebas else self.monto_minimo


class Agencia(models.Model):
    nombre = models.CharField(max_length=60, unique=True)
    codigo = models.CharField(max_length=3, unique=True, help_text='Serie de comprobantes, ej. TRU')
    direccion = models.CharField(max_length=200, blank=True, default='')
    telefono = models.CharField(max_length=20, blank=True, default='')
    ultimo_comprobante = models.PositiveIntegerField(default=0, editable=False)
    ultimo_prestamo = models.PositiveIntegerField(default=0, editable=False)

    class Meta:
        ordering = ['nombre']

    def __str__(self):
        return self.nombre


class Usuario(AbstractUser):
    ADMIN = 'ADMIN'
    GERENTE = 'GERENTE'
    CAJERO = 'CAJERO'
    ROLES = [
        (ADMIN, 'Administrador'),
        (GERENTE, 'Gerente de agencia'),
        (CAJERO, 'Cajero / Asesor'),
    ]
    rol = models.CharField(max_length=10, choices=ROLES, default=CAJERO)
    agencia = models.ForeignKey(Agencia, null=True, blank=True, on_delete=models.PROTECT,
                                related_name='usuarios')
    firma = models.ImageField(upload_to='firmas/', null=True, blank=True,
                              help_text='Imagen de la firma (solo gerentes).')

    @property
    def es_admin(self):
        return self.rol == self.ADMIN or self.is_superuser

    @property
    def es_gerente(self):
        return self.rol == self.GERENTE

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        if self.pk and 'test' not in sys.argv:
            cache.delete(f'auth_user_v1:{self.pk}')

    def __str__(self):
        return self.get_full_name() or self.username


class Cliente(models.Model):
    actividad = models.CharField('Actividad económica u ocupación', max_length=120, blank=True)
    ingresos = models.DecimalField('Ingresos mensuales declarados', max_digits=12, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(0)])
    gastos = models.DecimalField('Gastos mensuales y otras deudas', max_digits=12, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(0)])
    origen_ingresos = models.CharField('Origen de ingresos declarado', max_length=200, blank=True)
    poderes = models.CharField('Referencia de facultades de representación', max_length=150, blank=True)

    @property
    def empresa(self):
        return len(self.dni) == 11 and self.dni.startswith('20')

    @property
    def margen(self):
        if self.ingresos is not None and self.gastos is not None:
            return self.ingresos - self.gastos

    dni = models.CharField('Documento', max_length=11, unique=True, validators=[RegexValidator(r'^(?:[0-9]{8}|[0-9]{11})$')])
    ruc_personal = models.CharField(max_length=11, blank=True, default='')
    razon_social = models.CharField(max_length=150, blank=True, default='')
    dni_representante = models.CharField(max_length=8, blank=True, default='', validators=[dni_validator])

    @property
    def documento(self):
        return self.ruc_personal or self.dni

    @property
    def tipo_documento(self):
        return 'RUC' if len(self.documento) == 11 else 'DNI'

    nombres = models.CharField(max_length=80, validators=[nombre_validator])
    apellido_paterno = models.CharField(max_length=60, validators=[nombre_validator])
    apellido_materno = models.CharField(max_length=60, validators=[nombre_validator])
    fecha_nacimiento = models.DateField()
    celular = models.CharField(max_length=9, validators=[celular_validator])
    email = models.EmailField(blank=True, default='')
    direccion = models.CharField(max_length=200)
    agencia = models.ForeignKey(Agencia, on_delete=models.PROTECT, related_name='clientes')
    registrado_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
                                       related_name='clientes_registrados')
    fecha_registro = models.DateTimeField(auto_now_add=True)
    fecha_sistema = models.DateField(
        null=True, blank=True,
        help_text='Fecha efectiva para la visibilidad de este registro en modo pruebas. La auditoría real queda en fecha_registro.',
    )

    class Meta:
        ordering = ['apellido_paterno', 'apellido_materno', 'nombres']

    @property
    def cupo_ocupado(self):
        prestamos = self.prestamos.filter(estado__in=Prestamo.ESTADOS_ABIERTOS)
        config = Configuracion.obtener()
        if config.modo_pruebas:
            fecha = config.fecha_simulada or timezone.localdate()
            prestamos = prestamos.exclude(
                Q(fecha_prestamo__gt=fecha)
                | (Q(fecha_prestamo__isnull=True) & Q(fecha_solicitada__gt=fecha))
            )
        return prestamos.aggregate(
            total=models.Sum('monto', default=Decimal('0.00')))['total']

    @property
    def cupo_disponible(self):
        return max(Decimal('0.00'), Decimal('10000.00') - self.cupo_ocupado)

    @property
    def exceso_cupo(self):
        return max(Decimal('0.00'), self.cupo_ocupado - Decimal('10000.00'))

    @property
    def nombre_completo(self):
        return self.razon_social or f'{self.apellido_paterno} {self.apellido_materno}, {self.nombres}'

    def __str__(self):
        return f'{self.nombre_completo} ({self.dni})'


class Prestamo(models.Model):
    PENDIENTE = 'PENDIENTE'
    ACTIVO = 'ACTIVO'
    PAGADO = 'PAGADO'
    JUDICIAL = 'JUDICIAL'
    RECHAZADO = 'RECHAZADO'
    ESTADOS = [
        (PENDIENTE, 'Pendiente de firma del cliente'),
        (ACTIVO, 'Vigente'),
        (PAGADO, 'Pagado'),
        (JUDICIAL, 'Judicial'),
        (RECHAZADO, 'Rechazado'),
    ]
    ESTADOS_ABIERTOS = (PENDIENTE, ACTIVO, JUDICIAL)

    codigo = models.CharField(max_length=20, unique=True)
    cliente = models.ForeignKey(Cliente, on_delete=models.PROTECT, related_name='prestamos')
    agencia = models.ForeignKey(Agencia, on_delete=models.PROTECT, related_name='prestamos')
    monto = models.DecimalField(max_digits=12, decimal_places=2,
                                validators=[MinValueValidator(Decimal('0.01'))])
    tea = models.DecimalField(max_digits=6, decimal_places=2)
    mora_diaria = models.DecimalField(max_digits=5, decimal_places=2)
    mora_compuesta = models.BooleanField(
        default=False,
        help_text='Snapshot de la regla de mora. Los préstamos antiguos conservan su cálculo original.',
    )
    plazo_meses = models.PositiveIntegerField()
    dias_entre_cuotas = models.PositiveIntegerField(default=30)
    fecha_prestamo = models.DateField(null=True, blank=True,
                                      help_text='Fecha de entrega efectiva del dinero.')
    fecha_solicitada = models.DateField(null=True, blank=True,
                                        help_text='Solo modo pruebas: fecha de préstamo deseada.')
    mes_calendario = models.BooleanField(default=False)
    cuota_fija = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    estado = models.CharField(max_length=10, choices=ESTADOS, default=PENDIENTE)

    tyc_aceptado = models.BooleanField(default=False)
    fecha_tyc = models.DateTimeField(null=True, blank=True)
    tyc_texto = models.TextField(
        blank=True, default='',
        help_text='Copia inmutable de los Términos y Condiciones aceptados al momento del contrato.',
    )
    ejemplar_firmado = models.BinaryField(null=True, editable=False)
    contrato_archivado = models.BinaryField(null=True, editable=False)
    requiere_ejemplar = models.BooleanField(default=False)
    empresa_snapshot = models.CharField(max_length=250, blank=True, default='')

    registrado_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
                                       related_name='prestamos_registrados')
    fecha_registro = models.DateTimeField(auto_now_add=True)

    gerente_firmante = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                         on_delete=models.PROTECT, related_name='prestamos_firmados',
                                         help_text='Representante cuya firma autorizada aparece en el contrato.')
    fecha_firma = models.DateTimeField(
        null=True, blank=True,
        help_text='Fecha en que el cajero registra el ejemplar suscrito por el cliente.',
    )
    firma_snapshot = models.ImageField(
        upload_to='firmas_contratos/', null=True, blank=True,
        help_text='Copia congelada de la firma autorizada de la empresa incorporada al contrato.',
    )

    fecha_judicial = models.DateField(null=True, blank=True)
    motivo_judicial = models.TextField(blank=True, default='')
    enviado_judicial_por = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                             on_delete=models.PROTECT, related_name='+')
    motivo_rechazo = models.TextField(blank=True, default='')

    @property
    def estado_visible(self):
        if self.estado == self.PENDIENTE:
            if self.ejemplar_firmado and self.fecha_firma:
                return 'Pendiente de desembolso'
            return 'Pendiente de firma del cliente'
        return self.get_estado_display()

    class Meta:
        ordering = ['-fecha_registro']

    def __str__(self):
        return f'{self.codigo} - {self.cliente.nombre_completo}'


class AdjuntoObservado(models.Model):
    """Resguardo del archivo anterior al subsanar un expediente."""
    prestamo = models.ForeignKey(Prestamo, on_delete=models.PROTECT)
    archivo = models.BinaryField(editable=False)
    corregido_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    fecha = models.DateTimeField(auto_now_add=True)


class Cuota(models.Model):
    prestamo = models.ForeignKey(Prestamo, on_delete=models.CASCADE, related_name='cuotas')
    numero = models.PositiveIntegerField()
    fecha_vencimiento = models.DateField()
    saldo_inicial = models.DecimalField(max_digits=12, decimal_places=2)
    capital = models.DecimalField(max_digits=12, decimal_places=2)
    interes = models.DecimalField(max_digits=12, decimal_places=2)
    monto = models.DecimalField(max_digits=12, decimal_places=2)
    # Acumulados pagados (se actualizan al registrar pagos)
    capital_pagado = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0'))
    interes_pagado = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0'))
    mora_pagada = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0'))
    fecha_pago_total = models.DateField(null=True, blank=True)

    class Meta:
        ordering = ['prestamo', 'numero']
        constraints = [
            models.UniqueConstraint(fields=['prestamo', 'numero'], name='cuota_unica_por_prestamo'),
        ]

    def __str__(self):
        return f'{self.prestamo.codigo} cuota {self.numero}'

    @property
    def pendiente(self):
        """Capital + interés aún no pagados (sin mora)."""
        return self.monto - self.capital_pagado - self.interes_pagado

    @property
    def pagada(self):
        return self.pendiente <= 0


class Pago(models.Model):
    @property
    def emisor(self):
        # Las cobranzas históricas importadas no tienen jornada propia.
        config = Configuracion.obtener()
        if self.jornada_id is None and self.prestamo.empresa_snapshot.count(' | ') >= 2:
            nombre, ruc, direccion = self.prestamo.empresa_snapshot.split(' | ', 2)
            return {'nombre_empresa': nombre, 'ruc': ruc.removeprefix('RUC ').strip(),
                    'direccion': direccion}
        return {'nombre_empresa': config.nombre_empresa, 'ruc': config.ruc,
                'direccion': config.direccion_empresa}

    prepago = models.BooleanField(default=False)
    intereses_previos = models.JSONField(default=dict, blank=True)
    ahorro_interes = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0.00'))
    jornada = models.ForeignKey('JornadaCaja', null=True, on_delete=models.PROTECT, related_name='cobros')
    EFECTIVO = 'EFECTIVO'
    YAPE = 'YAPE'
    TRANSFERENCIA = 'TRANSFERENCIA'
    MEDIOS = [
        (EFECTIVO, 'Efectivo'),
        (YAPE, 'Yape'),
        (TRANSFERENCIA, 'Transferencia'),
    ]

    numero_comprobante = models.CharField(max_length=20, unique=True)
    modo_pruebas = models.BooleanField(
        default=False,
        help_text='El cobro pertenece al flujo de pruebas y no forma parte del arqueo de efectivo real.',
    )
    prestamo = models.ForeignKey(Prestamo, on_delete=models.PROTECT, related_name='pagos')
    agencia = models.ForeignKey(Agencia, on_delete=models.PROTECT, related_name='pagos')
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='pagos')
    fecha = models.DateField(help_text='Fecha del pago (fecha del sistema).')
    fecha_hora_registro = models.DateTimeField(auto_now_add=True)
    monto = models.DecimalField(max_digits=12, decimal_places=2)
    medio = models.CharField(max_length=15, choices=MEDIOS)
    monto_recibido = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    vuelto = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    redondeo_efectivo = models.DecimalField(
        max_digits=12, decimal_places=2, default=Decimal('0.00'),
        help_text='Importe descontado del pago en efectivo por redondeo a favor del cliente.',
    )
    numero_operacion = models.CharField(max_length=30, blank=True, default='')
    banco = models.CharField(max_length=60, blank=True, default='')
    captura = models.ImageField(upload_to='capturas/', null=True, blank=True)
    mora_pagada = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0'))
    interes_pagado = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0'))
    capital_pagado = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0'))
    importe_real_demo = models.DecimalField(max_digits=4, decimal_places=2, null=True, editable=False)

    @property
    def cobrado(self):
        return self.importe_real_demo if self.importe_real_demo is not None else self.monto

    @property
    def efectivo_neto(self):
        """Efectivo que realmente ingresó a caja, después de vuelto y redondeo."""
        if self.medio != self.EFECTIVO:
            return Decimal('0.00')
        if self.monto_recibido is not None:
            return self.monto_recibido - (self.vuelto or Decimal('0.00'))
        return self.monto - self.redondeo_efectivo

    congela_mora = models.BooleanField(
        default=False,
        help_text='True si el pago amortizó deuda vencida: detiene la mora el resto del mes.',
    )
    saldo_despues = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0'))

    anulado = models.BooleanField(default=False)
    fecha_anulacion = models.DateTimeField(null=True, blank=True)
    anulado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT,
        related_name='pagos_anulados',
    )
    motivo_anulacion = models.TextField(blank=True, default='')

    class Meta:
        ordering = ['-fecha', '-fecha_hora_registro']
        constraints = [
            models.UniqueConstraint(
                fields=['medio', 'banco', 'numero_operacion'],
                condition=Q(anulado=False) & ~Q(numero_operacion=''),
                name='operacion_unica',
            ),
        ]

    def __str__(self):
        return self.numero_comprobante


class DocumentoFiscal(models.Model):
    pago = models.OneToOneField(Pago, on_delete=models.PROTECT)
    usuario = models.ForeignKey(Usuario, on_delete=models.PROTECT)
    emisor = models.CharField(max_length=11)
    numero = models.CharField(max_length=16)
    tipo = models.CharField(max_length=2)
    importe = models.DecimalField(max_digits=12,decimal_places=2)
    xml = models.BinaryField()
    creado = models.DateTimeField(auto_now_add=True)
    class Meta:
        constraints = [models.UniqueConstraint(fields=['emisor','numero','tipo'],name='cpe_emisor_serie_correlativo')]


class JornadaCaja(models.Model):
    desglose = models.JSONField(default=dict, blank=True)
    observacion = models.CharField(max_length=240, blank=True)
    agencia = models.ForeignKey(Agencia, on_delete=models.PROTECT)
    fecha = models.DateField()
    inicial = models.DecimalField(max_digits=12, decimal_places=2)
    origen = models.CharField(max_length=180)
    responsable = models.ForeignKey(Usuario,on_delete=models.PROTECT,related_name='+')
    contado = models.DecimalField(max_digits=12,decimal_places=2,null=True)
    esperado = models.DecimalField(max_digits=12,decimal_places=2,null=True)
    rendido = models.DateTimeField(null=True)
    firma_caja = models.BinaryField(null=True)
    gerente = models.ForeignKey(Usuario,on_delete=models.PROTECT,null=True,related_name='+')
    aprobado = models.DateTimeField(null=True)
    acta = models.BinaryField(null=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['agencia','fecha'],name='apertura_unica_agencia_fecha')]

    @property
    def diferencia(self):
        return self.contado-self.esperado


class MovimientoCaja(models.Model):
    prestamo = models.OneToOneField(Prestamo, null=True, on_delete=models.PROTECT, related_name='desembolso')
    jornada = models.ForeignKey(JornadaCaja,on_delete=models.PROTECT,related_name='movimientos')
    monto = models.DecimalField(max_digits=12,decimal_places=2)
    motivo = models.CharField(max_length=180)
    usuario = models.ForeignKey(Usuario,on_delete=models.PROTECT)
    creado = models.DateTimeField(auto_now_add=True)


class Remesa(models.Model):
    TIPOS = [('CAPITAL', 'Ingreso de capital'), ('ENVIO', 'Remesa'), ('CAJA', 'Entrega a caja')]
    ESTADOS = [('PENDIENTE', 'En tránsito'), ('RECIBIDA', 'Recibida'), ('DEVUELTA', 'Devuelta')]
    tipo = models.CharField(max_length=10, choices=TIPOS)
    estado = models.CharField(max_length=10, choices=ESTADOS, default='PENDIENTE')
    # En un envío, una sede nula identifica la tesorería central.
    origen = models.ForeignKey(Agencia, null=True, related_name='+', on_delete=models.PROTECT)
    destino = models.ForeignKey(Agencia, null=True, related_name='+', on_delete=models.PROTECT)
    cajero = models.ForeignKey(Usuario, null=True, related_name='+', on_delete=models.PROTECT)
    jornada = models.OneToOneField(JornadaCaja, null=True, on_delete=models.PROTECT)
    monto = models.DecimalField(max_digits=12, decimal_places=2)
    motivo = models.CharField(max_length=180)
    referencia = models.CharField(max_length=60, unique=True)
    emisor = models.ForeignKey(Usuario, related_name='+', on_delete=models.PROTECT)
    receptor = models.ForeignKey(Usuario, null=True, related_name='+', on_delete=models.PROTECT)
    creado = models.DateTimeField(auto_now_add=True)
    confirmado = models.DateTimeField(null=True)
    fecha = models.DateField()

    class Meta:
        ordering = ['-pk']
        constraints = [
            models.CheckConstraint(condition=Q(monto__gt=0), name='remesa_positiva'),
            models.UniqueConstraint(fields=['origen'], condition=Q(tipo='CAJA', estado='PENDIENTE'),
                                    name='entrega_pendiente_por_agencia'),
        ]


class SaldoInicialTesoreria(models.Model):
    """Saldo consolidado al reiniciar historiales sin inventar ingresos de capital."""

    codigo = models.CharField(max_length=3, unique=True, help_text='CEN para central o el código de la sede.')
    agencia = models.ForeignKey(
        Agencia, null=True, blank=True, on_delete=models.PROTECT, related_name='saldos_iniciales_tesoreria',
    )
    saldo = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal('0.00'))
    fecha = models.DateField()
    motivo = models.CharField(max_length=180, default='Saldo consolidado de apertura')
    registrado_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    creado = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['codigo']
        verbose_name = 'Saldo inicial de tesorería'
        verbose_name_plural = 'Saldos iniciales de tesorería'

    def __str__(self):
        return f'{self.codigo}: S/ {self.saldo}'


class AvisoYape(models.Model):
    numero_operacion = models.CharField(max_length=12, blank=True, default='')
    evento = models.CharField(max_length=64, unique=True)
    agencia = models.ForeignKey(Agencia, on_delete=models.PROTECT)
    pagador = models.CharField(max_length=80)
    instante = models.DateTimeField()
    pago = models.OneToOneField(Pago, null=True, blank=True, on_delete=models.PROTECT, related_name='aviso_android')


class DetallePago(models.Model):
    pago = models.ForeignKey(Pago, on_delete=models.CASCADE, related_name='detalles')
    cuota = models.ForeignKey(Cuota, on_delete=models.PROTECT, related_name='detalles')
    mora = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0'))
    interes = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0'))
    capital = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0'))

    @property
    def total(self):
        return self.mora + self.interes + self.capital


class Notificacion(models.Model):
    PREVIO = 'PREVIO'
    HOY = 'HOY'
    VENCIDO = 'VENCIDO'
    TIPOS = [
        (PREVIO, 'Próximo vencimiento'),
        (HOY, 'Vence hoy'),
        (VENCIDO, 'Cuota vencida'),
    ]
    cuota = models.ForeignKey(Cuota, on_delete=models.CASCADE, related_name='notificaciones')
    tipo = models.CharField(max_length=10, choices=TIPOS)
    fecha = models.DateField()
    mensaje = models.TextField()
    ultimo_error_email = models.CharField(max_length=160, blank=True)
    enviado_email = models.BooleanField(default=False)
    creado = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-fecha', '-creado']
        constraints = [
            models.UniqueConstraint(fields=['cuota', 'tipo', 'fecha'], name='notificacion_unica'),
        ]


class Gestion(models.Model):
    TIPOS = [('RECLAMO', 'Reclamo'), ('QUEJA', 'Queja'), ('ARCO', 'Derechos sobre datos personales'),
             ('CONTACTO', 'Contacto de cobranza'), ('COMPROMISO', 'Compromiso de pago'),
             ('CONTROL', 'Control documental')]
    agencia = models.ForeignKey(Agencia, on_delete=models.PROTECT)
    usuario = models.ForeignKey(Usuario, on_delete=models.PROTECT, related_name='+')
    tipo = models.CharField(max_length=12, choices=TIPOS)
    referencia = models.CharField(max_length=100)
    detalle = models.TextField(max_length=1800)
    fecha = models.DateField()
    vencimiento = models.DateField()
    creado = models.DateTimeField(auto_now_add=True)
    respuesta = models.TextField(blank=True, max_length=1800)
    atendido = models.DateTimeField(null=True)
    responsable = models.ForeignKey(Usuario, null=True, on_delete=models.PROTECT, related_name='+')

    class Meta:
        ordering = ['vencimiento', 'pk']


class Bitacora(models.Model):
    """Registro inmutable de auditoría de todas las operaciones sensibles del sistema."""

    fecha_hora = models.DateTimeField(auto_now_add=True, db_index=True)
    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='eventos_bitacora',
    )
    agencia = models.ForeignKey(
        Agencia, null=True, blank=True, on_delete=models.SET_NULL, related_name='eventos_bitacora',
    )
    accion = models.CharField(max_length=50, db_index=True)
    entidad = models.CharField(max_length=40, blank=True, default='')
    referencia = models.CharField(max_length=60, blank=True, default='')
    detalle = models.TextField(blank=True, default='')
    ip = models.CharField(max_length=45, blank=True, default='')

    class Meta:
        ordering = ['-fecha_hora', '-id']
        verbose_name = 'Bitácora de auditoría'
        verbose_name_plural = 'Bitácora de auditoría'

    def __str__(self):
        return f'{self.fecha_hora:%d/%m/%Y %H:%M} - {self.accion} ({self.referencia})'
