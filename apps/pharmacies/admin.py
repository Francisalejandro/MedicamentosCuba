"""Registro de los modelos territoriales y de farmacia en el panel de administración.

Solo se registran ``Provincia``, ``Municipio`` y ``Farmacia``. El estado de una
farmacia no se edita en el formulario del admin: se cambia con las acciones
explícitas, que delegan en ``cambiar_estado_farmacia()`` para conservar la
auditoría y las reglas de negocio.

``AsignacionFarmacia`` no se registra: el objetivo es no ampliar el alcance de
la tarea con la gestión de asignaciones desde el panel.
"""

from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied, ValidationError

from .models import Farmacia, Municipio, Provincia
from .services import cambiar_estado_farmacia


@admin.register(Provincia)
class ProvinciaAdmin(admin.ModelAdmin):
    """Administración de las provincias y divisiones especiales."""

    list_display = ("codigo", "nombre", "tipo", "habilitado")
    list_filter = ("tipo", "habilitado")
    search_fields = ("codigo", "nombre", "nombre_normalizado")
    readonly_fields = ("nombre_normalizado", "tipo")


@admin.register(Municipio)
class MunicipioAdmin(admin.ModelAdmin):
    """Administración de los municipios por provincia."""

    list_display = ("codigo", "nombre", "provincia")
    list_filter = ("provincia",)
    search_fields = (
        "codigo",
        "nombre",
        "nombre_normalizado",
        "provincia__nombre",
    )
    list_select_related = ("provincia",)
    readonly_fields = ("nombre_normalizado",)


@admin.register(Farmacia)
class FarmaciaAdmin(admin.ModelAdmin):
    """Administración de las farmacias.

    ``estado`` es de solo lectura. La activación y la suspensión se realizan
    con las acciones del panel, que llaman al servicio de dominio. Así el admin
    no puede eludir la auditoría ni las validaciones del cambio de estado.
    """

    list_display = ("codigo", "nombre", "municipio", "estado", "fecha_registro")
    list_filter = ("estado", "municipio__provincia", "municipio")
    search_fields = (
        "codigo",
        "nombre",
        "direccion",
        "municipio__nombre",
        "municipio__codigo",
        "municipio__provincia__nombre",
    )
    list_select_related = ("municipio", "municipio__provincia")
    readonly_fields = ("fecha_registro", "estado")
    actions = ("activar_farmacias", "suspender_farmacias")

    def save_model(self, request, obj, form, change):
        """Conserva el estado original si el admin intenta modificarlo.

        El campo es de solo lectura, pero esta comprobación actúa como red de
        seguridad ante una petición manipulada. El estado solo cambia con las
        acciones o con el servicio de dominio.
        """
        if change and obj.pk is not None:
            estado_original = (
                type(obj)
                .objects.filter(pk=obj.pk)
                .values_list("estado", flat=True)
                .first()
            )
            if estado_original is not None:
                obj.estado = estado_original
        super().save_model(request, obj, form, change)

    @admin.action(description="Activar farmacias seleccionadas")
    def activar_farmacias(self, request, queryset):
        self._cambiar_estado(request, queryset, activa=True)

    @admin.action(description="Suspender farmacias seleccionadas")
    def suspender_farmacias(self, request, queryset):
        self._cambiar_estado(request, queryset, activa=False)

    def _cambiar_estado(self, request, queryset, *, activa):
        cambiadas = 0
        for farmacia in queryset.select_related("municipio"):
            if farmacia.activa == activa:
                continue
            try:
                cambiar_estado_farmacia(
                    farmacia, activa=activa, ejecutor=request.user
                )
            except (PermissionDenied, ValidationError) as error:
                self.message_user(
                    request,
                    f"{farmacia}: {error}",
                    level=messages.ERROR,
                )
            else:
                cambiadas += 1
        if cambiadas:
            accion = "activada(s)" if activa else "suspendida(s)"
            self.message_user(
                request,
                f"Se ha(n) {accion} {cambiadas} farmacia(s).",
                level=messages.SUCCESS,
            )
