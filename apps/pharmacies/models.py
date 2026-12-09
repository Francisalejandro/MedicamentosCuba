"""Modelos de la aplicación pharmacies.

La aplicación define la estructura territorial y las farmacias:

- ``Provincia``: división territorial de primer nivel.
- ``Municipio``: división territorial que pertenece a una provincia.
- ``Farmacia``: establecimiento que pertenece a un municipio. La provincia no
  se almacena en la farmacia: se obtiene a través de su municipio.
- ``AsignacionFarmacia``: historial laboral que relaciona a un trabajador con
  una farmacia. Una asignación está activa mientras ``fecha_fin`` sea nula.

Reglas del historial
--------------------
Un trabajador solo puede tener una asignación activa a la vez. Al trasladarse
o causar baja, la asignación se cierra estableciendo ``fecha_fin``; nunca se
elimina. Las asignaciones cerradas constituyen el historial y las protege
``delete()``. Las claves foráneas usan ``PROTECT`` para que no se puedan borrar
trabajadores, farmacias, municipios ni provincias mientras tengan registros
asociados.

``AsignacionFarmacia`` no guarda un campo ``activa``: esa condición se deriva
de ``fecha_fin`` para evitar estados contradictorios.
"""

from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import (
    MaxValueValidator,
    MinValueValidator,
    RegexValidator,
)
from django.db import models
from django.db.models import F, Q
from django.db.models.deletion import ProtectedError
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from .normalizacion import normalizar_espacios, normalizar_nombre

_CODIGO_PROVINCIA = RegexValidator(
    r"^\d{2}$",
    _("El código territorial debe tener exactamente dos dígitos."),
)
_CODIGO_MUNICIPIO = RegexValidator(
    r"^\d{4}$",
    _("El código territorial debe tener exactamente cuatro dígitos."),
)


class TerritorioQuerySet(models.QuerySet):
    """Mantiene la clave normalizada en creación y actualización.

    ``save()`` calcula ``nombre_normalizado``, pero ``bulk_create()``,
    ``bulk_update()`` y ``update()`` no pasan por él. Este queryset evita que
    la clave quede desincronizada cuando se usan esas vías.
    """

    def _preparar(self, objeto):
        objeto.nombre = normalizar_espacios(objeto.nombre)
        objeto.nombre_normalizado = normalizar_nombre(objeto.nombre)
        return objeto

    def bulk_create(self, objs, *args, **kwargs):
        return super().bulk_create(
            [self._preparar(objeto) for objeto in objs], *args, **kwargs
        )

    def bulk_update(self, objs, fields, *args, **kwargs):
        for objeto in objs:
            self._preparar(objeto)
        if "nombre" in fields and "nombre_normalizado" not in fields:
            fields = [*fields, "nombre_normalizado"]
        return super().bulk_update(objs, fields, *args, **kwargs)

    def update(self, **kwargs):
        """Recalcula la clave normalizada cuando se actualiza el nombre.

        No se admite escribir ``nombre_normalizado`` directamente ni usar una
        expresión para ``nombre``: en ambos casos la clave podría quedar
        desincronizada.
        """
        if "nombre_normalizado" in kwargs:
            raise ValidationError(
                _(
                    "«nombre_normalizado» se calcula automáticamente a partir "
                    "de «nombre» y no puede actualizarse directamente."
                )
            )
        if "nombre" in kwargs:
            valor = kwargs["nombre"]
            if not isinstance(valor, str):
                raise ValidationError(
                    _(
                        "Solo se admite un texto literal al actualizar «nombre»: "
                        "las expresiones no permiten recalcular la clave "
                        "normalizada."
                    )
                )
            texto = normalizar_espacios(valor)
            if not texto:
                raise ValidationError(
                    {"nombre": _("El nombre es obligatorio.")}
                )
            kwargs["nombre"] = texto
            kwargs["nombre_normalizado"] = normalizar_nombre(texto)
        return super().update(**kwargs)


class Provincia(models.Model):
    """División territorial de primer nivel.

    El código es el identificador oficial del CoDPA. La provincia ``40`` es el
    Municipio Especial Isla de la Juventud y se distingue con ``tipo``.

    No se cargan datos territoriales en esta fase: el catálogo se llena en una
    etapa posterior y con autorización independiente.
    """

    class Tipo(models.TextChoices):
        PROVINCIA = "provincia", _("Provincia")
        MUNICIPIO_ESPECIAL = "municipio_especial", _("Municipio especial")

    codigo = models.CharField(
        _("código CoDPA"),
        max_length=2,
        unique=True,
        validators=[_CODIGO_PROVINCIA],
        help_text=_(
            "Código oficial de dos dígitos del CoDPA. El código 40 corresponde "
            "al Municipio Especial Isla de la Juventud."
        ),
    )
    nombre = models.CharField(_("nombre"), max_length=120, unique=True)
    nombre_normalizado = models.CharField(
        _("nombre normalizado"),
        max_length=120,
        unique=True,
        editable=False,
        help_text=_("Clave de búsqueda sin tildes ni distinción de mayúsculas."),
    )
    tipo = models.CharField(
        _("tipo"),
        max_length=20,
        choices=Tipo.choices,
        default=Tipo.PROVINCIA,
        help_text=_(
            "Se deriva del código: el código 40 es un municipio especial."
        ),
    )
    habilitado = models.BooleanField(
        _("habilitado"),
        default=True,
        help_text=_(
            "Las divisiones deshabilitadas se conservan, pero no se ofrecen "
            "para registros nuevos."
        ),
    )

    objects = TerritorioQuerySet.as_manager()

    class Meta:
        verbose_name = _("provincia")
        verbose_name_plural = _("provincias")
        ordering = ("nombre",)
        constraints = [
            models.CheckConstraint(
                condition=Q(codigo__regex=r"^\d{2}$"),
                name="provincia_codigo_dos_digitos",
                violation_error_message=_(
                    "El código de la provincia debe tener dos dígitos."
                ),
            ),
            models.CheckConstraint(
                condition=~Q(tipo="municipio_especial") | Q(codigo="40"),
                name="provincia_especial_codigo_40",
                violation_error_message=_(
                    "Solo el código 40 puede ser un municipio especial."
                ),
            ),
            models.CheckConstraint(
                condition=~Q(codigo="40") | Q(tipo="municipio_especial"),
                name="provincia_codigo_40_especial",
                violation_error_message=_(
                    "El código 40 debe registrarse como municipio especial."
                ),
            ),
        ]

    def __str__(self):
        return self.nombre

    def clean(self):
        """Normaliza el nombre y valida la coherencia del código y el tipo."""
        super().clean()

        if self.nombre is not None:
            self.nombre = normalizar_espacios(self.nombre)
            if not self.nombre:
                raise ValidationError(
                    {"nombre": _("El nombre de la provincia es obligatorio.")}
                )

        if self.codigo is not None:
            self.codigo = str(self.codigo).strip()
            if not self.codigo:
                raise ValidationError(
                    {"codigo": _("El código de la provincia es obligatorio.")}
                )
            # El tipo es una consecuencia del código: solo la división 40 es
            # un municipio especial. Se deriva siempre para que no pueda quedar
            # incoherente con el código.
            self.tipo = (
                self.Tipo.MUNICIPIO_ESPECIAL
                if self.codigo == "40"
                else self.Tipo.PROVINCIA
            )

    def save(self, *args, **kwargs):
        """Calcula la clave normalizada y valida antes de guardar."""
        self.nombre = normalizar_espacios(self.nombre)
        self.nombre_normalizado = normalizar_nombre(self.nombre)
        update_fields = kwargs.get("update_fields")
        if update_fields is not None and "nombre" in update_fields:
            kwargs["update_fields"] = set(update_fields) | {
                "nombre_normalizado"
            }
        self.full_clean()
        return super().save(*args, **kwargs)


class Municipio(models.Model):
    """División territorial que pertenece a una sola provincia.

    Un municipio puede tener muchas farmacias. Su nombre solo es único dentro
    de su provincia, de modo que dos provincias pueden tener un municipio con
    el mismo nombre.

    El código CoDPA tiene cuatro dígitos: los dos primeros coinciden con el
    código de su provincia. El municipio especial Isla de la Juventud usa
    ``4001`` y pertenece a la división ``40``.
    """

    codigo = models.CharField(
        _("código CoDPA"),
        max_length=4,
        unique=True,
        validators=[_CODIGO_MUNICIPIO],
        help_text=_(
            "Código oficial de cuatro dígitos. Los dos primeros coinciden con "
            "el código de la provincia."
        ),
    )
    nombre = models.CharField(_("nombre"), max_length=120)
    nombre_normalizado = models.CharField(
        _("nombre normalizado"),
        max_length=120,
        editable=False,
        help_text=_("Clave de búsqueda sin tildes ni distinción de mayúsculas."),
    )
    provincia = models.ForeignKey(
        Provincia,
        on_delete=models.PROTECT,
        related_name="municipios",
        verbose_name=_("provincia"),
    )

    objects = TerritorioQuerySet.as_manager()

    class Meta:
        verbose_name = _("municipio")
        verbose_name_plural = _("municipios")
        ordering = ("provincia__nombre", "nombre")
        constraints = [
            models.UniqueConstraint(
                fields=("nombre", "provincia"),
                name="municipio_unico_por_provincia",
                violation_error_message=_(
                    "Ya existe un municipio con ese nombre en la provincia."
                ),
            ),
            models.UniqueConstraint(
                fields=("nombre_normalizado", "provincia"),
                name="municipio_normalizado_unico_por_provincia",
                violation_error_message=_(
                    "Ya existe un municipio con ese nombre normalizado en la "
                    "provincia."
                ),
            ),
            models.CheckConstraint(
                condition=Q(codigo__regex=r"^\d{4}$"),
                name="municipio_codigo_cuatro_digitos",
                violation_error_message=_(
                    "El código del municipio debe tener cuatro dígitos."
                ),
            ),
        ]

    def __str__(self):
        return f"{self.nombre} ({self.provincia})"

    def clean(self):
        """Normaliza el nombre y valida el código contra su provincia."""
        super().clean()

        if self.nombre is not None:
            self.nombre = normalizar_espacios(self.nombre)
            if not self.nombre:
                raise ValidationError(
                    {"nombre": _("El nombre del municipio es obligatorio.")}
                )

        if self.codigo is not None:
            self.codigo = str(self.codigo).strip()
            if not self.codigo:
                raise ValidationError(
                    {"codigo": _("El código del municipio es obligatorio.")}
                )
            self._validar_codigo_territorial()

    def _validar_codigo_territorial(self):
        """Comprueba el prefijo provincial y el caso del municipio especial."""
        provincia = self.provincia if self.provincia_id else None
        if provincia is None or provincia.pk is None:
            return
        codigo_provincia = getattr(provincia, "codigo", None)
        if not codigo_provincia:
            raise ValidationError(
                {
                    "codigo": _(
                        "La provincia debe tener código antes de asignar "
                        "códigos a sus municipios."
                    )
                }
            )
        if self.codigo[:2] != codigo_provincia:
            raise ValidationError(
                {
                    "codigo": _(
                        "Los dos primeros dígitos del municipio deben coincidir "
                        "con el código de su provincia."
                    )
                }
            )
        if codigo_provincia == "40" and self.codigo != "4001":
            raise ValidationError(
                {
                    "codigo": _(
                        "El municipio especial Isla de la Juventud debe usar el "
                        "código 4001."
                    )
                }
            )

    def save(self, *args, **kwargs):
        """Calcula la clave normalizada y valida antes de guardar."""
        self.nombre = normalizar_espacios(self.nombre)
        self.nombre_normalizado = normalizar_nombre(self.nombre)
        update_fields = kwargs.get("update_fields")
        if update_fields is not None and "nombre" in update_fields:
            kwargs["update_fields"] = set(update_fields) | {
                "nombre_normalizado"
            }
        self.full_clean()
        return super().save(*args, **kwargs)


class Farmacia(models.Model):
    """Farmacia del país.

    La farmacia pertenece a un municipio y, a través de él, a una provincia.
    La provincia no se duplica como campo: se obtiene con la propiedad
    ``provincia`` o navegando por ``municipio.provincia``.

    Las asignaciones laborales usan ``PROTECT``: una farmacia con historial no
    puede eliminarse. Los futuros movimientos de inventario deberán usar el
    mismo criterio.
    """

    class Estado(models.TextChoices):
        ACTIVA = "activa", _("Activa")
        SUSPENDIDA = "suspendida", _("Suspendida")

    codigo = models.CharField(
        _("código interno"),
        max_length=30,
        unique=True,
        help_text=_("Identificador único de la farmacia en la plataforma."),
    )
    nombre = models.CharField(_("nombre"), max_length=200)
    municipio = models.ForeignKey(
        Municipio,
        on_delete=models.PROTECT,
        related_name="farmacias",
        verbose_name=_("municipio"),
    )
    direccion = models.CharField(_("dirección"), max_length=255)
    punto_referencia = models.CharField(
        _("punto de referencia"),
        max_length=255,
        blank=True,
        help_text=_("Dato opcional para facilitar la localización."),
    )
    latitud = models.DecimalField(
        _("latitud"),
        max_digits=9,
        decimal_places=6,
        null=True,
        blank=True,
        validators=[
            MinValueValidator(Decimal("-90")),
            MaxValueValidator(Decimal("90")),
        ],
    )
    longitud = models.DecimalField(
        _("longitud"),
        max_digits=9,
        decimal_places=6,
        null=True,
        blank=True,
        validators=[
            MinValueValidator(Decimal("-180")),
            MaxValueValidator(Decimal("180")),
        ],
    )
    telefono = models.CharField(_("teléfono"), max_length=30, blank=True)
    estado = models.CharField(
        _("estado"),
        max_length=20,
        choices=Estado.choices,
        default=Estado.ACTIVA,
    )
    fecha_registro = models.DateField(
        _("fecha de registro"),
        default=timezone.localdate,
        editable=False,
        help_text=_("Fecha en que la farmacia se incorpora a la plataforma."),
    )

    class Meta:
        verbose_name = _("farmacia")
        verbose_name_plural = _("farmacias")
        ordering = ("nombre",)
        constraints = [
            models.CheckConstraint(
                condition=Q(estado__in=["activa", "suspendida"]),
                name="farmacia_estado_valido",
                violation_error_message=_(
                    "El estado de la farmacia debe ser «activa» o «suspendida»."
                ),
            ),
        ]

    def __str__(self):
        if self.codigo:
            return f"{self.nombre} ({self.codigo})"
        return self.nombre

    @property
    def provincia(self):
        """Provincia de la farmacia, obtenida a través de su municipio."""
        if self.municipio_id is None:
            return None
        return self.municipio.provincia

    @property
    def activa(self) -> bool:
        """Indica si la farmacia está activa (no suspendida)."""
        return self.estado == self.Estado.ACTIVA

    def clean(self):
        """Valida las coordenadas y normaliza los textos.

        La latitud y la longitud son opcionales, pero deben proporcionarse
        juntas o dejarse ambas vacías. Los rangos los comprueban los validadores
        de cada campo al ejecutar ``full_clean()``.
        """
        super().clean()

        if self.codigo is not None:
            self.codigo = self.codigo.strip()
            if not self.codigo:
                raise ValidationError(
                    {"codigo": _("El código interno es obligatorio.")}
                )
        if self.nombre is not None:
            self.nombre = self.nombre.strip()
            if not self.nombre:
                raise ValidationError(
                    {"nombre": _("El nombre de la farmacia es obligatorio.")}
                )
        if self.direccion is not None:
            self.direccion = self.direccion.strip()
            if not self.direccion:
                raise ValidationError(
                    {"direccion": _("La dirección es obligatoria.")}
                )
        if self.punto_referencia:
            self.punto_referencia = self.punto_referencia.strip()
        if self.telefono:
            self.telefono = self.telefono.strip()

        if (self.latitud is None) != (self.longitud is None):
            mensaje = _(
                "Indique la latitud y la longitud juntas, o deje ambas vacías."
            )
            raise ValidationError({"latitud": mensaje, "longitud": mensaje})

    def save(self, *args, **kwargs):
        """Valida siempre antes de guardar.

        Se llama a ``full_clean()`` para que los rangos de coordenadas y la
        presencia conjunta se cumplan también cuando la farmacia se crea por
        código. ``bulk_create()`` y las actualizaciones masivas no pasan por
        aquí; las restricciones de base de datos siguen protegiendo la
        unicidad.
        """
        self.full_clean()
        return super().save(*args, **kwargs)


class AsignacionFarmaciaQuerySet(models.QuerySet):
    """Consultas habituales sobre el historial de asignaciones."""

    def activas(self):
        """Asignaciones abiertas (``fecha_fin`` nula)."""
        return self.filter(fecha_fin__isnull=True)

    def historicas(self):
        """Asignaciones cerradas, que forman parte del historial laboral."""
        return self.filter(fecha_fin__isnull=False)

    def de_trabajador(self, trabajador):
        """Asignaciones de un trabajador concreto."""
        return self.filter(trabajador=trabajador)

    def delete(self):
        """Impide el borrado masivo de asignaciones históricas.

        ``AsignacionFarmacia.delete()`` protege el borrado individual; este
        método cubre ``QuerySet.delete()``, que no pasa por el modelo. Las
        asignaciones activas sí pueden eliminarse para corregir un error.
        """
        historicas = self.filter(fecha_fin__isnull=False)
        if historicas.exists():
            raise ProtectedError(
                _(
                    "Las asignaciones históricas no pueden eliminarse: forman "
                    "parte del historial laboral."
                ),
                list(historicas),
            )
        return super().delete()


class AsignacionFarmaciaManager(
    models.Manager.from_queryset(AsignacionFarmaciaQuerySet)
):
    """Manager con accesos directos al historial de un trabajador.

    Hereda de ``from_queryset()`` para exponer también ``activas()``,
    ``historicas()`` y ``de_trabajador()`` directamente en ``objects``.
    """

    def activa_de(self, trabajador):
        """Devuelve la asignación activa del trabajador, o ``None``."""
        return self.get_queryset().activas().filter(trabajador=trabajador).first()


class AsignacionFarmacia(models.Model):
    """Relación laboral entre un trabajador de farmacia y una farmacia.

    ``fecha_fin`` nula significa que la asignación sigue vigente. Para cerrarla
    se usa ``cerrar()``, que conserva el registro. No se permite que un
    trabajador tenga dos asignaciones activas simultáneamente: lo validan
    ``clean()`` y una restricción única parcial de la base de datos. Una cuenta
    inactiva tampoco puede mantener una asignación activa.

    Las asignaciones cerradas son inmutables: no admiten cambios ordinarios de
    trabajador, farmacia, fecha de inicio ni fecha de fin. Cualquier corrección
    histórica requiere un procedimiento administrativo controlado.
    """

    trabajador = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="asignaciones_farmacia",
        limit_choices_to={"role": "pharmacy_worker"},
        verbose_name=_("trabajador"),
        help_text=_("Solo puede ser una cuenta con rol de trabajador de farmacia."),
    )
    farmacia = models.ForeignKey(
        Farmacia,
        on_delete=models.PROTECT,
        related_name="asignaciones",
        verbose_name=_("farmacia"),
    )
    fecha_inicio = models.DateField(_("fecha de inicio"))
    fecha_fin = models.DateField(
        _("fecha de fin"),
        null=True,
        blank=True,
        help_text=_("Vacía mientras la asignación esté activa."),
    )

    objects = AsignacionFarmaciaManager()

    class Meta:
        verbose_name = _("asignación de farmacia")
        verbose_name_plural = _("asignaciones de farmacia")
        ordering = ("-fecha_inicio", "-pk")
        constraints = [
            # Solo puede existir una fila abierta por trabajador. Al ser una
            # restricción parcial, las asignaciones cerradas no compiten entre
            # sí y el historial puede crecer sin límite.
            models.UniqueConstraint(
                fields=("trabajador",),
                condition=Q(fecha_fin__isnull=True),
                name="asignacion_activa_unica",
                violation_error_message=_(
                    "El trabajador ya tiene una asignación activa."
                ),
            ),
            # Una asignación no puede terminar antes de empezar. Se permite la
            # misma fecha (contratación y baja el mismo día).
            models.CheckConstraint(
                condition=Q(fecha_fin__isnull=True)
                | Q(fecha_fin__gte=F("fecha_inicio")),
                name="asignacion_fechas_coherentes",
                violation_error_message=_(
                    "La fecha de fin no puede ser anterior a la fecha de inicio."
                ),
            ),
        ]

    def __str__(self):
        fin = self.fecha_fin.isoformat() if self.fecha_fin else "actual"
        return (
            f"{self.trabajador} en {self.farmacia} "
            f"({self.fecha_inicio.isoformat()} – {fin})"
        )

    @property
    def activa(self) -> bool:
        """Indica si la asignación sigue vigente (``fecha_fin`` nula)."""
        return self.fecha_fin is None

    def clean(self):
        """Valida rol, actividad, fechas, unicidad activa e inmutabilidad.

        La restricción de base de datos impide dos asignaciones activas, pero
        esta validación produce un error comprensible antes de llegar a ella.
        También comprueba el rol y la actividad, que no pueden expresarse como
        restricciones de tabla porque viven en ``accounts.User``. Por último,
        impide modificar una asignación ya cerrada.
        """
        super().clean()

        if (
            self.fecha_inicio is not None
            and self.fecha_fin is not None
            and self.fecha_fin < self.fecha_inicio
        ):
            raise ValidationError(
                {
                    "fecha_fin": _(
                        "La fecha de fin no puede ser anterior a la fecha de inicio."
                    )
                }
            )

        if self.trabajador_id is None:
            return

        if not self.trabajador.is_pharmacy_worker:
            raise ValidationError(
                {
                    "trabajador": _(
                        "Solo las cuentas con rol de trabajador de farmacia pueden "
                        "tener asignaciones."
                    )
                }
            )

        if self.fecha_fin is None and not self.trabajador.is_active:
            raise ValidationError(
                {
                    "trabajador": _(
                        "Un trabajador inactivo no puede mantener una asignación "
                        "activa. Cierre la asignación antes de desactivar la cuenta."
                    )
                }
            )

        if self.fecha_fin is None:
            conflicto = type(self).objects.filter(
                trabajador_id=self.trabajador_id,
                fecha_fin__isnull=True,
            )
            if self.pk is not None:
                conflicto = conflicto.exclude(pk=self.pk)
            if conflicto.exists():
                raise ValidationError(
                    {
                        "trabajador": _(
                            "El trabajador ya tiene una asignación activa. Cierre "
                            "la asignación anterior antes de crear una nueva."
                        )
                    }
                )

        self._validar_inmutabilidad_historica()

    def _validar_inmutabilidad_historica(self) -> None:
        """Impide modificar una asignación que ya está cerrada.

        Se comparan los cuatro campos que definen el registro histórico. La
        comprobación se salta en objetos nuevos o construidos en memoria: solo
        aplica a instancias cargadas de la base de datos.
        """
        if self._state.adding or self.pk is None:
            return

        original = (
            type(self)
            .objects.filter(pk=self.pk)
            .values("trabajador_id", "farmacia_id", "fecha_inicio", "fecha_fin")
            .first()
        )
        if original is None or original["fecha_fin"] is None:
            return

        mensaje = _(
            "Una asignación cerrada es inmutable. El historial solo puede "
            "corregirse mediante un procedimiento administrativo controlado."
        )
        errores = {}
        for campo, anterior, actual in (
            ("trabajador", original["trabajador_id"], self.trabajador_id),
            ("farmacia", original["farmacia_id"], self.farmacia_id),
            ("fecha_inicio", original["fecha_inicio"], self.fecha_inicio),
            ("fecha_fin", original["fecha_fin"], self.fecha_fin),
        ):
            if anterior != actual:
                errores[campo] = mensaje

        if errores:
            raise ValidationError(errores)

    def save(self, *args, **kwargs):
        """Valida siempre antes de guardar.

        Se llama a ``full_clean()`` para que la regla del rol y la unicidad
        activa se cumplan también cuando se crea una asignación por código, no
        solo desde un formulario. ``bulk_create()`` y las actualizaciones
        masivas no pasan por aquí; la unicidad activa y las fechas siguen
        protegidas por las restricciones de base de datos.
        """
        self.full_clean()
        return super().save(*args, **kwargs)

    def cerrar(self, fecha_fin=None):
        """Cierra la asignación sin borrarla y conserva el historial.

        Si no se indica fecha, se usa la fecha local actual. La asignación debe
        estar activa; una asignación ya cerrada no se modifica.
        """
        if not self.activa:
            raise ValidationError(
                _("La asignación ya está cerrada; forma parte del historial.")
            )

        self.fecha_fin = fecha_fin or timezone.localdate()
        self.save(update_fields=["fecha_fin"])
        return self

    def delete(self, *args, **kwargs):
        """Impide eliminar asignaciones cerradas.

        El historial laboral no debe perderse. Una asignación activa puede
        eliminarse únicamente para corregir un registro erróneo; el flujo
        normal es cerrarla con ``cerrar()``. ``QuerySet.delete()`` no pasa por
        este método, por lo que la protección no es absoluta (ver informe).
        """
        if self.fecha_fin is not None:
            raise ProtectedError(
                _(
                    "Las asignaciones históricas no pueden eliminarse: forman "
                    "parte del historial laboral."
                ),
                [self],
            )
        return super().delete(*args, **kwargs)
