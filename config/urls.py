from django.conf import settings
from django.conf.urls.static import static
from django.contrib.auth.decorators import login_required
from django.http import FileResponse, Http404
from django.views.decorators.cache import never_cache
from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.urls import include, path

from prestamos import views as prestamos_views

admin.site.site_header = 'Administración - Sistema de Préstamos'
admin.site.site_title = 'Préstamos'

urlpatterns = [
    path('admin/', admin.site.urls),
    path('login/', prestamos_views.LoginSeguroView.as_view(), name='login'),
    path('logout/', auth_views.LogoutView.as_view(), name='logout'),
    path('cambiar-clave/', auth_views.PasswordChangeView.as_view(
        template_name='prestamos/cambiar_clave.html', success_url='/'), name='cambiar_clave'),
    path('', include('prestamos.urls')),
]

handler403 = 'prestamos.views.error_403'
handler404 = 'prestamos.views.error_404'
handler500 = 'prestamos.views.error_500'

@never_cache
@login_required
def imagen_local(request, path):
    from prestamos.models import Configuracion
    if path.startswith('yape/'):
        imagen = Configuracion.obtener().yape_qr
    else:
        imagen = request.user.firma
    if not imagen or path != imagen.name:
        raise Http404
    try:
        return FileResponse(imagen.open('rb'))
    except FileNotFoundError:
        raise Http404


if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, view=imagen_local)
