"""Punto único de creación de registros de auditoría.

Los servicios de la aplicación llaman a ``registrar_auditoria()`` dentro de la
misma transacción que la operación auditada. Así, si la operación falla y se
revierte, su registro desaparece con ella; si falla el registro, la operación
tampoco se confirma.

Este módulo no registra contraseñas, hashes, tokens ni secretos. Las
descripciones se generan con datos mínimos e identificadores, nunca con el
contenido completo de un formulario.
"""

from django.contrib.auth import get_user_model

from .models import RegistroAuditoria
from .permissions import escritura_desde_servicio

_MAX_DESCRIPCION = 300
_MARCADORES_SENSIBLES = (
    "password=",
    "contraseña=",
    "contrasena=",
    "token=",
    "secret=",
    "api_key=",
    "apikey=",
    "csrfmiddlewaretoken",
    "authorization:",
)


def registrar_auditoria(
    *,
    actor,
    operacion,
    objeto_tipo,
    objeto_id=None,
    descripcion="",
    fecha=None,
):
    """Crea un registro de auditoría en la transacción actual.

    ``actor`` es la cuenta que ejecuta la operación. Se guarda su identificador
    y, adicionalmente, su nombre de usuario como texto para conservar la
    trazabilidad aunque la cuenta se elimine más adelante. El parámetro opcional
    ``fecha`` permite fijar el momento del evento; si se omite se usa la fecha
    y hora actual del modelo.

    Devuelve la instancia creada.
    """
    if operacion not in RegistroAuditoria.Operacion.values:
        raise ValueError(f"Operación de auditoría desconocida: {operacion!r}")
    if not isinstance(objeto_tipo, str) or not objeto_tipo.strip():
        raise ValueError("El tipo de objeto afectado es obligatorio.")

    texto = " ".join((descripcion or "").split())
    if not texto:
        texto = str(RegistroAuditoria.Operacion(operacion).label)
    if len(texto) > _MAX_DESCRIPCION:
        raise ValueError("La descripción de auditoría es demasiado larga.")

    normalizada = texto.lower()
    if any(marcador in normalizada for marcador in _MARCADORES_SENSIBLES):
        raise ValueError(
            "La descripción de auditoría contiene un dato sensible y no se guardó."
        )

    actor_pk = None
    actor_username = ""
    if actor is not None and getattr(actor, "pk", None) is not None:
        actor_pk = actor.pk
        actor_username = str(getattr(actor, "username", "") or "")[:150]

    datos = {
        "actor_id": actor_pk,
        "actor_username": actor_username,
        "operacion": operacion,
        "objeto_tipo": objeto_tipo.strip()[:64],
        "objeto_id": objeto_id,
        "descripcion": texto,
        "resultado": RegistroAuditoria.Resultado.EXITOSA,
    }
    if fecha is not None:
        datos["fecha"] = fecha

    with escritura_desde_servicio():
        return RegistroAuditoria.objects.create(**datos)


def tipos_de_objeto():
    """Tipos de objeto usados por los registros, para la interfaz de consulta."""
    return RegistroAuditoria.TIPOS_OBJETO.items()


def usuarios_con_auditorias():
    """Usuarios que aparecen como responsables de algún registro."""
    return (
        get_user_model()
        .objects.filter(registros_auditoria__isnull=False)
        .distinct()
        .order_by("username")
    )
