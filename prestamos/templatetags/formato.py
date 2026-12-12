from decimal import Decimal

from django import template

register = template.Library()


@register.filter
def soles(valor):
    if valor in (None, ''):
        return '-'
    try:
        return f'S/ {Decimal(valor):,.2f}'
    except Exception:
        return valor


COLORES = {'rojo': 'fila-roja', 'amarillo': 'fila-amarilla', 'verde': 'fila-verde', 'negro': 'fila-negra'}


@register.filter
def clase_color(color):
    return COLORES.get(color, '')

