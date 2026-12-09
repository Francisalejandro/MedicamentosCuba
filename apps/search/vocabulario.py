"""Vocabulario canónico del parser de consultas del Buscador V2.

Módulo de datos puros: define las unidades reconocidas, sus alias, las
conversiones seguras dentro de cada familia y los patrones de identidad
numérica protegida (Omega 3, Vitamina B12, Vitamina D3, Coenzima Q10,
Vitamina B6 y Vitamina B3).

No depende del ORM ni de ningún servicio del proyecto: solo lo consume
``apps.search.interpretacion`` y puede ejecutarse en cualquier contexto de
Python estándar.

Conversiones seguras
--------------------
Cada familia se canoniza hacia su unidad base:

- Masa: ``g`` y ``mcg`` se expresan como ``mg`` (g × 1000; mcg × 0.001).
- Volumen: ``l`` se expresa como ``ml`` (l × 1000).

La misma tabla de factores cubre ambas direcciones de cada conversión
(g ↔ mg, mcg ↔ mg, l ↔ ml). Los porcentajes y las unidades internacionales
nunca se convierten a otras unidades.
"""

from __future__ import annotations

from decimal import Decimal

# ---------------------------------------------------------------------------
# Unidades canónicas y familias
# ---------------------------------------------------------------------------

UNIDAD_MG = "mg"
UNIDAD_G = "g"
UNIDAD_MCG = "mcg"
UNIDAD_ML = "ml"
UNIDAD_L = "l"
UNIDAD_PORCENTAJE = "%"
UNIDAD_UI = "ui"

FAMILIA_MASA = (UNIDAD_MG, UNIDAD_G, UNIDAD_MCG)
FAMILIA_VOLUMEN = (UNIDAD_ML, UNIDAD_L)

# Factor para llevar el valor a la unidad base de su familia. Las unidades
# sin factor (porcentaje y unidades internacionales) se conservan tal cual.
FACTOR_A_BASE = {
    UNIDAD_MG: Decimal("1"),
    UNIDAD_G: Decimal("1000"),
    UNIDAD_MCG: Decimal("0.001"),
    UNIDAD_ML: Decimal("1"),
    UNIDAD_L: Decimal("1000"),
}

UNIDADES_SIN_CONVERSION = (UNIDAD_PORCENTAJE, UNIDAD_UI)

# Alias normalizados (minúsculas, sin tildes) -> unidad canónica.
ALIAS_UNIDADES = {
    "mg": UNIDAD_MG,
    "mgs": UNIDAD_MG,
    "miligramo": UNIDAD_MG,
    "miligramos": UNIDAD_MG,
    "g": UNIDAD_G,
    "gr": UNIDAD_G,
    "gramo": UNIDAD_G,
    "gramos": UNIDAD_G,
    "mcg": UNIDAD_MCG,
    "ug": UNIDAD_MCG,
    "microgramo": UNIDAD_MCG,
    "microgramos": UNIDAD_MCG,
    "ml": UNIDAD_ML,
    "mililitro": UNIDAD_ML,
    "mililitros": UNIDAD_ML,
    "l": UNIDAD_L,
    "litro": UNIDAD_L,
    "litros": UNIDAD_L,
    "%": UNIDAD_PORCENTAJE,
    "porciento": UNIDAD_PORCENTAJE,
    "ui": UNIDAD_UI,
    "iu": UNIDAD_UI,
}

# Reemplazos previos a la tokenización: variantes del símbolo de micro.
REEMPLAZOS_PREVIOS = (
    ("\u00b5g", "mcg"),  # µg
    ("\u03bcg", "mcg"),  # μg
)

# ---------------------------------------------------------------------------
# Identidades numéricas protegidas
# ---------------------------------------------------------------------------

# Secuencias de tokens (ya normalizados) cuya parte numérica pertenece a la
# identidad y jamás se interpreta como concentración. La protección es
# léxica: no depende de que exista una coincidencia en el catálogo.
PATRONES_IDENTIDAD_PROTEGIDA = (
    ("omega", "3"),
    ("omega3",),
    ("vitamina", "b12"),
    ("vitamina", "b", "12"),
    ("vitamina", "d3"),
    ("vitamina", "d", "3"),
    ("coenzima", "q10"),
    ("coenzima", "q", "10"),
    ("vitamina", "b6"),
    ("vitamina", "b", "6"),
    ("vitamina", "b3"),
    ("vitamina", "b", "3"),
)

# Un entero sin unidad menor que este umbral se conserva como identidad y no
# se interpreta como concentración.
UMBRAL_NUMERO_GRANDE = 10

# Separadores de dosis entre expresiones numéricas.
SEPARADOR_SUMA = "+"
SEPARADOR_RAZON = "/"


def unidad_canonica(texto: str) -> str | None:
    """Devuelve la unidad canónica para un alias, o ``None`` si no es unidad."""
    return ALIAS_UNIDADES.get(texto)


def es_unidad(texto: str) -> bool:
    """Indica si el texto (ya normalizado) es una unidad reconocida."""
    return texto in ALIAS_UNIDADES
