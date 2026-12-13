"""Servidor TLS local limitado al aviso Android y a la lectura del recibo."""
import ipaddress
import json
import os
import shutil
import ssl
import subprocess
from pathlib import Path
from wsgiref.simple_server import make_server, WSGIRequestHandler

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.core.wsgi import get_wsgi_application

class Silencioso(WSGIRequestHandler):
    def log_message(self, format, *args):
        pass

class Command(BaseCommand):
    help = 'Genera el archivo de vinculación y recibe avisos en la red privada de la demo.'

    def add_arguments(self, parser):
        parser.add_argument('--ip', required=True)
        parser.add_argument('--puerto', type=int, default=8443)
        parser.add_argument('--preparar', action='store_true')

    def handle(self, *args, **op):
        if not getattr(settings, 'YAPE_DEMO', False):
            raise CommandError('Utilice --settings=config.demo')
        ip = ipaddress.IPv4Address(op['ip'])
        if not ip.is_private or ip.is_unspecified or ip.is_multicast:
            raise CommandError('Indique la IPv4 de la PC en su Wi-Fi privado.')
        carpeta = settings.DEMO_DIR
        cert, key = carpeta/'puente.crt', carpeta/'puente.key'
        if not cert.exists() or not key.exists() or not (carpeta/'puente.ip').exists() or (carpeta/'puente.ip').read_text() != str(ip):
            openssl = shutil.which('openssl') or str(Path(os.environ.get('ProgramFiles', 'C:/Program Files'))/'Git/usr/bin/openssl.exe')
            conf = carpeta/'openssl.cnf'
            conf.write_text('[req]\ndistinguished_name=dn\n[dn]\n[servidor]\nbasicConstraints=critical,CA:TRUE\nsubjectAltName=IP:'+str(ip)+'\nextendedKeyUsage=serverAuth\n',encoding='ascii')
            subprocess.run([openssl,'req','-x509','-newkey','rsa:2048','-nodes','-days','365','-subj','/CN=Prestamos Castillo local',
                            '-config',str(conf),'-extensions','servidor', '-out',str(cert),'-keyout',str(key)],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            (carpeta/'puente.ip').write_text(str(ip))
        url = f'https://{ip}:{op["puerto"]}'
        archivo = carpeta/'vincular-android.json'
        archivo.write_text(json.dumps({'url': url+'/android/yape/avisos/', 'token': settings.YAPE_BRIDGE_TOKEN,
                                       'certificado': cert.read_text()}), encoding='utf-8')
        self.stdout.write(f'Importe desde Android el archivo privado {archivo}.')
        if op['preparar']:
            return
        app = get_wsgi_application()
        def receptor(env, start):
            if env['PATH_INFO'] != '/android/yape/avisos/' or env['REQUEST_METHOD'] != 'POST':
                start('404 Not Found', [('Content-Type','text/plain')])
                return [b'']
            env['wsgi.url_scheme'] = 'https'
            env['HTTP_HOST'] = 'localhost'
            return app(env, start)
        contexto = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        contexto.minimum_version = ssl.TLSVersion.TLSv1_2
        contexto.load_cert_chain(cert,key)
        with make_server(str(ip), op['puerto'], receptor, handler_class=Silencioso) as server:
            server.socket = contexto.wrap_socket(server.socket,server_side=True)
            self.stdout.write(f'Escuchando avisos del teléfono en {url}')
            server.serve_forever()
