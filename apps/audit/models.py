"""Modelo de registros de auditoría de MedicamentosCuba.

Los registros se crean desde los servicios de la aplicación, nunca desde una
interfaz editable. Se conservan aunque el usuario responsable se desactive o
se elimine: la relación usa ``SET_NULL`` y se guarda también el nombre de
usuario como texto. No se almacenan contraseñas, hashes ni secretos.
"""

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from .permissions import escritura_autorizada


class RegistroAuditoriaQuerySet(models.QuerySet):
    """Bloquea escrituras directas y modificaciones del historial."""

    def create(self, **kwargs):
        if not escritura_autorizada():
            raise ValidationError(
                "Los registros de auditoría solo se crean desde "
                "registrar_auditoria()."
            )
        return super().create(**kwargs)

    def update(self, *args, **kwargs):
        raise ValidationError(
            "Los registros de auditoría no se pueden modificar."
        )

    def bulk_update(self, *args, **kwargs):
        raise ValidationError(
            "Los registros de auditoría no se pueden modificar."
        )

    def bulk_create(self, *args, **kwargs):
        raise ValidationError(
            "Los registros de auditoría solo se crean desde los servicios."
        )

    def delete(self):
        raise ValidationError(
            "Los registros de auditoría no se pueden eliminar."
        )


class RegistroAuditoria(models.Model):
    """Registro inmutable de una operación administrativa realizada."""

    class Operacion(models.TextChoices):
        """Operaciones auditadas por el sistema."""

        CREAR_TRABAJADOR = (
            "crear_trabajador",
            _("Creación de trabajador"),
        )
        CREAR_ADMINISTRADOR = (
            "crear_administrador",
            _("Creación de administrador"),
        )
        ACTIVAR_CUENTA = ("activar_cuenta", _("Activación de cuenta"))
        DESACTIVAR_CUENTA = (
            "desactivar_cuenta",
            _("Desactivación de cuenta"),
        )
        REGENERAR_CONTRASENA = (
            "regenerar_contrasena",
            _("Regeneración de contraseña temporal"),
        )
        CAMBIAR_CONTRASENA = (
            "cambiar_contrasena",
            _("Cambio obligatorio de contraseña"),
        )
        ASIGNAR_TRABAJADOR = (
            "asignar_trabajador",
            _("Asignación de trabajador"),
        )
        TRANSFERIR_TRABAJADOR = (
            "transferir_trabajador",
            _("Traslado de trabajador"),
        )
        CERRAR_ASIGNACION = (
            "cerrar_asignacion",
            _("Cierre de asignación"),
        )
        APROBAR_SOLICITUD = (
            "aprobar_solicitud",
            _("Aprobación de solicitud"),
        )
        RECHAZAR_SOLICITUD = (
            "rechazar_solicitud",
            _("Rechazo de solicitud"),
        )
        INVENTARIO_INICIAL = (
            "inventario_inicial",
            _("Registro inicial de existencias"),
        )
        ENTRADA_INVENTARIO = (
            "entrada_inventario",
            _("Entrada de medicamentos"),
        )
        SALIDA_INVENTARIO = (
            "salida_inventario",
            _("Salida de medicamentos"),
        )
        CORRECCION_INVENTARIO = (
            "correccion_inventario",
            _("Corrección de existencias"),
        )
        CREAR_MEDICAMENTO = (
            "crear_medicamento",
            _("Creación de medicamento"),
        )
        MODIFICAR_MEDICAMENTO = (
            "modificar_medicamento",
            _("Modificación de medicamento"),
        )
        CAMBIAR_ESTADO_MEDICAMENTO = (
            "cambiar_estado_medicamento",
            _("Cambio de estado de medicamento"),
        )
        CREAR_PROVINCIA = ("crear_provincia", _("Creación de provincia"))
        MODIFICAR_PROVINCIA = (
            "modificar_provincia",
            _("Modificación de provincia"),
        )
        CREAR_MUNICIPIO = ("crear_municipio", _("Creación de municipio"))
        MODIFICAR_MUNICIPIO = (
            "modificar_municipio",
            _("Modificación de municipio"),
        )
        CREAR_FARMACIA = ("crear_farmacia", _("Creación de farmacia"))
        MODIFICAR_FARMACIA = (
            "modificar_farmacia",
            _("Modificación de farmacia"),
        )
        CAMBIAR_ESTADO_FARMACIA = (
            "cambiar_estado_farmacia",
            _("Cambio de estado de farmacia"),
        )
        CREAR_PRINCIPIO_ACTIVO = (
            "crear_principio_activo",
            _("Creación de principio activo"),
        )
        MODIFICAR_PRINCIPIO_ACTIVO = (
            "modificar_principio_activo",
            _("Modificación de principio activo"),
        )
        HABILITAR_PRINCIPIO_ACTIVO = (
            "habilitar_principio_activo",
            _("Habilitación de principio activo"),
        )
        DESHABILITAR_PRINCIPIO_ACTIVO = (
            "deshabilitar_principio_activo",
            _("Deshabilitación de principio activo"),
        )

    class Resultado(models.TextChoices):
        """Resultado de la operación registrada."""

        EXITOSA = ("exitosa", _("Exitosa"))
        FALLIDA = ("fallida", _("Fallida"))

    TIPOS_OBJETO = {
        "accounts.User": _("Cuentas"),
        "pharmacies.AsignacionFarmacia": _("Asignaciones"),
        "pharmacies.Provincia": _("Provincias"),
        "pharmacies.Municipio": _("Municipios"),
        "pharmacies.Farmacia": _("Farmacias"),
        "medicines.SolicitudMedicamento": _("Solicitudes"),
        "medicines.Medicamento": _("Medicamentos"),
        "medicines.PrincipioActivo": _("Principios activos"),
        "inventory.Inventario": _("Existencias"),
        "inventory.MovimientoInventario": _("Movimientos"),
    }

    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="registros_auditoria",
        verbose_name=_("usuario responsable"),
    )
    actor_username = models.CharField(
        _("nombre de usuario del responsable"),
        max_length=150,
        blank=True,
    )
    operacion = models.CharField(
        _("operación"),
        max_length=40,
        choices=Operacion.choices,
    )
    objeto_tipo = models.CharField(
        _("tipo de objeto afectado"),
        max_length=64,
    )
    objeto_id = models.BigIntegerField(
        _("identificador del objeto afectado"),
        null=True,
        blank=True,
    )
    descripcion = models.TextField(_("descripción"))
    resultado = models.CharField(
        _("resultado"),
        max_length=10,
        choices=Resultado.choices,
        default=Resultado.EXITOSA,
    )
    fecha = models.DateTimeField(
        _("fecha y hora"),
        default=timezone.now,
    )

    objects = RegistroAuditoriaQuerySet.as_manager()

    class Meta:
        verbose_name = _("registro de auditoría")
        verbose_name_plural = _("registros de auditoría")
        ordering = ("-fecha", "-pk")
        indexes = [
            models.Index(fields=["fecha"], name="audit_fecha_idx"),
            models.Index(fields=["actor"], name="audit_actor_idx"),
            models.Index(fields=["operacion"], name="audit_operacion_idx"),
            models.Index(
                fields=["objeto_tipo", "objeto_id"], name="audit_objeto_idx"
            ),
            models.Index(
                fields=["fecha", "operacion"], name="audit_fecha_operacion_idx"
            ),
        ]

    @property
    def objeto_afectado(self):
        """Descripción legible del objeto afectado y su identificador."""
        tipo = str(self.TIPOS_OBJETO.get(self.objeto_tipo, self.objeto_tipo))
        if self.objeto_id is None:
            return tipo
        return f"{tipo} #{self.objeto_id}"

    def save(self, *args, **kwargs):
        """Solo permite crear desde el servicio; prohíbe modificar registros."""
        if self.pk is not None:
            raise ValidationError(
                "Los registros de auditoría no se pueden modificar."
            )
        if not escritura_autorizada():
            raise ValidationError(
                "Los registros de auditoría solo se crean desde "
                "registrar_auditoria()."
            )
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        """Impide eliminar registros de auditoría."""
        raise ValidationError(
            "Los registros de auditoría no se pueden eliminar."
        )

    def __str__(self):
        return (
            f"{self.fecha:%d/%m/%Y %H:%M} · "
            f"{self.get_operacion_display()} · "
            f"{self.actor_username or '-'}"
        )
