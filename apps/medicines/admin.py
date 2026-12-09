"""Registro de medicamentos y solicitudes en el panel de administración.

El catálogo y la revisión de solicitudes quedan en manos del administrador de
plataforma. ``PlatformAdminBackend`` concede al rol ``admin`` los permisos de la
aplicación ``medicines``; trabajadores y ciudadanos no son ``is_staff`` y no
pueden entrar al panel.

Las solicitudes no se crean desde el admin: las presenta un trabajador desde el
flujo de la aplicación. El admin solo las consulta y las revisa mediante
acciones. Las solicitudes revisadas son de solo lectura y no se pueden borrar.
"""

from django.contrib import admin, messages
from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _

from .forms import MedicamentoAdminForm
from .models import (
    AliasMedicamento,
    FuenteCatalogo,
    Medicamento,
    MedicamentoPrincipio,
    PrincipioActivo,
    RegistroProcedenciaMedicamento,
    SolicitudMedicamento,
)


@admin.register(PrincipioActivo)
class PrincipioActivoAdmin(admin.ModelAdmin):
    """Catálogo de principios activos."""

    list_display = ("nombre", "habilitado", "fecha_creacion")
    list_filter = ("habilitado",)
    search_fields = ("nombre",)
    readonly_fields = ("fecha_creacion", "fecha_actualizacion")

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(FuenteCatalogo)
class FuenteCatalogoAdmin(admin.ModelAdmin):
    """Documentos oficiales de procedencia del catálogo."""

    list_display = ("nombre_documento", "institucion", "anio")
    list_filter = ("institucion", "anio")
    search_fields = ("nombre_documento", "institucion", "sha256")


@admin.register(RegistroProcedenciaMedicamento)
class RegistroProcedenciaAdmin(admin.ModelAdmin):
    """Procedencia documental por medicamento y edición."""

    list_display = (
        "medicamento",
        "fuente",
        "estado_verificacion",
        "metodo_verificacion",
        "es_edicion_actual",
    )
    list_filter = ("estado_verificacion", "metodo_verificacion", "es_edicion_actual")
    search_fields = ("medicamento__nombre", "fuente__nombre_documento")
    readonly_fields = ("fecha_incorporacion",)


class MedicamentoPrincipioInline(admin.TabularInline):
    """Principios activos del medicamento, con orden opcional."""

    model = MedicamentoPrincipio
    extra = 1
    fields = ("principio_activo", "orden", "concentracion_componente")


class RegistroProcedenciaInline(admin.TabularInline):
    """Fuentes y verificación por edición documental."""

    model = RegistroProcedenciaMedicamento
    extra = 0
    fields = (
        "fuente",
        "codigo_cup_fuente",
        "pagina_fuente",
        "estado_verificacion",
        "metodo_verificacion",
        "es_edicion_actual",
    )


class AliasMedicamentoInline(admin.TabularInline):
    """Alias por los que también se puede encontrar el medicamento."""

    model = AliasMedicamento
    extra = 0
    fields = ("nombre", "tipo", "origen", "activo")


@admin.register(Medicamento)
class MedicamentoAdmin(admin.ModelAdmin):
    """Catálogo general de medicamentos."""

    list_display = (
        "codigo_cup",
        "nombre",
        "concentracion",
        "forma_farmaceutica",
        "presentacion_comercial",
        "activo",
        "fecha_registro",
    )
    list_filter = ("activo",)
    search_fields = (
        "codigo_cup",
        "nombre",
        "nombre_normalizado",
        "principio_activo",
        "concentracion",
        "presentacion",
    )
    readonly_fields = ("fecha_registro", "nombre_normalizado")
    inlines = (
        MedicamentoPrincipioInline,
        RegistroProcedenciaInline,
        AliasMedicamentoInline,
    )
    form = MedicamentoAdminForm
    ordering = ("nombre", "concentracion", "presentacion")


@admin.register(AliasMedicamento)
class AliasMedicamentoAdmin(admin.ModelAdmin):
    """Alias de medicamentos: nombre comercial y otras denominaciones."""

    list_display = (
        "nombre",
        "medicamento",
        "tipo",
        "origen",
        "activo",
        "fecha_creacion",
    )
    list_filter = ("tipo", "origen", "activo")
    search_fields = ("nombre", "nombre_normalizado", "medicamento__nombre")
    readonly_fields = (
        "nombre_normalizado",
        "fecha_creacion",
        "fecha_actualizacion",
    )
    list_select_related = ("medicamento",)
    ordering = ("nombre",)


@admin.register(SolicitudMedicamento)
class SolicitudMedicamentoAdmin(admin.ModelAdmin):
    """Consulta y revisión de las solicitudes presentadas por trabajadores."""

    list_display = (
        "nombre",
        "trabajador",
        "farmacia",
        "estado",
        "fecha_solicitud",
        "revisado_por",
    )
    list_filter = ("estado", "farmacia", "fecha_solicitud")
    search_fields = (
        "nombre",
        "principio_activo",
        "trabajador__username",
        "farmacia__nombre",
    )
    date_hierarchy = "fecha_solicitud"
    actions = ("aprobar_solicitudes", "rechazar_solicitudes")

    def get_queryset(self, request):
        return (
            super()
            .get_queryset(request)
            .select_related("trabajador", "farmacia", "revisado_por", "medicamento")
        )

    def get_readonly_fields(self, request, obj=None):
        """Hace la solicitud de solo lectura salvo la observación pendiente.

        Mientras está pendiente, el administrador puede escribir la
        observación en el formulario. Después usa las acciones de aprobación o
        rechazo. Una solicitud revisada queda completamente bloqueada.
        """
        campos = [
            campo.name
            for campo in self.model._meta.fields
            if campo.name != "id"
        ]
        if obj is not None and obj.pendiente:
            campos.remove("observacion_revision")
        return campos

    def has_add_permission(self, request):
        """Las solicitudes las presentan los trabajadores, no el admin."""
        return False

    def has_delete_permission(self, request, obj=None):
        """El historial de solicitudes no se elimina desde el admin."""
        return False

    def _informar(self, request, realizadas, errores, verbo):
        if realizadas:
            self.message_user(
                request,
                _("%(n)s solicitud(es) %(verbo)s.") % {
                    "n": realizadas,
                    "verbo": verbo,
                },
            )
        for error in errores:
            self.message_user(request, error, level=messages.ERROR)

    @admin.action(description="Aprobar solicitudes seleccionadas")
    def aprobar_solicitudes(self, request, queryset):
        """Aprueba las solicitudes pendientes y crea sus medicamentos."""
        aprobadas = 0
        errores = []
        for solicitud in queryset:
            try:
                solicitud.aprobar(request.user, solicitud.observacion_revision)
            except ValidationError as error:
                errores.append(f"{solicitud}: {'; '.join(error.messages)}")
            else:
                aprobadas += 1
        self._informar(request, aprobadas, errores, _("aprobada(s)"))

    @admin.action(
        description="Rechazar solicitudes seleccionadas (requiere observación)"
    )
    def rechazar_solicitudes(self, request, queryset):
        """Rechaza solicitudes pendientes usando su observación guardada."""
        rechazadas = 0
        errores = []
        for solicitud in queryset:
            try:
                solicitud.rechazar(request.user, solicitud.observacion_revision)
            except ValidationError as error:
                errores.append(f"{solicitud}: {'; '.join(error.messages)}")
            else:
                rechazadas += 1
        self._informar(request, rechazadas, errores, _("rechazada(s)"))
