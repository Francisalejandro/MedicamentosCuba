"""Operaciones centralizadas sobre cuentas de usuario.

La baja de un trabajador debe conservar su historial laboral: las asignaciones
activas se cierran, nunca se eliminan, y el usuario se desactiva en la misma
transacción. Usar ``desactivar_trabajador()`` evita depender de
``QuerySet.update(is_active=False)``, que no dispara señales ni validaciones.

La creación de cuentas desde la administración también vive aquí: el rol y los
indicadores administrativos se fijan en el servidor, nunca a partir de campos
manipulables del formulario. Las contraseñas temporales se generan con
``secrets`` y se devuelven una sola vez al llamador; solo se persiste su hash.
"""

import secrets
import string

from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.audit.models import RegistroAuditoria
from apps.audit.services import registrar_auditoria
from apps.pharmacies.models import AsignacionFarmacia

from .models import User

_ALFABETO_CONTRASENA = (
    string.ascii_letters + string.digits + "!@#$%&*+-_"
)
_CARACTERES_OBLIGATORIOS = (
    string.ascii_uppercase,
    string.ascii_lowercase,
    string.digits,
    "!@#$%&*+-_",
)


def generar_contrasena_temporal(longitud=16):
    """Genera una contraseña aleatoria que cumple los validadores del proyecto.

    Se usan ``secrets`` y un alfabeto con mayúsculas, minúsculas, dígitos y
    símbolos. La contraseña se valida con ``AUTH_PASSWORD_VALIDATORS`` antes de
    devolverla. No se registra ni se almacena en texto plano: quien la recibe
    debe entregarla al usuario y el sistema solo conserva su hash.
    """
    if longitud < 12:
        raise ValueError("La contraseña temporal debe tener al menos 12 caracteres.")

    generador = secrets.SystemRandom()
    while True:
        caracteres = [
            generador.choice(conjunto) for conjunto in _CARACTERES_OBLIGATORIOS
        ]
        caracteres.extend(
            generador.choice(_ALFABETO_CONTRASENA)
            for _ in range(longitud - len(caracteres))
        )
        generador.shuffle(caracteres)
        candidata = "".join(caracteres)
        try:
            validate_password(candidata)
        except ValidationError:
            continue
        return candidata


def _validar_ejecutor(ejecutor):
    """Comprueba que quien crea o modifica cuentas es un administrador activo."""
    if not (
        ejecutor is not None
        and getattr(ejecutor, "is_authenticated", False)
        and getattr(ejecutor, "is_active", False)
        and getattr(ejecutor, "is_staff", False)
        and getattr(ejecutor, "is_platform_admin", False)
    ):
        raise PermissionDenied(
            _("Solo un administrador de plataforma puede gestionar cuentas.")
        )


def _limpiar_nombres(first_name, last_name):
    """Normaliza los nombres que se guardan en la cuenta."""
    return (first_name or "").strip(), (last_name or "").strip()


@transaction.atomic
def crear_trabajador(
    *,
    username,
    email,
    first_name,
    last_name,
    farmacia,
    ejecutor,
):
    """Crea un trabajador y su asignación inicial de forma atómica.

    El rol se fija como ``pharmacy_worker`` y los indicadores administrativos
    quedan desactivados. La cuenta y la asignación se confirman o se revierten
    juntas: si la farmacia no admite la asignación, no queda una cuenta suelta.

    Devuelve ``(usuario, contrasena_temporal)``. La contraseña solo se devuelve
    en memoria para mostrarla una vez; la base de datos guarda su hash. La
    cuenta queda marcada con ``must_change_password=True`` para que el usuario
    establezca una contraseña personal antes de usar la plataforma.
    """
    _validar_ejecutor(ejecutor)

    if farmacia is None or getattr(farmacia, "pk", None) is None:
        raise ValidationError({"farmacia": _("Selecciona una farmacia.")})
    if not farmacia.activa:
        raise ValidationError(
            {"farmacia": _("La farmacia seleccionada no está activa.")}
        )

    nombre, apellidos = _limpiar_nombres(first_name, last_name)
    contrasena = generar_contrasena_temporal()

    usuario = User.objects.create_user(
        username=(username or "").strip(),
        email=email,
        password=contrasena,
        first_name=nombre,
        last_name=apellidos,
        role=User.Role.PHARMACY_WORKER,
        is_staff=False,
        is_superuser=False,
        must_change_password=True,
    )
    AsignacionFarmacia.objects.create(
        trabajador=usuario,
        farmacia=farmacia,
        fecha_inicio=timezone.localdate(),
    )
    registrar_auditoria(
        actor=ejecutor,
        operacion=RegistroAuditoria.Operacion.CREAR_TRABAJADOR,
        objeto_tipo="accounts.User",
        objeto_id=usuario.pk,
        descripcion=(
            f"Se creó la cuenta de trabajador «{usuario.username}» y se le "
            f"asignó la farmacia «{farmacia.nombre}»."
        ),
    )
    return usuario, contrasena


@transaction.atomic
def crear_administrador(
    *,
    username,
    email,
    first_name,
    last_name,
    ejecutor,
):
    """Crea una cuenta con rol de administrador de plataforma.

    No concede ``is_superuser`` y no modifica cuentas existentes. El modelo
    sincroniza ``is_staff=True`` para el rol ``admin``, que es el requisito
    técnico del panel y la base de ``PlatformAdminBackend``. El inventario sigue
    siendo de solo lectura para este rol.

    Devuelve ``(usuario, contrasena_temporal)``. La cuenta queda marcada con
    ``must_change_password=True`` para exigir el cambio en el primer acceso.
    """
    _validar_ejecutor(ejecutor)

    nombre, apellidos = _limpiar_nombres(first_name, last_name)
    contrasena = generar_contrasena_temporal()

    usuario = User.objects.create_user(
        username=(username or "").strip(),
        email=email,
        password=contrasena,
        first_name=nombre,
        last_name=apellidos,
        role=User.Role.ADMIN,
        is_staff=True,
        is_superuser=False,
        must_change_password=True,
    )
    registrar_auditoria(
        actor=ejecutor,
        operacion=RegistroAuditoria.Operacion.CREAR_ADMINISTRADOR,
        objeto_tipo="accounts.User",
        objeto_id=usuario.pk,
        descripcion=(
            f"Se creó la cuenta de administrador «{usuario.username}»."
        ),
    )
    return usuario, contrasena


@transaction.atomic
def regenerar_contrasena_temporal(usuario, *, ejecutor):
    """Genera una nueva contraseña temporal para una cuenta existente.

    La operación está reservada a administradores de plataforma activos y no
    permite regenerar la propia contraseña ni la de un superusuario técnico.
    Solo se aplica a trabajadores y administradores; los ciudadanos no pueden
    usar esta vía. El rol, los permisos, el correo y las asignaciones quedan
    intactos: únicamente se cambia el hash y se vuelve a marcar la cuenta para
    exigir el cambio en el próximo acceso.

    Devuelve ``(usuario_actualizado, contrasena_temporal)``. La contraseña se
    devuelve solo en memoria para mostrarla una vez; no se registra ni se
    almacena en texto plano.
    """
    _validar_ejecutor(ejecutor)

    if usuario is None or getattr(usuario, "pk", None) is None:
        raise ValidationError(
            {"usuario": _("Debe indicar una cuenta guardada.")}
        )

    actual = User.objects.select_for_update().filter(pk=usuario.pk).first()
    if actual is None:
        raise ValidationError({"usuario": _("El usuario no existe.")})

    if actual.pk == getattr(ejecutor, "pk", None):
        raise PermissionDenied(
            _("No puedes regenerar tu propia contraseña desde esta acción.")
        )
    if actual.is_superuser:
        raise PermissionDenied(
            _("No se puede regenerar la contraseña de un superusuario.")
        )
    if actual.role not in (User.Role.PHARMACY_WORKER, User.Role.ADMIN):
        raise PermissionDenied(
            _("Solo se pueden regenerar contraseñas de trabajadores o administradores.")
        )

    contrasena = generar_contrasena_temporal()
    actual.set_password(contrasena)
    actual.must_change_password = True
    actual.save(update_fields=["password", "must_change_password"])

    # Mantener coherente la instancia recibida por si el llamador la reutiliza.
    usuario.password = actual.password
    usuario.must_change_password = True
    registrar_auditoria(
        actor=ejecutor,
        operacion=RegistroAuditoria.Operacion.REGENERAR_CONTRASENA,
        objeto_tipo="accounts.User",
        objeto_id=actual.pk,
        descripcion=(
            "Se regeneró la contraseña temporal de la cuenta "
            f"«{actual.username}»."
        ),
    )
    return actual, contrasena


@transaction.atomic
def finalizar_cambio_contrasena(usuario):
    """Guarda el cambio de contraseña ya aplicado al objeto y lo audita.

    El formulario de cambio debe llamar a ``save(commit=False)``: la contraseña
    ya está establecida en memoria con ``set_password()`` y este servicio la
    persiste junto con la marca y el registro de auditoría.
    """
    usuario.must_change_password = False
    usuario.save(update_fields=["password", "must_change_password"])
    registrar_auditoria(
        actor=usuario,
        operacion=RegistroAuditoria.Operacion.CAMBIAR_CONTRASENA,
        objeto_tipo="accounts.User",
        objeto_id=usuario.pk,
        descripcion=(
            f"El usuario «{usuario.username}» completó el cambio de contraseña."
        ),
    )
    return usuario


def desactivar_trabajador(usuario):
    """Desactiva a un trabajador y cierra sus asignaciones vigentes.

    Todos los pasos ocurren dentro de una única transacción:

    1. se comprueba que la cuenta existe y puede desactivarse;
    2. se cierran las asignaciones activas, conservando el historial;
    3. se guarda ``is_active=False``;
    4. cualquier error revierte tanto el cierre como la desactivación.

    La instancia recibida también se actualiza en memoria. Devuelve la
    instancia recargada desde la base de datos.
    """

    if usuario is None or getattr(usuario, "pk", None) is None:
        raise ValidationError(
            {"usuario": _("Debe indicar un trabajador guardado.")}
        )

    with transaction.atomic():
        actual = type(usuario)._default_manager.filter(pk=usuario.pk).first()
        if actual is None:
            raise ValidationError({"usuario": _("El usuario no existe.")})
        if not actual.is_active:
            raise ValidationError(
                {"usuario": _("El usuario ya está desactivado.")}
            )
        if not actual.is_pharmacy_worker:
            raise ValidationError(
                {
                    "usuario": _(
                        "Solo se pueden desactivar cuentas con rol de "
                        "trabajador de farmacia."
                    )
                }
            )

        asignaciones = list(
            AsignacionFarmacia.objects.de_trabajador(actual).activas()
        )
        for asignacion in asignaciones:
            asignacion.cerrar()

        actual.is_active = False
        actual.save(update_fields=["is_active"])
        usuario.is_active = False
        return actual


@transaction.atomic
def cambiar_estado_cuenta(usuario, *, activar, ejecutor):
    """Activa o desactiva una cuenta respetando las reglas del proyecto.

    - Solo un administrador de plataforma activo puede ejecutar el cambio.
    - Un administrador no puede desactivar su propia cuenta.
    - Un administrador de plataforma no puede desactivar a un superusuario.
    - Al desactivar un trabajador se usa ``desactivar_trabajador()``, que cierra
      sus asignaciones vigentes sin borrar el historial.

    Devuelve la instancia recargada y bloqueada durante la transacción.
    """
    _validar_ejecutor(ejecutor)

    if usuario is None or getattr(usuario, "pk", None) is None:
        raise ValidationError({"usuario": _("Debe indicar una cuenta guardada.")})

    actual = (
        User.objects.select_for_update().filter(pk=usuario.pk).first()
    )
    if actual is None:
        raise ValidationError({"usuario": _("El usuario no existe.")})

    if activar:
        if actual.is_active:
            raise ValidationError({"usuario": _("La cuenta ya está activa.")})
        actual.is_active = True
        actual.save(update_fields=["is_active"])
        actualizado = actual
    else:
        if not actual.is_active:
            raise ValidationError({"usuario": _("La cuenta ya está desactivada.")})
        if actual.pk == ejecutor.pk:
            raise ValidationError(
                {"usuario": _("No puedes desactivar tu propia cuenta.")}
            )
        if actual.is_superuser and not ejecutor.is_superuser:
            raise PermissionDenied(
                _("Solo un superusuario puede desactivar una cuenta de superusuario.")
            )

        if actual.is_pharmacy_worker:
            actualizado = desactivar_trabajador(actual)
        else:
            actual.is_active = False
            actual.save(update_fields=["is_active"])
            actualizado = actual

    operacion = (
        RegistroAuditoria.Operacion.ACTIVAR_CUENTA
        if activar
        else RegistroAuditoria.Operacion.DESACTIVAR_CUENTA
    )
    accion = "activó" if activar else "desactivó"
    registrar_auditoria(
        actor=ejecutor,
        operacion=operacion,
        objeto_tipo="accounts.User",
        objeto_id=actualizado.pk,
        descripcion=(
            f"Se {accion} la cuenta «{actualizado.username}»."
        ),
    )
    usuario.is_active = actualizado.is_active
    return actualizado
