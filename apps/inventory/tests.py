"""Pruebas unitarias de los modelos de inventario, sin base de datos.

Las reglas que dependen de la base de datos, de asignaciones reales y del
servicio transaccional se comprueban en
``apps/inventory/integration_tests.py`` con ``config.settings_tests``.
"""

from unittest import mock

from django.contrib import admin
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import ProtectedError
from django.test import SimpleTestCase

from apps.accounts.backends import PlatformAdminBackend
from apps.accounts.models import User
from apps.inventory.admin import InventarioAdmin, MovimientoInventarioAdmin
from apps.inventory.models import (
    Inventario,
    MovimientoInventario,
    errores_contexto_laboral,
)
from apps.medicines.models import Medicamento
from apps.pharmacies.models import Farmacia


class InventarioModeloTests(SimpleTestCase):
    """Estructura declarativa de Inventario."""

    def test_campos_del_modelo(self):
        nombres = [campo.name for campo in Inventario._meta.fields]

        self.assertEqual(
            nombres,
            [
                "id",
                "farmacia",
                "medicamento",
                "cantidad",
                "fecha_actualizacion",
            ],
        )

    def test_la_cantidad_es_un_entero_positivo_con_valor_inicial_cero(self):
        campo = Inventario._meta.get_field("cantidad")

        self.assertIsInstance(campo, models.PositiveIntegerField)
        self.assertEqual(campo.default, 0)
        self.assertTrue(campo.validators)

    def test_la_fecha_de_actualizacion_es_automatica_y_no_editable(self):
        campo = Inventario._meta.get_field("fecha_actualizacion")

        self.assertFalse(campo.editable)
        self.assertTrue(callable(campo.default))

    def test_las_relaciones_protegen_el_historial(self):
        farmacia = Inventario._meta.get_field("farmacia")
        medicamento = Inventario._meta.get_field("medicamento")

        self.assertIs(farmacia.remote_field.on_delete, models.PROTECT)
        self.assertIs(medicamento.remote_field.on_delete, models.PROTECT)
        self.assertEqual(
            farmacia.remote_field.related_name, "inventarios"
        )
        self.assertEqual(
            medicamento.remote_field.related_name, "inventarios"
        )

    def test_restriccion_de_unicidad_por_farmacia_y_medicamento(self):
        restriccion = next(
            restriccion
            for restriccion in Inventario._meta.constraints
            if restriccion.name
            == "inventario_unico_por_farmacia_y_medicamento"
        )

        self.assertIsInstance(restriccion, models.UniqueConstraint)
        self.assertEqual(
            restriccion.fields, ("farmacia", "medicamento")
        )

    def test_restriccion_de_cantidad_no_negativa(self):
        restriccion = next(
            restriccion
            for restriccion in Inventario._meta.constraints
            if restriccion.name == "inventario_cantidad_no_negativa"
        )

        self.assertIsInstance(restriccion, models.CheckConstraint)

    def test_ordenamiento_por_farmacia_y_medicamento(self):
        self.assertEqual(
            Inventario._meta.ordering,
            (
                "farmacia__nombre",
                "medicamento__nombre",
                "medicamento__concentracion",
            ),
        )

    def test_representacion_textual(self):
        inventario = Inventario(
            farmacia=Farmacia(nombre="Farmacia Central"),
            medicamento=Medicamento(
                nombre="Paracetamol",
                concentracion="500 mg",
                presentacion="tabletas",
            ),
            cantidad=12,
        )

        self.assertEqual(
            str(inventario),
            "Paracetamol 500 mg (tabletas) en Farmacia Central: 12",
        )

    def test_pertenece_a_inventory(self):
        self.assertEqual(Inventario._meta.app_label, "inventory")


class MovimientoInventarioModeloTests(SimpleTestCase):
    """Estructura declarativa de MovimientoInventario."""

    def test_campos_del_modelo(self):
        nombres = [campo.name for campo in MovimientoInventario._meta.fields]

        self.assertEqual(
            nombres,
            [
                "id",
                "inventario",
                "trabajador",
                "asignacion",
                "cantidad_anterior",
                "cantidad_nueva",
                "tipo",
                "fecha",
                "observacion",
            ],
        )

    def test_tipos_de_movimiento_con_etiquetas_en_espanol(self):
        campo = MovimientoInventario._meta.get_field("tipo")
        etiquetas = {valor: str(etiqueta) for valor, etiqueta in campo.choices}

        self.assertEqual(
            list(etiquetas),
            ["registro_inicial", "entrada", "salida", "correccion"],
        )
        self.assertEqual(etiquetas["registro_inicial"], "Registro inicial")
        self.assertEqual(etiquetas["entrada"], "Entrada")
        self.assertEqual(etiquetas["salida"], "Salida")
        self.assertEqual(
            etiquetas["correccion"], "Corrección de inventario"
        )

    def test_las_relaciones_protegen_el_historial(self):
        relacionados = {
            "inventario": "movimientos",
            "trabajador": "movimientos_inventario",
            "asignacion": "movimientos_inventario",
        }
        for nombre, related_name in relacionados.items():
            with self.subTest(campo=nombre):
                campo = MovimientoInventario._meta.get_field(nombre)
                self.assertIs(campo.remote_field.on_delete, models.PROTECT)
                self.assertEqual(
                    campo.remote_field.related_name, related_name
                )

    def test_las_cantidades_no_pueden_ser_negativas(self):
        for nombre in ("cantidad_anterior", "cantidad_nueva"):
            with self.subTest(campo=nombre):
                campo = MovimientoInventario._meta.get_field(nombre)
                self.assertIsInstance(campo, models.PositiveIntegerField)
                self.assertTrue(campo.validators)

    def test_restricciones_de_cantidades_no_negativas(self):
        nombres = {
            restriccion.name
            for restriccion in MovimientoInventario._meta.constraints
            if isinstance(restriccion, models.CheckConstraint)
        }

        self.assertIn("movimiento_cantidad_anterior_no_negativa", nombres)
        self.assertIn("movimiento_cantidad_nueva_no_negativa", nombres)

    def test_la_fecha_es_automatica_y_no_editable(self):
        campo = MovimientoInventario._meta.get_field("fecha")

        self.assertFalse(campo.editable)
        self.assertTrue(callable(campo.default))
        self.assertTrue(campo.db_index)

    def test_ordenamiento_del_mas_reciente_al_mas_antiguo(self):
        self.assertEqual(
            MovimientoInventario._meta.ordering, ("-fecha", "-pk")
        )

    def test_representacion_textual(self):
        movimiento = MovimientoInventario(
            inventario=Inventario(
                farmacia=Farmacia(nombre="Farmacia Central"),
                medicamento=Medicamento(
                    nombre="Paracetamol",
                    concentracion="500 mg",
                    presentacion="tabletas",
                ),
                cantidad=15,
            ),
            cantidad_anterior=10,
            cantidad_nueva=15,
            tipo=MovimientoInventario.Tipo.ENTRADA,
        )

        self.assertEqual(
            str(movimiento),
            "Entrada: 10 → 15 (Paracetamol 500 mg (tabletas) en "
            "Farmacia Central: 15)",
        )

    def test_un_movimiento_no_puede_eliminarse(self):
        movimiento = MovimientoInventario(pk=1)

        with self.assertRaises(ProtectedError):
            movimiento.delete()

    def test_un_movimiento_guardado_no_puede_modificarse(self):
        movimiento = MovimientoInventario(pk=1)
        movimiento._state.adding = False

        with self.assertRaises(ValidationError):
            movimiento.save()

    def test_contexto_laboral_obligatorio(self):
        errores = errores_contexto_laboral(None, None, None)

        self.assertIn("trabajador", errores)
        self.assertIn("asignacion", errores)


class AdministracionInventarioTests(SimpleTestCase):
    """Configuración de solo lectura del panel de administración."""

    def setUp(self):
        self.request = mock.Mock()
        self.inventario_admin = InventarioAdmin(Inventario, admin.site)
        self.movimiento_admin = MovimientoInventarioAdmin(
            MovimientoInventario, admin.site
        )

    def test_no_se_pueden_crear_inventarios_desde_el_admin(self):
        self.assertFalse(
            self.inventario_admin.has_add_permission(self.request)
        )

    def test_no_se_pueden_modificar_inventarios_desde_el_admin(self):
        self.assertFalse(
            self.inventario_admin.has_change_permission(self.request)
        )

    def test_no_se_pueden_eliminar_inventarios_desde_el_admin(self):
        self.assertFalse(
            self.inventario_admin.has_delete_permission(self.request)
        )

    def test_todos_los_campos_del_inventario_son_de_solo_lectura(self):
        campos = self.inventario_admin.get_readonly_fields(self.request)

        for nombre in (
            "farmacia",
            "medicamento",
            "cantidad",
            "fecha_actualizacion",
        ):
            with self.subTest(campo=nombre):
                self.assertIn(nombre, campos)

    def test_no_se_pueden_crear_movimientos_desde_el_admin(self):
        self.assertFalse(
            self.movimiento_admin.has_add_permission(self.request)
        )

    def test_no_se_pueden_modificar_movimientos_desde_el_admin(self):
        self.assertFalse(
            self.movimiento_admin.has_change_permission(self.request)
        )

    def test_no_se_pueden_eliminar_movimientos_desde_el_admin(self):
        self.assertFalse(
            self.movimiento_admin.has_delete_permission(self.request)
        )

    def test_todos_los_campos_del_movimiento_son_de_solo_lectura(self):
        campos = self.movimiento_admin.get_readonly_fields(self.request)

        for nombre in (
            "inventario",
            "trabajador",
            "asignacion",
            "cantidad_anterior",
            "cantidad_nueva",
            "tipo",
            "fecha",
            "observacion",
        ):
            with self.subTest(campo=nombre):
                self.assertIn(nombre, campos)


class PermisosDeInventarioTests(SimpleTestCase):
    """Comprueba el backend de permisos sin consultar la base de datos."""

    def setUp(self):
        self.backend = PlatformAdminBackend()

    def _usuario(self, **extra):
        datos = {
            "username": "usuario",
            "email": "usuario@example.com",
            "is_active": True,
        }
        datos.update(extra)
        return User(**datos)

    def test_el_administrador_solo_consulta_el_inventario(self):
        administrador = self._usuario(
            role=User.Role.ADMIN,
            is_staff=True,
        )

        self.assertTrue(
            self.backend.has_module_perms(administrador, "inventory")
        )
        for permiso in (
            "inventory.view_inventario",
            "inventory.view_movimientoinventario",
        ):
            with self.subTest(permiso=permiso):
                self.assertTrue(self.backend.has_perm(administrador, permiso))

    def test_el_administrador_no_escribe_en_el_inventario(self):
        administrador = self._usuario(
            role=User.Role.ADMIN,
            is_staff=True,
        )

        for permiso in (
            "inventory.add_inventario",
            "inventory.change_inventario",
            "inventory.delete_inventario",
            "inventory.add_movimientoinventario",
            "inventory.change_movimientoinventario",
            "inventory.delete_movimientoinventario",
        ):
            with self.subTest(permiso=permiso):
                self.assertFalse(self.backend.has_perm(administrador, permiso))

    def test_el_trabajador_no_gestiona_el_inventario(self):
        trabajador = self._usuario(role=User.Role.PHARMACY_WORKER)

        self.assertFalse(
            self.backend.has_module_perms(trabajador, "inventory")
        )
        self.assertFalse(
            self.backend.has_perm(
                trabajador, "inventory.change_inventario"
            )
        )

    def test_el_ciudadano_no_gestiona_el_inventario(self):
        ciudadano = self._usuario(role=User.Role.CITIZEN)

        self.assertFalse(
            self.backend.has_module_perms(ciudadano, "inventory")
        )
        self.assertFalse(
            self.backend.has_perm(
                ciudadano, "inventory.change_inventario"
            )
        )

    def test_un_administrador_inactivo_pierde_los_permisos(self):
        administrador = self._usuario(
            role=User.Role.ADMIN,
            is_staff=True,
            is_active=False,
        )

        self.assertFalse(
            self.backend.has_module_perms(administrador, "inventory")
        )
        self.assertFalse(
            self.backend.has_perm(
                administrador, "inventory.change_inventario"
            )
        )
