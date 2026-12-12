import sys

from django.contrib.auth import get_user_model
from django.contrib.auth.backends import ModelBackend
from django.core.cache import cache


class UsuarioCacheBackend(ModelBackend):
    """Carga el Usuario junto con su Agencia en 1 sola consulta y lo mantiene en caché
    en memoria (invalidado automáticamente al editar el usuario)."""

    def get_user(self, user_id):
        UserModel = get_user_model()
        usar_cache = 'test' not in sys.argv
        key = f'auth_user_v1:{user_id}'
        if usar_cache:
            u = cache.get(key)
            if u is not None:
                return u if self.user_can_authenticate(u) else None
        try:
            u = UserModel._default_manager.select_related('agencia').get(pk=user_id)
        except UserModel.DoesNotExist:
            return None
        if usar_cache:
            cache.set(key, u, 180)
        return u if self.user_can_authenticate(u) else None

