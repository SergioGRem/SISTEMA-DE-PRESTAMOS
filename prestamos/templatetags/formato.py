from decimal import Decimal

from django import template
from prestamos.montos import soles_en_letras

register = template.Library()


@register.filter
def soles(valor):
    if valor in (None, ''):
        return '-'
    try:
        return f'S/ {Decimal(valor):,.2f}'
    except Exception:
        return valor


@register.filter
def soles_letras(valor):
    return soles_en_letras(valor)


COLORES = {'rojo': 'fila-roja', 'amarillo': 'fila-amarilla', 'verde': 'fila-verde', 'negro': 'fila-negra'}


@register.filter
def clase_color(color):
    return COLORES.get(color, '')

