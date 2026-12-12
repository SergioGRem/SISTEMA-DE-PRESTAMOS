"""Validadores estrictos nivel entidad financiera para Perú (SUNAT, RENIEC, telefonía,
medios de pago y prevención de datos basura o suplantación)."""
import re
from decimal import Decimal

from django.core.exceptions import ValidationError

BANCOS_PERU = [
    ('', 'Seleccione banco...'),
    ('BCP', 'BCP - Banco de Crédito del Perú'),
    ('BBVA', 'BBVA Perú'),
    ('INTERBANK', 'Interbank'),
    ('SCOTIABANK', 'Scotiabank Perú'),
    ('BANCO DE LA NACION', 'Banco de la Nación'),
    ('BANBIF', 'BanBif'),
    ('PICHINCHA', 'Banco Pichincha'),
    ('CAJA PIURA', 'Caja Piura'),
    ('CAJA TRUJILLO', 'Caja Trujillo'),
    ('CAJA SULLANA', 'Caja Sullana'),
    ('CAJA AREQUIPA', 'Caja Arequipa'),
    ('CAJA HUANCAYO', 'Caja Huancayo'),
    ('MIBANCO', 'Mibanco'),
    ('OTRO', 'Otra entidad financiera'),
]
BANCOS_VALIDOS = {cod for cod, _ in BANCOS_PERU if cod}

SECUENCIAS_CELULAR_FALSAS = {
    '900000000', '911111111', '922222222', '933333333', '944444444',
    '955555555', '966666666', '977777777', '988888888', '999999999',
    '912345678', '987654321', '901234567',
}

SECUENCIAS_DNI_FALSAS = {
    '00000000', '11111111', '22222222', '33333333', '44444444',
    '55555555', '66666666', '77777777', '88888888', '99999999',
    '12345678', '87654321', '01234567',
}

MAX_VUELTO_EFECTIVO = Decimal('200.00')  # Mayor denominación de billete en Perú (S/ 200)


def validar_ruc_sunat(ruc):
    """Valida RUC peruano de 11 dígitos con prefijo oficial (10, 15, 17, 20) y dígito verificador Módulo 11 SUNAT."""
    ruc = (ruc or '').strip()
    if not re.fullmatch(r'\d{11}', ruc):
        raise ValidationError('El RUC debe tener exactamente 11 dígitos numéricos.')
    if ruc[:2] not in ('10', '15', '17', '20'):
        raise ValidationError('El RUC debe iniciar con 10, 15, 17 o 20.')
    pesos = [5, 4, 3, 2, 7, 6, 5, 4, 3, 2]
    suma = sum(int(d) * p for d, p in zip(ruc[:10], pesos))
    resto = 11 - (suma % 11)
    digito = 0 if resto == 10 else (1 if resto == 11 else resto)
    if digito != int(ruc[10]):
        raise ValidationError('El RUC ingresado no supera la validación oficial SUNAT (dígito verificador inválido).')
    return ruc


def validar_dni_estricto(dni):
    dni = (dni or '').strip()
    if not re.fullmatch(r'\d{8}', dni):
        raise ValidationError('El DNI debe tener exactamente 8 dígitos numéricos.')
    if dni in SECUENCIAS_DNI_FALSAS or len(set(dni)) == 1:
        raise ValidationError('El DNI ingresado es una secuencia inválida o de prueba no permitida.')
    return dni


def calcular_digito_verificador_dni(dni):
    """Calcula el código verificador oficial RENIEC (Módulo 11) para un DNI de 8 dígitos.
    Retorna (digito_numerico, letra_equivalente), ej. ('3', 'D')."""
    dni = (dni or '').strip()
    if not re.fullmatch(r'\d{8}', dni):
        return None, None
    pesos = [3, 2, 7, 6, 5, 4, 3, 2]
    numeros = ['6', '7', '8', '9', '0', '1', '1', '2', '3', '4', '5']
    letras = ['K', 'A', 'B', 'C', 'D', 'E', 'F', 'G', 'H', 'I', 'J']
    suma = sum(int(d) * p for d, p in zip(dni, pesos))
    idx = 11 - (suma % 11)
    if idx == 11:
        idx = 0
    return numeros[idx], letras[idx]


def validar_digito_verificador_dni(dni, dv):
    """Verifica que el carácter después del guion del DNI físico coincida con el algoritmo RENIEC."""
    dv = (dv or '').strip().upper()
    num, letra = calcular_digito_verificador_dni(dni)
    if num is None:
        return dv
    if dv not in (num, letra):
        raise ValidationError(
            'El dígito verificador no coincide con el DNI según el algoritmo oficial de RENIEC. Verifique el DNI físico.'
        )
    return dv


def validar_nombre_persona(texto, etiqueta='Este campo'):
    valor = ' '.join((texto or '').split()).upper()
    if len(valor) < 2:
        raise ValidationError(f'{etiqueta} debe tener al menos 2 letras.')
    if not re.fullmatch(r"[A-ZÁÉÍÓÚÜÑ' ]+", valor):
        raise ValidationError(f'{etiqueta} solo puede contener letras y espacios.')
    for palabra in valor.split():
        limpia = palabra.replace("'", '')
        if len(limpia) >= 3 and len(set(limpia)) == 1:
            raise ValidationError(f'{etiqueta} contiene caracteres repetidos no válidos ("{palabra}").')
        if re.search(r'(.)\1\1\1', limpia):
            raise ValidationError(f'{etiqueta} contiene secuencias repetidas inválidas.')
    return valor


def validar_celular_peru(celular):
    cel = (celular or '').strip()
    if not re.fullmatch(r'9\d{8}', cel):
        raise ValidationError('El celular debe tener 9 dígitos y empezar con 9.')
    if cel in SECUENCIAS_CELULAR_FALSAS or len(set(cel[1:])) == 1:
        raise ValidationError('Ingrese un número de celular real (no secuencias repetidas).')
    return cel


def validar_direccion_real(direccion):
    valor = ' '.join((direccion or '').split())
    if len(valor) < 6:
        raise ValidationError('La dirección debe tener al menos 6 caracteres.')
    letras = re.findall(r'[A-Za-zÁÉÍÓÚÜÑáéíóúüñ]', valor)
    if len(letras) < 3:
        raise ValidationError('La dirección debe incluir el nombre de la vía/zona (no solo números o símbolos).')
    if len(set(valor.replace(' ', '').lower())) <= 2:
        raise ValidationError('Ingrese una dirección válida.')
    return valor


def validar_operacion_yape(codigo):
    op = ''.join((codigo or '').split())
    if not re.fullmatch(r'\d{6,12}', op):
        raise ValidationError('El N° de operación de Yape debe contener entre 6 y 12 dígitos numéricos.')
    if len(set(op)) == 1:
        raise ValidationError('N° de operación de Yape inválido.')
    return op


def validar_operacion_transferencia(codigo):
    op = ''.join((codigo or '').split()).upper()
    if not re.fullmatch(r'[A-Z0-9\-]{6,30}', op):
        raise ValidationError('El N° de operación bancaria debe ser alfanumérico de 6 a 30 caracteres.')
    solo_alnum = op.replace('-', '')
    if len(solo_alnum) < 6 or len(set(solo_alnum)) == 1:
        raise ValidationError('N° de operación bancaria inválido.')
    return op

