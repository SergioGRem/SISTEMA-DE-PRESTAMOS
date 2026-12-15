"""Lógica de negocio: fechas, cronograma (método francés), mora, estado de cuenta,
colores, registro de pagos y notificaciones.

Toda la aritmética monetaria usa Decimal redondeado a 2 decimales (ROUND_HALF_UP).
"""
import calendar
from dateutil.relativedelta import relativedelta
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.db import transaction
from django.utils import timezone

from .auditoria import registrar_evento
from .models import (Agencia, AvisoYape, JornadaCaja, Cliente, Configuracion, Cuota,
                     DetallePago, Notificacion, Pago, Prestamo, Usuario)
from .validadores import (BANCOS_VALIDOS, MAX_VUELTO_EFECTIVO, validar_operacion_transferencia,
                          validar_operacion_yape)

CENT = Decimal('0.01')
CERO = Decimal('0.00')
DECIMA = Decimal('0.10')
DIAS_MORA_PARA_JUDICIAL_AUTOMATICO = 365
REGLA_MORA_COMPUESTA = (
    'Regla complementaria de mora: para este préstamo, la mora se calcula al '
    '{tasa}% diario sobre el saldo vencido de cada cuota más la mora acumulada y pendiente '
    'de esa misma cuota. Un abono a deuda vencida suspende el devengo desde el día '
    'siguiente al abono hasta el fin del mes calendario; luego se reanuda sobre los '
    'saldos pendientes.'
)


def r2(valor):
    return Decimal(valor).quantize(CENT, rounding=ROUND_HALF_UP)


def efectivo_redondeado(monto):
    """Redondea el importe en efectivo hacia abajo al múltiplo de S/ 0.10."""
    monto = r2(monto)
    return (monto / DECIMA).to_integral_value(rounding=ROUND_DOWN) * DECIMA


# ---------------------------------------------------------------- fechas

def hoy(config=None):
    """Fecha 'de hoy' del sistema. En modo pruebas puede ser una fecha simulada."""
    config = config or Configuracion.obtener()
    if config.modo_pruebas and config.fecha_simulada:
        return config.fecha_simulada
    return timezone.localdate()


def fecha_hora_sistema(fecha=None):
    """Fecha efectiva para documentos, conservando la hora local real de la acción."""
    config = Configuracion.obtener()
    fecha = fecha or hoy(config)
    hora_local = timezone.localtime(timezone.now()).time().replace(tzinfo=None)
    return timezone.make_aware(datetime.combine(fecha, hora_local))


def fin_de_mes(d):
    return date(d.year, d.month, calendar.monthrange(d.year, d.month)[1])


def semana(d):
    """(lunes, domingo) de la semana que contiene d."""
    lunes = d - timedelta(days=d.weekday())
    return lunes, lunes + timedelta(days=6)


def calcular_edad(nacimiento, referencia):
    return referencia.year - nacimiento.year - (
        (referencia.month, referencia.day) < (nacimiento.month, nacimiento.day)
    )


# ---------------------------------------------------------------- cronograma

def tasa_periodica(tea, dias=30):
    """TEA (%) -> tasa efectiva del periodo de `dias` días (año comercial de 360)."""
    base = Decimal(1) + Decimal(tea) / Decimal(100)
    return base ** (Decimal(dias) / Decimal(360)) - Decimal(1)


def generar_cronograma(monto, tea, plazo, fecha_inicio, dias=30, mensual=False):
    """Cronograma de cuota fija (método francés). Devuelve lista de dicts."""
    monto = r2(monto)
    i = tasa_periodica(tea, dias)
    n = int(plazo)
    if i == 0:
        cuota = r2(monto / n)
    else:
        cuota = r2(monto * i / (Decimal(1) - (Decimal(1) + i) ** -n))
    saldo = monto
    filas = []
    for k in range(1, n + 1):
        interes = r2(saldo * i)
        if k == n:
            capital = saldo
        else:
            capital = min(max(cuota - interes, CERO), saldo)
        filas.append({
            'numero': k,
            'fecha_vencimiento': fecha_inicio + (relativedelta(months=k) if mensual else timedelta(days=dias * k)),
            'saldo_inicial': saldo,
            'capital': capital,
            'interes': interes,
            'monto': capital + interes,
        })
        saldo -= capital
    return filas


def cuota_fija_estimada(monto, tea, plazo, dias=30):
    filas = generar_cronograma(monto, tea, plazo, date.today(), dias)
    return filas[0]['monto'] if filas else CERO


# ---------------------------------------------------------------- mora

def periodos_congelados(pagos):
    """Un pago que amortiza deuda vencida detiene la mora desde el día siguiente al
    pago hasta el fin de ese mes. Devuelve lista de (fecha_pago, fin_de_mes)."""
    return [(p.fecha, fin_de_mes(p.fecha)) for p in pagos if p.congela_mora]


def mora_acumulada(cuota, hasta, pagos_cuota, congelados, tasa_diaria):
    """Mora total generada por la cuota desde su vencimiento hasta `hasta` (inclusive).

    - Corre 1 x tasa diaria sobre el saldo (capital + interés) vencido de la cuota.
    - El pago de un día reduce el saldo a partir del día siguiente (la mora de ese
      día se cobra en el mismo pago).
    - Los días dentro de un periodo congelado no generan mora.

    pagos_cuota: lista de (fecha, monto_capital_mas_interes) aplicados a la cuota.
    """
    venc = cuota.fecha_vencimiento
    if hasta <= venc:
        return CERO
    tasa = Decimal(tasa_diaria) / Decimal(100)
    inicio, fin = venc + timedelta(days=1), hasta + timedelta(days=1)  # [inicio, fin)

    cortes = {inicio, fin}
    for f, _ in pagos_cuota:
        cortes.add(f + timedelta(days=1))
    for p, eom in congelados:
        cortes.add(p + timedelta(days=1))
        cortes.add(eom + timedelta(days=1))
    cortes = sorted(c for c in cortes if inicio <= c <= fin)

    mora = Decimal(0)
    for a, b in zip(cortes, cortes[1:]):
        congelado = any(p < a <= eom for p, eom in congelados)
        if congelado:
            continue
        pagado = sum((m for f, m in pagos_cuota if f < a), Decimal(0))
        pendiente = cuota.monto - pagado
        if pendiente <= 0:
            break
        mora += r2(pendiente * tasa * (b - a).days)
    return mora


def mora_compuesta_acumulada(cuota, hasta, pagos_cuota, pagos_mora, congelados, tasa_diaria):
    """Calcula mora diaria sobre cuota vencida más mora devengada y aún impaga.

    Se cobra la mora del día y luego se aplican los pagos de ese día; el abono
    reduce cuota y mora desde el día siguiente. La suspensión mensual conserva
    la regla pactada de amortización.
    """
    venc = cuota.fecha_vencimiento
    if hasta <= venc:
        return CERO
    tasa = Decimal(tasa_diaria) / Decimal(100)
    pagos_base = {}
    for fecha, importe in pagos_cuota:
        pagos_base[fecha] = pagos_base.get(fecha, CERO) + importe
    pagos_fee = {}
    for fecha, importe in pagos_mora:
        pagos_fee[fecha] = pagos_fee.get(fecha, CERO) + importe
    base_pendiente = cuota.monto
    mora_pendiente = CERO
    generada = CERO
    fecha = venc + timedelta(days=1)
    while fecha <= hasta:
        congelado = any(inicio < fecha <= fin for inicio, fin in congelados)
        if not congelado and (base_pendiente > 0 or mora_pendiente > 0):
            diaria = r2((base_pendiente + mora_pendiente) * tasa)
            mora_pendiente += diaria
            generada += diaria
        mora_pendiente = max(CERO, mora_pendiente - pagos_fee.get(fecha, CERO))
        base_pendiente = max(CERO, base_pendiente - pagos_base.get(fecha, CERO))
        fecha += timedelta(days=1)
    return generada


# ---------------------------------------------------------------- estado de cuenta

@dataclass
class InfoCuota:
    cuota: Cuota
    pendiente: Decimal
    mora_generada: Decimal
    mora_pendiente: Decimal
    dias_atraso: int
    estado: str  # PAGADA | VENCIDA | HOY | SEMANA | PENDIENTE
    color: str   # negro | rojo | amarillo | verde | ''

    @property
    def total_pendiente(self):
        return self.pendiente + self.mora_pendiente

    @property
    def interes_pendiente(self):
        return self.cuota.interes - self.cuota.interes_pagado

    @property
    def capital_pendiente(self):
        return self.cuota.capital - self.cuota.capital_pagado


@dataclass
class EstadoCuenta:
    prestamo: Prestamo
    fecha: date
    cuotas: list = field(default_factory=list)

    @property
    def es_moroso(self):
        return any(c.estado == 'VENCIDA' for c in self.cuotas)

    @property
    def dias_atraso(self):
        return max((c.dias_atraso for c in self.cuotas), default=0)

    @property
    def deuda_vencida(self):
        return sum((c.pendiente for c in self.cuotas if c.estado == 'VENCIDA'), CERO)

    @property
    def mora_pendiente(self):
        return sum((c.mora_pendiente for c in self.cuotas), CERO)

    @property
    def saldo_cuotas(self):
        return sum((c.pendiente for c in self.cuotas), CERO)

    @property
    def total_adeudado(self):
        return self.saldo_cuotas + self.mora_pendiente

    @property
    def a_pagar_hoy(self):
        """Lo vencido + mora + cuota que vence hoy."""
        return sum((c.total_pendiente for c in self.cuotas if c.estado in ('VENCIDA', 'HOY')), CERO)

    @property
    def proxima(self):
        return next((c for c in self.cuotas if c.estado != 'PAGADA'), None)

    @property
    def cuotas_pagadas(self):
        return sum(1 for c in self.cuotas if c.estado == 'PAGADA')

    @property
    def estado_texto(self):
        p = self.prestamo
        if p.estado == Prestamo.ACTIVO and self.es_moroso:
            return 'Moroso'
        return p.estado_visible

    @property
    def color(self):
        """Color de la fila del préstamo en la lista principal."""
        p = self.prestamo
        if p.estado == Prestamo.PAGADO:
            return 'negro'
        if p.estado != Prestamo.ACTIVO and p.estado != Prestamo.JUDICIAL:
            return ''
        if self.es_moroso:
            return 'rojo'
        if any(c.estado == 'HOY' for c in self.cuotas):
            return 'amarillo'
        if any(c.estado == 'SEMANA' for c in self.cuotas):
            return 'verde'
        lunes, domingo = semana(self.fecha)
        del_periodo = [
            c for c in self.cuotas
            if (c.cuota.fecha_vencimiento.year, c.cuota.fecha_vencimiento.month)
            == (self.fecha.year, self.fecha.month)
            or lunes <= c.cuota.fecha_vencimiento <= domingo
        ]
        if del_periodo and all(c.estado == 'PAGADA' for c in del_periodo):
            return 'negro'
        return ''


def _clasificar(cuota, pendiente, fecha, mora_pend=CERO):
    venc = cuota.fecha_vencimiento
    if pendiente <= 0 and mora_pend <= 0:
        return 'PAGADA', 'negro'
    if venc < fecha:
        return 'VENCIDA', 'rojo'
    if venc == fecha:
        return 'HOY', 'amarillo'
    lunes, domingo = semana(fecha)
    if lunes <= venc <= domingo:
        return 'SEMANA', 'verde'
    return 'PENDIENTE', ''


def estado_cuenta(prestamo, fecha=None):
    """Calcula el estado de cuenta del préstamo a la fecha indicada (por defecto hoy())."""
    fecha = fecha or hoy()
    pagos = [p for p in prestamo.pagos.all() if not p.anulado and p.fecha <= fecha]
    congelados = periodos_congelados(pagos)
    pagos_fecha = {p.id: p.fecha for p in pagos}
    ec = EstadoCuenta(prestamo=prestamo, fecha=fecha)
    for cuota in prestamo.cuotas.all():
        detalles = [d for d in cuota.detalles.all() if d.pago_id in pagos_fecha]
        pagos_cuota = sorted((pagos_fecha[d.pago_id], d.capital + d.interes) for d in detalles)
        pagos_mora = sorted((pagos_fecha[d.pago_id], d.mora) for d in detalles)
        pendiente = cuota.monto - sum((m for _, m in pagos_cuota), CERO)
        mora_pagada = sum((d.mora for d in detalles), CERO)
        if prestamo.mora_compuesta:
            mora_gen = mora_compuesta_acumulada(
                cuota, fecha, pagos_cuota, pagos_mora, congelados, prestamo.mora_diaria,
            )
        else:
            mora_gen = mora_acumulada(cuota, fecha, pagos_cuota, congelados, prestamo.mora_diaria)
        mora_pend = max(mora_gen - mora_pagada, CERO)
        estado, color = _clasificar(cuota, pendiente, fecha, mora_pend)
        dias = (fecha - cuota.fecha_vencimiento).days if estado == 'VENCIDA' else 0
        ec.cuotas.append(InfoCuota(cuota, pendiente, mora_gen, mora_pend, dias, estado, color))
    return ec


def puede_enviar_judicial(ec, config=None):
    config = config or Configuracion.obtener()
    if ec.prestamo.estado != Prestamo.ACTIVO or not ec.es_moroso:
        return False
    return config.modo_pruebas or ec.dias_atraso >= config.dias_para_judicial


def actualizar_judiciales_automaticos(fecha=None):
    """Clasifica mora de un año como cobranza judicial interna, sin afirmar demanda."""
    fecha = fecha or hoy()
    config = Configuracion.obtener()
    actualizados = 0
    # El reloj de pruebas puede avanzar y retroceder. Solo revertimos registros
    # automáticos creados por esta regla; clasificaciones manuales conservan autoría.
    if config.modo_pruebas:
        automaticos = Prestamo.objects.filter(
            estado=Prestamo.JUDICIAL,
            enviado_judicial_por__isnull=True,
            motivo_judicial__startswith='Clasificación automática interna por mora continua',
        ).values_list('pk', flat=True)
        for pk in automaticos.iterator():
            with transaction.atomic():
                prestamo = (Prestamo.objects.select_for_update()
                            .select_related('agencia')
                            .prefetch_related('cuotas__detalles', 'pagos__detalles')
                            .get(pk=pk))
                ec = estado_cuenta(prestamo, fecha)
                if not ec.es_moroso or ec.dias_atraso < DIAS_MORA_PARA_JUDICIAL_AUTOMATICO:
                    prestamo.estado = Prestamo.ACTIVO
                    prestamo.fecha_judicial = None
                    prestamo.motivo_judicial = ''
                    prestamo.save(update_fields=['estado', 'fecha_judicial', 'motivo_judicial'])
                    registrar_evento(
                        'PRESTAMO_JUDICIAL_REVERTIDO_PRUEBAS', agencia=prestamo.agencia,
                        entidad='Prestamo', referencia=prestamo.codigo,
                        detalle=f'Reclasificación automática revertida por fecha simulada {fecha:%d/%m/%Y}.',
                    )
                    actualizados += 1
    ids = Prestamo.objects.filter(estado=Prestamo.ACTIVO).values_list('pk', flat=True)
    for pk in ids.iterator():
        with transaction.atomic():
            prestamo = (Prestamo.objects.select_for_update()
                        .select_related('cliente', 'agencia')
                        .prefetch_related('cuotas__detalles', 'pagos__detalles')
                        .get(pk=pk))
            if prestamo.estado != Prestamo.ACTIVO:
                continue
            ec = estado_cuenta(prestamo, fecha)
            if not ec.es_moroso or ec.dias_atraso < DIAS_MORA_PARA_JUDICIAL_AUTOMATICO:
                continue
            inicio_mora = fecha - timedelta(days=ec.dias_atraso - 1)
            prestamo.estado = Prestamo.JUDICIAL
            prestamo.fecha_judicial = fecha
            prestamo.motivo_judicial = (
                f'Clasificación automática interna por mora continua desde {inicio_mora:%d/%m/%Y} '
                f'({ec.dias_atraso} días). No acredita que se haya presentado una demanda.'
            )
            prestamo.enviado_judicial_por = None
            prestamo.save(update_fields=[
                'estado', 'fecha_judicial', 'motivo_judicial', 'enviado_judicial_por',
            ])
            registrar_evento(
                'PRESTAMO_JUDICIAL_AUTOMATICO', agencia=prestamo.agencia,
                entidad='Prestamo', referencia=prestamo.codigo,
                detalle=prestamo.motivo_judicial,
            )
            actualizados += 1
    return actualizados


# ---------------------------------------------------------------- préstamos

@transaction.atomic
def crear_prestamo(cliente, monto, plazo, usuario, tyc_aceptado, fecha_solicitada=None, requiere_ejemplar=False):
    config = Configuracion.obtener()
    if not tyc_aceptado:
        raise ValidationError('El cliente debe aceptar los Términos y Condiciones.')
    cliente = Cliente.objects.select_for_update().get(pk=cliente.pk)
    if not usuario.es_admin and cliente.agencia_id != usuario.agencia_id:
        raise ValidationError('Solo el personal de la agencia del cliente puede registrarle préstamos.')
    if usuario.email and cliente.email and usuario.email.lower() == cliente.email.lower():
        raise ValidationError('Conflicto de interés: un empleado no puede registrarse préstamos a sí mismo.')
    monto = r2(monto)
    if monto < config.monto_minimo_vigente:
        raise ValidationError(f'El monto mínimo es S/ {config.monto_minimo_vigente}.')
    if config.monto_maximo and not config.modo_pruebas and monto > config.monto_maximo:
        raise ValidationError(f'El monto máximo permitido es S/ {config.monto_maximo}.')
    if not (config.plazo_minimo <= int(plazo) <= config.plazo_maximo):
        raise ValidationError(f'El plazo debe estar entre {config.plazo_minimo} y {config.plazo_maximo} meses.')
    disponible = cliente.cupo_disponible
    if monto > disponible:
        raise ValidationError(f'Cupo disponible: S/ {disponible}. Cada préstamo ocupa su importe hasta la cancelación total.')
    if not config.modo_pruebas:
        if cliente.prestamos.filter(fecha_judicial__isnull=False).exists():
            raise ValidationError('Cliente bloqueado por antecedente de cobranza judicial interna en la empresa.')
        edad_actual = calcular_edad(cliente.fecha_nacimiento, hoy(config))
        if not cliente.empresa and (edad_actual < config.edad_minima or (edad_actual + (int(plazo) / 12.0)) > config.edad_maxima):
            raise ValidationError('La edad del cliente más el plazo del préstamo supera el límite permitido.')
    agencia = Agencia.objects.select_for_update().get(pk=cliente.agencia_id)
    agencia.ultimo_prestamo += 1
    agencia.save(update_fields=['ultimo_prestamo'])
    fecha_efectiva = (fecha_solicitada or hoy(config)) if config.modo_pruebas else timezone.localdate()
    # La aceptación ocurre en la fecha simulada actual, aunque el caso del préstamo
    # use otra fecha pactada seleccionada en el formulario.
    fecha_tyc = fecha_hora_sistema(hoy(config))
    p = Prestamo.objects.create(
        codigo=f'{agencia.codigo}-P{agencia.ultimo_prestamo:06d}',
        cliente=cliente,
        agencia=agencia,
        monto=r2(monto),
        tea=config.tea,
        mora_diaria=config.mora_diaria,
        mora_compuesta=True,
        plazo_meses=plazo,
        # Los nuevos préstamos usan intervalos exactos. ``mes_calendario`` queda
        # reservado para conservar cronogramas históricos ya pactados.
        dias_entre_cuotas=config.dias_entre_cuotas, mes_calendario=False,
        fecha_solicitada=fecha_efectiva if config.modo_pruebas else None,
        tyc_aceptado=True, requiere_ejemplar=requiere_ejemplar,
        fecha_tyc=fecha_tyc,
        tyc_texto='\n\n'.join(filter(None, [
            config.condiciones_vigentes,
            REGLA_MORA_COMPUESTA.format(tasa=config.mora_diaria),
        ])),
        empresa_snapshot=f'{config.nombre_empresa} | RUC {config.ruc} | {config.direccion_empresa}',
        registrado_por=usuario,
    )
    registrar_evento('PRESTAMO_CREADO', usuario=usuario, agencia=agencia, entidad='Prestamo',
                     referencia=p.codigo, detalle=f'Cliente {cliente.dni}, monto S/ {p.monto}, {plazo} meses.')
    preparar_contrato_empresa(p, actor=usuario)
    return p


def _firmante_empresa_autorizado():
    firmantes = Usuario.objects.filter(rol=Usuario.ADMIN, is_active=True).exclude(firma='')
    if firmantes.count() != 1:
        raise ValidationError('Debe existir una sola firma autorizada de la empresa en el usuario administrador.')
    return firmantes.get()


@transaction.atomic
def preparar_contrato_empresa(prestamo, actor=None):
    """Aplica la firma institucional autorizada y congela el ejemplar que se entrega al cliente."""
    p = Prestamo.objects.select_for_update().select_related('cliente', 'agencia').get(pk=prestamo.pk)
    if p.estado != Prestamo.PENDIENTE:
        raise ValidationError('Solo se puede preparar el contrato de una solicitud pendiente.')
    if requiere_revision_empresa(p):
        raise ValidationError('Primero registre la aceptación del cliente para el contrato vigente.')
    if p.firma_snapshot and p.contrato_archivado:
        return p
    if not p.firma_snapshot:
        firmante = _firmante_empresa_autorizado()
        try:
            with firmante.firma.open('rb') as archivo:
                firma = archivo.read()
        except Exception as exc:
            raise ValidationError('No se pudo cargar la firma autorizada de la empresa.') from exc
        if not firma:
            raise ValidationError('El administrador debe cargar la firma autorizada de la empresa.')
        p.gerente_firmante = firmante
        p.firma_snapshot.save(f'contrato_{p.codigo}.png', ContentFile(firma), save=False)
        p.save(update_fields=['gerente_firmante', 'firma_snapshot'])
    if not p.contrato_archivado:
        from .pdf import pdf_contrato
        p.contrato_archivado = pdf_contrato(p)
        p.save(update_fields=['contrato_archivado'])
    if actor:
        registrar_evento('CONTRATO_PREPARADO', usuario=actor, agencia=p.agencia,
                         entidad='Prestamo', referencia=p.codigo,
                         detalle='Contrato congelado con la firma institucional autorizada; pendiente de firma del cliente.')
    return p


@transaction.atomic
def registrar_ejemplar_cliente(prestamo, cajero, archivo):
    """Registra el contrato físico firmado por el cliente y lo deja listo para caja."""
    p = Prestamo.objects.select_for_update().select_related('agencia').get(pk=prestamo.pk)
    if p.estado != Prestamo.PENDIENTE:
        raise ValidationError('Solo se reciben contratos de solicitudes pendientes.')
    if cajero.rol != Usuario.CAJERO or cajero.agencia_id != p.agencia_id:
        raise ValidationError('El cajero debe pertenecer a la agencia del préstamo.')
    if not p.firma_snapshot or not p.contrato_archivado:
        raise ValidationError('Primero descargue el contrato con la firma de la empresa.')
    if p.ejemplar_firmado:
        raise ValidationError('Ya existe un ejemplar firmado para esta solicitud.')
    if not archivo or len(archivo) > 8 * 1024 * 1024:
        raise ValidationError('Adjunte el contrato firmado en PDF de hasta 8 MB.')
    from .mutuo import validar_ejemplar
    validar_ejemplar(p, archivo)
    if archivo == p.contrato_archivado:
        raise ValidationError('Adjunte el ejemplar firmado por el cliente, no el contrato en blanco.')
    p.ejemplar_firmado = archivo
    p.fecha_firma = timezone.now()
    p.save(update_fields=['ejemplar_firmado', 'fecha_firma'])
    registrar_evento('CONTRATO_CLIENTE_FIRMADO', usuario=cajero, agencia=p.agencia,
                     entidad='Prestamo', referencia=p.codigo,
                     detalle='El cajero cargó el ejemplar suscrito por el cliente; listo para desembolso.')
    return p


@transaction.atomic
def registrar_firma_cliente_en_pantalla(prestamo, cajero, firma_png, request=None):
    """Captura la firma manuscrita del cliente en pantalla y la añade al ejemplar archivado."""
    p = Prestamo.objects.select_for_update().select_related('agencia').get(pk=prestamo.pk)
    if p.estado != Prestamo.PENDIENTE:
        raise ValidationError('Solo se reciben firmas de solicitudes pendientes.')
    if cajero.rol != Usuario.CAJERO or cajero.agencia_id != p.agencia_id:
        raise ValidationError('El cajero debe pertenecer a la agencia del préstamo.')
    if not p.firma_snapshot or not p.contrato_archivado:
        raise ValidationError('Primero prepare el contrato con la firma de la empresa.')
    if p.ejemplar_firmado:
        raise ValidationError('Ya existe un ejemplar firmado para esta solicitud.')
    if not firma_png or len(firma_png) > 3 * 1024 * 1024:
        raise ValidationError('Dibuje la firma del cliente en el recuadro.')
    from .mutuo import incorporar_firma_cliente, validar_ejemplar
    ejemplar = incorporar_firma_cliente(bytes(p.contrato_archivado), firma_png)
    validar_ejemplar(p, ejemplar)
    p.ejemplar_firmado = ejemplar
    p.fecha_firma = timezone.now()
    p.save(update_fields=['ejemplar_firmado', 'fecha_firma'])
    registrar_evento('CONTRATO_FIRMA_PANTALLA', usuario=cajero, agencia=p.agencia,
                     entidad='Prestamo', referencia=p.codigo,
                     detalle='Firma manuscrita del cliente capturada en pantalla; ejemplar guardado para desembolso.',
                     request=request)
    return p


def requiere_revision_empresa(p):
    return (p.estado == Prestamo.PENDIENTE and not p.fecha_firma and not p.contrato_archivado
            and not p.ejemplar_firmado and p.empresa_snapshot.startswith('Préstamos Costa Norte S.A.C. | RUC 20601234568 | ')
            and Configuracion.obtener().ruc == '10190981245')


def empresa_documental(p):
    if requiere_revision_empresa(p):
        c = Configuracion.obtener()
        return f'{c.nombre_empresa} | RUC {c.ruc} | {c.direccion_empresa}'
    return p.empresa_snapshot


@transaction.atomic
def firmar_prestamo(prestamo, gerente, ejemplar=None, *, historico=False):
    """La firma reserva el cupo. Solo la carga histórica importa créditos ya entregados."""
    prestamo = Prestamo.objects.select_for_update().get(pk=prestamo.pk)
    if prestamo.estado != Prestamo.PENDIENTE or prestamo.fecha_firma:
        raise ValidationError('Solo se pueden firmar préstamos pendientes.')
    if not historico and requiere_revision_empresa(prestamo):
        raise ValidationError('Debe registrarse la nueva aceptación del cliente al cambiar el prestamista.')
    if not historico and prestamo.registrado_por_id == gerente.pk:
        raise ValidationError('Otro responsable debe revisar y firmar esta solicitud.')
    es_gerente_sede = gerente.es_gerente and gerente.agencia_id == prestamo.agencia_id
    if not (es_gerente_sede or gerente.es_admin):
        raise ValidationError('Solo el gerente de la agencia o el administrador pueden firmar este contrato.')
    if (prestamo.requiere_ejemplar or not historico) and not ejemplar:
        raise ValidationError('Adjunte el contrato completo firmado por el cliente y la empresa.')
    if ejemplar:
        from .mutuo import validar_ejemplar
        validar_ejemplar(prestamo, ejemplar)
        prestamo.ejemplar_firmado = ejemplar
    if not gerente.firma:
        raise ValidationError('El firmante debe registrar su firma en "Mi firma" antes de firmar contratos.')
    config = Configuracion.obtener()
    fecha = prestamo.fecha_solicitada if (config.modo_pruebas and prestamo.fecha_solicitada) else hoy(config)
    prestamo.fecha_solicitada = fecha
    if historico:
        _activar(prestamo, fecha)
    prestamo.gerente_firmante = gerente
    prestamo.fecha_firma = timezone.now()
    try:
        gerente.firma.open('rb')
        firma_bytes = gerente.firma.read()
        gerente.firma.close()
        prestamo.firma_snapshot.save(f'contrato_{prestamo.codigo}.png', ContentFile(firma_bytes), save=False)
    except Exception as exc:
        raise ValidationError('No se pudo conservar la firma del responsable.') from exc
    prestamo.save()
    from .pdf import pdf_contrato
    prestamo.contrato_archivado = pdf_contrato(prestamo)
    prestamo.save(update_fields=['contrato_archivado'])
    nota_auto = ' [AUTO-FIRMA DE SOLICITUD PROPIA]' if prestamo.registrado_por_id == gerente.id else ''
    registrar_evento('PRESTAMO_FIRMADO', usuario=gerente, agencia=prestamo.agencia, entidad='Prestamo',
                     referencia=prestamo.codigo, detalle=('Importación histórica' if historico else 'Pendiente de desembolso') + nota_auto)
    return prestamo


def _activar(prestamo, fecha):
    filas = generar_cronograma(prestamo.monto, prestamo.tea, prestamo.plazo_meses, fecha,
                               prestamo.dias_entre_cuotas, mensual=prestamo.mes_calendario)
    Cuota.objects.bulk_create([Cuota(prestamo=prestamo, **f) for f in filas])
    prestamo.fecha_prestamo = fecha
    prestamo.cuota_fija = filas[0]['monto']
    prestamo.estado = Prestamo.ACTIVO


def caja_abierta(agencia, fecha, usuario):
    if Configuracion.obtener().modo_pruebas:
        # Las operaciones de prueba no se vinculan a ninguna caja física abierta.
        return None
    j = JornadaCaja.objects.select_for_update().filter(agencia=agencia, fecha=fecha, rendido__isnull=True).first()
    if not j or j.responsable_id != usuario.pk or usuario.agencia_id != agencia.pk:
        raise ValidationError('El cajero responsable debe abrir la caja de hoy desde Tesorería.')
    return j


@transaction.atomic
def corregir_ejemplar(prestamo, usuario, archivo):
    from .models import AdjuntoObservado
    from .mutuo import adjunto_observado, validar_ejemplar
    p = Prestamo.objects.select_for_update().get(pk=prestamo.pk)
    if not (usuario.es_admin or (usuario.es_gerente and usuario.agencia_id == p.agencia_id)):
        raise ValidationError('La corrección requiere autorización de gerencia.')
    if usuario.pk == p.registrado_por_id or not p.fecha_firma or not adjunto_observado(p):
        raise ValidationError('No procede la corrección de este expediente.')
    validar_ejemplar(p, archivo)
    if archivo == p.contrato_archivado:
        raise ValidationError('Adjunte el ejemplar firmado por el cliente, no la copia de referencia.')
    anterior = AdjuntoObservado.objects.create(prestamo=p, archivo=p.ejemplar_firmado, corregido_por=usuario)
    p.ejemplar_firmado = archivo
    p.save(update_fields=['ejemplar_firmado'])
    registrar_evento('CORRECCION_EJEMPLAR', usuario=usuario, agencia=p.agencia, entidad='Prestamo',
                     referencia=p.codigo, detalle=f'Adjunto observado conservado con número {anterior.pk}')


@transaction.atomic
def desembolsar(prestamo, usuario):
    from .models import MovimientoCaja
    from .operaciones import efectivo
    p = Prestamo.objects.select_for_update().get(pk=prestamo.pk)
    if p.estado != Prestamo.PENDIENTE or not p.fecha_firma or not p.ejemplar_firmado:
        raise ValidationError('El préstamo debe estar firmado y pendiente de desembolso.')
    from .mutuo import validar_ejemplar
    validar_ejemplar(p, bytes(p.ejemplar_firmado))
    ag = Agencia.objects.select_for_update().get(pk=p.agencia_id)
    config = Configuracion.obtener()
    fecha = (p.fecha_solicitada if config.modo_pruebas and p.fecha_solicitada else hoy(config))
    j = caja_abierta(ag, fecha, usuario)
    modo_pruebas = config.modo_pruebas
    if j and not modo_pruebas and p.monto > efectivo(j):
        raise ValidationError('Efectivo insuficiente. Solicite una reposición al gerente.')
    if j:
        MovimientoCaja.objects.create(jornada=j, prestamo=p, usuario=usuario, monto=-p.monto,
                                       motivo=f'Desembolso del préstamo {p.codigo}')
    # El contrato presenta fechas propuestas sujetas a confirmación al desembolsar.
    # La fecha real de entrega y la caja abierta son la fuente del cronograma definitivo.
    _activar(p, fecha)
    p.save(update_fields=['estado', 'fecha_prestamo', 'cuota_fija'])
    registrar_evento('DESEMBOLSO', usuario=usuario, agencia=ag, entidad='Prestamo',
                     referencia=p.codigo,
                     detalle=f'{("Caja " + str(j.pk)) if j else "Modo pruebas sin apertura de caja"} · S/ {p.monto} · Fecha pactada {p.fecha_solicitada or "—"} · Fecha efectiva {fecha}')
    return p


@transaction.atomic
def rechazar_prestamo(prestamo, gerente, motivo):
    prestamo = Prestamo.objects.select_for_update().get(pk=prestamo.pk)
    if prestamo.estado != Prestamo.PENDIENTE:
        raise ValidationError('Solo se pueden rechazar préstamos pendientes.')
    if not (gerente.es_admin or (gerente.es_gerente and gerente.agencia_id == prestamo.agencia_id)):
        raise ValidationError('No autorizado.')
    prestamo.estado = Prestamo.RECHAZADO
    prestamo.motivo_rechazo = motivo
    prestamo.save(update_fields=['estado', 'motivo_rechazo'])
    registrar_evento('PRESTAMO_RECHAZADO', usuario=gerente, agencia=prestamo.agencia, entidad='Prestamo',
                     referencia=prestamo.codigo, detalle=motivo)


@transaction.atomic
def enviar_a_judicial(prestamo, usuario, motivo):
    prestamo = Prestamo.objects.select_for_update().get(pk=prestamo.pk)
    if not (usuario.es_admin or (usuario.es_gerente and usuario.agencia_id == prestamo.agencia_id)):
        raise ValidationError('Solo el gerente de la agencia puede enviar a judicial.')
    ec = estado_cuenta(prestamo)
    if not puede_enviar_judicial(ec):
        raise ValidationError('El préstamo no cumple los días de atraso para enviarlo a judicial.')
    prestamo.estado = Prestamo.JUDICIAL
    prestamo.fecha_judicial = ec.fecha
    prestamo.motivo_judicial = motivo
    prestamo.enviado_judicial_por = usuario
    prestamo.save()
    registrar_evento('PRESTAMO_JUDICIAL', usuario=usuario, agencia=prestamo.agencia, entidad='Prestamo',
                     referencia=prestamo.codigo, detalle=motivo)
    return prestamo


# ---------------------------------------------------------------- pagos

@transaction.atomic
def registrar_pago(prestamo, monto, medio, usuario, monto_recibido=None,
                   numero_operacion='', banco='', captura=None, aviso_id=None, *, historico=False, prepago=False):
    prestamo = Prestamo.objects.select_for_update().get(pk=prestamo.pk)
    if prestamo.estado not in (Prestamo.ACTIVO, Prestamo.JUDICIAL):
        raise ValidationError('Solo se registran pagos de préstamos vigentes o en judicial.')
    monto = r2(monto)
    if monto <= 0:
        raise ValidationError('El monto debe ser mayor a cero.')
    if usuario.email and prestamo.cliente.email and usuario.email.lower() == prestamo.cliente.email.lower():
        raise ValidationError('Conflicto de interés: un empleado no puede registrarse pagos a su propio préstamo.')

    config = Configuracion.obtener()
    fecha = hoy(config)
    ahora = timezone.now()
    from .yape import cobro_yape_un_sol, puente_habilitado
    yape_un_sol = medio == Pago.YAPE and cobro_yape_un_sol()
    reciente = prestamo.pagos.filter(
        anulado=False, usuario=usuario, monto=monto, medio=medio,
        fecha_hora_registro__gte=ahora - timedelta(seconds=5),
    ).first()
    demo = getattr(settings, 'YAPE_DEMO', False) and medio == Pago.YAPE
    if reciente and not demo:
        raise ValidationError(
            f'Posible doble envío detectado: ya se registró un pago idéntico hace unos segundos ({reciente.numero_comprobante}).'
        )
    ultimo = prestamo.pagos.filter(anulado=False).order_by('-fecha').first()
    if ultimo and ultimo.fecha > fecha:
        raise ValidationError('Ya existe un pago con fecha posterior a la fecha actual del sistema.')

    numero_operacion = (numero_operacion or '').strip()
    banco = ' '.join((banco or '').split()).upper() if medio == Pago.TRANSFERENCIA else ''
    vuelto = None
    redondeo_efectivo = CERO
    aviso = None
    if medio == Pago.EFECTIVO:
        if not usuario.agencia_id and not config.modo_pruebas:
            raise ValidationError('Para cobrar efectivo físico en ventanilla, el usuario debe tener una agencia asignada.')
        numero_operacion = ''
        monto_efectivo = efectivo_redondeado(monto)
        redondeo_efectivo = monto - monto_efectivo
        if monto_recibido is None:
            monto_recibido = monto_efectivo
        monto_recibido = r2(monto_recibido)
        if monto_recibido % DECIMA != 0:
            raise ValidationError('El efectivo recibido debe ser múltiplo de S/ 0.10.')
        if monto_recibido < monto_efectivo:
            raise ValidationError(f'El efectivo recibido es menor al importe redondeado (S/ {monto_efectivo}).')
        vuelto = monto_recibido - monto_efectivo
        if vuelto > MAX_VUELTO_EFECTIVO:
            raise ValidationError(f'El vuelto (S/ {vuelto}) supera el límite máximo permitido (S/ {MAX_VUELTO_EFECTIVO}).')
    elif medio == Pago.YAPE:
        monto_recibido = None
        if not (config.yape_numero and config.yape_titular):
            raise ValidationError('La empresa aún no ha configurado su cuenta oficial de Yape.')
        numero_operacion = validar_operacion_yape(numero_operacion)
        if puente_habilitado():
            if not config.yape_qr:
                raise ValidationError('Cargue el QR real del titular antes de cobrar.')
            agencia_caja = usuario.agencia_id or prestamo.agencia_id
            aviso = AvisoYape.objects.select_for_update().filter(
                pk=aviso_id, agencia_id=agencia_caja, agencia__codigo=settings.YAPE_AGENCIA,
                instante__gte=timezone.now()-timedelta(hours=24)).first()
            if not aviso or aviso.pago_id:
                raise ValidationError('Seleccione un aviso Android vigente y sin asignar de esta sede.')
            if aviso.numero_operacion and aviso.numero_operacion != numero_operacion:
                raise ValidationError('El número de operación no coincide con el aviso de Yape.')
            if Pago.objects.filter(medio=medio, numero_operacion=numero_operacion, importe_real_demo__isnull=False).exists():
                raise ValidationError('Ya se utilizó esta operación de Yape, aunque se haya anulado el registro.')
        if Pago.objects.filter(anulado=False, medio=medio, banco='', numero_operacion=numero_operacion).exists():
            raise ValidationError('Ese número de operación de Yape ya fue registrado en otro pago.')
    elif medio == Pago.TRANSFERENCIA:
        monto_recibido = None
        if not banco or banco not in BANCOS_VALIDOS:
            raise ValidationError('Seleccione una entidad financiera válida de la lista.')
        numero_operacion = validar_operacion_transferencia(numero_operacion)
        if Pago.objects.filter(anulado=False, medio=medio, banco=banco, numero_operacion=numero_operacion).exists():
            raise ValidationError('Ese número de operación bancaria ya fue registrado en otro pago.')
    else:
        raise ValidationError('Medio de pago no válido.')

    ec = estado_cuenta(prestamo, fecha)
    if monto > ec.total_adeudado:
        raise ValidationError(f'El monto excede la deuda total (S/ {ec.total_adeudado}).')
    from .finanzas import distribuir
    if prepago and not getattr(settings, 'YAPE_DEMO', False):
        raise ValidationError('El cálculo de prepago no está habilitado en este entorno.')
    lineas, ahorro = distribuir(ec, monto, prepago)

    agencia_id = usuario.agencia_id or prestamo.agencia_id
    agencia = Agencia.objects.select_for_update().get(pk=agencia_id)
    jornada = None if historico else caja_abierta(agencia, fecha, usuario)
    agencia.ultimo_comprobante += 1
    agencia.save(update_fields=['ultimo_comprobante'])

    pago = Pago.objects.create(
        numero_comprobante=f'{agencia.codigo}-{agencia.ultimo_comprobante:08d}',
        prestamo=prestamo, agencia=agencia, usuario=usuario, fecha=fecha, monto=monto,
        jornada=jornada, modo_pruebas=config.modo_pruebas,
        medio=medio, importe_real_demo=Decimal("1.00") if yape_un_sol else None,
        prepago=prepago, ahorro_interes=ahorro,
        monto_recibido=monto_recibido, vuelto=vuelto,
        redondeo_efectivo=redondeo_efectivo,
        numero_operacion=numero_operacion, banco=banco, captura=captura,
    )

    if aviso:
        aviso.pago = pago
        aviso.save(update_fields=["pago"])

    tot_mora = tot_int = tot_cap = CERO
    congela = False
    for info, a_mora, a_int, a_cap, nuevo_interes in lineas:
        cuota = info.cuota
        if cuota.interes != nuevo_interes:
            pago.intereses_previos[str(cuota.pk)] = str(cuota.interes)
            cuota.interes = nuevo_interes
            cuota.monto = cuota.capital + nuevo_interes
            cuota.save(update_fields=['interes', 'monto'])
        if a_mora + a_int + a_cap <= 0:
            continue
        DetallePago.objects.create(pago=pago, cuota=cuota, mora=a_mora, interes=a_int, capital=a_cap)
        cuota.mora_pagada += a_mora
        cuota.interes_pagado += a_int
        cuota.capital_pagado += a_cap
        mora_restante_cuota = info.mora_pendiente - a_mora
        if cuota.pendiente <= 0 and mora_restante_cuota <= 0:
            cuota.fecha_pago_total = fecha
        cuota.save()
        if info.estado == 'VENCIDA' and (a_mora + a_int + a_cap) > 0:
            congela = True
        tot_mora += a_mora; tot_int += a_int; tot_cap += a_cap

    pago.mora_pagada, pago.interes_pagado, pago.capital_pagado = tot_mora, tot_int, tot_cap
    pago.congela_mora = congela
    pago.saldo_despues = ec.total_adeudado - monto - ahorro
    pago.save()

    if pago.saldo_despues <= CERO and not prestamo.cuotas.exclude(fecha_pago_total__isnull=False).exists():
        prestamo.estado = Prestamo.PAGADO
        prestamo.save(update_fields=['estado'])
    registrar_evento('PAGO_REGISTRADO', usuario=usuario, agencia=agencia, entidad='Pago',
                     referencia=pago.numero_comprobante,
                     detalle=f'Préstamo {prestamo.codigo}, S/ {pago.monto} ({pago.medio}).')
    return pago


@transaction.atomic
def anular_pago(pago, usuario, motivo):
    """Anula el último pago vigente de un préstamo (solo gerente de la sede o admin),
    revirtiendo exactamente capital, interés y mora aplicados a cada cuota."""
    pago = Pago.objects.select_for_update().select_related('prestamo').get(pk=pago.pk)
    Agencia.objects.select_for_update().get(pk=pago.agencia_id)
    modo_pruebas = Configuracion.obtener().modo_pruebas
    if pago.modo_pruebas != modo_pruebas:
        raise ValidationError(
            'Este pago pertenece a otro modo de operación. Active el mismo modo en que se registró para anularlo.'
        )
    if not modo_pruebas and JornadaCaja.objects.filter(agencia_id=pago.agencia_id,fecha=pago.fecha,rendido__isnull=False).exists():
        raise ValidationError('El pago pertenece a una caja rendida.')
    if pago.anulado:
        raise ValidationError('Este pago ya se encuentra anulado.')
    prestamo = Prestamo.objects.select_for_update().get(pk=pago.prestamo_id)
    es_gerente_sede = usuario.es_gerente and (
        usuario.agencia_id == pago.agencia_id or usuario.agencia_id == prestamo.agencia_id
    )
    if not (usuario.es_admin or es_gerente_sede):
        raise ValidationError('Solo el gerente de la agencia o el administrador pueden anular pagos.')
    if pago.medio == Pago.EFECTIVO and not modo_pruebas:
        from .operaciones import efectivo
        j = JornadaCaja.objects.filter(agencia=pago.agencia, fecha=pago.fecha).first()
        if j and pago.monto > efectivo(j):
            raise ValidationError('El retiro dejaría la caja sin fondos. Reponga efectivo antes de anular.')
    motivo = (motivo or '').strip()
    if len(motivo) < 10:
        raise ValidationError('Indique un motivo detallado (mínimo 10 caracteres).')

    ultimo_vigente = prestamo.pagos.filter(anulado=False).order_by('-fecha', '-id').first()
    if ultimo_vigente and ultimo_vigente.pk != pago.pk:
        raise ValidationError(
            f'Solo se puede anular el último pago vigente ({ultimo_vigente.numero_comprobante}) '
            f'para mantener la integridad del cálculo de mora y cuotas.'
        )

    for c in prestamo.cuotas.filter(pk__in=pago.intereses_previos.keys()):
        c.interes = Decimal(pago.intereses_previos[str(c.pk)])
        c.monto = c.capital + c.interes
        c.save(update_fields=['interes', 'monto'])
    for det in pago.detalles.select_related('cuota'):
        c = det.cuota
        c.mora_pagada = max(c.mora_pagada - det.mora, CERO)
        c.interes_pagado = max(c.interes_pagado - det.interes, CERO)
        c.capital_pagado = max(c.capital_pagado - det.capital, CERO)
        if c.pendiente > 0:
            c.fecha_pago_total = None
        else:
            ult_det = (c.detalles.exclude(pago=pago)
                       .filter(pago__anulado=False)
                       .select_related('pago')
                       .order_by('-pago__fecha', '-pago__id')
                       .first())
            c.fecha_pago_total = ult_det.pago.fecha if ult_det else None
        c.save()

    pago.anulado = True
    pago.fecha_anulacion = timezone.now()
    pago.anulado_por = usuario
    pago.motivo_anulacion = motivo
    pago.save(update_fields=['anulado', 'fecha_anulacion', 'anulado_por', 'motivo_anulacion'])

    if prestamo.estado == Prestamo.PAGADO:
        prestamo.estado = Prestamo.JUDICIAL if prestamo.fecha_judicial else Prestamo.ACTIVO
        prestamo.save(update_fields=['estado'])
    registrar_evento('PAGO_ANULADO', usuario=usuario, agencia=pago.agencia, entidad='Pago',
                     referencia=pago.numero_comprobante,
                     detalle=f'Préstamo {prestamo.codigo}, S/ {pago.monto}. Motivo: {motivo}')
    return pago


# ---------------------------------------------------------------- notificaciones

def mensaje_cuota(cuota, total, tipo, config):
    c = cuota.prestamo.cliente
    fecha = cuota.fecha_vencimiento.strftime('%d/%m/%Y')
    if tipo == Notificacion.PREVIO:
        txt = f'le recordamos que su cuota N° {cuota.numero} de S/ {total} vence el {fecha}.'
    elif tipo == Notificacion.HOY:
        txt = f'su cuota N° {cuota.numero} de S/ {total} vence HOY {fecha}.'
    else:
        txt = (f'su cuota N° {cuota.numero} venció el {fecha}. Monto a pagar con mora: S/ {total}. '
               f'La mora es de {cuota.prestamo.mora_diaria}% diario.')
    return f'Estimado(a) {c.nombres}, {txt} Préstamo {cuota.prestamo.codigo}. {config.nombre_empresa}.'


def generar_notificaciones(fecha=None, enviar_correo=True, agencia=None):
    """Crea avisos (en sistema y por correo) para cuotas próximas, de hoy y vencidas.
    Pensado para ejecutarse una vez al día. Es idempotente por (cuota, tipo, fecha)."""
    config = Configuracion.obtener()
    fecha = fecha or hoy(config)
    creadas = 0
    prestamos = (Prestamo.objects.filter(estado=Prestamo.ACTIVO)
                 .select_related('cliente')
                 .prefetch_related('pagos', 'cuotas__detalles'))
    if agencia is not None:
        prestamos = prestamos.filter(agencia=agencia)
    aviso = fecha + timedelta(days=config.dias_aviso_previo)
    for prestamo in prestamos:
        ec = estado_cuenta(prestamo, fecha)
        for info in ec.cuotas:
            venc = info.cuota.fecha_vencimiento
            if info.estado == 'PAGADA':
                continue
            if venc == aviso:
                tipo = Notificacion.PREVIO
            elif venc == fecha:
                tipo = Notificacion.HOY
            elif info.estado == 'VENCIDA' and info.dias_atraso in (1, 7, 15, 30):
                tipo = Notificacion.VENCIDO
            else:
                continue
            total = info.total_pendiente
            notif, nueva = Notificacion.objects.get_or_create(
                cuota=info.cuota, tipo=tipo, fecha=fecha,
                defaults={'mensaje': mensaje_cuota(info.cuota, total, tipo, config)},
            )
            creadas += int(nueva)
    if enviar_correo:
        from .correo import enviar_pendientes
        enviar_pendientes(agencia=agencia)
    return creadas

