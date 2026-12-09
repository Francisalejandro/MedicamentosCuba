"""Normalización de nombres del catálogo de medicamentos.

La clave normalizada se usa solo para búsqueda y comparación; el nombre original
se conserva intacto. Se eliminan tildes y diéresis, se preserva la ñ y se
colapsan los espacios.
"""

import unicodedata

_MARCADOR_ENE = "\u0000"


def normalizar_espacios(valor: str | None) -> str:
    """Recorta y colapsa los espacios internos de un texto corto."""
    if valor is None:
        return ""
    return " ".join(valor.split())


def normalizar_nombre(valor: str | None) -> str:
    """Devuelve la clave de comparación de un nombre farmacéutico."""
    texto = normalizar_espacios(valor)
    protegido = texto.replace("ñ", _MARCADOR_ENE).replace("Ñ", _MARCADOR_ENE)
    descompuesto = unicodedata.normalize("NFKD", protegido)
    sin_marcas = "".join(
        caracter
        for caracter in descompuesto
        if not unicodedata.combining(caracter)
    )
    return sin_marcas.replace(_MARCADOR_ENE, "ñ").casefold()
