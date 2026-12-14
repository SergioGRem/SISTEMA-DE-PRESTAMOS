"""Entorno académico local, con cartera, archivos y claves independientes."""
import secrets
from .settings import *

DEMO_DIR = BASE_DIR / '.demo-local'
DEMO_DIR.mkdir(exist_ok=True)
def clave_local(nombre):
    archivo = DEMO_DIR / nombre
    if not archivo.exists():
        try:
            with archivo.open('x', encoding='ascii') as salida:
                salida.write(secrets.token_urlsafe(36))
        except FileExistsError:
            pass
    return archivo.read_text(encoding='ascii').strip()

YAPE_DEMO = True
SECRET_KEY = clave_local('django.key')
YAPE_BRIDGE_TOKEN = os.environ.get('YAPE_BRIDGE_TOKEN', '').strip() or clave_local('android.key')
YAPE_AGENCIA = os.environ.get('YAPE_AGENCIA', 'TRU')
YAPE_ANDROID_BRIDGE_ENABLED = True
YAPE_COBRO_UN_SOL = True
DEBUG = True
DATABASES = {'default': {'ENGINE': 'django.db.backends.sqlite3', 'NAME': DEMO_DIR / 'cartera.sqlite3',
                         'OPTIONS': {'transaction_mode': 'IMMEDIATE', 'timeout': 15}}}
MEDIA_ROOT = DEMO_DIR / 'media'
STORAGES = {'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
            'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'}}
CACHES = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}}
EMAIL_BACKEND = 'django.core.mail.backends.locmem.EmailBackend'
ALLOWED_HOSTS = ['localhost', '127.0.0.1', '[::1]']
SECURE_SSL_REDIRECT = False
SESSION_COOKIE_SECURE = False
CSRF_COOKIE_SECURE = False
