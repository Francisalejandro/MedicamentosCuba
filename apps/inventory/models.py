"""Modelos de la aplicación inventory.

El inventario relaciona una farmacia con un medicamento del catálogo general y
guarda las presentaciones comerciales disponibles. Cada cambio de cantidad debe
quedar registrado en ``MovimientoInventario`` para poder reconstruir y auditar
la evolución de las existencias.

Reglas principales
------------------
- Solo existe un registro de inventario por combinación de farmacia y
  medicamento.
- La cantidad es un entero no negativo. Cero significa agotado; un valor mayor
  que cero representa existencias reportadas. No se guarda un campo adicional
  de disponibilidad.
- La cantidad solo puede modificarse mediante el servicio de
  ``apps.inventory.services``, que actualiza el inventario y crea el movimiento
  correspondiente dentro de una transacción.
- Los movimientos históricos son inmutables y no pueden eliminarse.
- Las relaciones con farmacias, medicamentos, trabajadores y asignaciones usan
  ``PROTECT`` para conservar la trazabilidad.

Limitaciones de Django ORM
--------------------------
``QuerySet.update()`` y ``bulk_update()`` están bloqueados en los ``QuerySet``
de estos modelos: las existencias solo cambian mediante el servicio y los
movimientos históricos son inmutables. ``bulk_create()`` y el SQL directo
tampoco pasan por ``save()`` ni por ``clean()`` y no pueden impedirse desde
Python; las restricciones de base de datos protegen la unicidad y las
cantidades no negativas, pero un SQL directo podría dejar un inventario sin su
movimiento. **Las operaciones masivas sobre inventarios no deben utilizarse
para cambiar existencias.**
"""

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import ProtectedError, Q
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.medicines.models import Medicamento
from apps.pharmacies.models import AsignacionFarmacia, Farmacia


def errores_contexto_laboral(trabajador, asignacion, farmacia):
    """Devuelve los errores de rol, actividad y asignación laboral.

    Se usa tanto en ``MovimientoInventario.clean()`` como en el servicio de
    inventario. Centralizar las comprobaciones evita que el modelo y el servicio
    apliquen reglas distintas.

    ``farmacia`` es la farmacia del inventario. La asignación debe pertenecer al
    trabajador y a esa misma farmacia, y debe estar activa.
    """

    errores = {}

    if trabajador is None or getattr(trabajador, "pk", None) is None:
        errores["trabajador"] = _("El trabajador es obligatorio.")
    elif not trabajador.is_active:
        errores["trabajador"] = _(
            "Un trabajador inactivo no puede modificar el inventario."
        )
    elif not trabajador.is_pharmacy_worker:
        errores["trabajador"] = _(
            "Solo un trabajador de farmacia puede modificar el inventario."
        )

    if asignacion is None or getattr(asignacion, "pk", None) is None:
        errores["asignacion"] = _("La asignación es obligatoria.")
    elif asignacion.fecha_fin is not None:
        errores["asignacion"] = _(
            "La asignación debe estar activa para modificar el inventario."
        )
    elif (
        trabajador is not None
        and getattr(trabajador, "pk", None) is not None
        and asignacion.trabajador_id != trabajador.pk
    ):
        errores["asignacion"] = _(
            "La asignación no pertenece al trabajador indicado."
        )
    elif farmacia is not None and asignacion.farmacia_id != farmacia.pk:
        errores["asignacion"] = _(
            "La asignación no corresponde a la farmacia del inventario."
        )
    elif (
        asignacion.fecha_inicio is not None
        and asignacion.fecha_inicio > timezone.localdate()
    ):
        errores["asignacion"] = _(
            "La asignación todavía no ha comenzado; su fecha de inicio es futura."
        )

    if farmacia is not None and not farmacia.activa:
        errores["inventario"] = _(
            "La farmacia está suspendida y no admite operaciones de inventario."
        )

    return errores


class InventarioQuerySet(models.QuerySet):
    """Consultas de inventario que impiden cambios masivos de existencias."""

    def update(self, **kwargs):
        """Bloquea ``update()``: cada cambio debe crear un movimiento.

        El servicio actualiza la cantidad con ``Model.save()``, que no pasa por
        este método. Las consultas de solo lectura y ``select_for_update()``
        siguen funcionando con normalidad.
        """

        raise ValidationError(
            _(
                "No se permite modificar inventarios con update(): use los "
                "servicios de apps.inventory.services para conservar el historial."
            )
        )

    def bulk_update(self, objs, fields, batch_size=None):
        """Bloquea ``bulk_update()`` por el mismo motivo que ``update()``."""

        raise ValidationError(
            _(
                "No se permite modificar inventarios con bulk_update(): use los "
                "servicios de apps.inventory.services."
            )
        )

    def bulk_create(self, objs, *args, **kwargs):
        """Bloquea inserciones masivas que no pasan por ``save()``/``clean()``."""

        raise ValidationError(
            _(
                "No se permite crear inventarios con bulk_create(): use los "
                "servicios de apps.inventory.services para conservar el "
                "historial."
            )
        )


class InventarioManager(models.Manager.from_queryset(InventarioQuerySet)):
    """Manager que expone las consultas protegidas de inventario."""


class Inventario(models.Model):
    """Existencias de un medicamento en una farmacia concreta.

    ``cantidad`` cuenta presentaciones comerciales (tabletas, frascos,
    ampollas…), no unidades individuales de consumo. El registro es único por
    farmacia y medicamento.
    """

    farmacia = models.ForeignKey(
        Farmacia,
        on_delete=models.PROTECT,
        related_name="inventarios",
        verbose_name=_("farmacia"),
    )
    medicamento = models.ForeignKey(
        Medicamento,
        on_delete=models.PROTECT,
        related_name="inventarios",
        verbose_name=_("medicamento"),
    )
    cantidad = models.PositiveIntegerField(
        _("cantidad"),
        default=0,
        validators=[MinValueValidator(0)],
        help_text=_(
            "Presentaciones comerciales disponibles. Cero indica agotado."
        ),
    )
    fecha_actualizacion = models.DateTimeField(
        _("fecha de actualización"),
        default=timezone.now,
        editable=False,
        help_text=_("Momento de la última modificación del inventario."),
    )

    objects = InventarioManager()

    class Meta:
        verbose_name = _("inventario")
        verbose_name_plural = _("inventarios")
        ordering = (
            "farmacia__nombre",
            "medicamento__nombre",
            "medicamento__concentracion",
        )
        constraints = [
            models.UniqueConstraint(
                fields=("farmacia", "medicamento"),
                name="inventario_unico_por_farmacia_y_medicamento",
                violation_error_message=_(
                    "Ya existe un inventario para este medicamento en esta "
                    "farmacia."
                ),
            ),
            models.CheckConstraint(
                condition=Q(cantidad__gte=0),
                name="inventario_cantidad_no_negativa",
                violation_error_message=_(
                    "La cantidad del inventario no puede ser negativa."
                ),
            ),
        ]

    def __str__(self):
        return f"{self.medicamento} en {self.farmacia}: {self.cantidad}"

    def clean(self):
        """Valida la cantidad y protege los datos que identifican la fila.

        La farmacia y el medicamento no se pueden cambiar una vez creado el
        inventario: los movimientos históricos quedarían asociados a otra
        combinación. La cantidad solo se modifica desde el servicio, que marca
        la instancia para permitir el cambio.
        """

        super().clean()
        errores = {}

        if self.cantidad is None:
            errores["cantidad"] = _("La cantidad es obligatoria.")
        elif self.cantidad < 0:
            errores["cantidad"] = _("La cantidad no puede ser negativa.")

        if (
            self._state.adding
            and self.farmacia_id is not None
            and not self.farmacia.activa
        ):
            errores["farmacia"] = _(
                "No se puede crear inventario para una farmacia suspendida."
            )

        if not self._state.adding and self.pk is not None:
            original = (
                type(self)
                .objects.filter(pk=self.pk)
                .values("farmacia_id", "medicamento_id", "cantidad")
                .first()
            )
            if original is not None:
                if original["farmacia_id"] != self.farmacia_id:
                    errores["farmacia"] = _(
                        "La farmacia de un inventario no puede cambiarse."
                    )
                if original["medicamento_id"] != self.medicamento_id:
                    errores["medicamento"] = _(
                        "El medicamento de un inventario no puede cambiarse."
                    )
                if (
                    original["cantidad"] != self.cantidad
                    and not getattr(
                        self, "_cantidad_actualizada_por_servicio", False
                    )
                ):
                    errores["cantidad"] = _(
                        "La cantidad solo puede modificarse mediante el "
                        "servicio de inventario, para conservar el historial."
                    )

        if errores:
            raise ValidationError(errores)

    def save(self, *args, **kwargs):
        """Actualiza la fecha y valida antes de guardar.

        ``bulk_create()`` y las actualizaciones masivas no pasan por este
        método. Las restricciones de base de datos protegen la unicidad y las
        cantidades no negativas.
        """

        self.fecha_actualizacion = timezone.now()
        update_fields = kwargs.get("update_fields")
        if update_fields is not None:
            kwargs["update_fields"] = set(update_fields) | {
                "fecha_actualizacion"
            }
        self.full_clean()
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        """Impide eliminar un inventario que ya tiene movimientos."""

        if self.pk is not None and self.movimientos.exists():
            raise ProtectedError(
                _(
                    "Un inventario con movimientos no puede eliminarse: forma "
                    "parte del historial."
                ),
                list(self.movimientos.all()),
            )
        return super().delete(*args, **kwargs)


class MovimientoInventarioQuerySet(models.QuerySet):
    """Consultas sobre el historial de movimientos de inventario."""

    def entradas(self):
        """Movimientos que incrementaron las existencias."""
        return self.filter(tipo=MovimientoInventario.Tipo.ENTRADA)

    def salidas(self):
        """Movimientos que disminuyeron las existencias."""
        return self.filter(tipo=MovimientoInventario.Tipo.SALIDA)

    def correcciones(self):
        """Movimientos de corrección de inventario."""
        return self.filter(tipo=MovimientoInventario.Tipo.CORRECCION)

    def delete(self):
        """Impide el borrado masivo del historial de movimientos."""

        if self.exists():
            raise ProtectedError(
                _(
                    "Los movimientos de inventario forman parte del historial "
                    "y no pueden eliminarse."
                ),
                list(self),
            )
        return super().delete()

    def update(self, **kwargs):
        """Impide modificar movimientos históricos con ``update()``."""

        if self.exists():
            raise ProtectedError(
                _(
                    "Los movimientos de inventario son inmutables y no pueden "
                    "modificarse con update()."
                ),
                list(self),
            )
        return super().update(**kwargs)

    def bulk_update(self, objs, fields, batch_size=None):
        """Impide modificar movimientos históricos con ``bulk_update()``.

        Django implementa ``bulk_update()`` apoyándose en ``update()``, pero se
        sobrescribe aquí para ofrecer un error claro y rechazar la operación
        antes de construir las sentencias.
        """

        if objs:
            raise ProtectedError(
                _(
                    "Los movimientos de inventario son inmutables y no pueden "
                    "modificarse con bulk_update()."
                ),
                list(objs),
            )
        return super().bulk_update(objs, fields, batch_size)

    def bulk_create(self, objs, *args, **kwargs):
        """Impide crear movimientos omitiendo ``save()``/``clean()``."""

        raise ProtectedError(
            _(
                "Los movimientos de inventario solo se crean desde los "
                "servicios de apps.inventory.services; bulk_create() está "
                "prohibido."
            ),
            list(objs),
        )


class MovimientoInventarioManager(
    models.Manager.from_queryset(MovimientoInventarioQuerySet)
):
    """Manager con accesos directos al historial de movimientos."""


class MovimientoInventario(models.Model):
    """Cambio histórico de las existencias de un inventario.

    Cada movimiento conserva la cantidad anterior, la cantidad nueva, el
    trabajador responsable y la asignación laboral vigente. No se guarda solo la
    cantidad final: el historial permite reconstruir y auditar los cambios.

    Los movimientos son inmutables y no se eliminan. Cualquier corrección debe
    registrarse como un nuevo movimiento de tipo ``correccion``.
    """

    class Tipo(models.TextChoices):
        REGISTRO_INICIAL = "registro_inicial", _("Registro inicial")
        ENTRADA = "entrada", _("Entrada")
        SALIDA = "salida", _("Salida")
        CORRECCION = "correccion", _("Corrección de inventario")

    inventario = models.ForeignKey(
        Inventario,
        on_delete=models.PROTECT,
        related_name="movimientos",
        verbose_name=_("inventario"),
    )
    trabajador = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="movimientos_inventario",
        limit_choices_to={"role": "pharmacy_worker"},
        verbose_name=_("trabajador"),
        help_text=_("Trabajador que realizó el movimiento."),
    )
    asignacion = models.ForeignKey(
        AsignacionFarmacia,
        on_delete=models.PROTECT,
        related_name="movimientos_inventario",
        verbose_name=_("asignación"),
        help_text=_("Asignación vigente cuando se realizó el movimiento."),
    )
    cantidad_anterior = models.PositiveIntegerField(
        _("cantidad anterior"),
        validators=[MinValueValidator(0)],
        help_text=_("Existencias antes de la operación."),
    )
    cantidad_nueva = models.PositiveIntegerField(
        _("cantidad nueva"),
        validators=[MinValueValidator(0)],
        help_text=_("Existencias después de la operación."),
    )
    tipo = models.CharField(
        _("tipo de movimiento"),
        max_length=20,
        choices=Tipo.choices,
        db_index=True,
    )
    fecha = models.DateTimeField(
        _("fecha"),
        default=timezone.now,
        editable=False,
        db_index=True,
    )
    observacion = models.TextField(
        _("observación"),
        blank=True,
        help_text=_("Obligatoria para las correcciones de inventario."),
    )

    objects = MovimientoInventarioManager()

    class Meta:
        verbose_name = _("movimiento de inventario")
        verbose_name_plural = _("movimientos de inventario")
        ordering = ("-fecha", "-pk")
        constraints = [
            models.CheckConstraint(
                condition=Q(cantidad_anterior__gte=0),
                name="movimiento_cantidad_anterior_no_negativa",
                violation_error_message=_(
                    "La cantidad anterior no puede ser negativa."
                ),
            ),
            models.CheckConstraint(
                condition=Q(cantidad_nueva__gte=0),
                name="movimiento_cantidad_nueva_no_negativa",
                violation_error_message=_(
                    "La cantidad nueva no puede ser negativa."
                ),
            ),
        ]

    def __str__(self):
        return (
            f"{self.get_tipo_display()}: {self.cantidad_anterior} → "
            f"{self.cantidad_nueva} ({self.inventario})"
        )

    def clean(self):
        """Valida cantidades, tipo de movimiento y contexto laboral."""

        super().clean()
        errores = {}

        self.observacion = (self.observacion or "").strip()

        if self.cantidad_anterior is None:
            errores["cantidad_anterior"] = _(
                "La cantidad anterior es obligatoria."
            )
        elif self.cantidad_anterior < 0:
            errores["cantidad_anterior"] = _(
                "La cantidad anterior no puede ser negativa."
            )

        if self.cantidad_nueva is None:
            errores["cantidad_nueva"] = _("La cantidad nueva es obligatoria.")
        elif self.cantidad_nueva < 0:
            errores["cantidad_nueva"] = _(
                "La cantidad nueva no puede ser negativa."
            )

        self._validar_tipo(errores)
        self._validar_contexto(errores)
        self._validar_inmutabilidad(errores)

        if errores:
            raise ValidationError(errores)

    def _validar_tipo(self, errores):
        """Comprueba la coherencia entre el tipo y las cantidades."""

        if (
            self.cantidad_anterior is None
            or self.cantidad_nueva is None
            or self.cantidad_anterior < 0
            or self.cantidad_nueva < 0
        ):
            return

        if self.tipo == self.Tipo.REGISTRO_INICIAL:
            if self.cantidad_anterior != 0:
                errores["cantidad_anterior"] = _(
                    "El registro inicial debe partir de una cantidad anterior "
                    "igual a cero."
                )
            return

        if self.tipo not in (
            self.Tipo.ENTRADA,
            self.Tipo.SALIDA,
            self.Tipo.CORRECCION,
        ):
            return

        if self.cantidad_nueva == self.cantidad_anterior:
            errores["cantidad_nueva"] = _(
                "El movimiento debe cambiar la cantidad; no se registran "
                "movimientos sin efecto."
            )
        elif (
            self.tipo == self.Tipo.ENTRADA
            and self.cantidad_nueva < self.cantidad_anterior
        ):
            errores["cantidad_nueva"] = _(
                "Una entrada debe aumentar la cantidad."
            )
        elif (
            self.tipo == self.Tipo.SALIDA
            and self.cantidad_nueva > self.cantidad_anterior
        ):
            errores["cantidad_nueva"] = _(
                "Una salida debe disminuir la cantidad."
            )

        if self.tipo == self.Tipo.CORRECCION and not self.observacion:
            errores["observacion"] = _(
                "Indique el motivo de la corrección de inventario."
            )

    def _validar_contexto(self, errores):
        """Comprueba el inventario y la asignación laboral."""

        if self.inventario_id is None:
            errores["inventario"] = _("El inventario es obligatorio.")
            farmacia = None
        else:
            farmacia = self.inventario.farmacia

        trabajador = self.trabajador if self.trabajador_id else None
        asignacion = self.asignacion if self.asignacion_id else None

        errores.update(
            errores_contexto_laboral(trabajador, asignacion, farmacia)
        )

    def _validar_inmutabilidad(self, errores):
        """Impide cambiar un movimiento que ya está guardado."""

        if self._state.adding or self.pk is None:
            return

        original = (
            type(self)
            .objects.filter(pk=self.pk)
            .values(
                "inventario_id",
                "trabajador_id",
                "asignacion_id",
                "cantidad_anterior",
                "cantidad_nueva",
                "tipo",
                "fecha",
                "observacion",
            )
            .first()
        )
        if original is None:
            return

        mensaje = _(
            "Los movimientos de inventario son inmutables: forman parte del "
            "historial."
        )
        for campo, anterior, actual in (
            ("inventario", original["inventario_id"], self.inventario_id),
            ("trabajador", original["trabajador_id"], self.trabajador_id),
            ("asignacion", original["asignacion_id"], self.asignacion_id),
            (
                "cantidad_anterior",
                original["cantidad_anterior"],
                self.cantidad_anterior,
            ),
            (
                "cantidad_nueva",
                original["cantidad_nueva"],
                self.cantidad_nueva,
            ),
            ("tipo", original["tipo"], self.tipo),
            ("fecha", original["fecha"], self.fecha),
            ("observacion", original["observacion"], self.observacion),
        ):
            if anterior != actual:
                errores[campo] = mensaje

    def save(self, *args, **kwargs):
        """Crea el movimiento y rechaza cualquier modificación posterior."""

        if not self._state.adding and self.pk is not None:
            raise ValidationError(
                _(
                    "Los movimientos de inventario son inmutables: no pueden "
                    "modificarse después de guardados."
                )
            )
        self.full_clean()
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        """Impide eliminar el movimiento, incluso desde el flujo ordinario."""

        raise ProtectedError(
            _(
                "Los movimientos de inventario forman parte del historial y no "
                "pueden eliminarse."
            ),
            [self],
        )


class OperacionInventario(models.Model):
    """Registro persistente de una operación de inventario idempotente.

    Guarda únicamente hashes: la clave de idempotencia y una huella del contenido
    de la operación. La clave en claro solo existe en el formulario y en la
    petición; en la base de datos queda ``clave_hash``. La restricción de
    unicidad de ese campo es la que impide aplicar dos veces una misma clave,
    incluso con peticiones concurrentes.

    El registro se crea dentro de la misma transacción que la operación: si
    esta se revierte, la clave queda libre para un reintento seguro.
    """

    class Tipo(models.TextChoices):
        REGISTRO_INICIAL = (
            "registro_inicial",
            _("Registro inicial"),
        )
        ENTRADA = ("entrada", _("Entrada"))
        SALIDA = ("salida", _("Salida"))
        CORRECCION = ("correccion", _("Corrección de inventario"))

    clave_hash = models.CharField(
        _("hash de la clave de idempotencia"),
        max_length=64,
        unique=True,
        editable=False,
    )
    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="operaciones_inventario",
        verbose_name=_("usuario que ejecutó la operación"),
    )
    tipo = models.CharField(
        _("tipo de operación"),
        max_length=20,
        choices=Tipo.choices,
    )
    contenido_hash = models.CharField(
        _("hash del contenido de la operación"),
        max_length=64,
        editable=False,
    )
    resultado_tipo = models.CharField(
        _("tipo de resultado"),
        max_length=32,
        blank=True,
    )
    resultado_id = models.BigIntegerField(
        _("identificador del resultado"),
        null=True,
        blank=True,
    )
    creado_en = models.DateTimeField(
        _("fecha de creación"),
        default=timezone.now,
        editable=False,
    )

    class Meta:
        verbose_name = _("operación de inventario")
        verbose_name_plural = _("operaciones de inventario")
        ordering = ("-creado_en", "-pk")
        indexes = [
            models.Index(
                fields=["usuario", "creado_en"],
                name="inv_operacion_usuario_idx",
            ),
            models.Index(
                fields=["tipo", "creado_en"],
                name="inv_operacion_tipo_idx",
            ),
        ]

    def __str__(self):
        return f"{self.get_tipo_display()} · {self.creado_en:%d/%m/%Y %H:%M}"
