"""Formato en letras para importes en soles mostrados en documentos al cliente."""
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP


_UNIDADES = (
    'cero', 'uno', 'dos', 'tres', 'cuatro', 'cinco', 'seis', 'siete', 'ocho', 'nueve',
    'diez', 'once', 'doce', 'trece', 'catorce', 'quince', 'dieciséis', 'diecisiete',
    'dieciocho', 'diecinueve', 'veinte', 'veintiuno', 'veintidós', 'veintitrés',
    'veinticuatro', 'veinticinco', 'veintiséis', 'veintisiete', 'veintiocho', 'veintinueve',
)
_DECENAS = {30: 'treinta', 40: 'cuarenta', 50: 'cincuenta', 60: 'sesenta',
            70: 'setenta', 80: 'ochenta', 90: 'noventa'}
_CENTENAS = {100: 'cien', 200: 'doscientos', 300: 'trescientos', 400: 'cuatrocientos',
             500: 'quinientos', 600: 'seiscientos', 700: 'setecientos',
             800: 'ochocientos', 900: 'novecientos'}


def _apocopar(texto):
    if texto == 'uno':
        return 'un'
    if texto == 'veintiuno':
        return 'veintiún'
    if texto.endswith(' veintiuno'):
        return texto[:-9] + 'veintiún'
    if texto.endswith(' y uno'):
        return texto[:-6] + ' y un'
    return texto


def _entero_letras(n):
    if n < 30:
        return _UNIDADES[n]
    if n < 100:
        decena = n // 10 * 10
        resto = n % 10
        return _DECENAS[decena] if not resto else f'{_DECENAS[decena]} y {_UNIDADES[resto]}'
    if n == 100:
        return 'cien'
    if n < 1000:
        centena = n // 100 * 100
        resto = n % 100
        return _CENTENAS[centena] if not resto else f'{"ciento" if centena == 100 else _CENTENAS[centena]} {_entero_letras(resto)}'
    if n < 1_000_000:
        miles, resto = divmod(n, 1000)
        prefijo = 'mil' if miles == 1 else f'{_apocopar(_entero_letras(miles))} mil'
        return prefijo if not resto else f'{prefijo} {_entero_letras(resto)}'
    if n < 1_000_000_000:
        millones, resto = divmod(n, 1_000_000)
        prefijo = 'un millón' if millones == 1 else f'{_apocopar(_entero_letras(millones))} millones'
        return prefijo if not resto else f'{prefijo} {_entero_letras(resto)}'
    miles_millones, resto = divmod(n, 1_000_000_000)
    prefijo = 'mil millones' if miles_millones == 1 else f'{_apocopar(_entero_letras(miles_millones))} mil millones'
    return prefijo if not resto else f'{prefijo} {_entero_letras(resto)}'


def soles_en_letras(valor):
    """Devuelve la expresión monetaria tradicional: SEISCIENTOS Y 00/100 SOLES."""
    try:
        monto = Decimal(str(valor)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
    except (InvalidOperation, TypeError, ValueError):
        return ''
    if not monto.is_finite() or monto < 0:
        return ''
    entero = int(monto)
    centimos = int((monto - entero) * 100)
    if entero == 1 and centimos == 0:
        return 'UN SOL'
    palabras = _apocopar(_entero_letras(entero))
    return f'{palabras.upper()} Y {centimos:02d}/100 SOLES'
