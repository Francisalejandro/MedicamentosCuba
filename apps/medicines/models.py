"""Modelos de la aplicación medicines.

El catálogo general lo gestiona únicamente el administrador de plataforma. Los
trabajadores de farmacia no modifican el catálogo: cuando detectan un
medicamento ausente presentan una ``SolicitudMedicamento``, que el
administrador revisa.

Identidad de un medicamento
---------------------------
Un medicamento se identifica por la combinación de ``nombre``,
``principio_activo``, ``concentracion`` y ``presentacion``. Esa combinación es
única para evitar duplicados evidentes, pero permite registrar el mismo
principio activo en concentraciones o presentaciones diferentes. No se
implementan equivalencias farmacológicas ni se decide si dos nombres
comerciales distintos representan el mismo producto.

Las solicitudes revisadas forman parte del historial: no se eliminan y no
admiten cambios ordinarios. La aprobación crea el medicamento y enlaza ambos
registros dentro de una transacción.
"""

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator
from django.db import models, transaction
from django.db.models import ProtectedError, Q
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.audit.models import RegistroAuditoria
from apps.audit.services import registrar_auditoria
from apps.pharmacies.models import AsignacionFarmacia, Farmacia

from .normalizacion import normalizar_espacios, normalizar_nombre


_validador_cup = RegexValidator(
    r"^\d{14}$",
    _("El código CUP debe tener exactamente catorce dígitos."),
)


def _normalizar_clave(valor: str | None) -> str:
    """Clave estable para comparar nombres (sin tildes, preservando ñ)."""
    return normalizar_nombre(valor)


class PrincipioActivoQuerySet(models.QuerySet):
    """Mantiene la clave normalizada también en escrituras masivas."""

    def _preparar(self, objeto):
        objeto.nombre = normalizar_espacios(objeto.nombre)
        objeto.nombre_normalizado = _normalizar_clave(objeto.nombre)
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

        No se admite escribir ``nombre_normalizado`` por separado ni usar
        expresiones para ``nombre``: en ambos casos la clave podría quedar
        desincronizada, así que se rechaza la operación de forma explícita.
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
                    {"nombre": _("El nombre del principio activo es obligatorio.")}
                )
            kwargs["nombre"] = texto
            # La restricción UNIQUE de la base de datos impide duplicados; el
            # chequeo previo en Python sería insuficiente ante concurrencia.
            kwargs["nombre_normalizado"] = _normalizar_clave(texto)
            # ``auto_now`` no se aplica en ``QuerySet.update()``.
            kwargs.setdefault("fecha_actualizacion", timezone.now())

        return super().update(**kwargs)


class PrincipioActivo(models.Model):
    """Catálogo reutilizable de sustancias activas de los medicamentos."""

    nombre = models.CharField(
        _("nombre"),
        max_length=200,
        unique=True,
    )
    nombre_normalizado = models.CharField(
        _("nombre normalizado"),
        max_length=200,
        unique=True,
        editable=False,
        help_text=_("Clave casefold del nombre, sin espacios sobrantes."),
    )
    habilitado = models.BooleanField(
        _("habilitado"),
        default=True,
        db_index=True,
        help_text=_(
            "Los principios deshabilitados no se ofrecen al registrar "
            "medicamentos nuevos, pero se conservan en el historial."
        ),
    )
    fecha_creacion = models.DateTimeField(
        _("fecha de creación"),
        default=timezone.now,
        editable=False,
    )
    fecha_actualizacion = models.DateTimeField(
        _("fecha de última actualización"),
        auto_now=True,
        editable=False,
    )

    objects = PrincipioActivoQuerySet.as_manager()

    class Meta:
        verbose_name = _("principio activo")
        verbose_name_plural = _("principios activos")
        ordering = ("nombre",)

    def __str__(self):
        return self.nombre

    def clean(self):
        super().clean()
        self.nombre = normalizar_espacios(self.nombre)
        self.nombre_normalizado = _normalizar_clave(self.nombre)
        if not self.nombre:
            raise ValidationError(
                {"nombre": _("El nombre del principio activo es obligatorio.")}
            )
        duplicado = PrincipioActivo.objects.filter(
            nombre_normalizado=self.nombre_normalizado
        )
        if self.pk:
            duplicado = duplicado.exclude(pk=self.pk)
        if duplicado.exists():
            raise ValidationError(
                {"nombre": _("Ya existe un principio activo con ese nombre.")}
            )

    def save(self, *args, **kwargs):
        self.full_clean()
        update_fields = kwargs.get("update_fields")
        if update_fields is not None and "nombre" in update_fields:
            kwargs["update_fields"] = set(update_fields) | {
                "nombre_normalizado"
            }
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        """Conserva los principios ya utilizados por medicamentos."""
        if self.medicamentos.exists():
            raise ValidationError(
                _(
                    "No se puede eliminar un principio activo que está "
                    "asociado a medicamentos. Deshabilítelo en su lugar."
                )
            )
        return super().delete(*args, **kwargs)


def obtener_o_crear_principio(nombre):
    """Devuelve el principio equivalente por texto normalizado o lo crea."""
    texto = normalizar_espacios(nombre)
    existente = PrincipioActivo.objects.filter(
        nombre_normalizado=texto.casefold()
    ).first()
    if existente is not None:
        return existente
    return PrincipioActivo.objects.create(nombre=texto)


class Medicamento(models.Model):
    """Medicamento del catálogo general.

    ``presentacion`` describe la forma comercial (tabletas, cápsulas, frasco,
    ampollas, blíster, etc.), no una unidad individual de consumo.

    El catálogo solo lo gestiona el administrador de plataforma. Los
    trabajadores proponen medicamentos ausentes mediante
    ``SolicitudMedicamento``.
    """

    codigo_cup = models.CharField(
        _("código CUP"),
        max_length=14,
        null=True,
        blank=True,
        validators=[_validador_cup],
        help_text=_(
            "Código oficial de 14 dígitos del Cuadro Básico de Medicamentos."
        ),
    )
    nombre = models.CharField(_("nombre"), max_length=200)
    nombre_normalizado = models.CharField(
        _("nombre normalizado"),
        max_length=200,
        db_index=True,
        editable=False,
        help_text=_(
            "Clave de búsqueda sin tildes ni distinción de mayúsculas. No es única."
        ),
    )
    principio_activo = models.CharField(_("principio activo"), max_length=200)
    principios_activos = models.ManyToManyField(
        PrincipioActivo,
        through="MedicamentoPrincipio",
        related_name="medicamentos",
        blank=True,
        verbose_name=_("principios activos"),
        help_text=_(
            "Permite representar medicamentos con más de un principio activo."
        ),
    )
    concentracion = models.CharField(
        _("concentración"),
        max_length=100,
        help_text=_("Por ejemplo: 500 mg, 5 mg/5 ml."),
    )
    forma_farmaceutica = models.CharField(
        _("forma farmacéutica"),
        max_length=100,
        null=True,
        blank=True,
        help_text=_("Por ejemplo: tabletas, cápsulas, crema, colirio."),
    )
    presentacion_comercial = models.CharField(
        _("presentación comercial"),
        max_length=100,
        null=True,
        blank=True,
        help_text=_("Recipiente: estuche, frasco, tubo, ampolla, bulbo."),
    )
    contenido_envase = models.CharField(
        _("contenido del envase"),
        max_length=100,
        null=True,
        blank=True,
        help_text=_("Por ejemplo: 20 tabletas, 60 ml, 5 ml."),
    )
    presentacion = models.CharField(
        _("presentación"),
        max_length=100,
        help_text=_("Campo heredado: texto original de presentación."),
    )
    descripcion = models.TextField(_("descripción"), blank=True)
    activo = models.BooleanField(
        _("activo"),
        default=True,
        db_index=True,
        help_text=_("Un medicamento inactivo no se ofrece, pero se conserva."),
    )
    fecha_registro = models.DateField(
        _("fecha de registro"),
        default=timezone.localdate,
        editable=False,
        help_text=_("Fecha en que el medicamento se incorpora al catálogo."),
    )

    class Meta:
        verbose_name = _("medicamento")
        verbose_name_plural = _("medicamentos")
        ordering = ("nombre", "concentracion", "presentacion")
        constraints = [
            models.UniqueConstraint(
                fields=(
                    "nombre",
                    "principio_activo",
                    "concentracion",
                    "presentacion",
                ),
                name="medicamento_identidad_unica",
                violation_error_message=_(
                    "Ya existe un medicamento con el mismo nombre, principio "
                    "activo, concentración y presentación."
                ),
            ),
            models.UniqueConstraint(
                fields=("codigo_cup",),
                condition=Q(codigo_cup__isnull=False),
                name="medicamento_cup_unico",
                violation_error_message=_(
                    "Ya existe un medicamento con ese código CUP."
                ),
            ),
        ]

    def __str__(self):
        return f"{self.nombre} {self.concentracion} ({self.presentacion})"

    def clean(self):
        """Normaliza los textos y exige los campos obligatorios.

        La restricción de unicidad se valida en ``full_clean()``. Se permite
        el mismo principio activo con otra concentración o presentación.
        """
        super().clean()

        obligatorios = {
            "nombre": _("El nombre del medicamento es obligatorio."),
            "principio_activo": _("El principio activo es obligatorio."),
            "concentracion": _("La concentración es obligatoria."),
            "presentacion": _("La presentación es obligatoria."),
        }
        errores = {}
        for campo, mensaje in obligatorios.items():
            valor = normalizar_espacios(getattr(self, campo))
            setattr(self, campo, valor)
            if not valor:
                errores[campo] = mensaje

        if self.descripcion is not None:
            self.descripcion = self.descripcion.strip()

        if self.codigo_cup is not None:
            self.codigo_cup = str(self.codigo_cup).strip()
            if not self.codigo_cup:
                self.codigo_cup = None

        if errores:
            raise ValidationError(errores)

    def save(self, *args, **kwargs):
        """Calcula la clave normalizada y valida antes de guardar."""
        self.nombre = normalizar_espacios(self.nombre)
        self.nombre_normalizado = normalizar_nombre(self.nombre)
        actualizacion = kwargs.get("update_fields")
        if actualizacion is not None and "nombre" in actualizacion:
            kwargs["update_fields"] = set(actualizacion) | {
                "nombre_normalizado"
            }
        self.full_clean()
        return super().save(*args, **kwargs)


class MedicamentoPrincipio(models.Model):
    """Relación estructurada entre un medicamento y sus principios activos.

    ``orden`` y ``concentracion_componente`` son opcionales: solo se completan
    cuando la fuente documental los respalda. No se infieren del identificador
    ni se dividen automáticamente desde la concentración general.
    """

    medicamento = models.ForeignKey(
        Medicamento,
        on_delete=models.CASCADE,
        related_name="principios_detalle",
        verbose_name=_("medicamento"),
    )
    principio_activo = models.ForeignKey(
        PrincipioActivo,
        on_delete=models.PROTECT,
        related_name="medicamentos_detalle",
        db_column="principioactivo_id",
        verbose_name=_("principio activo"),
    )
    orden = models.PositiveSmallIntegerField(
        _("orden"), null=True, blank=True
    )
    concentracion_componente = models.CharField(
        _("concentración del componente"),
        max_length=100,
        null=True,
        blank=True,
    )

    class Meta:
        db_table = "medicines_medicamento_principios_activos"
        verbose_name = _("principio activo del medicamento")
        verbose_name_plural = _("principios activos del medicamento")
        ordering = ("orden", "pk")
        # La tabla ya existe desde la M2M original de 0002 y trae consigo esta
        # restricción única. Se declara con su mismo nombre para que el estado
        # de Django refleje fielmente el esquema real sin crear un índice nuevo.
        constraints = [
            models.UniqueConstraint(
                fields=("medicamento", "principio_activo"),
                name=(
                    "medicines_medicamento_pr_medicamento_id_principio_"
                    "206c39fc_uniq"
                ),
            ),
        ]

    def __str__(self):
        return f"{self.medicamento} — {self.principio_activo}"


class AliasMedicamento(models.Model):
    """Nombre alternativo por el que también se puede buscar un medicamento.

    Puede ser el nombre comercial («Estracip» para Ciproterona +
    Etinilestradiol), un genérico, un sinónimo o una abreviatura validada.
    Reglas:

    - La unicidad es por ``(medicamento, nombre_normalizado)``: el mismo
      medicamento no repite un alias, pero un mismo alias puede pertenecer a
      varios medicamentos válidos. En ese caso se conservan todos y ninguna
      búsqueda puede seleccionar uno arbitrariamente.
    - Un alias no crea equivalencias farmacológicas ni fusiona medicamentos.
    - Se normaliza con la misma clave del catálogo (sin tildes, preservando
      la ñ); el nombre original se conserva intacto.
    - No se infieren alias para completar el catálogo: solo se registran los
      que la fuente documental o el administrador validan expresamente.
    """

    class TipoAlias(models.TextChoices):
        """Denominación del alias dentro del catálogo."""

        COMERCIAL = "comercial", _("Nombre comercial")
        GENERICO = "generico", _("Nombre genérico")
        SINONIMO = "sinonimo", _("Sinónimo")
        ABREVIATURA = "abreviatura", _("Abreviatura")

    class OrigenAlias(models.TextChoices):
        """Procedencia del alias: catálogo oficial o carga manual."""

        CATALOGO = "catalogo", _("Catálogo")
        MANUAL = "manual", _("Manual")

    medicamento = models.ForeignKey(
        Medicamento,
        on_delete=models.CASCADE,
        related_name="alias",
        verbose_name=_("medicamento"),
    )
    nombre = models.CharField(_("nombre"), max_length=200)
    nombre_normalizado = models.CharField(
        _("nombre normalizado"),
        max_length=200,
        editable=False,
        help_text=_(
            "Clave casefold del alias, sin tildes ni espacios sobrantes."
        ),
    )
    tipo = models.CharField(
        _("tipo"),
        max_length=20,
        choices=TipoAlias.choices,
        default=TipoAlias.COMERCIAL,
    )
    origen = models.CharField(
        _("origen"),
        max_length=20,
        choices=OrigenAlias.choices,
        default=OrigenAlias.MANUAL,
    )
    activo = models.BooleanField(
        _("activo"),
        default=True,
        help_text=_("Un alias inactivo deja de ofrecerse en búsquedas."),
    )
    fecha_creacion = models.DateTimeField(
        _("fecha de creación"),
        default=timezone.now,
        editable=False,
    )
    fecha_actualizacion = models.DateTimeField(
        _("fecha de última actualización"),
        auto_now=True,
        editable=False,
    )

    class Meta:
        verbose_name = _("alias de medicamento")
        verbose_name_plural = _("alias de medicamentos")
        ordering = ("nombre", "pk")
        constraints = [
            models.UniqueConstraint(
                fields=("medicamento", "nombre_normalizado"),
                name="alias_medicamento_unico_por_medicamento",
                violation_error_message=_(
                    "El medicamento ya tiene un alias con ese nombre."
                ),
            ),
        ]
        indexes = [
            models.Index(
                fields=("nombre_normalizado",),
                name="alias_medicamento_norm_idx",
            ),
        ]

    def __str__(self):
        return f"{self.nombre} → {self.medicamento}"

    def clean(self):
        """Normaliza el nombre y evita duplicados dentro del medicamento.

        No hay unicidad global: el mismo alias puede pertenecer a varios
        medicamentos válidos y se conservan todos.
        """
        super().clean()
        self.nombre = normalizar_espacios(self.nombre)
        self.nombre_normalizado = normalizar_nombre(self.nombre)
        if not self.nombre:
            raise ValidationError(
                {"nombre": _("El alias es obligatorio.")}
            )
        if self.medicamento_id is None:
            return
        duplicados = AliasMedicamento.objects.filter(
            medicamento_id=self.medicamento_id,
            nombre_normalizado=self.nombre_normalizado,
        )
        if self.pk:
            duplicados = duplicados.exclude(pk=self.pk)
        if duplicados.exists():
            raise ValidationError(
                {"nombre": _("El medicamento ya tiene un alias con ese nombre.")}
            )

    def save(self, *args, **kwargs):
        """Calcula la clave normalizada y valida antes de guardar."""
        self.nombre = normalizar_espacios(self.nombre)
        self.nombre_normalizado = normalizar_nombre(self.nombre)
        actualizacion = kwargs.get("update_fields")
        if actualizacion is not None and "nombre" in actualizacion:
            kwargs["update_fields"] = set(actualizacion) | {
                "nombre_normalizado"
            }
        self.full_clean()
        return super().save(*args, **kwargs)


class FuenteCatalogo(models.Model):
    """Documento oficial del que proceden datos del catálogo."""

    institucion = models.CharField(_("institución"), max_length=200)
    nombre_documento = models.CharField(_("nombre del documento"), max_length=200)
    anio = models.PositiveSmallIntegerField(_("año o edición"), null=True, blank=True)
    url = models.URLField(_("URL de referencia"), blank=True)
    sha256 = models.CharField(_("SHA-256"), max_length=64, blank=True)
    observaciones = models.TextField(_("observaciones"), blank=True)

    class Meta:
        verbose_name = _("fuente del catálogo")
        verbose_name_plural = _("fuentes del catálogo")
        ordering = ("institucion", "nombre_documento")

    def __str__(self):
        return f"{self.nombre_documento} ({self.anio or 's/año'})"


class RegistroProcedenciaMedicamento(models.Model):
    """Procedencia documental y verificación de un medicamento por edición."""

    class Estado(models.TextChoices):
        PENDIENTE = "pendiente", _("Pendiente")
        VERIFICADO = "verificado", _("Verificado")
        RECHAZADO = "rechazado", _("Rechazado")

    class Metodo(models.TextChoices):
        EXTRACCION_TEXTUAL = "extraccion_textual", _("Extracción textual")
        CONTRASTE_DOCUMENTAL = "contraste_documental", _("Contraste documental")
        REVISION_VISUAL = "revision_visual", _("Revisión visual")

    medicamento = models.ForeignKey(
        Medicamento,
        on_delete=models.PROTECT,
        related_name="procedencias",
        verbose_name=_("medicamento"),
    )
    fuente = models.ForeignKey(
        FuenteCatalogo,
        on_delete=models.PROTECT,
        related_name="registros",
        verbose_name=_("fuente"),
    )
    codigo_cup_fuente = models.CharField(
        _("CUP en la fuente"), max_length=14, blank=True
    )
    descripcion_original = models.TextField(_("descripción original"), blank=True)
    pagina_fuente = models.PositiveSmallIntegerField(
        _("página de la fuente"), null=True, blank=True
    )
    estado_verificacion = models.CharField(
        _("estado de verificación"),
        max_length=20,
        choices=Estado.choices,
        default=Estado.PENDIENTE,
        db_index=True,
    )
    metodo_verificacion = models.CharField(
        _("método de verificación"),
        max_length=25,
        choices=Metodo.choices,
        default=Metodo.EXTRACCION_TEXTUAL,
    )
    observaciones = models.TextField(_("observaciones"), blank=True)
    es_edicion_actual = models.BooleanField(
        _("edición de referencia"), default=False
    )
    fecha_incorporacion = models.DateTimeField(
        _("fecha de incorporación"),
        default=timezone.now,
        editable=False,
    )

    class Meta:
        verbose_name = _("procedencia del medicamento")
        verbose_name_plural = _("procedencias de medicamentos")
        ordering = ("-fecha_incorporacion", "-pk")

    def __str__(self):
        return f"{self.medicamento} · {self.fuente}"


class SolicitudMedicamentoQuerySet(models.QuerySet):
    """Consultas habituales sobre las solicitudes de medicamentos."""

    def pendientes(self):
        """Solicitudes que todavía no han sido revisadas."""
        return self.filter(estado=SolicitudMedicamento.Estado.PENDIENTE)

    def revisadas(self):
        """Solicitudes aprobadas o rechazadas, que forman el historial."""
        return self.exclude(estado=SolicitudMedicamento.Estado.PENDIENTE)

    def de_trabajador(self, trabajador):
        """Solicitudes presentadas por un trabajador concreto."""
        return self.filter(trabajador=trabajador)

    def delete(self):
        """Impide el borrado masivo de solicitudes revisadas."""
        revisadas = self.revisadas()
        if revisadas.exists():
            raise ProtectedError(
                _(
                    "Las solicitudes revisadas no pueden eliminarse: forman "
                    "parte del historial."
                ),
                list(revisadas),
            )
        return super().delete()


class SolicitudMedicamentoManager(
    models.Manager.from_queryset(SolicitudMedicamentoQuerySet)
):
    """Manager con accesos directos al historial de solicitudes."""


class SolicitudMedicamento(models.Model):
    """Propuesta de un trabajador para incorporar un medicamento al catálogo.

    Reglas principales:

    - Solo un trabajador de farmacia activo con asignación vigente a la
      farmacia indicada puede presentar la solicitud.
    - Solo un administrador de plataforma activo puede aprobarla o rechazarla.
    - Una solicitud pendiente puede aprobarse o rechazarse una sola vez.
    - La aprobación crea el ``Medicamento`` y lo enlaza en la misma transacción.
    - Las solicitudes revisadas se conservan y no admiten cambios ni borrado.
    """

    class Estado(models.TextChoices):
        PENDIENTE = "pendiente", _("Pendiente")
        APROBADA = "aprobada", _("Aprobada")
        RECHAZADA = "rechazada", _("Rechazada")

    trabajador = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="solicitudes_medicamento",
        limit_choices_to={"role": "pharmacy_worker"},
        verbose_name=_("trabajador"),
        help_text=_("Solo puede ser una cuenta con rol de trabajador de farmacia."),
    )
    farmacia = models.ForeignKey(
        Farmacia,
        on_delete=models.PROTECT,
        related_name="solicitudes_medicamento",
        verbose_name=_("farmacia"),
    )
    nombre = models.CharField(_("nombre"), max_length=200)
    principio_activo = models.CharField(_("principio activo"), max_length=200)
    concentracion = models.CharField(
        _("concentración"),
        max_length=100,
        help_text=_("Por ejemplo: 500 mg, 5 mg/5 ml."),
    )
    presentacion = models.CharField(
        _("presentación"),
        max_length=100,
        help_text=_("Forma comercial: tabletas, cápsulas, frasco, ampollas…"),
    )
    descripcion = models.TextField(_("descripción"), blank=True)
    estado = models.CharField(
        _("estado"),
        max_length=20,
        choices=Estado.choices,
        default=Estado.PENDIENTE,
        db_index=True,
    )
    fecha_solicitud = models.DateTimeField(
        _("fecha de solicitud"),
        default=timezone.now,
        editable=False,
    )
    revisado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="solicitudes_medicamento_revisadas",
        null=True,
        blank=True,
        limit_choices_to={"role": "admin"},
        verbose_name=_("revisado por"),
        help_text=_("Administrador de plataforma que revisó la solicitud."),
    )
    fecha_revision = models.DateTimeField(
        _("fecha de revisión"),
        null=True,
        blank=True,
        editable=False,
    )
    observacion_revision = models.TextField(
        _("observación de la revisión"),
        blank=True,
        help_text=_(
            "Obligatoria para rechazar. Escríbala antes de usar la acción de "
            "rechazo."
        ),
    )
    medicamento = models.ForeignKey(
        Medicamento,
        on_delete=models.PROTECT,
        related_name="solicitudes_origen",
        null=True,
        blank=True,
        verbose_name=_("medicamento"),
        help_text=_("Medicamento creado al aprobar la solicitud."),
    )

    objects = SolicitudMedicamentoManager()

    class Meta:
        verbose_name = _("solicitud de medicamento")
        verbose_name_plural = _("solicitudes de medicamento")
        ordering = ("-fecha_solicitud", "-pk")

    def __str__(self):
        return (
            f"{self.nombre} {self.concentracion} "
            f"({self.presentacion}) — {self.get_estado_display()}"
        )

    @property
    def pendiente(self) -> bool:
        """Indica si la solicitud aún puede revisarse."""
        return self.estado == self.Estado.PENDIENTE

    @property
    def revisada(self) -> bool:
        """Indica si la solicitud ya fue aprobada o rechazada."""
        return self.estado != self.Estado.PENDIENTE

    def clean(self):
        """Normaliza los textos y aplica las reglas de negocio."""
        super().clean()
        self._normalizar_campos()
        self._validar_solicitante()
        self._validar_estado_y_revision()
        self._validar_inmutabilidad_revisada()

    def _normalizar_campos(self):
        """Recorta los textos y colapsa los espacios de los campos cortos."""
        obligatorios = {
            "nombre": _("El nombre del medicamento es obligatorio."),
            "principio_activo": _("El principio activo es obligatorio."),
            "concentracion": _("La concentración es obligatoria."),
            "presentacion": _("La presentación es obligatoria."),
        }
        errores = {}
        for campo, mensaje in obligatorios.items():
            valor = normalizar_espacios(getattr(self, campo))
            setattr(self, campo, valor)
            if not valor:
                errores[campo] = mensaje

        if self.descripcion is not None:
            self.descripcion = self.descripcion.strip()
        if self.observacion_revision is not None:
            self.observacion_revision = self.observacion_revision.strip()

        if errores:
            raise ValidationError(errores)

    def _validar_solicitante(self):
        """Comprueba rol, actividad y asignación vigente del trabajador.

        La comprobación se repite cuando se crea la solicitud o cuando cambian
        el trabajador o la farmacia. Así una revisión posterior no queda
        bloqueada si la cuenta se desactiva o la asignación se cierra después
        de presentar la solicitud.
        """
        errores = {}

        if self.trabajador_id is None:
            errores["trabajador"] = _("El trabajador es obligatorio.")
        if self.farmacia_id is None:
            errores["farmacia"] = _("La farmacia es obligatoria.")

        if errores:
            raise ValidationError(errores)

        if not self._debe_validar_asignacion():
            return

        trabajador = self.trabajador
        if not trabajador.is_pharmacy_worker:
            errores["trabajador"] = _(
                "Solo un trabajador de farmacia puede presentar solicitudes."
            )
        elif not trabajador.is_active:
            errores["trabajador"] = _(
                "Un trabajador inactivo no puede presentar solicitudes."
            )
        elif not AsignacionFarmacia.objects.filter(
            trabajador_id=self.trabajador_id,
            farmacia_id=self.farmacia_id,
            fecha_fin__isnull=True,
        ).exists():
            errores["farmacia"] = _(
                "El trabajador no tiene una asignación activa en esta farmacia."
            )

        if errores:
            raise ValidationError(errores)

    def _debe_validar_asignacion(self) -> bool:
        """Indica si hay que revalidar rol, actividad y asignación."""
        if self._state.adding or self.pk is None:
            return True

        original = (
            type(self)
            .objects.filter(pk=self.pk)
            .values("trabajador_id", "farmacia_id")
            .first()
        )
        if original is None:
            return True

        return (
            original["trabajador_id"],
            original["farmacia_id"],
        ) != (self.trabajador_id, self.farmacia_id)

    def _validar_estado_y_revision(self):
        """Comprueba la coherencia entre estado, revisor y medicamento."""
        errores = {}

        if self.estado == self.Estado.PENDIENTE:
            if self.revisado_por_id is not None:
                errores["revisado_por"] = _(
                    "Una solicitud pendiente no puede tener revisor."
                )
            if self.fecha_revision is not None:
                errores["fecha_revision"] = _(
                    "Una solicitud pendiente no puede tener fecha de revisión."
                )
            if self.medicamento_id is not None:
                errores["medicamento"] = _(
                    "Una solicitud pendiente no puede tener medicamento asociado."
                )
        else:
            if self.revisado_por_id is None:
                errores["revisado_por"] = _(
                    "Una solicitud revisada debe indicar quién la revisó."
                )
            elif not (
                self.revisado_por.is_platform_admin
                and self.revisado_por.is_active
            ):
                errores["revisado_por"] = _(
                    "Solo un administrador de plataforma activo puede revisar "
                    "solicitudes."
                )
            if self.fecha_revision is None:
                errores["fecha_revision"] = _(
                    "Una solicitud revisada debe tener fecha de revisión."
                )

            if self.estado == self.Estado.APROBADA and self.medicamento_id is None:
                errores["medicamento"] = _(
                    "Una solicitud aprobada debe tener un medicamento asociado."
                )
            if self.estado == self.Estado.RECHAZADA:
                if self.medicamento_id is not None:
                    errores["medicamento"] = _(
                        "Una solicitud rechazada no puede tener medicamento "
                        "asociado."
                    )
                if not self.observacion_revision:
                    errores["observacion_revision"] = _(
                        "Indique el motivo del rechazo."
                    )

        if errores:
            raise ValidationError(errores)

    def _validar_inmutabilidad_revisada(self):
        """Impide modificar una solicitud que ya fue revisada."""
        if self._state.adding or self.pk is None:
            return

        original = (
            type(self)
            .objects.filter(pk=self.pk)
            .values(
                "trabajador_id",
                "farmacia_id",
                "nombre",
                "principio_activo",
                "concentracion",
                "presentacion",
                "descripcion",
                "estado",
                "fecha_solicitud",
                "revisado_por_id",
                "fecha_revision",
                "observacion_revision",
                "medicamento_id",
            )
            .first()
        )
        if original is None or original["estado"] == self.Estado.PENDIENTE:
            return

        mensaje = _(
            "Una solicitud revisada es inmutable. Solo puede consultarse como "
            "parte del historial."
        )
        errores = {}
        for campo, anterior, actual in (
            ("trabajador", original["trabajador_id"], self.trabajador_id),
            ("farmacia", original["farmacia_id"], self.farmacia_id),
            ("nombre", original["nombre"], self.nombre),
            ("principio_activo", original["principio_activo"], self.principio_activo),
            ("concentracion", original["concentracion"], self.concentracion),
            ("presentacion", original["presentacion"], self.presentacion),
            ("descripcion", original["descripcion"], self.descripcion),
            ("estado", original["estado"], self.estado),
            ("fecha_solicitud", original["fecha_solicitud"], self.fecha_solicitud),
            ("revisado_por", original["revisado_por_id"], self.revisado_por_id),
            ("fecha_revision", original["fecha_revision"], self.fecha_revision),
            (
                "observacion_revision",
                original["observacion_revision"],
                self.observacion_revision,
            ),
            ("medicamento", original["medicamento_id"], self.medicamento_id),
        ):
            if anterior != actual:
                errores[campo] = mensaje

        if errores:
            raise ValidationError(errores)

    @staticmethod
    def _validar_administrador(administrador):
        """Exige un administrador de plataforma activo."""
        if not (
            administrador is not None
            and getattr(administrador, "is_authenticated", False)
            and administrador.is_platform_admin
            and administrador.is_active
        ):
            raise ValidationError(
                _(
                    "Solo un administrador de plataforma activo puede revisar "
                    "solicitudes."
                )
            )

    def aprobar(self, administrador, observacion=""):
        """Aprueba la solicitud y crea el medicamento en una transacción.

        Si la creación del medicamento falla, la solicitud permanece pendiente:
        no puede quedar aprobada sin su medicamento. No se reutiliza un
        medicamento existente; si ya existe uno con la misma identidad, la
        aprobación falla y la solicitud sigue pendiente.
        """
        self._validar_administrador(administrador)

        if not self.pendiente:
            raise ValidationError(
                _("Solo una solicitud pendiente puede aprobarse.")
            )

        with transaction.atomic():
            medicamento = Medicamento.objects.create(
                nombre=self.nombre,
                principio_activo=self.principio_activo,
                concentracion=self.concentracion,
                presentacion=self.presentacion,
                descripcion=self.descripcion,
                activo=True,
            )

            for parte in str(self.principio_activo or "").split("+"):
                texto = normalizar_espacios(parte)
                if not texto:
                    continue
                medicamento.principios_activos.add(
                    obtener_o_crear_principio(texto)
                )

            self.medicamento = medicamento
            self.estado = self.Estado.APROBADA
            self.revisado_por = administrador
            self.fecha_revision = timezone.now()
            self.observacion_revision = (observacion or "").strip()
            self.save(
                update_fields=[
                    "medicamento",
                    "estado",
                    "revisado_por",
                    "fecha_revision",
                    "observacion_revision",
                ]
            )
            registrar_auditoria(
                actor=administrador,
                operacion=RegistroAuditoria.Operacion.APROBAR_SOLICITUD,
                objeto_tipo="medicines.SolicitudMedicamento",
                objeto_id=self.pk,
                descripcion=(
                    f"Se aprobó la solicitud {self.pk} presentada por "
                    f"«{self.trabajador.username}» y se creó el medicamento "
                    f"«{medicamento.nombre}»."
                ),
            )

        return medicamento

    def rechazar(self, administrador, observacion):
        """Rechaza la solicitud y conserva el motivo en el historial."""
        self._validar_administrador(administrador)

        if not self.pendiente:
            raise ValidationError(
                _("Solo una solicitud pendiente puede rechazarse.")
            )

        observacion = (observacion or "").strip()
        if not observacion:
            raise ValidationError(
                {"observacion_revision": _("Indique el motivo del rechazo.")}
            )

        with transaction.atomic():
            self.estado = self.Estado.RECHAZADA
            self.revisado_por = administrador
            self.fecha_revision = timezone.now()
            self.observacion_revision = observacion
            self.save(
                update_fields=[
                    "estado",
                    "revisado_por",
                    "fecha_revision",
                    "observacion_revision",
                ]
            )
            registrar_auditoria(
                actor=administrador,
                operacion=RegistroAuditoria.Operacion.RECHAZAR_SOLICITUD,
                objeto_tipo="medicines.SolicitudMedicamento",
                objeto_id=self.pk,
                descripcion=(
                    f"Se rechazó la solicitud {self.pk} presentada por "
                    f"«{self.trabajador.username}»."
                ),
            )

        return self

    def save(self, *args, **kwargs):
        """Valida siempre antes de guardar."""
        self.full_clean()
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        """Impide eliminar solicitudes revisadas."""
        if self.revisada:
            raise ProtectedError(
                _(
                    "Las solicitudes revisadas no pueden eliminarse: forman "
                    "parte del historial."
                ),
                [self],
            )
        return super().delete(*args, **kwargs)
