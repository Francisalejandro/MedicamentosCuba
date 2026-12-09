"""Comprobaciones de consistencia de la migración 0005 (Subfase 12C-G2)."""

import importlib

from django.db import migrations, models
from django.test import SimpleTestCase

from apps.medicines.models import MedicamentoPrincipio

NOMBRE_RESTRICCION = (
    "medicines_medicamento_pr_medicamento_id_principio_206c39fc_uniq"
)
TABLA_INTERMEDIA = "medicines_medicamento_principios_activos"


class ModeloIntermedioConsistenteTests(SimpleTestCase):
    """El modelo refleja la tabla M2M creada por la migración 0002."""

    def test_tabla_y_campos(self):
        self.assertEqual(MedicamentoPrincipio._meta.db_table, TABLA_INTERMEDIA)
        nombres = {campo.name for campo in MedicamentoPrincipio._meta.fields}
        self.assertTrue({"id", "medicamento", "principio_activo"} <= nombres)
        self.assertEqual(
            MedicamentoPrincipio._meta.get_field("medicamento").column,
            "medicamento_id",
        )
        self.assertEqual(
            MedicamentoPrincipio._meta.get_field("principio_activo").column,
            "principioactivo_id",
        )

    def test_restriccion_unica_declarada_en_el_modelo(self):
        restricciones = [
            restriccion
            for restriccion in MedicamentoPrincipio._meta.constraints
            if isinstance(restriccion, models.UniqueConstraint)
        ]
        self.assertEqual(len(restricciones), 1)
        self.assertEqual(restricciones[0].name, NOMBRE_RESTRICCION)
        self.assertEqual(
            set(restricciones[0].fields), {"medicamento", "principio_activo"}
        )


class Migracion0005ConsistenteTests(SimpleTestCase):
    """La migración usa el estado sin recrear la tabla existente."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.modulo = importlib.import_module(
            "apps.medicines.migrations.0005_modelo_ampliado"
        )

    def _separadas(self):
        return [
            operacion
            for operacion in self.modulo.Migration.operations
            if isinstance(operacion, migrations.SeparateDatabaseAndState)
        ]

    def test_bloque_state_database(self):
        separadas = self._separadas()
        self.assertEqual(len(separadas), 1)
        self.assertEqual(separadas[0].database_operations, [])

    def test_estado_registra_modelo_tabla_y_restriccion(self):
        separadas = self._separadas()[0]
        creados = [
            operacion
            for operacion in separadas.state_operations
            if isinstance(operacion, migrations.CreateModel)
        ]
        self.assertEqual(len(creados), 1)
        self.assertEqual(creados[0].options["db_table"], TABLA_INTERMEDIA)
        restricciones = [
            restriccion
            for restriccion in creados[0].options.get("constraints", [])
            if isinstance(restriccion, models.UniqueConstraint)
        ]
        self.assertEqual(len(restricciones), 1)
        self.assertEqual(restricciones[0].name, NOMBRE_RESTRICCION)

    def test_estado_cambia_la_m2m_sin_ddl(self):
        separadas = self._separadas()[0]
        alterados = [
            operacion
            for operacion in separadas.state_operations
            if isinstance(operacion, migrations.AlterField)
        ]
        self.assertEqual(len(alterados), 1)
        self.assertEqual(alterados[0].model_name_lower, "medicamento")
        self.assertEqual(alterados[0].name, "principios_activos")
        self.assertEqual(
            alterados[0].field.remote_field.through,
            "medicines.MedicamentoPrincipio",
        )

    def test_solo_se_anaden_dos_columnas_a_la_intermedia(self):
        campos = [
            operacion.name
            for operacion in self.modulo.Migration.operations
            if isinstance(operacion, migrations.AddField)
            and operacion.model_name_lower == "medicamentoprincipio"
        ]
        self.assertEqual(set(campos), {"orden", "concentracion_componente"})

    def test_migracion_inversa_disponible(self):
        self.assertTrue(callable(self.modulo.recalcular_claves))
        self.assertTrue(callable(self.modulo.restaurar_claves))
