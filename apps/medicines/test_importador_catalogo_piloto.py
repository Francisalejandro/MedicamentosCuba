"""Pruebas del importador del catálogo piloto (Subfase 12C-H1)."""

import json
import tempfile
from io import StringIO
from pathlib import Path

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext

from apps.audit.models import RegistroAuditoria
from apps.inventory.models import Inventario, MovimientoInventario
from apps.medicines.management.commands.importar_catalogo_piloto import (
    ANIO_DOCUMENTO,
    INSTITUCION,
    NOMBRE_DOCUMENTO,
    SHA256_FUENTE,
    URL_FUENTE,
)
from apps.medicines.models import (
    FuenteCatalogo,
    Medicamento,
    MedicamentoPrincipio,
    PrincipioActivo,
    RegistroProcedenciaMedicamento,
)

CATALOGO = (
    Path(settings.BASE_DIR)
    / "data"
    / "medicamentos"
    / "catalogo_piloto_20.json"
)


class BaseImportadorTests(TestCase):
    """Utilidades comunes: ejecución y copia modificable del JSON."""

    def ejecutar(self, *argumentos):
        salida = StringIO()
        call_command(
            "importar_catalogo_piloto",
            *argumentos,
            stdout=salida,
        )
        return salida.getvalue()

    def copia_modificada(self, mutador=None):
        datos = json.loads(CATALOGO.read_text(encoding="utf-8"))
        if mutador is not None:
            mutador(datos)
        carpeta = tempfile.TemporaryDirectory()
        self.addCleanup(carpeta.cleanup)
        ruta = Path(carpeta.name) / "catalogo.json"
        ruta.write_text(
            json.dumps(datos, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return ruta

    def assert_catalogo_vacio(self):
        self.assertEqual(Medicamento.objects.count(), 0)
        self.assertEqual(PrincipioActivo.objects.count(), 0)
        self.assertEqual(FuenteCatalogo.objects.count(), 0)
        self.assertEqual(RegistroProcedenciaMedicamento.objects.count(), 0)
        self.assertEqual(MedicamentoPrincipio.objects.count(), 0)


class SimulacionTests(BaseImportadorTests):
    """El modo por defecto no escribe y describe el plan completo."""

    def test_simulacion_por_defecto_no_escribe(self):
        with CaptureQueriesContext(connection) as consultas:
            salida = self.ejecutar()

        self.assertIn("Modo simulación", salida)
        self.assert_catalogo_vacio()

        escrituras = [
            consulta["sql"]
            for consulta in consultas.captured_queries
            if consulta["sql"].lstrip().upper().startswith(
                ("INSERT", "UPDATE", "DELETE")
            )
        ]
        self.assertEqual(escrituras, [])

    def test_simulacion_informa_el_plan(self):
        salida = self.ejecutar()
        self.assertIn("Registros validados: 20", salida)
        self.assertIn("pendientes: 0", salida)
        self.assertIn("conflictos: 0", salida)
        self.assertIn("Medicamentos: 20 nuevos, 0 existentes", salida)
        self.assertIn(
            "Principios activos únicos: 21 nuevos, 0 existentes", salida
        )
        self.assertIn(
            "Relaciones MedicamentoPrincipio: 23 nuevas, 0 existentes",
            salida,
        )
        self.assertIn("Procedencias: 20 nuevas, 0 existentes", salida)
        self.assertIn("Niveles de distribución ignorados: 0", salida)
        self.assertIn("Escritura: no", salida)

    def test_detalle_lista_los_veinte_registros(self):
        salida = self.ejecutar("--detalle")
        self.assertEqual(salida.count(" | nuevo | principios:"), 20)
        self.assertIn("33892401060000 | Amoxicilina + Sulbactam", salida)


class EscrituraTests(BaseImportadorTests):
    """La escritura explícita crea el catálogo de forma atómica."""

    def test_escritura_crea_catalogo_completo(self):
        salida = self.ejecutar("--escribir")
        self.assertIn("Importación terminada", salida)

        self.assertEqual(Medicamento.objects.count(), 20)
        self.assertEqual(PrincipioActivo.objects.count(), 21)
        self.assertEqual(FuenteCatalogo.objects.count(), 1)
        self.assertEqual(RegistroProcedenciaMedicamento.objects.count(), 20)
        self.assertEqual(MedicamentoPrincipio.objects.count(), 23)
        self.assertEqual(Inventario.objects.count(), 0)
        self.assertEqual(MovimientoInventario.objects.count(), 0)
        self.assertEqual(RegistroAuditoria.objects.count(), 0)

    def test_escritura_es_idempotente(self):
        self.ejecutar("--escribir")
        salida = self.ejecutar("--escribir")

        self.assertEqual(Medicamento.objects.count(), 20)
        self.assertEqual(PrincipioActivo.objects.count(), 21)
        self.assertEqual(FuenteCatalogo.objects.count(), 1)
        self.assertEqual(RegistroProcedenciaMedicamento.objects.count(), 20)
        self.assertEqual(MedicamentoPrincipio.objects.count(), 23)
        self.assertIn("0 medicamentos nuevos, 20 existentes", salida)
        self.assertIn("0 principios nuevos, 21 existentes", salida)
        self.assertIn(
            "Relaciones MedicamentoPrincipio: 0 nuevas, 23 existentes",
            salida,
        )
        self.assertIn("Procedencias: 0 nuevas, 20 existentes", salida)

    def test_mapeo_de_campos_y_procedencia(self):
        self.ejecutar("--escribir")

        medicamento = Medicamento.objects.get(codigo_cup="33891885350000")
        self.assertEqual(medicamento.nombre, "Acetazolamida")
        self.assertEqual(medicamento.principio_activo, "Acetazolamida")
        self.assertEqual(medicamento.concentracion, "250 mg")
        self.assertEqual(medicamento.forma_farmaceutica, "Tabletas")
        self.assertEqual(medicamento.presentacion_comercial, "Estuche")
        self.assertEqual(medicamento.contenido_envase, "20 tabletas")
        # Campo heredado: la forma farmacéutica, no el recipiente.
        self.assertEqual(medicamento.presentacion, "Tabletas")
        self.assertEqual(medicamento.nombre_normalizado, "acetazolamida")
        self.assertTrue(medicamento.activo)

        fuente = FuenteCatalogo.objects.get()
        self.assertEqual(fuente.institucion, INSTITUCION)
        self.assertEqual(fuente.nombre_documento, NOMBRE_DOCUMENTO)
        self.assertEqual(fuente.anio, ANIO_DOCUMENTO)
        self.assertEqual(fuente.url, URL_FUENTE)
        self.assertEqual(fuente.sha256, SHA256_FUENTE)
        self.assertIn("no certifica disponibilidad", fuente.observaciones)

        procedencia = medicamento.procedencias.get()
        self.assertEqual(procedencia.fuente, fuente)
        self.assertEqual(procedencia.codigo_cup_fuente, "33891885350000")
        self.assertTrue(
            procedencia.descripcion_original.startswith("1 A C E T")
        )
        self.assertEqual(procedencia.pagina_fuente, 8)
        self.assertEqual(procedencia.estado_verificacion, "verificado")
        self.assertEqual(procedencia.metodo_verificacion, "revision_visual")
        self.assertTrue(procedencia.es_edicion_actual)
        self.assertIn("No se afirma vigencia", procedencia.observaciones)

    def test_principios_combinados_con_orden_y_sin_division(self):
        self.ejecutar("--escribir")

        esperados = {
            "33892401060000": ["Amoxicilina", "Sulbactam"],
            "33899936690000": ["Atazanavir", "Ritonavir"],
            "33893441110000": ["Ciproterona", "Etinilestradiol"],
        }
        for cup, nombres in esperados.items():
            medicamento = Medicamento.objects.get(codigo_cup=cup)
            relaciones = list(
                medicamento.principios_detalle.order_by("orden")
            )
            self.assertEqual(
                [relacion.principio_activo.nombre for relacion in relaciones],
                nombres,
            )
            self.assertEqual(
                [relacion.orden for relacion in relaciones],
                list(range(1, len(nombres) + 1)),
            )
            self.assertTrue(
                all(
                    relacion.concentracion_componente is None
                    for relacion in relaciones
                )
            )
            self.assertEqual(
                medicamento.principio_activo, " + ".join(nombres)
            )

    def test_reutiliza_principios_repetidos(self):
        self.ejecutar("--escribir")

        aciclovir = PrincipioActivo.objects.get(
            nombre_normalizado="aciclovir"
        )
        amoxicilina = PrincipioActivo.objects.get(
            nombre_normalizado="amoxicilina"
        )
        self.assertEqual(aciclovir.medicamentos.count(), 2)
        self.assertEqual(amoxicilina.medicamentos.count(), 2)
        self.assertEqual(
            Medicamento.objects.filter(
                codigo_cup__in=[
                    "33892495220000",
                    "33892494970000",
                ]
            ).count(),
            2,
        )

    def test_principio_acentuado_se_crea_una_sola_vez(self):
        self.ejecutar("--escribir")
        principio = PrincipioActivo.objects.get(
            nombre_normalizado="acido folico"
        )
        self.assertEqual(principio.nombre, "Ácido fólico")
        self.assertEqual(principio.medicamentos.count(), 1)


class ValidacionTests(BaseImportadorTests):
    """Los datos inválidos o incompletos no producen escrituras parciales."""

    def test_cup_invalido_aborta(self):
        ruta = self.copia_modificada(
            lambda datos: datos["medicamentos"][0].__setitem__(
                "codigo_cup", "123"
            )
        )
        with self.assertRaises(CommandError):
            self.ejecutar("--archivo", str(ruta), "--escribir")
        self.assert_catalogo_vacio()

    def test_cup_duplicado_aborta(self):
        def duplicar(datos):
            datos["medicamentos"][1]["codigo_cup"] = datos["medicamentos"][0][
                "codigo_cup"
            ]

        ruta = self.copia_modificada(duplicar)
        with self.assertRaises(CommandError):
            self.ejecutar("--archivo", str(ruta), "--escribir")
        self.assert_catalogo_vacio()

    def test_sin_principios_queda_pendiente_y_no_escribe(self):
        ruta = self.copia_modificada(
            lambda datos: datos["medicamentos"][0].__setitem__(
                "principios_activos", []
            )
        )
        salida = self.ejecutar("--archivo", str(ruta))
        self.assertIn("pendientes: 1", salida)
        self.assertIn("sin principios activos documentados", salida)

        with self.assertRaises(CommandError):
            self.ejecutar("--archivo", str(ruta), "--escribir")
        self.assert_catalogo_vacio()

    def test_fuente_con_sha_distinto_aborta(self):
        ruta = self.copia_modificada(
            lambda datos: datos["fuente"].__setitem__(
                "sha256_documento", "0" * 64
            )
        )
        with self.assertRaises(CommandError):
            self.ejecutar("--archivo", str(ruta), "--escribir")
        self.assert_catalogo_vacio()

    def test_verificacion_visual_pendiente_no_importa(self):
        ruta = self.copia_modificada(
            lambda datos: datos["medicamentos"][0]["verificacion_visual"].__setitem__(
                "estado", "pendiente"
            )
        )
        salida = self.ejecutar("--archivo", str(ruta))
        self.assertIn("pendientes: 1", salida)

        with self.assertRaises(CommandError):
            self.ejecutar("--archivo", str(ruta), "--escribir")
        self.assert_catalogo_vacio()

    def test_escribir_y_simular_juntos_aborta(self):
        with self.assertRaises(CommandError):
            self.ejecutar("--escribir", "--simular")
        self.assert_catalogo_vacio()


class ConflictoTests(BaseImportadorTests):
    """Los datos existentes no se sobrescriben ni se duplican."""

    def test_cup_existente_con_datos_distintos_aborta(self):
        Medicamento.objects.create(
            nombre="Otro medicamento",
            principio_activo="Otro",
            concentracion="1 mg",
            presentacion="Tabletas",
            codigo_cup="33891885350000",
        )
        with self.assertRaises(CommandError):
            self.ejecutar("--escribir")

        self.assertEqual(Medicamento.objects.count(), 1)
        self.assertEqual(PrincipioActivo.objects.count(), 0)
        self.assertEqual(FuenteCatalogo.objects.count(), 0)
        self.assertEqual(RegistroProcedenciaMedicamento.objects.count(), 0)
        self.assertEqual(MedicamentoPrincipio.objects.count(), 0)

    def test_colision_de_identidad_sin_cup_aborta(self):
        Medicamento.objects.create(
            nombre="Acetazolamida",
            principio_activo="Acetazolamida",
            concentracion="250 mg",
            presentacion="Tabletas",
        )
        with self.assertRaises(CommandError):
            self.ejecutar("--escribir")
        self.assertEqual(Medicamento.objects.count(), 1)
        self.assertEqual(FuenteCatalogo.objects.count(), 0)

    def test_principio_deshabilitado_aborta(self):
        PrincipioActivo.objects.create(
            nombre="Acetazolamida", habilitado=False
        )
        with self.assertRaises(CommandError):
            self.ejecutar("--escribir")
        self.assertEqual(Medicamento.objects.count(), 0)
        self.assertEqual(FuenteCatalogo.objects.count(), 0)

    def test_procedencia_revisada_no_se_sobrescribe(self):
        self.ejecutar("--escribir")
        procedencia = RegistroProcedenciaMedicamento.objects.get(
            medicamento__codigo_cup="33891885350000"
        )
        procedencia.observaciones = "Revisión manual conservada"
        procedencia.save(update_fields=["observaciones"])

        with self.assertRaises(CommandError):
            self.ejecutar("--escribir")

        procedencia.refresh_from_db()
        self.assertEqual(
            procedencia.observaciones, "Revisión manual conservada"
        )
        self.assertEqual(RegistroProcedenciaMedicamento.objects.count(), 20)
        self.assertEqual(Medicamento.objects.count(), 20)

    def test_orden_de_relacion_revisado_no_se_sobrescribe(self):
        self.ejecutar("--escribir")
        relacion = MedicamentoPrincipio.objects.get(
            medicamento__codigo_cup="33892401060000",
            principio_activo__nombre="Sulbactam",
        )
        relacion.orden = 9
        relacion.save(update_fields=["orden"])

        with self.assertRaises(CommandError):
            self.ejecutar("--escribir")

        relacion.refresh_from_db()
        self.assertEqual(relacion.orden, 9)
        self.assertEqual(MedicamentoPrincipio.objects.count(), 23)

    def test_fuente_divergente_no_se_sobrescribe(self):
        FuenteCatalogo.objects.create(
            institucion=INSTITUCION,
            nombre_documento=NOMBRE_DOCUMENTO,
            anio=ANIO_DOCUMENTO,
            url="https://example.org/otro-documento.pdf",
            sha256=SHA256_FUENTE,
            observaciones="Revisión manual",
        )
        with self.assertRaises(CommandError):
            self.ejecutar("--escribir")

        fuente = FuenteCatalogo.objects.get()
        self.assertEqual(fuente.url, "https://example.org/otro-documento.pdf")
        self.assertEqual(fuente.observaciones, "Revisión manual")
        self.assertEqual(Medicamento.objects.count(), 0)

    def test_fuente_existente_se_reutiliza_sin_sobrescribir(self):
        fuente = FuenteCatalogo.objects.create(
            institucion=INSTITUCION,
            nombre_documento=NOMBRE_DOCUMENTO,
            anio=ANIO_DOCUMENTO,
            url=URL_FUENTE,
            sha256=SHA256_FUENTE,
            observaciones="Revisión manual conservada",
        )
        self.ejecutar("--escribir")

        self.assertEqual(FuenteCatalogo.objects.count(), 1)
        fuente.refresh_from_db()
        self.assertEqual(fuente.observaciones, "Revisión manual conservada")
        self.assertEqual(Medicamento.objects.count(), 20)
        self.assertEqual(RegistroProcedenciaMedicamento.objects.count(), 20)
