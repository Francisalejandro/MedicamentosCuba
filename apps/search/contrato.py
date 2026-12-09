"""Contrato público del Buscador V2 (Etapa C).

Define los enums y estructuras de datos que producirá el buscador V2 para
cualquier consumidor (la web en la etapa F y el contrato del bot en la G).

Reglas de privacidad
--------------------
``MedicamentoPublicoV2`` contiene solo información necesaria para identificar
y presentar un medicamento: **nunca** incluye ``codigo_cup``, datos internos
de farmacias (código, dirección, teléfono, coordenadas, trabajadores),
información personal, auditoría ni datos internos de inventario. Las
existencias se exponen con la misma ficha pública de V1
(``DisponibilidadPublica``, importada sin modificarla).

Estados de filtros
------------------
``concentracion_filtro`` y ``forma_filtro`` los rellenan los filtros
explícitos de la etapa D (``NO_APLICADO`` cuando no se aplican);
``concentracion_texto`` sigue describiendo la concentración escrita en la
consulta y no excluye nunca. ``forma_texto`` permanece ``NO_APLICA`` hasta
contar con el diccionario de formas farmacéuticas aprobado (extraer formas
del texto libre exige tocar el parser, fuera del alcance de esta etapa).
``valor_fuzzy`` sigue ``None`` hasta que la búsqueda aproximada sea
autorizada.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass
from datetime import datetime

from apps.search.interpretacion import (
    OrigenInterpretacionNumerica,
    ResultadoInterpretacion,
)
from apps.search.services import DisponibilidadPublica

__all__ = [
    "ViaCoincidencia",
    "NivelCoincidencia",
    "CoincidenciaConcentracionTexto",
    "EstadoFiltroConcentracion",
    "EstadoFormaTexto",
    "EstadoFiltroForma",
    "EtiquetaCoincidencia",
    "MedicamentoPublicoV2",
    "ItemResultado",
    "ResultadoBusquedaV2",
]


class ViaCoincidencia(enum.Enum):
    """Ruta real por la que la identidad de la consulta casó con el candidato."""

    NOMBRE = "nombre"
    ALIAS = "alias"
    PRINCIPIO = "principio"
    TOKEN_PARCIAL = "token_parcial"
    FUZZY = "fuzzy"


class NivelCoincidencia(enum.Enum):
    """Qué tan completa es la identificación; determina el orden de presentación.

    ``EXACTA`` significa identidad exacta (el conjunto de tokens de la
    consulta coincide con el nombre, un alias o el conjunto completo de
    principios activos): **no** depende de que coincidan la concentración ni
    la presentación.
    """

    EXACTA = "exacta"
    NOMBRE_PARCIAL = "nombre_parcial"
    POR_PRINCIPIO = "por_principio"
    PARCIAL = "parcial"
    APROXIMADA = "aproximada"


class CoincidenciaConcentracionTexto(enum.Enum):
    """Cómo se comporta la concentración escrita en la consulta frente al catálogo.

    Es información de coincidencia y de orden: nunca altera el nivel de
    identidad. Es distinta de ``EstadoFiltroConcentracion``, que describe el
    cumplimiento de un filtro elegido expresamente por el usuario.
    """

    NO_APLICA = "no_aplica"
    COINCIDE_TOTAL = "coincide_total"
    COINCIDE_PARCIAL = "coincide_parcial"
    SIN_UNIDAD_COINCIDE = "sin_unidad_coincide"
    SIN_UNIDAD_SIN_COINCIDENCIA = "sin_unidad_sin_coincidencia"
    NO_COINCIDE = "no_coincide"
    CATALOGO_NO_VERIFICABLE = "catalogo_no_verificable"
    TEXTO_NO_INTERPRETABLE = "texto_no_interpretable"


class EstadoFiltroConcentracion(enum.Enum):
    """Cumplimiento del filtro explícito de concentración (etapa D, activa)."""

    NO_APLICADO = "no_aplicado"
    COMPLETO = "completo"
    PARCIAL = "parcial"
    NO_VERIFICABLE = "no_verificable"


class EstadoFormaTexto(enum.Enum):
    """Coincidencia de la forma farmacéutica escrita en la consulta (etapa D)."""

    NO_APLICA = "no_aplica"
    COINCIDE = "coincide"
    DISTINTA = "distinta"
    TEXTO_NO_INTERPRETABLE = "texto_no_interpretable"
    CATALOGO_NO_VERIFICABLE = "catalogo_no_verificable"


class EstadoFiltroForma(enum.Enum):
    """Cumplimiento del filtro explícito de forma farmacéutica (etapa D, activa).

    ``NO_CUMPLE`` no es un estado de resultado: produce exclusión.
    """

    NO_APLICADO = "no_aplicado"
    CUMPLE = "cumple"


class EtiquetaCoincidencia(enum.Enum):
    """Etiquetas explicativas: acompañan al nivel, jamás lo sustituyen."""

    CONCENTRACION_DISTINTA = "concentracion_distinta"
    NUMERO_SIN_UNIDAD = "numero_sin_unidad"
    NUMERO_SIN_COINCIDENCIA = "numero_sin_coincidencia"
    CONCENTRACION_MAS_ESPECIFICA_EN_CATALOGO = (
        "concentracion_mas_especifica_en_catalogo"
    )
    CONCENTRACION_COMPONENTES_SIN_MAPEO = "concentracion_componentes_sin_mapeo"
    CONCENTRACION_TEXTO_NO_INTERPRETABLE = "concentracion_texto_no_interpretable"
    CATALOGO_CONCENTRACION_NO_INTERPRETABLE = (
        "catalogo_concentracion_no_interpretable"
    )
    # Reservadas para la etapa de filtros y forma farmacéutica.
    FORMA_DISTINTA = "forma_distinta"
    FORMA_TEXTO_NO_INTERPRETABLE = "forma_texto_no_interpretable"
    CATALOGO_SIN_FORMA = "catalogo_sin_forma"
    ALIAS_COMERCIAL = "alias_comercial"
    ALIAS_COMPARTIDO = "alias_compartido"
    CONTIENE_ADICIONALES = "contiene_adicionales"
    # Reservada para la búsqueda aproximada autorizada.
    RESULTADO_APROXIMADO = "resultado_aproximado"
    AMBIGUEDAD_NUMERICA = "ambiguedad_numerica"


@dataclass(frozen=True)
class MedicamentoPublicoV2:
    """Ficha pública de un medicamento para el Buscador V2.

    ``presentacion_comercial`` es descriptiva (empaque) y no determina la
    identidad. ``concentracion_canonica`` es la forma normalizada de la
    concentración del catálogo (decimales con punto, unidades canónicas) y se
    usa como desempate estable del ordenamiento.
    """

    id: int
    nombre: str
    nombre_normalizado: str
    concentracion: str
    concentracion_canonica: str
    forma_farmaceutica: str | None
    presentacion_comercial: str | None
    contenido_envase: str | None
    principios: tuple[str, ...]
    inventarios: tuple[DisponibilidadPublica, ...]
    estado_existencias: str


@dataclass(frozen=True)
class ItemResultado:
    """Un candidato clasificado, con su procedencia completa."""

    medicamento: MedicamentoPublicoV2
    via: ViaCoincidencia
    tipo_alias: str | None
    nivel: NivelCoincidencia
    origen_interpretacion: OrigenInterpretacionNumerica
    concentracion_texto: CoincidenciaConcentracionTexto
    concentracion_filtro: EstadoFiltroConcentracion
    forma_texto: EstadoFormaTexto
    forma_filtro: EstadoFiltroForma
    etiquetas: tuple[EtiquetaCoincidencia, ...]
    motivo: str
    completitud: float
    valor_fuzzy: float | None


@dataclass(frozen=True)
class ResultadoBusquedaV2:
    """Resultado completo de una búsqueda V2.

    ``interpretacion`` conserva el resultado completo del parser (todas las
    variantes cuando hay números ambiguos). ``motivos_exclusion`` registra las
    exclusiones por filtros como pares (motivo, cantidad); en la Etapa C no
    hay filtros y permanece vacío.
    """

    consulta: str
    interpretacion: ResultadoInterpretacion
    items: tuple[ItemResultado, ...]
    total: int
    excluidos_por_filtros: int
    motivos_exclusion: tuple[tuple[str, int], ...]
    avisos: tuple[str, ...]
