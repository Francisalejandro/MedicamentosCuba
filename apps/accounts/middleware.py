"""Middleware que exige cambiar la contraseña temporal antes de continuar.

La comprobación se hace en el servidor. Ocultar enlaces en las plantillas no
sustituye esta protección: mientras ``must_change_password`` sea ``True``, el
usuario autenticado solo puede acceder al formulario de cambio, cerrar sesión y
cargar los recursos estáticos y multimedia de la interfaz.

Debe colocarse después de ``AuthenticationMiddleware`` para que
``request.user`` esté disponible.
"""

from urllib.parse import urlsplit

from django.conf import settings
from django.shortcuts import redirect
from django.utils.deprecation import MiddlewareMixin


class RequirePasswordChangeMiddleware(MiddlewareMixin):
    """Redirige al cambio de contraseña a las cuentas marcadas."""

    def process_request(self, request):
        usuario = getattr(request, "user", None)
        if usuario is None or not usuario.is_authenticated:
            return None
        if not getattr(usuario, "must_change_password", False):
            return None

        ruta = request.path_info
        if ruta in self._rutas_permitidas() or self._es_recurso_publico(ruta):
            return None

        return redirect("cambiar_contrasena")

    @staticmethod
    def _rutas_permitidas():
        """Rutas necesarias para completar el cambio o abandonar la sesión."""
        from django.urls import reverse

        return {
            reverse("cambiar_contrasena"),
            reverse("logout"),
        }

    @staticmethod
    def _es_recurso_publico(ruta):
        """Indica si la ruta pertenece a los archivos estáticos o multimedia."""
        for nombre in ("STATIC_URL", "MEDIA_URL"):
            valor = getattr(settings, nombre, "") or ""
            prefijo = urlsplit(valor).path
            if not prefijo:
                continue
            if not prefijo.startswith("/"):
                prefijo = "/" + prefijo
            if ruta.startswith(prefijo):
                return True
        # Los navegadores solicitan este recurso fuera de las rutas de Django.
        return ruta == "/favicon.ico"
