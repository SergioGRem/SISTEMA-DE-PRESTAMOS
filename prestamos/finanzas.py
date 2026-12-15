"""Simulación académica. El modelo usa cuotas sin seguros, gastos ni comisiones."""
from decimal import Decimal, ROUND_HALF_UP
from django.core.exceptions import ValidationError

CERO = Decimal('0.00')


def redondear(n):
    return n.quantize(Decimal('.01'), rounding=ROUND_HALF_UP)


def tcea(monto, inicio, filas):
    """Tasa que iguala el valor presente de los pagos con el desembolso neto, base 360."""
    flujos = [(float(f['monto']), (f['fecha_vencimiento'] - inicio).days / 360) for f in filas]
    if not flujos or monto <= 0 or min(t for _, t in flujos) <= 0:
        raise ValidationError('Revise los flujos del crédito.')
    def presente(tasa):
        return sum(v / (1 + tasa) ** t for v, t in flujos)
    inferior, superior = 0., 1.
    while presente(superior) > float(monto):
        superior *= 2
    for _ in range(64):
        media = (inferior + superior) / 2
        if presente(media) > float(monto):
            inferior = media
        else:
            superior = media
    return redondear(Decimal(str(superior * 100)))


def devengado(ec):
    """Prorratea el interés de la cuota en curso desde el inicio o último prepago."""
    inicio = ec.prestamo.fecha_prestamo
    ultimo = max((p.fecha for p in ec.prestamo.pagos.all()
                  if p.prepago and not p.anulado and p.fecha <= ec.fecha), default=inicio)
    for i in ec.cuotas:
        fin = i.cuota.fecha_vencimiento
        if fin > ec.fecha:
            if i.total_pendiente <= 0:
                return CERO
            base = max(inicio, ultimo)
            fraccion = Decimal(max(0, (ec.fecha - base).days)) / (fin - base).days
            if ultimo >= inicio and ultimo > ec.prestamo.fecha_prestamo:
                return redondear(i.interes_pendiente * fraccion)
            return max(CERO, redondear(i.cuota.interes * fraccion) - i.cuota.interes_pagado)
        inicio = fin
    return CERO


def liquidacion(ec):
    return ec.a_pagar_hoy + devengado(ec) + sum(
        (i.capital_pendiente for i in ec.cuotas if i.cuota.fecha_vencimiento > ec.fecha), CERO)


def distribuir(ec, monto, prepago=False):
    """Devuelve imputaciones y nuevos intereses, sin escribir en la base."""
    if not monto.is_finite() or monto <= 0 or monto > ec.total_adeudado:
        raise ValidationError('El importe debe ser positivo y no superar el saldo programado.')
    if not ec.es_moroso and not prepago:
        acumulado = CERO
        cubre_cuotas_completas = False
        for info in ec.cuotas:
            if info.total_pendiente <= 0:
                continue
            acumulado = redondear(acumulado + info.total_pendiente)
            if acumulado == monto:
                cubre_cuotas_completas = True
                break
            if acumulado > monto:
                break
        if not cubre_cuotas_completas:
            raise ValidationError(
                'Sin cuotas vencidas, el pago debe cubrir una o varias cuotas completas consecutivas. '
                'Los abonos parciales se admiten cuando existe deuda vencida.'
            )
    restante = monto
    resultado = {}
    futuros = []
    for i in ec.cuotas:
        c = i.cuota
        if i.total_pendiente <= 0:
            continue
        if prepago and c.fecha_vencimiento > ec.fecha:
            futuros.append(i)
            continue
        if restante <= 0:
            break
        mora = min(restante, i.mora_pendiente)
        interes = min(restante - mora, i.interes_pendiente)
        capital = min(restante - mora - interes, i.capital_pendiente)
        restante -= mora + interes + capital
        resultado[c.pk] = (i, mora, interes, capital, c.interes)
    if prepago:
        dev = devengado(ec)
        if restante <= dev or not futuros:
            raise ValidationError('Para prepagar, cubra lo exigible y el interés devengado y añada capital.')
        restante -= dev
        if restante > sum(i.capital_pendiente for i in futuros):
            raise ValidationError(f'El máximo para cancelar hoy es S/ {liquidacion(ec):.2f}.')
        # Amortizar primero el capital del último vencimiento acorta el plazo.
        # Se reducen proporcionalmente los intereses todavía no devengados.
        original = nuevo = CERO
        for i in reversed(futuros):
            c = i.cuota
            capital = min(i.capital_pendiente, restante)
            restante -= capital
            original += i.capital_pendiente
            nuevo += i.capital_pendiente - capital
            interes = dev if i is futuros[0] else CERO
            futuro = redondear((i.interes_pendiente - interes) * nuevo / original) if original else CERO
            resultado[c.pk] = (i, CERO, interes, capital, c.interes_pagado + interes + futuro)
    if restante:
        raise ValidationError('El importe no coincide con las cuotas pendientes.')
    lineas = [resultado[i.cuota.pk] for i in ec.cuotas if i.cuota.pk in resultado]
    ahorro = sum((i.cuota.interes - nuevo for i, _, _, _, nuevo in lineas), CERO)
    return lineas, ahorro
