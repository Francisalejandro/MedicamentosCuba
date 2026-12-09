"""Servicios de búsqueda pública de medicamentos.

La ciudadanía puede buscar medicamentos por nombre o por principio activo y
consultar en qué farmacias activas existen datos de inventario. Este módulo es
la única pieza obligatoria de la subfase 12D: las vistas y la interfaz pública
se construirán después sobre estos servicios.

Reglas de negocio
-----------------

- Solo se muestran medicamentos activos.
- La búsqueda compara contra las claves normalizadas (sin tildes, sin
  distinción de mayúsculas) ya calculadas en los modelos; el texto buscado se
  normaliza con la misma función.
- Solo se muestran farmacias activas. De cada farmacia pública solo salen su
  nombre, su municipio y su provincia: nunca el código interno, la dirección,
  el punto de referencia, los teléfonos, las coordenadas ni datos de
  trabajadores o de auditoría.
- Los tres estados de existencias son distintos y no se mezclan:
  * ``con_existencias``: al menos un inventario con ``cantidad > 0``.
  * ``agotado``: hay inventarios registrados, todos con ``cantidad == 0``.
  * ``sin_informacion``: no hay inventario registrado en el ámbito consultado.
  La ausencia de inventario **nunca** se convierte en cantidad cero.
- Una existencia reportada no es una garantía de disponibilidad: quien muestre
  estos datos debe presentarlos como información reportada y con fecha.

Rendimiento
-----------

Los servicios de lista resuelven todo con tres consultas (medicamentos,
principios e inventarios) gracias a ``prefetch_related()`` con ``Prefetch``
delimitados al ámbito territorial; el filtrado por estado de existencias se
aplica en Python sobre esos datos ya cargados.

Los filtros territoriales acotan los inventarios considerados, no el catálogo:
un medicamento sin inventario en la provincia consultada sigue apareciendo
como «sin información» en lugar de desaparecer.
"""

from dataclasses import dataclass
from datetime import datetime

from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Prefetch, Q
from django.utils.translation import gettext_lazy as _

from apps.inventory.models import Inventario
from apps.medicines.models import Medicamento, MedicamentoPrincipio
from apps.medicines.normalizacion import normalizar_nombre
from apps.pharmacies.models import Farmacia, Municipio, Provincia


class EstadoExistencias(models.TextChoices):
    """Estado agregado de existencias de un medicamento en un ámbito."""

    CON_EXISTENCIAS = (
        "con_existencias",
        _("Con existencias reportadas"),
    )
    AGOTADO = "agotado", _("Sin existencias reportadas (agotado)")
    SIN_INFORMACION = (
        "sin_informacion",
        _("Sin información de inventario"),
    )


class EstadoDisponibilidad(models.TextChoices):
    """Estado de un inventario concreto en una farmacia activa."""

    REPORTADA = "reportada", _("Existencia reportada")
    AGOTADA = "agotada", _("Registro agotado")


@dataclass(frozen=True)
class DisponibilidadPublica:
    """Inventario de un medicamento en una farmacia activa.

    Solo contiene datos públicos: nombre de la farmacia y ubicación
    territorial. La cantidad y la fecha son las reportadas por la farmacia; su
    presentación como «existencia reportada» es responsabilidad de la interfaz.
    """

    farmacia: str
    municipio: str
    provincia: str
    cantidad: int
    fecha_actualizacion: datetime | None

    @property
    def estado(self) -> str:
        """``reportada`` si la cantidad es mayor que cero; ``agotada`` si es 0."""
        if self.cantidad > 0:
            return EstadoDisponibilidad.REPORTADA
        return EstadoDisponibilidad.AGOTADA


@dataclass(frozen=True)
class MedicamentoPublico:
    """Ficha pública de un medicamento con sus principios y su disponibilidad.

    ``principios`` conserva el orden documentado de la fuente; ``inventarios``
    solo incluye farmacias activas dentro del ámbito territorial consultado.
    """

    id: int
    nombre: str
    concentracion: str
    forma_farmaceutica: str | None
    presentacion_comercial: str | None
    contenido_envase: str | None
    codigo_cup: str | None
    principios: tuple[str, ...] = ()
    inventarios: tuple[DisponibilidadPublica, ...] = ()
    estado_existencias: str = EstadoExistencias.SIN_INFORMACION


def normalizar_termino(termino: str | None) -> str:
    """Normaliza el texto de búsqueda igual que las claves de los modelos.

    Quita tildes y diéresis (preservando la ñ), colapsa espacios y pasa a
    minúsculas, de modo que «Ácido fólico» y «acido folico» equivalgan.
    """

    return normalizar_nombre(termino)


def resolver_filtros_territoriales(
    provincia_id=None, municipio_id=None
) -> tuple[Provincia | None, Municipio | None]:
    """Valida y resuelve los filtros territoriales opcionales.

    Devuelve las instancias correspondientes (o ``None`` si no se piden).
    Rechaza identificadores desconocidos y la combinación incoherente de un
    municipio que no pertenece a la provincia indicada. Un municipio sin
    provincia implica su propia provincia.
    """

    if provincia_id is None and municipio_id is None:
        return None, None

    municipio = None
    if municipio_id is not None:
        municipio = Municipio.objects.filter(pk=municipio_id).first()
        if municipio is None:
            raise ValidationError(
                {"municipio": _("El municipio indicado no existe.")}
            )

    if provincia_id is not None:
        provincia = Provincia.objects.filter(pk=provincia_id).first()
        if provincia is None:
            raise ValidationError(
                {"provincia": _("La provincia indicada no existe.")}
            )
    else:
        provincia = municipio.provincia if municipio is not None else None

    if (
        municipio is not None
        and provincia is not None
        and municipio.provincia_id != provincia.pk
    ):
        raise ValidationError(
            {
                "municipio": _(
                    "El municipio indicado no pertenece a la provincia "
                    "seleccionada."
                )
            }
        )

    return provincia, municipio


def _inventarios_publicos(provincia, municipio):
    """Inventarios elegibles: farmacias activas del ámbito territorial."""

    consultas = Inventario.objects.filter(
        farmacia__estado=Farmacia.Estado.ACTIVA
    ).select_related("farmacia__municipio__provincia")
    if provincia is not None:
        consultas = consultas.filter(farmacia__municipio__provincia=provincia)
    if municipio is not None:
        consultas = consultas.filter(farmacia__municipio=municipio)
    return consultas.order_by(
        "farmacia__municipio__provincia__nombre",
        "farmacia__municipio__nombre",
        "farmacia__nombre",
    )


def _medicamentos_base(provincia=None, municipio=None):
    """Queryset de medicamentos activos ordenado para presentación pública."""

    return Medicamento.objects.filter(activo=True).order_by(
        "nombre", "concentracion", "presentacion"
    )


def _con_carga_relacionada(queryset, provincia=None, municipio=None):
    """Añade los prefetchs de principios e inventarios del ámbito.

    Dos ``prefetch_related()`` resuelven principios (en orden documentado) e
    inventarios (solo farmacias activas del ámbito) sin consultas N+1.
    """

    return queryset.prefetch_related(
        Prefetch(
            "principios_detalle",
            queryset=MedicamentoPrincipio.objects.select_related(
                "principio_activo"
            ),
        ),
        Prefetch(
            "inventarios",
            queryset=_inventarios_publicos(provincia, municipio),
        ),
    )


def _disponibilidad_de_instancia(medicamento) -> tuple[DisponibilidadPublica, ...]:
    """Construye la disponibilidad pública a partir de los inventarios cargados."""

    filas = sorted(
        medicamento.inventarios.all(),
        key=lambda inventario: (
            inventario.farmacia.municipio.provincia.nombre,
            inventario.farmacia.municipio.nombre,
            inventario.farmacia.nombre,
        ),
    )
    return tuple(
        DisponibilidadPublica(
            farmacia=inventario.farmacia.nombre,
            municipio=inventario.farmacia.municipio.nombre,
            provincia=inventario.farmacia.municipio.provincia.nombre,
            cantidad=inventario.cantidad,
            fecha_actualizacion=inventario.fecha_actualizacion,
        )
        for inventario in filas
    )


def _principios_de_instancia(medicamento) -> tuple[str, ...]:
    """Nombres de los principios activos en el orden documentado."""

    return tuple(
        relacion.principio_activo.nombre
        for relacion in medicamento.principios_detalle.all()
    )


def _estado_existencias(inventarios) -> str:
    """Estado agregado sin mezclar «agotado» con «sin información»."""

    if any(inventario.cantidad > 0 for inventario in inventarios):
        return EstadoExistencias.CON_EXISTENCIAS
    if inventarios:
        return EstadoExistencias.AGOTADO
    return EstadoExistencias.SIN_INFORMACION


def _medicamento_publico(medicamento) -> MedicamentoPublico:
    """Construye la ficha pública sin consultas adicionales."""

    inventarios = _disponibilidad_de_instancia(medicamento)
    return MedicamentoPublico(
        id=medicamento.pk,
        nombre=medicamento.nombre,
        concentracion=medicamento.concentracion,
        forma_farmaceutica=medicamento.forma_farmaceutica,
        presentacion_comercial=medicamento.presentacion_comercial,
        contenido_envase=medicamento.contenido_envase,
        codigo_cup=medicamento.codigo_cup,
        principios=_principios_de_instancia(medicamento),
        inventarios=inventarios,
        estado_existencias=_estado_existencias(inventarios),
    )


def _validar_estado_existencias(existencias):
    """Comprueba que el filtro de existencias sea uno de los tres estados."""

    if existencias is None:
        return None
    valores = {valor for valor, _ in EstadoExistencias.choices}
    if existencias not in valores:
        raise ValidationError(
            {
                "existencias": _(
                    "El filtro de existencias debe ser «con_existencias», "
                    "«agotado» o «sin_informacion»."
                )
            }
        )
    return existencias


def _filtrar_por_existencias(resultados, existencias):
    """Aplica el filtro de estado ya validado, sin consultas adicionales."""

    if existencias is None:
        return resultados
    return [
        resultado
        for resultado in resultados
        if resultado.estado_existencias == existencias
    ]


def _resultados(queryset, provincia, municipio, existencias):
    """Construye los resultados del queryset ya filtrado por término."""

    medicamentos = _con_carga_relacionada(queryset, provincia, municipio)
    resultados = [_medicamento_publico(m) for m in medicamentos]
    return _filtrar_por_existencias(resultados, existencias)


def buscar_medicamentos(
    termino=None,
    *,
    provincia_id=None,
    municipio_id=None,
    existencias=None,
):
    """Busca medicamentos activos por nombre **o** principio activo.

    Sin término devuelve todo el catálogo activo con su estado de existencias,
    útil para navegar. El término se normaliza igual que las claves de los
    modelos, así que «Ácido fólico» y «acido folico» producen el mismo
    resultado.
    """

    provincia, municipio = resolver_filtros_territoriales(
        provincia_id, municipio_id
    )
    estado = _validar_estado_existencias(existencias)
    clave = normalizar_termino(termino)

    queryset = _medicamentos_base(provincia, municipio)
    if clave:
        queryset = queryset.filter(
            Q(nombre_normalizado__icontains=clave)
            | Q(principios_activos__nombre_normalizado__icontains=clave)
        ).distinct()
    return _resultados(queryset, provincia, municipio, estado)


def buscar_medicamentos_por_nombre(
    termino,
    *,
    provincia_id=None,
    municipio_id=None,
    existencias=None,
):
    """Busca medicamentos activos cuyo nombre coincida con el término."""

    provincia, municipio = resolver_filtros_territoriales(
        provincia_id, municipio_id
    )
    estado = _validar_estado_existencias(existencias)
    clave = normalizar_termino(termino)

    queryset = _medicamentos_base(provincia, municipio)
    if clave:
        queryset = queryset.filter(nombre_normalizado__icontains=clave)
    return _resultados(queryset, provincia, municipio, estado)


def buscar_medicamentos_por_principio_activo(
    termino,
    *,
    provincia_id=None,
    municipio_id=None,
    existencias=None,
):
    """Busca medicamentos activos que contengan el principio indicado.

    Comparte el principio no significa que dos medicamentos sean
    intercambiables: cada resultado conserva su propia ficha.
    """

    provincia, municipio = resolver_filtros_territoriales(
        provincia_id, municipio_id
    )
    estado = _validar_estado_existencias(existencias)
    clave = normalizar_termino(termino)

    queryset = _medicamentos_base(provincia, municipio)
    if clave:
        queryset = queryset.filter(
            principios_activos__nombre_normalizado__icontains=clave
        ).distinct()
    return _resultados(queryset, provincia, municipio, estado)


def consultar_disponibilidad(
    medicamento, *, provincia_id=None, municipio_id=None
):
    """Inventarios de un medicamento en farmacias activas del ámbito.

    Devuelve una tupla con una entrada por farmacia activa que tenga inventario
    del medicamento. La ausencia de entradas significa «sin información», no
    cantidad cero.
    """

    provincia, municipio = resolver_filtros_territoriales(
        provincia_id, municipio_id
    )
    filas = (
        _inventarios_publicos(provincia, municipio)
        .filter(medicamento=medicamento)
        .select_related("medicamento")
    )
    return tuple(
        DisponibilidadPublica(
            farmacia=fila.farmacia.nombre,
            municipio=fila.farmacia.municipio.nombre,
            provincia=fila.farmacia.municipio.provincia.nombre,
            cantidad=fila.cantidad,
            fecha_actualizacion=fila.fecha_actualizacion,
        )
        for fila in filas
    )


def detalle_publico_medicamento(
    medicamento_id, *, provincia_id=None, municipio_id=None
):
    """Ficha pública de un medicamento activo, o ``None`` si no es pública.

    Un medicamento inexistente o inactivo devuelve ``None``: no existen
    detalles públicos de catálogos retirados.
    """

    provincia, municipio = resolver_filtros_territoriales(
        provincia_id, municipio_id
    )
    coincidencias = list(
        _con_carga_relacionada(
            _medicamentos_base(provincia, municipio).filter(pk=medicamento_id),
            provincia,
            municipio,
        )
    )
    if not coincidencias:
        return None
    return _medicamento_publico(coincidencias[0])
