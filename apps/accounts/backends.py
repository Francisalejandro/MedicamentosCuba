"""Backend de permisos de los administradores de MedicamentosCuba.

El administrador permanente de la plataforma es una cuenta normal con
``role="admin"``, ``is_staff=True`` e ``is_superuser=False``. Para que pueda
gestionar los módulos del sistema sin ser superusuario, este backend autoriza
por **etiqueta de aplicación**, no por nombres de permisos concretos. Así no se
crean ni se inventan codenames de modelos que todavía no existen: cuando un
módulo incorpore sus modelos y migraciones, Django generará sus permisos y este
backend los reconocerá automáticamente.

Los permisos granulares de Django (grupos y permisos individuales) siguen
funcionando para el resto de cuentas porque la clase hereda de ``ModelBackend``
y delega en él cuando no se trata de un administrador de plataforma.

Extensiones futuras
-------------------
Para incorporar un módulo nuevo a la administración, añadir su ``app_label`` a
``PLATFORM_ADMIN_APPS`` cuando el módulo ya exista. Los módulos de consulta
(``search``) y el asistente (``assistant``) no forman parte de la gestión
administrativa y quedan fuera de la lista.

Excepción de inventario
-----------------------
Las existencias solo se modifican mediante ``apps.inventory.services``, que
crea el movimiento correspondiente en la misma transacción. Por ello el rol
``admin`` recibe únicamente permisos de consulta (``view_``) sobre
``inventario.Inventario`` e ``inventario.MovimientoInventario``; los permisos
de alta, cambio y borrado se deniegan incluso si estuvieran asignados por
grupos o individualmente. El resto de aplicaciones conserva su comportamiento.
"""

from django.contrib.auth.backends import ModelBackend

# Aplicaciones cuyas funciones administrativas gestiona el rol ``admin``.
# Las etiquetas deben coincidir con el ``label`` de cada AppConfig.
PLATFORM_ADMIN_APPS = frozenset(
    {
        "accounts",
        "pharmacies",
        "medicines",
        "inventory",
    }
)

# Modelos de inventory cuyo historial solo puede consultarse desde el panel.
INVENTARIO_SOLO_LECTURA = frozenset({"inventario", "movimientoinventario"})
# Prefijos de los permisos que implican escritura sobre esos modelos.
PERMISOS_DE_ESCRITURA = ("add_", "change_", "delete_")


def _permiso_escritura_inventario(perm: str) -> bool:
    """Indica si ``perm`` concede escritura sobre un modelo de inventory."""

    app_label, _, codename = perm.partition(".")
    if app_label != "inventory":
        return False
    if not codename.startswith(PERMISOS_DE_ESCRITURA):
        return False
    _, _, modelo = codename.partition("_")
    return modelo in INVENTARIO_SOLO_LECTURA


class PlatformAdminBackend(ModelBackend):
    """Concede permisos de gestión a las cuentas con rol ``admin``.

    Requisitos para recibir los permisos:

    - ``is_active=True``: una cuenta suspendida pierde el acceso.
    - ``is_staff=True``: requisito de Django para el panel de administración.
    - ``role="admin"``: rol organizativo de administrador de la plataforma.

    ``is_superuser`` no interviene: un administrador de plataforma no necesita
    ser superusuario y su acceso continúa funcionando si el superusuario técnico
    se elimina.
    """

    @staticmethod
    def _is_platform_admin(user_obj) -> bool:
        """Comprueba los requisitos de una cuenta administradora."""
        return bool(
            getattr(user_obj, "is_active", False)
            and getattr(user_obj, "is_staff", False)
            and getattr(user_obj, "is_platform_admin", False)
        )

    @staticmethod
    def _app_label(perm: str) -> str:
        """Extrae la etiqueta de aplicación de un permiso ``app.codename``."""
        return perm.partition(".")[0]

    def has_perm(self, user_obj, perm, obj=None) -> bool:
        """Autoriza permisos de los módulos gestionados al administrador."""
        if not getattr(user_obj, "is_active", False):
            return False

        if getattr(user_obj, "is_superuser", False):
            return True

        if (
            self._is_platform_admin(user_obj)
            and self._app_label(perm) in PLATFORM_ADMIN_APPS
        ):
            # inventory es de solo lectura para el administrador: las
            # existencias se modifican únicamente desde el servicio.
            if _permiso_escritura_inventario(perm):
                return False
            return True

        # Una cuenta sin guardar no tiene permisos almacenados y sus relaciones
        # M2M no se pueden consultar; se deniega sin tocar la base de datos.
        if getattr(user_obj, "pk", None) is None:
            return False

        # Permisos asignados por grupos o individualmente a otras cuentas.
        return super().has_perm(user_obj, perm, obj)

    def has_module_perms(self, user_obj, app_label) -> bool:
        """Muestra en el panel las aplicaciones que administra el rol ``admin``."""
        if not getattr(user_obj, "is_active", False):
            return False

        if getattr(user_obj, "is_superuser", False):
            return True

        if self._is_platform_admin(user_obj) and app_label in PLATFORM_ADMIN_APPS:
            return True

        # Igual que en has_perm(): sin pk no hay permisos almacenados.
        if getattr(user_obj, "pk", None) is None:
            return False

        return super().has_module_perms(user_obj, app_label)
