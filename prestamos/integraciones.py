"""Integraciones reales con padrones oficiales de Perú (RENIEC por DNI y SUNAT por RUC)
con soporte multi-proveedor (Decolecta, Apis.net.pe v2, APIsPerú, ApiPeruDev + fallback v1),
caché de 24h y degradación limpia."""
import json
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import ValidationError

from .validadores import calcular_digito_verificador_dni, validar_dni_estricto, validar_ruc_sunat

CACHE_TTL = 86400  # 24 horas
HEADERS_BASE = {
    'Accept': 'application/json',
    'User-Agent': 'PrestamosCostaNorte/2.0',
}


def _http_json(url, token=''):
    headers = dict(HEADERS_BASE)
    if token:
        headers['Authorization'] = f'Bearer {token}'
    req = Request(url, headers=headers)
    with urlopen(req, timeout=6) as resp:
        return json.loads(resp.read().decode('utf-8'))


def _extraer_persona(raw):
    if not isinstance(raw, dict):
        return None
    if raw.get('success') is False:
        return None
    data = raw.get('data', raw) if isinstance(raw.get('data'), dict) else raw
    nombres = (data.get('nombres') or data.get('first_name') or '').strip().upper()
    paterno = (data.get('apellidoPaterno') or data.get('apellido_paterno')
               or data.get('first_last_name') or '').strip().upper()
    materno = (data.get('apellidoMaterno') or data.get('apellido_materno')
               or data.get('second_last_name') or '').strip().upper()
    if nombres and paterno:
        return {
            'nombres': nombres,
            'apellido_paterno': paterno,
            'apellido_materno': materno,
            'nombre_completo': f'{paterno} {materno}, {nombres}'.strip(),
        }
    return None


def _proveedores_con_token(dni, token):
    """Arma la lista de endpoints compatibles según el formato del token entregado."""
    token = token.strip()
    url_custom = getattr(settings, 'RENIEC_API_URL', '').strip()
    lista = []
    if token.startswith('eyJ'):  # JWT típico de APIsPERU (dniruc.apisperu.com)
        lista.append((f'https://dniruc.apisperu.com/api/v1/dni/{dni}?token={quote(token)}', '', 'APIsPERU RENIEC'))
    if url_custom:
        sep = '&' if '?' in url_custom else '?'
        lista.append((f'{url_custom}{sep}numero={dni}', token, 'RENIEC API'))
    lista.extend([
        (f'https://api.decolecta.com/v1/reniec/dni?numero={dni}', token, 'Decolecta RENIEC'),
        (f'https://api.apis.net.pe/v2/reniec/dni?numero={dni}', token, 'ApisNetPe v2 RENIEC'),
        (f'https://apiperu.dev/api/dni/{dni}', token, 'ApiPeruDev RENIEC'),
        (f'https://dniruc.apisperu.com/api/v1/dni/{dni}?token={quote(token)}', '', 'APIsPERU RENIEC'),
    ])
    vistos = set()
    unicos = []
    for item in lista:
        if item[0] not in vistos:
            vistos.add(item[0])
            unicos.append(item)
    return unicos


def consultar_reniec_dni(dni, permitir_red_en_tests=False):
    """Consulta nombres y apellidos reales por DNI en Perú."""
    dni = (dni or '').strip()
    try:
        validar_dni_estricto(dni)
    except ValidationError as e:
        return {'disponible': True, 'ok': False, 'mensaje': e.messages[0]}

    dv_num, dv_letra = calcular_digito_verificador_dni(dni)
    base_info = {'digito_verificador': dv_num, 'letra_verificadora': dv_letra}
    token = (getattr(settings, 'RENIEC_API_TOKEN', '') or '').strip()

    if 'test' in sys.argv and not permitir_red_en_tests:
        return {
            **base_info,
            'disponible': bool(token),
            'ok': False,
            'mensaje': 'Modo test sin red externa.',
        }

    cache_key = f'reniec_dni_v3:{bool(token)}:{dni}'
    cached = cache.get(cache_key)
    if cached:
        return {**base_info, **cached}

    proveedores = _proveedores_con_token(dni, token) if token else []
    proveedores.append((f'https://api.apis.net.pe/v1/dni?numero={dni}', '', 'Padrón Público v1'))

    token_invalido = False
    no_encontrado_con_token = False
    for url, tok, fuente in proveedores:
        try:
            raw = _http_json(url, tok)
            persona = _extraer_persona(raw)
            if persona:
                resultado = {'disponible': True, 'ok': True, 'fuente': fuente, **persona}
                cache.set(cache_key, resultado, CACHE_TTL)
                return {**base_info, **resultado}
            if tok or 'token=' in url:
                no_encontrado_con_token = True
        except HTTPError as e:
            if e.code in (401, 403) and (tok or 'token=' in url):
                token_invalido = True
            elif e.code == 404 and (tok or 'token=' in url):
                no_encontrado_con_token = True
        except (URLError, TimeoutError, ValueError, KeyError):
            continue

    if not token:
        msg = (
            'Este DNI (serie moderna 60–79) requiere Token de API RENIEC v2 (el padrón gratuito sin token '
            'solo cubre DNIs antiguos 00–48). Pásame un token gratuito de decolecta.com o apisperu.com, '
            'o ingresa los nombres manualmente.'
        )
    elif token_invalido and not no_encontrado_con_token:
        msg = 'El token RENIEC configurado fue rechazado o venció. Verifique su RENIEC_API_TOKEN.'
    else:
        msg = 'No se encontraron datos para este DNI en el padrón consultado; puede ingresarlos manualmente.'

    return {**base_info, 'disponible': bool(token), 'ok': False, 'mensaje': msg}


def consultar_sunat_ruc(ruc, permitir_red_en_tests=False):
    """Consulta Razón Social, Estado (ACTIVO), Condición (HABIDO) y Dirección Fiscal en SUNAT."""
    ruc = (ruc or '').strip()
    try:
        validar_ruc_sunat(ruc)
    except ValidationError as e:
        return {'ok': False, 'mensaje': e.messages[0]}

    if 'test' in sys.argv and not permitir_red_en_tests:
        return {'ok': False, 'mensaje': 'Modo test sin red externa.'}

    cache_key = f'sunat_ruc_v2:{ruc}'
    cached = cache.get(cache_key)
    if cached:
        return cached

    token = (getattr(settings, 'RENIEC_API_TOKEN', '') or '').strip()
    urls = []
    if token:
        if token.startswith('eyJ'):
            urls.append((f'https://dniruc.apisperu.com/api/v1/ruc/{ruc}?token={quote(token)}', ''))
        urls.extend([
            (f'https://api.decolecta.com/v1/sunat/ruc?numero={ruc}', token),
            (f'https://api.apis.net.pe/v2/sunat/ruc?numero={ruc}', token),
        ])
    urls.append((f'https://api.apis.net.pe/v1/ruc?numero={ruc}', ''))

    for url, tok in urls:
        try:
            raw = _http_json(url, tok)
            data = raw.get('data', raw) if isinstance(raw, dict) else {}
            nombre = (data.get('nombre') or data.get('razonSocial') or data.get('razon_social') or '').strip()
            if not nombre:
                continue
            partes_dir = [
                (data.get('direccion') or '').strip(),
                (data.get('distrito') or '').strip(),
                (data.get('provincia') or '').strip(),
                (data.get('departamento') or '').strip(),
            ]
            direccion = ' - '.join([p for p in [partes_dir[0], ', '.join(x for x in partes_dir[1:] if x)] if p])
            resultado = {
                'ok': True,
                'razon_social': nombre,
                'estado': (data.get('estado') or '').strip().upper(),
                'condicion': (data.get('condicion') or '').strip().upper(),
                'direccion': direccion,
            }
            cache.set(cache_key, resultado, CACHE_TTL)
            return resultado
        except Exception:
            continue
    return {'ok': False, 'mensaje': 'No se pudo consultar SUNAT en este momento.'}
