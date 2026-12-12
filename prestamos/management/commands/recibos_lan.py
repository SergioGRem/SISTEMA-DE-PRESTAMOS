import ipaddress
from wsgiref.simple_server import make_server
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.core.wsgi import get_wsgi_application
from .puente_yape import Silencioso

class Command(BaseCommand):
    help = 'Sirve únicamente la consulta del recibo académico en el Wi-Fi.'
    def add_arguments(self,parser):
        parser.add_argument('--ip',required=True)
        parser.add_argument('--puerto',type=int,default=8091)
    def handle(self,*args,**op):
        ip=ipaddress.IPv4Address(op['ip'])
        if not getattr(settings,'YAPE_DEMO',False) or not ip.is_private or ip.is_unspecified:
            raise CommandError('Disponible únicamente en la red privada de la demo.')
        app=get_wsgi_application()
        def publico(env,start):
            if env['REQUEST_METHOD']!='GET' or not env['PATH_INFO'].startswith('/verificar/'):
                start('404 Not Found',[('Content-Type','text/plain')])
                return [b'']
            env['HTTP_HOST']='localhost'
            return app(env,start)
        with make_server(str(ip),op['puerto'],publico,handler_class=Silencioso) as server:
            server.serve_forever()
