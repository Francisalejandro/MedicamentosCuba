"""Utilidades mínimas para leer la configuración desde variables de entorno.

Este módulo evita añadir dependencias externas en la etapa inicial: solo
utiliza la biblioteca estándar de Python. El archivo ``.env`` es opcional;
si no existe, el proyecto funciona con los valores por defecto definidos en
``config/settings.py``.

Formato admitido en ``.env``::

    # Comentario
    VARIABLE=valor
    OTRA_VARIABLE="valor con espacios"
    export TERCERA=valor

Las variables que ya existen en el entorno del sistema tienen prioridad sobre
las declaradas en el archivo, de modo que en producción se pueden inyectar
directamente sin crear un ``.env``.
"""

from __future__ import annotations

import os
from pathlib import Path

_VALORES_VERDADEROS = {"1", "true", "yes", "y", "on", "si", "sí"}
_VALORES_FALSOS = {"0", "false", "no", "n", "off"}


def load_dotenv(ruta: Path) -> bool:
    """Carga las variables de un archivo ``.env`` en ``os.environ``.

    Devuelve ``True`` si el archivo existía y pudo leerse, ``False`` en caso
    contrario. Nunca sobrescribe variables ya definidas en el sistema.
    """
    if not ruta.is_file():
        return False

    for linea_bruta in ruta.read_text(encoding="utf-8").splitlines():
        linea = linea_bruta.strip()
        if not linea or linea.startswith("#"):
            continue
        if linea.startswith("export "):
            linea = linea[len("export ") :].strip()
        if "=" not in linea:
            continue

        clave, _, valor = linea.partition("=")
        clave = clave.strip()
        if not clave:
            continue

        valor = valor.strip()
        if len(valor) >= 2 and valor[0] == valor[-1] and valor[0] in "'\"":
            # Valor entre comillas: se conserva tal cual.
            valor = valor[1:-1]
        elif " #" in valor:
            # Comentario al final de una línea sin comillas.
            valor = valor.split(" #", 1)[0].strip()

        os.environ.setdefault(clave, valor)

    return True


def get_env(nombre: str, valor_por_defecto: str = "") -> str:
    """Devuelve el valor de una variable de entorno ya normalizado."""
    valor = os.environ.get(nombre)
    if valor is None:
        return valor_por_defecto
    valor = valor.strip()
    return valor if valor else valor_por_defecto


def get_env_bool(nombre: str, valor_por_defecto: bool = False) -> bool:
    """Interpreta una variable de entorno como booleano."""
    valor = os.environ.get(nombre)
    if valor is None or not valor.strip():
        return valor_por_defecto

    valor = valor.strip().lower()
    if valor in _VALORES_VERDADEROS:
        return True
    if valor in _VALORES_FALSOS:
        return False
    return valor_por_defecto


def get_env_list(nombre: str, valor_por_defecto: list[str] | None = None) -> list[str]:
    """Interpreta una lista separada por comas (por ejemplo, ``ALLOWED_HOSTS``)."""
    valor = get_env(nombre)
    if not valor:
        return list(valor_por_defecto or [])

    return [elemento.strip() for elemento in valor.split(",") if elemento.strip()]
