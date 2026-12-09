"""Normalización de nombres territoriales.

La normalización se usa para dos fines:

- Comparar nombres sin distinguir mayúsculas ni tildes (``Guantánamo`` y
  ``guantanamo`` deben coincidir).
- Mantener una clave única estable por nombre, de modo que no puedan coexistir
  dos provincias —o dos municipios de la misma provincia— con nombres que solo
  difieran en mayúsculas o tildes.

El nombre original nunca se modifica: se conserva en el campo ``nombre`` para
mostrarlo. La clave normalizada se guarda en ``nombre_normalizado``.

Reglas aplicadas:

- Se colapsan los espacios sobrantes.
- Se conserva la eñe (``ñ``/``Ñ``), que no es una tilde.
- Se eliminan las tildes y diéresis (``á``, ``é``, ``í``, ``ó``, ``ú``, ``ü``).
- Los guiones se conservan. En los nombres compuestos con guion se eliminan los
  espacios alrededor y entre las partes (``Songo-La Maya`` → ``songo-la-maya``),
  porque el guion forma parte de la identidad del nombre.
- Se aplica ``casefold()`` para comparar sin distinguir mayúsculas.
"""

import re
import unicodedata

_MARCADOR_ENE = "\u0000"


def normalizar_espacios(valor: str | None) -> str:
    """Recorta y colapsa los espacios internos de un texto corto."""
    if valor is None:
        return ""
    return " ".join(valor.split())


def _quitar_tildes(texto: str) -> str:
    """Elimina las marcas diacríticas sin convertir la eñe en una ene.

    ``unicodedata.normalize("NFKD", "ñ")`` produce ``n`` + tilde combinada. Si
    se eliminaran todas las marcas, la eñe se perdería. Por eso se protege
    temporalmente antes de descomponer y se restaura después.
    """
    protegido = texto.replace("ñ", _MARCADOR_ENE).replace("Ñ", _MARCADOR_ENE)
    descompuesto = unicodedata.normalize("NFKD", protegido)
    sin_marcas = "".join(
        caracter
        for caracter in descompuesto
        if not unicodedata.combining(caracter)
    )
    return sin_marcas.replace(_MARCADOR_ENE, "ñ")


def normalizar_nombre(valor: str | None) -> str:
    """Devuelve la clave de comparación de un nombre territorial."""
    texto = normalizar_espacios(valor)
    if not texto:
        return ""
    if "-" in texto:
        # ``Songo - La Maya`` y ``Songo-La Maya`` representan el mismo nombre.
        texto = re.sub(r"\s*-\s*", "-", texto)
        texto = re.sub(r"\s+", "-", texto)
    return _quitar_tildes(texto).casefold()
