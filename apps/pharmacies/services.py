"""Servicios de asignación de trabajadores a farmacias.

Las operaciones se ejecutan en transacciones y respetan las validaciones del
modelo ``AsignacionFarmacia``: rol y actividad del trabajador, farmacia activa,
una sola asignación vigente y conservación del historial cerrado.
"""

import logging
from dataclasses import dataclass
from enum import Enum

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.audit.models import RegistroAuditoria
from apps.audit.services import registrar_auditoria

from .models import AsignacionFarmacia, Farmacia, Municipio, Provincia

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Resolución de la asignación vigente de un trabajador
# ---------------------------------------------------------------------------


class EstadoAsignacion(str, Enum):
    """Resultado posible al resolver la asignación operativa de un trabajador."""

    VIGENTE = "vigente"
    SIN_ASIGNACION = "sin_asignacion"
    FUTURA = "futura"
    CERRADA = "cerrada"
    FARMACIA_SUSPENDIDA = "farmacia_suspendida"
    INCONSISTENTE = "inconsistente"
    NO_AUTORIZADO = "no_autorizado"


@dataclass(frozen=True)
class ResultadoAsignacion:
    """Estado de la asignación y, si existe, la asignación detectada.

    ``asignacion`` puede estar presente en estados no operativos (por ejemplo,
    una asignación futura o de una farmacia suspendida) para que la interfaz
    pueda explicar la situación. Solo ``VIGENTE`` concede acceso operativo.
    """

    estado: EstadoAsignacion
    asignacion: AsignacionFarmacia | None = None

    @property
    def vigente(self) -> bool:
        """Indica si el trabajador puede operar sobre la farmacia asignada."""
        return self.estado is EstadoAsignacion.VIGENTE


def _asignaciones_abiertas(trabajador):
    """Asignaciones con ``fecha_fin`` nula del trabajador, con su farmacia."""
    return list(
        AsignacionFarmacia.objects.filter(
            trabajador=trabajador,
            fecha_fin__isnull=True,
        )
        .select_related("farmacia__municipio__provincia")
        .order_by("pk")
    )


def _tiene_asignaciones_cerradas(trabajador):
    """Indica si el trabajador conserva historial de asignaciones cerradas."""
    return AsignacionFarmacia.objects.filter(
        trabajador=trabajador,
        fecha_fin__isnull=False,
    ).exists()


def resolver_asignacion_vigente(trabajador, *, hoy=None) -> ResultadoAsignacion:
    """Determina si un trabajador puede operar y en qué farmacia.

    Es la única fuente de verdad para el acceso operativo del trabajador de
    farmacia. Comprueba la cuenta, el rol, la existencia de una asignación
    abierta, la fecha de inicio, la fecha de fin y el estado de la farmacia.
    No basta con ``activas()`` o ``activa_de()``: esos métodos solo miran
    ``fecha_fin``.

    Si hay más de una asignación abierta (dato inconsistente que la restricción
    de base de datos debería impedir), se deniega el acceso en lugar de elegir
    una farmacia arbitrariamente y se deja constancia en el registro.
    """
    if not (
        trabajador is not None
        and getattr(trabajador, "pk", None) is not None
        and getattr(trabajador, "is_authenticated", False)
        and getattr(trabajador, "is_active", False)
        and getattr(trabajador, "is_pharmacy_worker", False)
    ):
        return ResultadoAsignacion(EstadoAsignacion.NO_AUTORIZADO)

    fecha = hoy or timezone.localdate()
    abiertas = _asignaciones_abiertas(trabajador)

    if len(abiertas) > 1:
        logger.warning(
            "El trabajador %s tiene %s asignaciones abiertas (%s). "
            "Se deniega el acceso hasta revisión administrativa.",
            trabajador.pk,
            len(abiertas),
            ", ".join(str(asignacion.pk) for asignacion in abiertas),
        )
        return ResultadoAsignacion(EstadoAsignacion.INCONSISTENTE)

    if abiertas:
        asignacion = abiertas[0]
        if asignacion.fecha_inicio > fecha:
            return ResultadoAsignacion(EstadoAsignacion.FUTURA, asignacion)
        if not asignacion.farmacia.activa:
            return ResultadoAsignacion(
                EstadoAsignacion.FARMACIA_SUSPENDIDA, asignacion
            )
        return ResultadoAsignacion(EstadoAsignacion.VIGENTE, asignacion)

    if _tiene_asignaciones_cerradas(trabajador):
        return ResultadoAsignacion(EstadoAsignacion.CERRADA)
    return ResultadoAsignacion(EstadoAsignacion.SIN_ASIGNACION)


def _validar_ejecutor(ejecutor):
    """Comprueba que quien opera es un administrador de plataforma activo."""
    if not (
        ejecutor is not None
        and getattr(ejecutor, "is_authenticated", False)
        and getattr(ejecutor, "is_active", False)
        and getattr(ejecutor, "is_staff", False)
        and getattr(ejecutor, "is_platform_admin", False)
    ):
        raise PermissionDenied(
            _("Solo un administrador de plataforma puede gestionar asignaciones.")
        )


def _validar_trabajador(trabajador):
    """Comprueba que la cuenta puede recibir una asignación."""
    if trabajador is None or getattr(trabajador, "pk", None) is None:
        raise ValidationError(
            {"trabajador": _("Debe indicar un trabajador guardado.")}
        )
    if not trabajador.is_pharmacy_worker:
        raise ValidationError(
            {
                "trabajador": _(
                    "Solo las cuentas con rol de trabajador de farmacia pueden "
                    "tener asignaciones."
                )
            }
        )
    if not trabajador.is_active:
        raise ValidationError(
            {
                "trabajador": _(
                    "Un trabajador inactivo no puede recibir una asignación. "
                    "Activa la cuenta primero."
                )
            }
        )


def _validar_farmacia(farmacia):
    """Comprueba que la farmacia existe y está activa."""
    if farmacia is None or getattr(farmacia, "pk", None) is None:
        raise ValidationError(
            {"farmacia": _("Debe indicar una farmacia guardada.")}
        )
    if not farmacia.activa:
        raise ValidationError(
            {"farmacia": _("La farmacia seleccionada no está activa.")}
        )


def _bloquear_farmacia(farmacia):
    """Recarga y bloquea la farmacia antes de comprobar que está activa.

    Los servicios reciben instancias que pueden ser obsoletas (por ejemplo,
    suspendidas mediante ``cambiar_estado_farmacia()`` después de que la vista
    cargara el objeto). Confiar en esa copia permitiría asignar trabajadores a
    una farmacia suspendida.
    """
    if farmacia is None or getattr(farmacia, "pk", None) is None:
        raise ValidationError(
            {"farmacia": _("Debe indicar una farmacia guardada.")}
        )
    actual = (
        Farmacia._default_manager.select_for_update()
        .filter(pk=farmacia.pk)
        .first()
    )
    if actual is None:
        raise ValidationError({"farmacia": _("La farmacia no existe.")})
    _validar_farmacia(actual)
    return actual


def _bloquear_trabajador(trabajador):
    """Recarga y bloquea la cuenta para serializar cambios de asignación."""
    actual = (
        type(trabajador)
        ._default_manager.select_for_update()
        .filter(pk=trabajador.pk)
        .first()
    )
    if actual is None:
        raise ValidationError({"trabajador": _("El trabajador no existe.")})
    _validar_trabajador(actual)
    return actual


@transaction.atomic
def asignar_trabajador(trabajador, farmacia, ejecutor, fecha_inicio=None):
    """Asigna un trabajador a una farmacia si no tiene otra asignación activa."""
    _validar_ejecutor(ejecutor)
    farmacia_actual = _bloquear_farmacia(farmacia)
    actual = _bloquear_trabajador(trabajador)

    if (
        AsignacionFarmacia.objects.select_for_update()
        .activas()
        .filter(trabajador=actual)
        .exists()
    ):
        raise ValidationError(
            {
                "trabajador": _(
                    "El trabajador ya tiene una asignación activa. Usa la "
                    "transferencia para cambiarlo de farmacia."
                )
            }
        )

    asignacion = AsignacionFarmacia.objects.create(
        trabajador=actual,
        farmacia=farmacia_actual,
        fecha_inicio=fecha_inicio or timezone.localdate(),
    )
    registrar_auditoria(
        actor=ejecutor,
        operacion=RegistroAuditoria.Operacion.ASIGNAR_TRABAJADOR,
        objeto_tipo="pharmacies.AsignacionFarmacia",
        objeto_id=asignacion.pk,
        descripcion=(
            f"Se asignó al trabajador «{actual.username}» a la farmacia "
            f"«{farmacia_actual.nombre}»."
        ),
    )
    return asignacion


@transaction.atomic
def transferir_trabajador(trabajador, nueva_farmacia, ejecutor, fecha=None):
    """Traslada a un trabajador cerrando la asignación vigente.

    Si no existe una asignación activa, crea la primera. El cierre y la nueva
    asignación se confirman o revierten juntos.
    """
    _validar_ejecutor(ejecutor)
    nueva_actual = _bloquear_farmacia(nueva_farmacia)
    actual = _bloquear_trabajador(trabajador)
    fecha_operacion = fecha or timezone.localdate()

    activa = (
        AsignacionFarmacia.objects.select_for_update()
        .activas()
        .filter(trabajador=actual)
        .first()
    )
    if activa is None:
        asignacion = AsignacionFarmacia.objects.create(
            trabajador=actual,
            farmacia=nueva_actual,
            fecha_inicio=fecha_operacion,
        )
        registrar_auditoria(
            actor=ejecutor,
            operacion=RegistroAuditoria.Operacion.ASIGNAR_TRABAJADOR,
            objeto_tipo="pharmacies.AsignacionFarmacia",
            objeto_id=asignacion.pk,
            descripcion=(
                f"Se asignó al trabajador «{actual.username}» a la farmacia "
                f"«{nueva_actual.nombre}»."
            ),
        )
        return asignacion

    if activa.farmacia_id == nueva_actual.pk:
        raise ValidationError(
            {
                "farmacia": _(
                    "El trabajador ya está asignado a esa farmacia."
                )
            }
        )

    # Si la asignación vigente empieza en el futuro, la transferencia se
    # efectúa en esa misma fecha para no dejar intervalos incoherentes.
    fecha_efectiva = max(fecha_operacion, activa.fecha_inicio)
    activa.cerrar(fecha_efectiva)

    asignacion = AsignacionFarmacia.objects.create(
        trabajador=actual,
        farmacia=nueva_actual,
        fecha_inicio=fecha_efectiva,
    )
    registrar_auditoria(
        actor=ejecutor,
        operacion=RegistroAuditoria.Operacion.TRANSFERIR_TRABAJADOR,
        objeto_tipo="pharmacies.AsignacionFarmacia",
        objeto_id=asignacion.pk,
        descripcion=(
            f"Se trasladó al trabajador «{actual.username}» desde la farmacia "
            f"«{activa.farmacia.nombre}» a «{nueva_actual.nombre}»."
        ),
    )
    return asignacion


@transaction.atomic
def cerrar_asignacion(asignacion, ejecutor, fecha=None):
    """Cierra una asignación activa sin eliminar el registro histórico."""
    _validar_ejecutor(ejecutor)
    if asignacion is None or getattr(asignacion, "pk", None) is None:
        raise ValidationError(
            {"asignacion": _("Debe indicar una asignación guardada.")}
        )

    actual = (
        AsignacionFarmacia.objects.select_for_update()
        .filter(pk=asignacion.pk)
        .first()
    )
    if actual is None:
        raise ValidationError({"asignacion": _("La asignación no existe.")})
    if not actual.activa:
        raise ValidationError(
            {"asignacion": _("La asignación ya está cerrada.")}
        )

    fecha_operacion = fecha or timezone.localdate()
    actual.cerrar(max(fecha_operacion, actual.fecha_inicio))
    # Mantener sincronizada la instancia recibida: ``actual`` es una copia
    # recargada y bloqueada, no necesariamente el mismo objeto.
    asignacion.fecha_fin = actual.fecha_fin
    registrar_auditoria(
        actor=ejecutor,
        operacion=RegistroAuditoria.Operacion.CERRAR_ASIGNACION,
        objeto_tipo="pharmacies.AsignacionFarmacia",
        objeto_id=actual.pk,
        descripcion=(
            f"Se cerró la asignación del trabajador «{actual.trabajador.username}» "
            f"a la farmacia «{actual.farmacia.nombre}»."
        ),
    )
    return actual


# ---------------------------------------------------------------------------
# Catálogo territorial y de farmacias
# ---------------------------------------------------------------------------


def _validar_administrador_catalogo(ejecutor):
    """Comprueba que quien administra el catálogo es un administrador activo."""
    if not (
        ejecutor is not None
        and getattr(ejecutor, "is_authenticated", False)
        and getattr(ejecutor, "is_active", False)
        and getattr(ejecutor, "is_staff", False)
        and getattr(ejecutor, "is_platform_admin", False)
    ):
        raise PermissionDenied(
            _("Solo un administrador de plataforma puede administrar el catálogo.")
        )


def _recargar_bloqueado(modelo, objeto):
    """Recarga y bloquea una instancia guardada dentro de la transacción."""
    if objeto is None or getattr(objeto, "pk", None) is None:
        raise ValidationError(
            {"objeto": _("Debe indicar un registro guardado.")}
        )
    actual = (
        modelo._default_manager.select_for_update().filter(pk=objeto.pk).first()
    )
    if actual is None:
        raise ValidationError({"objeto": _("El registro no existe.")})
    return actual


@transaction.atomic
def crear_provincia(*, codigo, nombre, ejecutor, habilitado=True):
    """Crea una provincia y registra la operación."""
    _validar_administrador_catalogo(ejecutor)
    provincia = Provincia.objects.create(
        codigo=codigo, nombre=nombre, habilitado=habilitado
    )
    registrar_auditoria(
        actor=ejecutor,
        operacion=RegistroAuditoria.Operacion.CREAR_PROVINCIA,
        objeto_tipo="pharmacies.Provincia",
        objeto_id=provincia.pk,
        descripcion=(
            f"Se creó la provincia «{provincia.nombre}» "
            f"({provincia.codigo})."
        ),
    )
    return provincia


@transaction.atomic
def actualizar_provincia(
    provincia, *, codigo, nombre, ejecutor, habilitado=None
):
    """Modifica una provincia y registra el cambio.

    El código no puede cambiarse mientras la provincia tenga municipios: los
    códigos de sus municipios dejarían de ser coherentes con el prefijo.
    """
    _validar_administrador_catalogo(ejecutor)
    actual = _recargar_bloqueado(Provincia, provincia)
    if codigo != actual.codigo and actual.municipios.exists():
        raise ValidationError(
            {
                "codigo": _(
                    "No se puede cambiar el código de una provincia que tiene "
                    "municipios. Corrija primero los municipios."
                )
            }
        )
    actual.codigo = codigo
    actual.nombre = nombre
    if habilitado is not None:
        actual.habilitado = habilitado
    actual.save()
    registrar_auditoria(
        actor=ejecutor,
        operacion=RegistroAuditoria.Operacion.MODIFICAR_PROVINCIA,
        objeto_tipo="pharmacies.Provincia",
        objeto_id=actual.pk,
        descripcion=(
            f"Se modificó la provincia «{actual.nombre}» "
            f"({actual.codigo})."
        ),
    )
    return actual


@transaction.atomic
def crear_municipio(*, codigo, nombre, provincia, ejecutor):
    """Crea un municipio asociado a una provincia existente."""
    _validar_administrador_catalogo(ejecutor)
    municipio = Municipio.objects.create(
        codigo=codigo, nombre=nombre, provincia=provincia
    )
    registrar_auditoria(
        actor=ejecutor,
        operacion=RegistroAuditoria.Operacion.CREAR_MUNICIPIO,
        objeto_tipo="pharmacies.Municipio",
        objeto_id=municipio.pk,
        descripcion=(
            f"Se creó el municipio «{municipio.nombre}» "
            f"({municipio.codigo}) en la provincia "
            f"«{municipio.provincia.nombre}»."
        ),
    )
    return municipio


@transaction.atomic
def actualizar_municipio(
    municipio, *, codigo, nombre, provincia, ejecutor
):
    """Modifica un municipio conservando la coherencia territorial.

    El código y la provincia no pueden cambiarse si el municipio ya tiene
    farmacias: la reubicación de una farmacia se hace cambiando su municipio,
    no el territorio del municipio.
    """
    _validar_administrador_catalogo(ejecutor)
    actual = _recargar_bloqueado(Municipio, municipio)
    cambia_territorio = codigo != actual.codigo or (
        provincia is not None and provincia.pk != actual.provincia_id
    )
    if cambia_territorio and actual.farmacias.exists():
        raise ValidationError(
            {
                "codigo": _(
                    "No se puede cambiar el código o la provincia de un "
                    "municipio que tiene farmacias."
                )
            }
        )
    actual.codigo = codigo
    actual.nombre = nombre
    if provincia is not None and getattr(provincia, "pk", None) is not None:
        actual.provincia = provincia
    actual.save()
    registrar_auditoria(
        actor=ejecutor,
        operacion=RegistroAuditoria.Operacion.MODIFICAR_MUNICIPIO,
        objeto_tipo="pharmacies.Municipio",
        objeto_id=actual.pk,
        descripcion=(
            f"Se modificó el municipio «{actual.nombre}» "
            f"({actual.codigo}) de la provincia "
            f"«{actual.provincia.nombre}»."
        ),
    )
    return actual


@transaction.atomic
def crear_farmacia(*, ejecutor, **datos):
    """Crea una farmacia con la coherencia territorial del modelo."""
    _validar_administrador_catalogo(ejecutor)
    farmacia = Farmacia.objects.create(**datos)
    registrar_auditoria(
        actor=ejecutor,
        operacion=RegistroAuditoria.Operacion.CREAR_FARMACIA,
        objeto_tipo="pharmacies.Farmacia",
        objeto_id=farmacia.pk,
        descripcion=(
            f"Se creó la farmacia «{farmacia.nombre}» ({farmacia.codigo}) "
            f"en «{farmacia.municipio.nombre}»."
        ),
    )
    return farmacia


@transaction.atomic
def actualizar_farmacia(farmacia, *, datos, ejecutor):
    """Modifica los datos de una farmacia y registra el cambio.

    El estado no se modifica aquí: se cambia exclusivamente con
    ``cambiar_estado_farmacia()``. Si se intenta incluir ``estado``, se rechaza
    para no perder la trazabilidad específica del cambio de estado.
    """
    _validar_administrador_catalogo(ejecutor)
    if "estado" in datos:
        raise ValidationError(
            {
                "estado": _(
                    "El estado de la farmacia solo se cambia con la acción "
                    "«Cambiar estado»."
                )
            }
        )
    actual = _recargar_bloqueado(Farmacia, farmacia)
    municipio_anterior = actual.municipio
    campos = (
        "codigo",
        "nombre",
        "municipio",
        "direccion",
        "punto_referencia",
        "latitud",
        "longitud",
        "telefono",
    )
    for campo in campos:
        if campo in datos:
            setattr(actual, campo, datos[campo])
    actual.save()

    descripcion = (
        f"Se modificaron los datos de la farmacia «{actual.nombre}» "
        f"({actual.codigo})."
    )
    if actual.municipio_id != municipio_anterior.pk:
        descripcion += (
            f" Se trasladó del municipio «{municipio_anterior.nombre}» "
            f"a «{actual.municipio.nombre}»."
        )

    registrar_auditoria(
        actor=ejecutor,
        operacion=RegistroAuditoria.Operacion.MODIFICAR_FARMACIA,
        objeto_tipo="pharmacies.Farmacia",
        objeto_id=actual.pk,
        descripcion=descripcion,
    )
    return actual


@transaction.atomic
def cambiar_estado_farmacia(farmacia, *, activa, ejecutor):
    """Activa o suspende una farmacia sin borrar sus registros históricos."""
    _validar_administrador_catalogo(ejecutor)
    actual = _recargar_bloqueado(Farmacia, farmacia)
    nuevo_estado = (
        Farmacia.Estado.ACTIVA if activa else Farmacia.Estado.SUSPENDIDA
    )
    if actual.estado == nuevo_estado:
        raise ValidationError(
            {
                "estado": (
                    _("La farmacia ya está activa.")
                    if activa
                    else _("La farmacia ya está suspendida.")
                )
            }
        )
    actual.estado = nuevo_estado
    actual.save(update_fields=["estado"])

    estado = "activa" if activa else "suspendida"
    registrar_auditoria(
        actor=ejecutor,
        operacion=RegistroAuditoria.Operacion.CAMBIAR_ESTADO_FARMACIA,
        objeto_tipo="pharmacies.Farmacia",
        objeto_id=actual.pk,
        descripcion=(
            f"Se marcó como {estado} la farmacia «{actual.nombre}» "
            f"({actual.codigo})."
        ),
    )
    return actual
