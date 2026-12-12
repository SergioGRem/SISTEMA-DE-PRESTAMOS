"""Respaldo privado de Windows. Nunca restaura encima de la cartera activa."""
import argparse
import ctypes as ct
from datetime import datetime
from io import BytesIO
from pathlib import Path
import sqlite3
import tempfile
from zipfile import ZipFile, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parent
BD = '.demo-local/cartera.sqlite3'
COPIAS = ROOT / '.respaldos'


class Blob(ct.Structure):
    _fields_ = [('size', ct.c_uint32), ('data', ct.c_void_p)]


def proteger(data, abrir=False):
    buf = ct.create_string_buffer(data)
    entrada = Blob(len(data), ct.addressof(buf))
    salida = Blob()
    api = ct.windll.crypt32
    fn = api.CryptUnprotectData if abrir else api.CryptProtectData
    if not fn(ct.byref(entrada), None, None, None, None, 1, ct.byref(salida)):
        raise ct.WinError()
    try:
        return ct.string_at(salida.data, salida.size)
    finally:
        ct.windll.kernel32.LocalFree(ct.c_void_p(salida.data))


def comprobar(db):
    if db.execute('PRAGMA integrity_check').fetchall() != [('ok',)] or db.execute('PRAGMA foreign_key_check').fetchone():
        raise ValueError('Cartera inconsistente')
    return tuple(db.execute('SELECT COUNT(*) FROM prestamos_' + t).fetchone()[0]
                 for t in ('prestamo', 'cuota', 'pago'))


def crear():
    from contextlib import closing
    COPIAS.mkdir(exist_ok=True)
    contenido = BytesIO()
    with ZipFile(contenido, 'w', ZIP_DEFLATED) as archivo:
        with closing(sqlite3.connect((ROOT / BD).as_uri() + '?mode=ro', uri=True)) as origen, \
                closing(sqlite3.connect(':memory:')) as copia:
            origen.backup(copia)
            comprobar(copia)
            archivo.writestr(BD, copia.serialize())
        for f in ROOT.rglob('*'):
            rel = f.relative_to(ROOT)
            if (set(rel.parts) & {'.git', '.venv', '.venv-pc', '.respaldos', '__pycache__',
                                  'staticfiles', '.gradle', '.recuperacion'} or f.is_symlink()
                    or not f.is_file() or rel.as_posix().startswith(BD)):
                continue
            archivo.write(f, rel.as_posix())
    destino = COPIAS / datetime.now().strftime('costa-%Y%m%d-%H%M%S-%f.dpapi')
    with destino.open('xb') as f:
        f.write(proteger(contenido.getvalue()))
    return destino


def restaurar(archivo, directorio):
    from contextlib import closing
    with ZipFile(BytesIO(proteger(archivo.read_bytes(), abrir=True))) as z:
        for item in z.namelist():
            if not (directorio / item).resolve().is_relative_to(directorio.resolve()):
                raise ValueError('Ruta de respaldo inválida')
        z.extractall(directorio)
        if any((directorio / nombre).read_bytes() != z.read(nombre) for nombre in z.namelist()):
            raise ValueError('Restauración incompleta')
        with closing(sqlite3.connect((directorio / BD).as_uri() + '?mode=ro', uri=True)) as db:
            print('Archivos verificados:', len(z.namelist()), 'Préstamos, cuotas y pagos:', comprobar(db))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--restaurar', type=Path, help='Copia .dpapi que se extraerá en una carpeta nueva')
    args = parser.parse_args()
    if args.restaurar:
        carpeta = ROOT / '.recuperacion' / datetime.now().strftime('%Y%m%d-%H%M%S-%f')
        carpeta.mkdir(parents=True, exist_ok=False)
        restaurar(args.restaurar, carpeta)
        print(carpeta)
    else:
        archivo = crear()
        with tempfile.TemporaryDirectory(dir=COPIAS) as tmp:
            restaurar(archivo, Path(tmp))
        print(archivo)
