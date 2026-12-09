"""Servicios del catálogo de medicamentos.

Todas las escrituras administrativas del catálogo pasan por aquí: validan al
ejecutor, reutilizan las validaciones del modelo y registran la operación en la
misma transacción. No se crean registros nuevos de auditoría fuera de este
módulo ni se duplican eventos cuando un servicio llama a otro.
"""

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction

from apps.audit.models import RegistroAuditoria
from apps.audit.services import registrar_auditoria

from .models import Medicamento, PrincipioActivo, obtener_o_crear_principio

_CAMPOS_EDITABLES = (
    "codigo_cup",
    "nombre",
    "principio_activo",
    "concentracion",
    "presentacion",
    "forma_farmaceutica",
    "presentacion_comercial",
    "contenido_envase",
    "descripcion",
    "activo",
)


def _validar_administrador(ejecutor):
    """Exige un administrador de plataforma activo y autenticado."""
    if not (
        ejecutor is not None
        and getattr(ejecutor, "is_authenticated", False)
        and getattr(ejecutor, "is_active", False)
        and getattr(ejecutor, "is_staff", False)
        and getattr(ejecutor, "is_platform_admin", False)
    ):
        raise PermissionDenied(
            "Solo un administrador de plataforma puede gestionar el catálogo."
        )


def _texto_principios(principios):
    """Compone el texto histórico a partir de los principios seleccionados."""
    nombres = [
        " ".join((principio.nombre or "").split())
        for principio in sorted(principios, key=lambda item: item.pk or 0)
        if principio and " ".join((principio.nombre or "").split())
    ]
    return " + ".join(nombres)


def _resolver_principios(principios, texto_legacy, nuevo):
    """Devuelve la lista final de principios activos de un medicamento."""
    lista = list(principios or [])
    nombre_nuevo = " ".join((nuevo or "").split())
    if nombre_nuevo:
        principio = obtener_o_crear_principio(nombre_nuevo)
        if principio not in lista:
            lista.append(principio)

    if not lista and texto_legacy:
        for parte in str(texto_legacy).split("+"):
            texto = " ".join(parte.split())
            if not texto:
                continue
            principio = obtener_o_crear_principio(texto)
            if principio not in lista:
                lista.append(principio)

    return lista


@transaction.atomic
def crear_medicamento(
    *,
    nombre,
    concentracion,
    presentacion,
    principio_activo="",
    descripcion="",
    activo=True,
    principios_activos=None,
    principio_activo_nuevo="",
    codigo_cup=None,
    forma_farmaceutica=None,
    presentacion_comercial=None,
    contenido_envase=None,
    ejecutor,
):
    """Crea un medicamento y registra la operación de forma atómica."""
    _validar_administrador(ejecutor)

    principios = _resolver_principios(
        principios_activos, principio_activo, principio_activo_nuevo
    )
    texto_principios = (
        _texto_principios(principios)
        if principios
        else " ".join((principio_activo or "").split())
    )

    medicamento = Medicamento.objects.create(
        codigo_cup=codigo_cup or None,
        nombre=nombre,
        principio_activo=texto_principios,
        concentracion=concentracion,
        presentacion=presentacion,
        forma_farmaceutica=forma_farmaceutica,
        presentacion_comercial=presentacion_comercial,
        contenido_envase=contenido_envase,
        descripcion=descripcion or "",
        activo=activo,
    )
    if principios:
        medicamento.principios_activos.set(principios)

    registrar_auditoria(
        actor=ejecutor,
        operacion=RegistroAuditoria.Operacion.CREAR_MEDICAMENTO,
        objeto_tipo="medicines.Medicamento",
        objeto_id=medicamento.pk,
        descripcion=(
            f"Se creó el medicamento «{medicamento.nombre}» "
            f"({medicamento.concentracion}, {medicamento.presentacion})."
        ),
    )
    return medicamento


@transaction.atomic
def actualizar_medicamento(medicamento, *, datos, ejecutor):
    """Modifica los datos de un medicamento y registra el cambio."""
    _validar_administrador(ejecutor)

    datos = dict(datos or {})
    principios = datos.pop("principios_activos", None)
    nuevo = datos.pop("principio_activo_nuevo", "")
    texto_legacy = datos.get("principio_activo", "")

    if medicamento is None or getattr(medicamento, "pk", None) is None:
        raise ValidationError(
            {"medicamento": "Debe indicar un medicamento guardado."}
        )
    actual = Medicamento.objects.select_for_update().filter(pk=medicamento.pk)
    original = actual.first()
    if original is None:
        raise ValidationError({"medicamento": "El medicamento no existe."})

    texto_anterior = original.principio_activo

    if principios is not None or nuevo:
        resueltos = _resolver_principios(
            principios, texto_legacy or original.principio_activo, nuevo
        )
        if resueltos:
            datos["principio_activo"] = _texto_principios(resueltos)
            original.principios_activos.set(resueltos)
    elif "principio_activo" in datos:
        resueltos = _resolver_principios(
            None, datos.get("principio_activo", ""), ""
        )
        if resueltos:
            datos["principio_activo"] = _texto_principios(resueltos)
            original.principios_activos.set(resueltos)

    for campo in _CAMPOS_EDITABLES:
        if campo in datos:
            setattr(original, campo, datos[campo])
    original.save()

    cambio = ""
    if texto_anterior != original.principio_activo:
        cambio = (
            f" Principios: «{texto_anterior[:80]}» → "
            f"«{original.principio_activo[:80]}»."
        )
    descripcion = (
        f"Se modificaron los datos del medicamento «{original.nombre}»."
        f"{cambio}"
    )[:300]
    registrar_auditoria(
        actor=ejecutor,
        operacion=RegistroAuditoria.Operacion.MODIFICAR_MEDICAMENTO,
        objeto_tipo="medicines.Medicamento",
        objeto_id=original.pk,
        descripcion=descripcion,
    )
    return original


@transaction.atomic
def cambiar_estado_medicamento(medicamento, *, activo, ejecutor):
    """Activa o desactiva un medicamento sin borrar su historial."""
    _validar_administrador(ejecutor)

    if medicamento is None or getattr(medicamento, "pk", None) is None:
        raise ValidationError(
            {"medicamento": "Debe indicar un medicamento guardado."}
        )
    actual = Medicamento.objects.select_for_update().filter(pk=medicamento.pk)
    original = actual.first()
    if original is None:
        raise ValidationError({"medicamento": "El medicamento no existe."})

    nuevo_estado = bool(activo)
    if original.activo == nuevo_estado:
        raise ValidationError(
            {
                "activo": (
                    "El medicamento ya está activo."
                    if nuevo_estado
                    else "El medicamento ya está inactivo."
                )
            }
        )
    original.activo = nuevo_estado
    original.save(update_fields=["activo"])

    estado = "activo" if nuevo_estado else "inactivo"
    registrar_auditoria(
        actor=ejecutor,
        operacion=RegistroAuditoria.Operacion.CAMBIAR_ESTADO_MEDICAMENTO,
        objeto_tipo="medicines.Medicamento",
        objeto_id=original.pk,
        descripcion=(
            f"Se marcó como {estado} el medicamento «{original.nombre}»."
        ),
    )
    return original


# ---------------------------------------------------------------------------
# Catálogo de principios activos
# ---------------------------------------------------------------------------


@transaction.atomic
def crear_principio_activo(*, nombre, ejecutor):
    """Crea un principio activo habilitado por defecto y lo audita."""
    _validar_administrador(ejecutor)
    principio = PrincipioActivo.objects.create(nombre=nombre)
    registrar_auditoria(
        actor=ejecutor,
        operacion=RegistroAuditoria.Operacion.CREAR_PRINCIPIO_ACTIVO,
        objeto_tipo="medicines.PrincipioActivo",
        objeto_id=principio.pk,
        descripcion=f"Se creó el principio activo «{principio.nombre}».",
    )
    return principio


@transaction.atomic
def actualizar_principio_activo(principio, *, nombre, ejecutor):
    """Modifica el nombre de un principio activo y registra el cambio."""
    _validar_administrador(ejecutor)
    if principio is None or getattr(principio, "pk", None) is None:
        raise ValidationError(
            {"principio": "Debe indicar un principio activo guardado."}
        )
    actual = (
        PrincipioActivo.objects.select_for_update()
        .filter(pk=principio.pk)
        .first()
    )
    if actual is None:
        raise ValidationError({"principio": "El principio activo no existe."})

    actual.nombre = nombre
    actual.save()
    registrar_auditoria(
        actor=ejecutor,
        operacion=RegistroAuditoria.Operacion.MODIFICAR_PRINCIPIO_ACTIVO,
        objeto_tipo="medicines.PrincipioActivo",
        objeto_id=actual.pk,
        descripcion=f"Se modificó el principio activo «{actual.nombre}».",
    )
    return actual


@transaction.atomic
def cambiar_estado_principio_activo(principio, *, habilitado, ejecutor):
    """Habilita o deshabilita un principio activo sin borrar su historial."""
    _validar_administrador(ejecutor)
    if principio is None or getattr(principio, "pk", None) is None:
        raise ValidationError(
            {"principio": "Debe indicar un principio activo guardado."}
        )
    actual = (
        PrincipioActivo.objects.select_for_update()
        .filter(pk=principio.pk)
        .first()
    )
    if actual is None:
        raise ValidationError({"principio": "El principio activo no existe."})

    nuevo_estado = bool(habilitado)
    if actual.habilitado == nuevo_estado:
        raise ValidationError(
            {
                "habilitado": (
                    "El principio activo ya está habilitado."
                    if nuevo_estado
                    else "El principio activo ya está deshabilitado."
                )
            }
        )
    actual.habilitado = nuevo_estado
    actual.save(update_fields=["habilitado", "fecha_actualizacion"])

    operacion = (
        RegistroAuditoria.Operacion.HABILITAR_PRINCIPIO_ACTIVO
        if nuevo_estado
        else RegistroAuditoria.Operacion.DESHABILITAR_PRINCIPIO_ACTIVO
    )
    estado = "habilitó" if nuevo_estado else "deshabilitó"
    registrar_auditoria(
        actor=ejecutor,
        operacion=operacion,
        objeto_tipo="medicines.PrincipioActivo",
        objeto_id=actual.pk,
        descripcion=f"Se {estado} el principio activo «{actual.nombre}».",
    )
    return actual

