"""Registro de inventarios y movimientos en el panel de administración.

El administrador de plataforma supervisa las existencias y el historial, pero no
las modifica desde el panel: la cantidad solo cambia mediante el servicio de
inventario, que crea el movimiento correspondiente. Los movimientos históricos
son de solo lectura y no pueden eliminarse.

``PlatformAdminBackend`` concede al rol ``admin`` los permisos de la aplicación
``inventory``. Trabajadores y ciudadanos no son ``is_staff`` y no pueden entrar
al panel.
"""

from django.contrib import admin

from .models import Inventario, MovimientoInventario


class SoloLecturaInventarioAdmin(admin.ModelAdmin):
    """Base para consultar sin abrir vías de modificación directa."""

    def get_readonly_fields(self, request, obj=None):
        """Devuelve todos los campos como solo lectura."""

        return tuple(
            campo.name
            for campo in self.model._meta.fields
            if campo.name != "id"
        )

    def has_add_permission(self, request):
        """Los registros se crean con el servicio de inventario."""

        return False

    def has_change_permission(self, request, obj=None):
        """La cantidad solo se modifica con el servicio de inventario."""

        return False

    def has_delete_permission(self, request, obj=None):
        """El historial no se elimina desde el panel."""

        return False


@admin.register(Inventario)
class InventarioAdmin(SoloLecturaInventarioAdmin):
    """Consulta de existencias por farmacia y medicamento."""

    list_display = (
        "farmacia",
        "medicamento",
        "cantidad",
        "fecha_actualizacion",
    )
    list_filter = ("farmacia", "medicamento__activo")
    search_fields = (
        "farmacia__nombre",
        "farmacia__codigo",
        "medicamento__nombre",
        "medicamento__principio_activo",
    )
    list_select_related = ("farmacia", "medicamento")
    ordering = (
        "farmacia__nombre",
        "medicamento__nombre",
        "medicamento__concentracion",
    )


@admin.register(MovimientoInventario)
class MovimientoInventarioAdmin(SoloLecturaInventarioAdmin):
    """Consulta del historial de cambios de existencias."""

    list_display = (
        "fecha",
        "inventario",
        "tipo",
        "cantidad_anterior",
        "cantidad_nueva",
        "trabajador",
        "asignacion",
    )
    list_filter = ("tipo", "fecha", "inventario__farmacia")
    search_fields = (
        "inventario__farmacia__nombre",
        "inventario__medicamento__nombre",
        "trabajador__username",
        "observacion",
    )
    list_select_related = (
        "inventario",
        "inventario__farmacia",
        "inventario__medicamento",
        "trabajador",
        "asignacion",
    )
    date_hierarchy = "fecha"
    ordering = ("-fecha", "-pk")
