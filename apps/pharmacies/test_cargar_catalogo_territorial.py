"""Pruebas del comando de carga del catálogo territorial CoDPA.

Se ejecutan con ``config.settings_tests`` (SQLite en memoria); nunca escriben
en la base real.
"""

import json
import tempfile
from pathlib import Path

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from apps.pharmacies.models import Municipio, Provincia

ARCHIVO = (
    Path(__file__).resolve().parents[2]
    / "data"
    / "territorios"
    / "codpa_onei_2022.json"
)


class CargarCatalogoTerritorialTests(TestCase):
    """Validación, idempotencia y seguridad de la carga inicial."""

    def test_dry_run_no_escribe_registros(self):
        call_command("cargar_catalogo_territorial", "--dry-run", verbosity=0)

        self.assertEqual(Provincia.objects.count(), 0)
        self.assertEqual(Municipio.objects.count(), 0)

    def test_la_carga_crea_16_divisiones_y_168_municipios(self):
        call_command("cargar_catalogo_territorial", verbosity=0)

        self.assertEqual(Provincia.objects.count(), 16)
        self.assertEqual(Municipio.objects.count(), 168)
        self.assertEqual(
            Provincia.objects.filter(tipo=Provincia.Tipo.MUNICIPIO_ESPECIAL).count(),
            1,
        )
        isla = Provincia.objects.get(codigo="40")
        self.assertEqual(isla.tipo, Provincia.Tipo.MUNICIPIO_ESPECIAL)
        especial = Municipio.objects.get(codigo="4001")
        self.assertEqual(especial.provincia, isla)
        self.assertEqual(
            Municipio.objects.exclude(provincia__codigo="40").count(), 167
        )

    def test_todos_los_municipios_tienen_el_prefijo_correcto(self):
        call_command("cargar_catalogo_territorial", verbosity=0)

        for municipio in Municipio.objects.select_related("provincia"):
            self.assertEqual(
                municipio.codigo[:2], municipio.provincia.codigo
            )
            self.assertTrue(municipio.nombre_normalizado)

    def test_una_segunda_ejecucion_no_duplica_ni_cambia_registros(self):
        call_command("cargar_catalogo_territorial", verbosity=0)
        nombres_antes = list(
            Provincia.objects.values_list("codigo", "nombre")
        )
        municipios_antes = list(
            Municipio.objects.values_list("codigo", "nombre", "provincia_id")
        )

        call_command("cargar_catalogo_territorial", verbosity=0)

        self.assertEqual(Provincia.objects.count(), 16)
        self.assertEqual(Municipio.objects.count(), 168)
        self.assertEqual(
            list(Provincia.objects.values_list("codigo", "nombre")),
            nombres_antes,
        )
        self.assertEqual(
            list(
                Municipio.objects.values_list(
                    "codigo", "nombre", "provincia_id"
                )
            ),
            municipios_antes,
        )

    def test_un_codigo_duplicado_aborta_sin_escribir(self):
        datos = json.loads(ARCHIVO.read_text(encoding="utf-8"))
        datos["provincias"][0]["municipios"][1]["codigo"] = "2101"

        with tempfile.TemporaryDirectory() as temporal:
            ruta = Path(temporal) / "catalogo_invalido.json"
            ruta.write_text(
                json.dumps(datos, ensure_ascii=False), encoding="utf-8"
            )
            with self.assertRaises(CommandError):
                call_command(
                    "cargar_catalogo_territorial",
                    "--archivo",
                    str(ruta),
                    verbosity=0,
                )

        self.assertEqual(Provincia.objects.count(), 0)
        self.assertEqual(Municipio.objects.count(), 0)

    def test_una_fila_inexperada_en_la_base_aborta_la_carga(self):
        Provincia.objects.create(
            codigo="99", nombre="Territorio inesperado"
        )

        with self.assertRaises(CommandError):
            call_command("cargar_catalogo_territorial", verbosity=0)

        self.assertEqual(Provincia.objects.count(), 1)
        self.assertEqual(Municipio.objects.count(), 0)
