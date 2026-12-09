"""Servicio centralizado para registrar y modificar existencias.

Toda modificación de ``Inventario.cantidad`` debe pasar por este módulo. El
servicio valida el contexto laboral, bloquea la fila del inventario cuando el
motor lo permite, actualiza la cantidad y crea el ``MovimientoInventario``
correspondiente dentro de una única transacción atómica.

Uso normal
----------
- ``registrar_inventario()``: crea el inventario y su movimiento de registro
  inicial.
- ``registrar_entrada()``: incrementa las existencias.
- ``registrar_salida()``: disminuye las existencias.
- ``corregir_existencias()``: fija una cantidad absoluta y exige un motivo.
- ``modificar_existencias()``: fija una cantidad absoluta y deduce si es
  entrada o salida.

``select_for_update()`` solo bloquea de verdad en motores que lo soportan
(PostgreSQL, por ejemplo). SQLite lo ignora, por lo que las pruebas de
concurrencia real deben repetirse en PostgreSQL.
"""

import hashlib
import json
import re
import secrets

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils.translation import gettext_lazy as _

from apps.audit.models import RegistroAuditoria
from apps.audit.services import registrar_auditoria

from .models import (
    Inventario,
    MovimientoInventario,
    OperacionInventario,
    errores_contexto_laboral,
)

_PATRON_CLAVE = re.compile(r"^[A-Za-z0-9_-]{32,128}$")


def generar_clave_idempotencia():
    """Devuelve una clave opaca de 43 caracteres para un formulario."""

    return secrets.token_urlsafe(32)


def _hash_clave(clave):
    """Valida el formato de la clave y devuelve su SHA-256."""

    if not isinstance(clave, str) or not _PATRON_CLAVE.fullmatch(clave):
        raise ValidationError(
            {
                "clave_idempotencia": _(
                    "La clave de idempotencia no tiene un formato válido."
                )
            }
        )
    return hashlib.sha256(clave.encode("utf-8")).hexdigest()


def _hash_contenido(contenido):
    """Huella determinista del contenido que identifica una operación."""

    crudo = json.dumps(
        contenido,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=str,
    )
    return hashlib.sha256(crudo.encode("utf-8")).hexdigest()


def _resultado_de_operacion(operacion):
    """Recupera el resultado original de una operación ya completada."""

    modelos = {
        "inventario": Inventario,
        "movimiento": MovimientoInventario,
    }
    modelo = modelos.get(operacion.resultado_tipo)
    if modelo is None or operacion.resultado_id is None:
        raise ValidationError(
            {
                "clave_idempotencia": _(
                    "La operación repetida no tiene un resultado registrado."
                )
            }
        )
    try:
        return modelo.objects.get(pk=operacion.resultado_id)
    except modelo.DoesNotExist as error:
        raise ValidationError(
            {
                "clave_idempotencia": _(
                    "El resultado de la operación repetida ya no existe."
                )
            }
        ) from error


def _iniciar_idempotencia(clave, usuario, tipo, contenido):
    """Reserva la clave dentro de la transacción o devuelve el resultado previo.

    La inserción se hace en un ``atomic()`` anidado: si la restricción de
    unicidad detecta una clave repetida, se deshace el savepoint y la
    transacción exterior sigue siendo utilizable para consultar la operación
    original. Una operación fallida revierte también esta reserva.
    """

    if clave is None:
        return None, None

    clave_hash = _hash_clave(clave)
    contenido_hash = _hash_contenido(contenido)

    try:
        with transaction.atomic():
            operacion = OperacionInventario.objects.create(
                clave_hash=clave_hash,
                usuario=usuario,
                tipo=tipo,
                contenido_hash=contenido_hash,
            )
    except IntegrityError:
        anterior = OperacionInventario.objects.filter(
            clave_hash=clave_hash
        ).first()
        if anterior is None:
            raise ValidationError(
                {
                    "clave_idempotencia": _(
                        "No se pudo comprobar la clave de idempotencia."
                    )
                }
            )
        if anterior.usuario_id != usuario.pk:
            raise ValidationError(
                {
                    "clave_idempotencia": _(
                        "Esa clave pertenece a otro usuario."
                    )
                }
            )
        if anterior.contenido_hash != contenido_hash:
            raise ValidationError(
                {
                    "clave_idempotencia": _(
                        "Esa clave ya se usó para una operación diferente."
                    )
                }
            )
        resultado = _resultado_de_operacion(anterior)
        resultado._idempotencia_reenvio = True
        return None, resultado

    return operacion, None


def _finalizar_idempotencia(operacion, resultado_tipo, resultado_id):
    """Asocia el resultado real a la clave reservada."""

    if operacion is not None:
        OperacionInventario.objects.filter(pk=operacion.pk).update(
            resultado_tipo=resultado_tipo,
            resultado_id=resultado_id,
        )


def _contenido_cambio(
    tipo, inventario, cantidad, trabajador, asignacion, observacion
):
    """Contenido canónico que identifica una operación sobre un inventario."""

    return {
        "tipo": tipo,
        "inventario_id": getattr(inventario, "pk", None),
        "cantidad": cantidad,
        "observacion": (observacion or "").strip(),
        "usuario_id": getattr(trabajador, "pk", None),
        "asignacion_id": getattr(asignacion, "pk", None),
    }

_OPERACIONES_POR_TIPO = {
    MovimientoInventario.Tipo.ENTRADA: RegistroAuditoria.Operacion.ENTRADA_INVENTARIO,
    MovimientoInventario.Tipo.SALIDA: RegistroAuditoria.Operacion.SALIDA_INVENTARIO,
    MovimientoInventario.Tipo.CORRECCION: RegistroAuditoria.Operacion.CORRECCION_INVENTARIO,
}


def _validar_cantidad(cantidad, campo="cantidad"):
    """Comprueba que la cantidad sea un entero no negativo."""

    if isinstance(cantidad, bool) or not isinstance(cantidad, int):
        raise ValidationError(
            {campo: _("La cantidad debe ser un número entero.")}
        )
    if cantidad < 0:
        raise ValidationError({campo: _("La cantidad no puede ser negativa.")})


def _validar_cantidad_positiva(cantidad, campo="cantidad"):
    """Comprueba que la cantidad sea un entero mayor que cero."""

    _validar_cantidad(cantidad, campo)
    if cantidad == 0:
        raise ValidationError(
            {campo: _("La cantidad debe ser mayor que cero.")}
        )


def _recargar_instancia(instancia):
    """Vuelve a leer una instancia guardada dentro de la transacción."""

    if instancia is not None and getattr(instancia, "pk", None) is not None:
        return type(instancia)._default_manager.get(pk=instancia.pk)
    return instancia


def _recargar_contexto(trabajador, asignacion):
    """Vuelve a leer el trabajador y la asignación dentro de la transacción.

    El llamador puede haber cargado esas instancias antes de que la cuenta se
    desactive o la asignación se cierre. Releerlas evita aceptar un contexto
    laboral desactualizado.
    """

    return (
        _recargar_instancia(trabajador),
        _recargar_instancia(asignacion),
    )


def _validar_contexto(trabajador, asignacion, farmacia):
    """Rechaza trabajadores o asignaciones que no pueden operar."""

    errores = errores_contexto_laboral(trabajador, asignacion, farmacia)
    if errores:
        raise ValidationError(errores)


def _guardar_cantidad(inventario, cantidad):
    """Guarda una nueva cantidad marcando la instancia como autorizada.

    La marca es privada y solo la usa este módulo. ``Inventario.clean()`` la
    consulta para distinguir un cambio legítimo de una modificación directa.
    """

    inventario.cantidad = cantidad
    inventario._cantidad_actualizada_por_servicio = True
    try:
        inventario.save(update_fields=["cantidad"])
    finally:
        inventario._cantidad_actualizada_por_servicio = False


def _determinar_tipo(anterior, nueva, tipo, observacion):
    """Deduce o valida el tipo de movimiento solicitado."""

    if tipo == MovimientoInventario.Tipo.REGISTRO_INICIAL:
        raise ValidationError(
            {
                "tipo": _(
                    "El registro inicial solo se usa al crear el inventario."
                )
            }
        )

    if tipo is None:
        return (
            MovimientoInventario.Tipo.ENTRADA
            if nueva > anterior
            else MovimientoInventario.Tipo.SALIDA
        )

    if tipo == MovimientoInventario.Tipo.ENTRADA and nueva <= anterior:
        raise ValidationError(
            {"tipo": _("Una entrada debe aumentar la cantidad.")}
        )
    if tipo == MovimientoInventario.Tipo.SALIDA and nueva >= anterior:
        raise ValidationError(
            {"tipo": _("Una salida debe disminuir la cantidad.")}
        )
    if tipo == MovimientoInventario.Tipo.CORRECCION:
        if not (observacion or "").strip():
            raise ValidationError(
                {"observacion": _("Indique el motivo de la corrección.")}
            )
        return tipo
    if tipo not in (
        MovimientoInventario.Tipo.ENTRADA,
        MovimientoInventario.Tipo.SALIDA,
    ):
        raise ValidationError({"tipo": _("Tipo de movimiento no válido.")})
    return tipo


def _aplicar_cambio(
    inventario,
    trabajador,
    asignacion,
    *,
    calcular_nueva,
    tipo=None,
    observacion="",
    clave_idempotencia=None,
    contenido_operacion=None,
    tipo_operacion=None,
):
    """Aplica un cambio de cantidad y crea su movimiento en una transacción."""

    with transaction.atomic():
        operacion, reenvio = _iniciar_idempotencia(
            clave_idempotencia,
            trabajador,
            tipo_operacion,
            contenido_operacion or {},
        )
        if reenvio is not None:
            return reenvio

        # En PostgreSQL esta consulta bloquea la fila hasta terminar la
        # transacción. En SQLite es una operación normal: el motor no soporta
        # SELECT ... FOR UPDATE.
        bloqueado = Inventario.objects.select_for_update().get(pk=inventario.pk)
        trabajador, asignacion = _recargar_contexto(trabajador, asignacion)

        _validar_contexto(trabajador, asignacion, bloqueado.farmacia)

        anterior = bloqueado.cantidad
        nueva = calcular_nueva(anterior)
        _validar_cantidad(nueva, "cantidad")

        if nueva == anterior:
            raise ValidationError(
                {
                    "cantidad": _(
                        "No se registra un movimiento sin cambio de cantidad."
                    )
                }
            )

        tipo_final = _determinar_tipo(
            anterior, nueva, tipo, observacion
        )
        _guardar_cantidad(bloqueado, nueva)

        movimiento = MovimientoInventario.objects.create(
            inventario=bloqueado,
            trabajador=trabajador,
            asignacion=asignacion,
            cantidad_anterior=anterior,
            cantidad_nueva=nueva,
            tipo=tipo_final,
            observacion=(observacion or "").strip(),
        )
        registrar_auditoria(
            actor=trabajador,
            operacion=_OPERACIONES_POR_TIPO[tipo_final],
            objeto_tipo="inventory.MovimientoInventario",
            objeto_id=movimiento.pk,
            descripcion=(
                f"Se registró {movimiento.get_tipo_display().lower()} en el "
                f"inventario de «{bloqueado.medicamento.nombre}» de la farmacia "
                f"«{bloqueado.farmacia.nombre}»: {anterior} → {nueva}."
            ),
        )
        _finalizar_idempotencia(operacion, "movimiento", movimiento.pk)
        return movimiento


def registrar_inventario(
    *,
    farmacia,
    medicamento,
    cantidad,
    trabajador,
    asignacion,
    observacion="",
    clave_idempotencia=None,
):
    """Crea el inventario y registra su primer movimiento de forma atómica.

    El inventario se crea inicialmente en cero y después se fija la cantidad
    solicitada. Así el movimiento de registro inicial queda enlazado con el
    valor final. Si la creación del movimiento falla, la transacción se revierte
    y no queda un inventario sin historial.

    Se permite ``cantidad=0``: representa un medicamento agotado desde su
    registro. En ese caso el movimiento inicial conserva ``0 -> 0``, un caso
    justificado para dejar constancia de la creación del registro.
    """

    _validar_cantidad(cantidad, "cantidad")

    contenido = {
        "tipo": OperacionInventario.Tipo.REGISTRO_INICIAL,
        "farmacia_id": getattr(farmacia, "pk", None),
        "medicamento_id": getattr(medicamento, "pk", None),
        "cantidad": cantidad,
        "observacion": (observacion or "").strip(),
        "usuario_id": getattr(trabajador, "pk", None),
        "asignacion_id": getattr(asignacion, "pk", None),
    }

    with transaction.atomic():
        operacion, reenvio = _iniciar_idempotencia(
            clave_idempotencia,
            trabajador,
            OperacionInventario.Tipo.REGISTRO_INICIAL,
            contenido,
        )
        if reenvio is not None:
            return reenvio

        farmacia = _recargar_instancia(farmacia)
        medicamento = _recargar_instancia(medicamento)
        trabajador, asignacion = _recargar_contexto(trabajador, asignacion)
        _validar_contexto(trabajador, asignacion, farmacia)

        inventario = Inventario(
            farmacia=farmacia,
            medicamento=medicamento,
            cantidad=0,
        )
        inventario.save()
        _guardar_cantidad(inventario, cantidad)

        MovimientoInventario.objects.create(
            inventario=inventario,
            trabajador=trabajador,
            asignacion=asignacion,
            cantidad_anterior=0,
            cantidad_nueva=cantidad,
            tipo=MovimientoInventario.Tipo.REGISTRO_INICIAL,
            observacion=(observacion or "").strip(),
        )
        registrar_auditoria(
            actor=trabajador,
            operacion=RegistroAuditoria.Operacion.INVENTARIO_INICIAL,
            objeto_tipo="inventory.Inventario",
            objeto_id=inventario.pk,
            descripcion=(
                f"Se registraron existencias iniciales de "
                f"«{medicamento.nombre}» en la farmacia «{farmacia.nombre}» "
                f"con {cantidad} unidades."
            ),
        )
        _finalizar_idempotencia(operacion, "inventario", inventario.pk)
        return inventario


def modificar_existencias(
    inventario,
    nueva_cantidad,
    trabajador,
    asignacion,
    *,
    tipo=None,
    observacion="",
    clave_idempotencia=None,
):
    """Fija una cantidad absoluta y deduce entrada o salida.

    Si se indica ``tipo``, debe ser coherente con el cambio. Para una
    corrección use ``corregir_existencias()`` o pase
    ``tipo=MovimientoInventario.Tipo.CORRECCION`` y una observación.
    """

    _validar_cantidad(nueva_cantidad, "cantidad")
    tipo_operacion = tipo or OperacionInventario.Tipo.CORRECCION
    return _aplicar_cambio(
        inventario,
        trabajador,
        asignacion,
        calcular_nueva=lambda anterior: nueva_cantidad,
        tipo=tipo,
        observacion=observacion,
        clave_idempotencia=clave_idempotencia,
        contenido_operacion=_contenido_cambio(
            tipo_operacion,
            inventario,
            nueva_cantidad,
            trabajador,
            asignacion,
            observacion,
        ),
        tipo_operacion=tipo_operacion,
    )


def registrar_entrada(
    inventario,
    cantidad,
    trabajador,
    asignacion,
    observacion="",
    clave_idempotencia=None,
):
    """Incrementa las existencias en ``cantidad`` presentaciones."""

    _validar_cantidad_positiva(cantidad, "cantidad")
    return _aplicar_cambio(
        inventario,
        trabajador,
        asignacion,
        calcular_nueva=lambda anterior: anterior + cantidad,
        tipo=MovimientoInventario.Tipo.ENTRADA,
        observacion=observacion,
        clave_idempotencia=clave_idempotencia,
        contenido_operacion=_contenido_cambio(
            OperacionInventario.Tipo.ENTRADA,
            inventario,
            cantidad,
            trabajador,
            asignacion,
            observacion,
        ),
        tipo_operacion=OperacionInventario.Tipo.ENTRADA,
    )


def registrar_salida(
    inventario,
    cantidad,
    trabajador,
    asignacion,
    observacion="",
    clave_idempotencia=None,
):
    """Disminuye las existencias sin permitir cantidades negativas."""

    _validar_cantidad_positiva(cantidad, "cantidad")

    def calcular_nueva(anterior):
        nueva = anterior - cantidad
        if nueva < 0:
            raise ValidationError(
                {
                    "cantidad": _(
                        "La salida supera las existencias disponibles."
                    )
                }
            )
        return nueva

    return _aplicar_cambio(
        inventario,
        trabajador,
        asignacion,
        calcular_nueva=calcular_nueva,
        tipo=MovimientoInventario.Tipo.SALIDA,
        observacion=observacion,
        clave_idempotencia=clave_idempotencia,
        contenido_operacion=_contenido_cambio(
            OperacionInventario.Tipo.SALIDA,
            inventario,
            cantidad,
            trabajador,
            asignacion,
            observacion,
        ),
        tipo_operacion=OperacionInventario.Tipo.SALIDA,
    )


def corregir_existencias(
    inventario,
    nueva_cantidad,
    trabajador,
    asignacion,
    observacion,
    clave_idempotencia=None,
):
    """Fija una cantidad absoluta como corrección y exige un motivo."""

    _validar_cantidad(nueva_cantidad, "cantidad")
    if not (observacion or "").strip():
        raise ValidationError(
            {"observacion": _("Indique el motivo de la corrección.")}
        )
    return _aplicar_cambio(
        inventario,
        trabajador,
        asignacion,
        calcular_nueva=lambda anterior: nueva_cantidad,
        tipo=MovimientoInventario.Tipo.CORRECCION,
        observacion=observacion,
        clave_idempotencia=clave_idempotencia,
        contenido_operacion=_contenido_cambio(
            OperacionInventario.Tipo.CORRECCION,
            inventario,
            nueva_cantidad,
            trabajador,
            asignacion,
            observacion,
        ),
        tipo_operacion=OperacionInventario.Tipo.CORRECCION,
    )
