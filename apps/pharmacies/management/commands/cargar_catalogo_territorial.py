"""Carga idempotente del catálogo territorial CoDPA.

El catálogo es un archivo JSON versionable, no una migración de datos. El
comando valida todo antes de escribir, identifica los registros por código y
nunca sobrescribe silenciosamente nombres o relaciones diferentes.

Uso:

    py manage.py cargar_catalogo_territorial --dry-run
    py manage.py cargar_catalogo_territorial
"""

import hashlib
import json
import re
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.pharmacies.models import Municipio, Provincia
from apps.pharmacies.normalizacion import normalizar_nombre

ARCHIVO_POR_DEFECTO = (
    Path(settings.BASE_DIR) / "data" / "territorios" / "codpa_onei_2022.json"
)

# Distribución verificada contra la fuente (informe 11A, sección 3).
DISTRIBUCION = {
    "21": 11, "22": 11, "23": 15, "24": 11, "25": 13, "26": 13,
    "27": 8, "28": 8, "29": 10, "30": 13, "31": 8, "32": 14,
    "33": 13, "34": 9, "35": 10, "40": 1,
}
CODIGOS_PROVINCIA = set(DISTRIBUCION)


class Command(BaseCommand):
    """Valida, muestra y ejecuta la carga inicial del catálogo CoDPA."""

    help = "Carga las provincias y municipios del catálogo CoDPA de la ONEI."

    def add_arguments(self, parser):
        parser.add_argument(
            "--archivo",
            default=str(ARCHIVO_POR_DEFECTO),
            help="Ruta del archivo JSON del catálogo.",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Valida y muestra el plan sin escribir en la base de datos.",
        )

    def handle(self, *args, **opciones):
        ruta = self._ruta(opciones["archivo"])
        documento = self._leer(ruta)
        registros = self._validar(documento)
        self._validar_base(registros)
        self._resumen(registros, ruta, opciones["dry_run"])

        if opciones["dry_run"]:
            self.stdout.write(
                self.style.WARNING(
                    "Modo --dry-run: no se ha escrito ningún registro."
                )
            )
            return

        with transaction.atomic():
            creadas, creados = self._crear(registros)

        self.stdout.write(
            self.style.SUCCESS(
                f"Carga terminada: {creadas} divisiones y {creados} municipios "
                "creados."
            )
        )

    # ------------------------------------------------------------------
    # Lectura y validación
    # ------------------------------------------------------------------

    @staticmethod
    def _ruta(valor):
        ruta = Path(valor)
        if not ruta.is_absolute():
            ruta = Path(settings.BASE_DIR) / ruta
        return ruta

    def _leer(self, ruta):
        if not ruta.is_file():
            raise CommandError(f"No se encontró el archivo de catálogo: {ruta}")
        try:
            return json.loads(ruta.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            raise CommandError(f"No se pudo leer el catálogo: {error}") from error

    def _validar(self, documento):
        if not isinstance(documento, dict):
            raise CommandError("El catálogo debe ser un objeto JSON.")
        for clave in ("fuente", "version", "fecha_referencia", "esperado"):
            if not documento.get(clave):
                raise CommandError(f"Falta la metadata obligatoria: {clave}.")

        esperado = documento["esperado"]
        if (
            esperado.get("divisiones_primer_nivel") != 16
            or esperado.get("provincias_ordinarias") != 15
            or esperado.get("municipios_totales") != 168
            or esperado.get("municipios_provinciales") != 167
            or esperado.get("municipios_especiales") != 1
        ):
            raise CommandError(
                "Las cantidades declaradas en el archivo no coinciden con la "
                "estructura verificada (16/15/168/167/1)."
            )

        filas = documento.get("provincias")
        if not isinstance(filas, list) or len(filas) != 16:
            raise CommandError("El catálogo debe contener 16 divisiones.")

        provincias = []
        codigos_provincia = set()
        codigos_municipio = set()
        for fila in filas:
            codigo = fila.get("codigo")
            nombre = fila.get("nombre")
            tipo = fila.get("tipo")
            self._validar_texto(codigo, f"código de provincia {codigo!r}")
            self._validar_texto(nombre, f"nombre de provincia {codigo!r}")
            if not re.fullmatch(r"\d{2}", codigo):
                raise CommandError(
                    f"El código de provincia {codigo!r} debe tener dos dígitos."
                )
            if codigo not in CODIGOS_PROVINCIA:
                raise CommandError(f"Código de provincia no oficial: {codigo!r}.")
            if codigo in codigos_provincia:
                raise CommandError(f"Código de provincia duplicado: {codigo}.")
            codigos_provincia.add(codigo)

            tipo_esperado = (
                "municipio_especial" if codigo == "40" else "provincia"
            )
            if tipo != tipo_esperado:
                raise CommandError(
                    f"El tipo declarado para {codigo} ({tipo!r}) no coincide "
                    f"con {tipo_esperado!r}."
                )

            municipios = fila.get("municipios")
            if not isinstance(municipios, list):
                raise CommandError(f"Faltan los municipios de {codigo}.")
            if len(municipios) != DISTRIBUCION[codigo]:
                raise CommandError(
                    f"La provincia {codigo} declara {len(municipios)} municipios "
                    f"y la fuente verificada indica {DISTRIBUCION[codigo]}."
                )

            nombres_normalizados = set()
            filas_municipios = []
            for municipio in municipios:
                mc = municipio.get("codigo")
                mn = municipio.get("nombre")
                mprov = municipio.get("provincia")
                self._validar_texto(mc, f"código de municipio {mc!r}")
                self._validar_texto(mn, f"nombre de municipio {mc!r}")
                if not re.fullmatch(r"\d{4}", mc):
                    raise CommandError(
                        f"El código municipal {mc!r} debe tener cuatro dígitos."
                    )
                if mc[:2] != codigo:
                    raise CommandError(
                        f"El municipio {mc} no pertenece a la provincia {codigo}."
                    )
                if mprov != codigo:
                    raise CommandError(
                        f"La provincia declarada para {mc} ({mprov!r}) no es {codigo}."
                    )
                if mc in codigos_municipio:
                    raise CommandError(f"Código de municipio duplicado: {mc}.")
                codigos_municipio.add(mc)

                normalizado = normalizar_nombre(mn)
                if not normalizado:
                    raise CommandError(f"Nombre vacío tras normalizar {mc}.")
                if normalizado in nombres_normalizados:
                    raise CommandError(
                        f"Nombre normalizado repetido en la provincia {codigo}: "
                        f"{mn!r}."
                    )
                nombres_normalizados.add(normalizado)
                filas_municipios.append(
                    {"codigo": mc, "nombre": mn, "provincia": codigo}
                )

            if codigo == "40" and [m["codigo"] for m in filas_municipios] != ["4001"]:
                raise CommandError(
                    "La Isla de la Juventud debe tener únicamente el municipio 4001."
                )
            provincias.append(
                {
                    "codigo": codigo,
                    "nombre": nombre,
                    "tipo": tipo,
                    "municipios": filas_municipios,
                }
            )

        if codigos_provincia != CODIGOS_PROVINCIA:
            faltan = sorted(CODIGOS_PROVINCIA - codigos_provincia)
            raise CommandError(f"Faltan códigos de provincia: {faltan}.")
        if len(codigos_municipio) != 168:
            raise CommandError(
                f"Se verificaron {len(codigos_municipio)} códigos municipales; "
                "deben ser 168."
            )
        return provincias

    @staticmethod
    def _validar_texto(valor, etiqueta):
        if not isinstance(valor, str) or not valor.strip():
            raise CommandError(f"Valor vacío o no textual en {etiqueta}.")

    def _validar_base(self, registros):
        """Aborta si la base contiene filas inesperadas o divergentes."""
        provincias = {p["codigo"]: p for p in registros}
        municipios = {
            m["codigo"]: m for p in registros for m in p["municipios"]
        }

        for provincia in Provincia.objects.all():
            esperada = provincias.get(provincia.codigo)
            if esperada is None:
                raise CommandError(
                    f"La base contiene la provincia {provincia.codigo} "
                    f"({provincia.nombre}), que no está en el catálogo."
                )
            if provincia.nombre != esperada["nombre"]:
                raise CommandError(
                    f"La provincia {provincia.codigo} tiene el nombre "
                    f"{provincia.nombre!r}; el catálogo indica "
                    f"{esperada['nombre']!r}. No se sobrescribirá."
                )
            if provincia.tipo != esperada["tipo"]:
                raise CommandError(
                    f"El tipo de la provincia {provincia.codigo} diverge del catálogo."
                )
            if not provincia.habilitado:
                raise CommandError(
                    f"La provincia {provincia.codigo} está deshabilitada; "
                    "se requiere revisión manual."
                )

        for municipio in Municipio.objects.select_related("provincia"):
            esperado = municipios.get(municipio.codigo)
            if esperado is None:
                raise CommandError(
                    f"La base contiene el municipio {municipio.codigo} "
                    f"({municipio.nombre}), que no está en el catálogo."
                )
            if municipio.nombre != esperado["nombre"]:
                raise CommandError(
                    f"El municipio {municipio.codigo} tiene el nombre "
                    f"{municipio.nombre!r}; el catálogo indica "
                    f"{esperado['nombre']!r}. No se sobrescribirá."
                )
            if municipio.provincia.codigo != esperado["provincia"]:
                raise CommandError(
                    f"El municipio {municipio.codigo} pertenece a "
                    f"{municipio.provincia.codigo}; el catálogo indica "
                    f"{esperado['provincia']}. No se sobrescribirá."
                )

    # ------------------------------------------------------------------
    # Resumen y escritura
    # ------------------------------------------------------------------

    def _resumen(self, registros, ruta, es_dry_run):
        provincias_existentes = set(
            Provincia.objects.values_list("codigo", flat=True)
        )
        municipios_existentes = set(
            Municipio.objects.values_list("codigo", flat=True)
        )
        hash_archivo = hashlib.sha256(ruta.read_bytes()).hexdigest()

        self.stdout.write("Catálogo CoDPA — validación completa")
        self.stdout.write(f"Archivo: {ruta}")
        self.stdout.write(f"SHA-256: {hash_archivo}")
        self.stdout.write(
            "División de primer nivel: 16 (15 provincias + 1 municipio especial)"
        )
        self.stdout.write(
            "Municipios: 168 (167 provinciales + 1 especial)"
        )
        self.stdout.write("")
        self.stdout.write("Código  Nombre                     Municipios")
        for provincia in registros:
            self.stdout.write(
                f"{provincia['codigo']:<7} "
                f"{provincia['nombre']:<26} "
                f"{len(provincia['municipios'])}"
            )

        nuevas = sum(
            p["codigo"] not in provincias_existentes for p in registros
        )
        nuevos = sum(
            m["codigo"] not in municipios_existentes
            for p in registros
            for m in p["municipios"]
        )
        self.stdout.write("")
        self.stdout.write(
            f"A crear: {nuevas} divisiones, {nuevos} municipios."
        )
        self.stdout.write(
            f"Ya existen y coinciden: {16 - nuevas} divisiones, "
            f"{168 - nuevos} municipios."
        )
        self.stdout.write(
            "Códigos únicos, prefijos correctos, nombres no vacíos: verificado."
        )
        self.stdout.write(
            "Fila vacía 14 de Camagüey: excluida."
        )
        self.stdout.write(f"Escritura: {'no' if es_dry_run else 'sí'}")

    @staticmethod
    def _crear(registros):
        provincias_existentes = set(
            Provincia.objects.values_list("codigo", flat=True)
        )
        municipios_existentes = set(
            Municipio.objects.values_list("codigo", flat=True)
        )
        creadas = 0
        creados = 0

        for fila in registros:
            if fila["codigo"] in provincias_existentes:
                provincia = Provincia.objects.get(codigo=fila["codigo"])
            else:
                provincia = Provincia(
                    codigo=fila["codigo"],
                    nombre=fila["nombre"],
                    tipo=fila["tipo"],
                    habilitado=True,
                )
                provincia.save()
                creadas += 1

            for municipio_fila in fila["municipios"]:
                if municipio_fila["codigo"] in municipios_existentes:
                    continue
                municipio = Municipio(
                    codigo=municipio_fila["codigo"],
                    nombre=municipio_fila["nombre"],
                    provincia=provincia,
                )
                municipio.save()
                creados += 1

        return creadas, creados
