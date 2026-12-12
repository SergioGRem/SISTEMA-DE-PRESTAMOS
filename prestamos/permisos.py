from functools import wraps

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect


def rol_requerido(*roles):
    """Permite el acceso a los roles indicados. El administrador siempre tiene acceso."""
    def decorador(vista):
        @wraps(vista)
        @login_required
        def envoltura(request, *args, **kwargs):
            u = request.user
            if u.es_admin or u.rol in roles:
                return vista(request, *args, **kwargs)
            messages.error(request, 'No tiene permisos para realizar esta acción.')
            return redirect('inicio')
        return envoltura
    return decorador


def solo_admin(vista):
    return rol_requerido()(vista)

