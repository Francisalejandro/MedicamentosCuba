"""Pruebas de integración de inventario con base de datos.

No se descubren con el patrón habitual ``test*.py``. Se ejecutan con una base
temporal en memoria porque el proyecto todavía no tiene migraciones propias:

    py manage.py test apps.inventory.integration_tests \
        --settings=config.settings_tests -v 1

``config.settings_tests`` marca las aplicaciones propias como no migradas para
que Django cree sus tablas con ``syncdb``. No se genera ninguna migración ni se
toca ``db.sqlite3``.

Limitación de concurrencia
--------------------------
SQLite no implementa ``SELECT ... FOR UPDATE``: Django ignora la cláusula y no
bloquea la fila. Las pruebas comprueban que el servicio vuelve a leer la fila
dentro de la transacción y que las operaciones sucesivas no pierden cambios.
La concurrencia real debe verificarse en PostgreSQL.
"""

from datetime import date, timedelta
from unittest import mock

from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction
from django.db.models import ProtectedError
from django.test import TestCase
from django.utils import timezone

from apps.accounts.models import User
from apps.inventory.models import Inventario, MovimientoInventario
from apps.inventory.services import (
    corregir_existencias,
    modificar_existencias,
    registrar_entrada,
    registrar_inventario,
    registrar_salida,
)
from apps.medicines.models import Medicamento
from apps.pharmacies.models import (
    AsignacionFarmacia,
    Farmacia,
    Municipio,
    Provincia,
)

FECHA_INICIO = date(2025, 1, 10)


class BaseInventarioTests(TestCase):
    """Datos comunes: territorio, farmacias, usuarios y medicamentos."""

    def setUp(self):
        self.provincia = Provincia.objects.create(
            codigo="23", nombre="La Habana"
        )
        self.municipio = Municipio.objects.create(
            codigo="2302",
            nombre="Plaza de la Revolución",
            provincia=self.provincia,
        )
        self.farmacia = Farmacia.objects.create(
            codigo="F-001",
            nombre="Farmacia Central",
            municipio=self.municipio,
            direccion="Calle 1 #2",
        )
        self.otra_farmacia = Farmacia.objects.create(
            codigo="F-002",
            nombre="Farmacia del Este",
            municipio=self.municipio,
            direccion="Calle 3 #4",
        )
        self.admin = User.objects.create_user(
            username="admin",
            email="admin@example.com",
            password="ClaveSegura-2026",
            role=User.Role.ADMIN,
        )
        self.trabajador = User.objects.create_user(
            username="trabajador",
            email="trabajador@example.com",
            password="ClaveSegura-2026",
            role=User.Role.PHARMACY_WORKER,
        )
        self.asignacion = AsignacionFarmacia.objects.create(
            trabajador=self.trabajador,
            farmacia=self.farmacia,
            fecha_inicio=FECHA_INICIO,
        )
        self.otro_trabajador = User.objects.create_user(
            username="otro-trabajador",
            email="otro-trabajador@example.com",
            password="ClaveSegura-2026",
            role=User.Role.PHARMACY_WORKER,
        )
        self.asignacion_otro = AsignacionFarmacia.objects.create(
            trabajador=self.otro_trabajador,
            farmacia=self.otra_farmacia,
            fecha_inicio=FECHA_INICIO,
        )
        self.ciudadano = User.objects.create_user(
            username="ciudadano",
            email="ciudadano@example.com",
            password="ClaveSegura-2026",
            role=User.Role.CITIZEN,
        )
        self.medicamento = Medicamento.objects.create(
            nombre="Paracetamol",
            principio_activo="Paracetamol",
            concentracion="500 mg",
            presentacion="tabletas",
        )
        self.otro_medicamento = Medicamento.objects.create(
            nombre="Ibuprofeno",
            principio_activo="Ibuprofeno",
            concentracion="400 mg",
            presentacion="tabletas",
        )

    def crear_inventario(
        self,
        cantidad=10,
        *,
        farmacia=None,
        medicamento=None,
        trabajador=None,
        asignacion=None,
        observacion="",
    ):
        return registrar_inventario(
            farmacia=farmacia or self.farmacia,
            medicamento=medicamento or self.medicamento,
            cantidad=cantidad,
            trabajador=trabajador or self.trabajador,
            asignacion=asignacion or self.asignacion,
            observacion=observacion,
        )


class InventarioBaseDeDatosTests(BaseInventarioTests):
    """Creación, unicidad y restricciones de cantidad."""

    def test_crea_un_inventario_con_su_registro_inicial(self):
        inventario = self.crear_inventario(12)

        self.assertEqual(inventario.cantidad, 12)
        self.assertIsNotNone(inventario.fecha_actualizacion)
        self.assertEqual(inventario.movimientos.count(), 1)

        movimiento = inventario.movimientos.get()
        self.assertEqual(
            movimiento.tipo, MovimientoInventario.Tipo.REGISTRO_INICIAL
        )
        self.assertEqual(movimiento.cantidad_anterior, 0)
        self.assertEqual(movimiento.cantidad_nueva, 12)
        self.assertEqual(movimiento.trabajador, self.trabajador)
        self.assertEqual(movimiento.asignacion, self.asignacion)
        self.assertIsNotNone(movimiento.fecha)

    def test_acepta_un_inventario_en_cero(self):
        inventario = self.crear_inventario(0)

        self.assertEqual(inventario.cantidad, 0)
        movimiento = inventario.movimientos.get()
        self.assertEqual(
            movimiento.tipo, MovimientoInventario.Tipo.REGISTRO_INICIAL
        )
        self.assertEqual(movimiento.cantidad_anterior, 0)
        self.assertEqual(movimiento.cantidad_nueva, 0)

    def test_acepta_la_creacion_directa_en_cero(self):
        inventario = Inventario.objects.create(
            farmacia=self.farmacia,
            medicamento=self.otro_medicamento,
            cantidad=0,
        )

        self.assertEqual(inventario.cantidad, 0)
        self.assertEqual(inventario.movimientos.count(), 0)

    def test_rechaza_una_cantidad_negativa(self):
        with self.assertRaises(ValidationError) as contexto:
            Inventario.objects.create(
                farmacia=self.farmacia,
                medicamento=self.medicamento,
                cantidad=-1,
            )

        self.assertIn("cantidad", contexto.exception.message_dict)
        self.assertEqual(Inventario.objects.count(), 0)

    def test_la_restriccion_de_base_de_datos_rechaza_la_cantidad_negativa(self):
        # SQL directo: bulk_create() está prohibido desde la Subfase 6 y ya no
        # sirve para evitar save()/clean(). La restricción CHECK se comprueba
        # insertando sin pasar por el ORM.
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute(
                        "INSERT INTO inventory_inventario "
                        "(farmacia_id, medicamento_id, cantidad, "
                        "fecha_actualizacion) VALUES (%s, %s, %s, %s)",
                        [
                            self.farmacia.pk,
                            self.medicamento.pk,
                            -1,
                            timezone.now(),
                        ],
                    )

    def test_unicidad_de_farmacia_y_medicamento(self):
        self.crear_inventario(5)

        with self.assertRaises(ValidationError) as contexto:
            self.crear_inventario(7)

        self.assertIn("__all__", contexto.exception.message_dict)
        self.assertEqual(Inventario.objects.count(), 1)

    def test_la_restriccion_de_base_de_datos_rechaza_el_duplicado(self):
        self.crear_inventario(5)

        # Igual que en la prueba anterior: se usa SQL directo porque
        # bulk_create() está prohibido por la protección del ORM.
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute(
                        "INSERT INTO inventory_inventario "
                        "(farmacia_id, medicamento_id, cantidad, "
                        "fecha_actualizacion) VALUES (%s, %s, %s, %s)",
                        [
                            self.farmacia.pk,
                            self.medicamento.pk,
                            7,
                            timezone.now(),
                        ],
                    )

    def test_no_permite_cambiar_la_cantidad_por_guardado_directo(self):
        inventario = self.crear_inventario(10)

        inventario.cantidad = 20

        with self.assertRaises(ValidationError) as contexto:
            inventario.save()

        self.assertIn("cantidad", contexto.exception.message_dict)
        inventario.refresh_from_db()
        self.assertEqual(inventario.cantidad, 10)
        self.assertEqual(inventario.movimientos.count(), 1)

    def test_no_permite_cambiar_la_farmacia_ni_el_medicamento(self):
        inventario = self.crear_inventario(10)

        inventario.farmacia = self.otra_farmacia
        with self.assertRaises(ValidationError) as contexto:
            inventario.save()
        self.assertIn("farmacia", contexto.exception.message_dict)

        inventario.farmacia = self.farmacia
        inventario.medicamento = self.otro_medicamento
        with self.assertRaises(ValidationError) as contexto:
            inventario.save()
        self.assertIn("medicamento", contexto.exception.message_dict)


class MovimientosBaseDeDatosTests(BaseInventarioTests):
    """Entradas, salidas, correcciones y tipos de movimiento."""

    def test_registra_una_entrada(self):
        inventario = self.crear_inventario(10)

        movimiento = registrar_entrada(
            inventario,
            5,
            self.trabajador,
            self.asignacion,
            "Compra mensual.",
        )

        inventario.refresh_from_db()
        self.assertEqual(inventario.cantidad, 15)
        self.assertEqual(
            movimiento.tipo, MovimientoInventario.Tipo.ENTRADA
        )
        self.assertEqual(movimiento.cantidad_anterior, 10)
        self.assertEqual(movimiento.cantidad_nueva, 15)
        self.assertEqual(movimiento.observacion, "Compra mensual.")
        self.assertEqual(inventario.movimientos.count(), 2)

    def test_registra_una_salida(self):
        inventario = self.crear_inventario(10)

        movimiento = registrar_salida(
            inventario, 4, self.trabajador, self.asignacion
        )

        inventario.refresh_from_db()
        self.assertEqual(inventario.cantidad, 6)
        self.assertEqual(
            movimiento.tipo, MovimientoInventario.Tipo.SALIDA
        )
        self.assertEqual(movimiento.cantidad_anterior, 10)
        self.assertEqual(movimiento.cantidad_nueva, 6)

    def test_permite_una_salida_hasta_cero(self):
        inventario = self.crear_inventario(10)

        movimiento = registrar_salida(
            inventario, 10, self.trabajador, self.asignacion
        )

        inventario.refresh_from_db()
        self.assertEqual(inventario.cantidad, 0)
        self.assertEqual(movimiento.cantidad_nueva, 0)

    def test_rechaza_una_salida_mayor_que_las_existencias(self):
        inventario = self.crear_inventario(10)

        with self.assertRaises(ValidationError) as contexto:
            registrar_salida(
                inventario, 11, self.trabajador, self.asignacion
            )

        self.assertIn("cantidad", contexto.exception.message_dict)
        inventario.refresh_from_db()
        self.assertEqual(inventario.cantidad, 10)
        self.assertEqual(inventario.movimientos.count(), 1)

    def test_registra_una_correccion(self):
        inventario = self.crear_inventario(10)

        movimiento = corregir_existencias(
            inventario,
            7,
            self.trabajador,
            self.asignacion,
            "Conteo físico.",
        )

        inventario.refresh_from_db()
        self.assertEqual(inventario.cantidad, 7)
        self.assertEqual(
            movimiento.tipo, MovimientoInventario.Tipo.CORRECCION
        )
        self.assertEqual(movimiento.cantidad_anterior, 10)
        self.assertEqual(movimiento.cantidad_nueva, 7)
        self.assertEqual(movimiento.observacion, "Conteo físico.")

    def test_la_correccion_puede_aumentar_la_cantidad(self):
        inventario = self.crear_inventario(10)

        movimiento = corregir_existencias(
            inventario,
            14,
            self.trabajador,
            self.asignacion,
            "Se encontraron unidades adicionales.",
        )

        self.assertEqual(movimiento.cantidad_anterior, 10)
        self.assertEqual(movimiento.cantidad_nueva, 14)

    def test_la_correccion_exige_observacion(self):
        inventario = self.crear_inventario(10)

        with self.assertRaises(ValidationError) as contexto:
            corregir_existencias(
                inventario, 7, self.trabajador, self.asignacion, "   "
            )

        self.assertIn("observacion", contexto.exception.message_dict)
        inventario.refresh_from_db()
        self.assertEqual(inventario.cantidad, 10)

    def test_modificar_existencias_deduce_entrada_o_salida(self):
        inventario = self.crear_inventario(10)

        salida = modificar_existencias(
            inventario, 8, self.trabajador, self.asignacion
        )
        self.assertEqual(salida.tipo, MovimientoInventario.Tipo.SALIDA)

        entrada = modificar_existencias(
            inventario, 12, self.trabajador, self.asignacion
        )
        self.assertEqual(entrada.tipo, MovimientoInventario.Tipo.ENTRADA)

    def test_no_permite_un_movimiento_sin_cambio(self):
        inventario = self.crear_inventario(10)

        with self.assertRaises(ValidationError) as contexto:
            modificar_existencias(
                inventario, 10, self.trabajador, self.asignacion
            )

        self.assertIn("cantidad", contexto.exception.message_dict)
        self.assertEqual(inventario.movimientos.count(), 1)

    def test_actualiza_la_fecha_de_actualizacion(self):
        inventario = self.crear_inventario(10)
        fecha_inicial = inventario.fecha_actualizacion

        registrar_entrada(inventario, 1, self.trabajador, self.asignacion)

        inventario.refresh_from_db()
        self.assertGreaterEqual(inventario.fecha_actualizacion, fecha_inicial)
        self.assertLessEqual(
            inventario.fecha_actualizacion, timezone.now()
        )


class ValidacionesDelMovimientoTests(BaseInventarioTests):
    """Reglas del modelo MovimientoInventario."""

    def _movimiento(self, **extra):
        datos = {
            "inventario": self.medicamento.inventarios.get(),
            "trabajador": self.trabajador,
            "asignacion": self.asignacion,
            "cantidad_anterior": 10,
            "cantidad_nueva": 15,
            "tipo": MovimientoInventario.Tipo.ENTRADA,
        }
        datos.update(extra)
        return MovimientoInventario(**datos)

    def setUp(self):
        super().setUp()
        self.inventario = self.crear_inventario(10)

    def test_rechaza_cantidades_negativas(self):
        for campo in ("cantidad_anterior", "cantidad_nueva"):
            with self.subTest(campo=campo):
                with self.assertRaises(ValidationError) as contexto:
                    self._movimiento(**{campo: -1}).full_clean()

                self.assertIn(campo, contexto.exception.message_dict)

    def test_la_restriccion_de_base_de_datos_rechaza_cantidades_negativas(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                MovimientoInventario.objects.bulk_create(
                    [
                        MovimientoInventario(
                            inventario=self.inventario,
                            trabajador=self.trabajador,
                            asignacion=self.asignacion,
                            cantidad_anterior=-1,
                            cantidad_nueva=5,
                            tipo=MovimientoInventario.Tipo.ENTRADA,
                        )
                    ]
                )

    def test_rechaza_movimientos_sin_cambio(self):
        for tipo in (
            MovimientoInventario.Tipo.ENTRADA,
            MovimientoInventario.Tipo.SALIDA,
            MovimientoInventario.Tipo.CORRECCION,
        ):
            with self.subTest(tipo=tipo):
                with self.assertRaises(ValidationError) as contexto:
                    self._movimiento(
                        tipo=tipo,
                        cantidad_anterior=10,
                        cantidad_nueva=10,
                        observacion="Motivo.",
                    ).full_clean()

                self.assertIn(
                    "cantidad_nueva", contexto.exception.message_dict
                )

    def test_el_registro_inicial_debe_partir_de_cero(self):
        with self.assertRaises(ValidationError) as contexto:
            self._movimiento(
                tipo=MovimientoInventario.Tipo.REGISTRO_INICIAL,
                cantidad_anterior=5,
                cantidad_nueva=10,
            ).full_clean()

        self.assertIn(
            "cantidad_anterior", contexto.exception.message_dict
        )

    def test_la_correccion_exige_observacion(self):
        with self.assertRaises(ValidationError) as contexto:
            self._movimiento(
                tipo=MovimientoInventario.Tipo.CORRECCION,
                cantidad_anterior=10,
                cantidad_nueva=8,
                observacion="   ",
            ).full_clean()

        self.assertIn("observacion", contexto.exception.message_dict)

    def test_rechaza_un_trabajador_inactivo(self):
        self.trabajador.is_active = False
        self.trabajador.save(update_fields=["is_active"])
        self.asignacion.refresh_from_db()

        with self.assertRaises(ValidationError) as contexto:
            self._movimiento().full_clean()

        self.assertIn("trabajador", contexto.exception.message_dict)

    def test_rechaza_un_usuario_que_no_es_trabajador(self):
        with self.assertRaises(ValidationError) as contexto:
            self._movimiento(trabajador=self.ciudadano).full_clean()

        self.assertIn("trabajador", contexto.exception.message_dict)

    def test_rechaza_una_asignacion_cerrada(self):
        self.asignacion.cerrar(date(2025, 2, 28))

        with self.assertRaises(ValidationError) as contexto:
            self._movimiento().full_clean()

        self.assertIn("asignacion", contexto.exception.message_dict)

    def test_rechaza_una_asignacion_de_otra_farmacia(self):
        with self.assertRaises(ValidationError) as contexto:
            self._movimiento(
                trabajador=self.otro_trabajador,
                asignacion=self.asignacion_otro,
            ).full_clean()

        self.assertIn("asignacion", contexto.exception.message_dict)

    def test_rechaza_una_asignacion_de_otro_trabajador(self):
        with self.assertRaises(ValidationError) as contexto:
            self._movimiento(asignacion=self.asignacion_otro).full_clean()

        self.assertIn("asignacion", contexto.exception.message_dict)

    def test_rechaza_un_inventario_de_farmacia_suspendida(self):
        self.farmacia.estado = Farmacia.Estado.SUSPENDIDA
        self.farmacia.save()

        with self.assertRaises(ValidationError) as contexto:
            self._movimiento().full_clean()

        self.assertIn("inventario", contexto.exception.message_dict)


class ContextoLaboralDelServicioTests(BaseInventarioTests):
    """El servicio rechaza trabajadores y asignaciones no autorizados."""

    def setUp(self):
        super().setUp()
        self.inventario = self.crear_inventario(10)

    def test_rechaza_un_trabajador_inactivo(self):
        self.trabajador.is_active = False
        self.trabajador.save(update_fields=["is_active"])
        self.asignacion.refresh_from_db()

        with self.assertRaises(ValidationError) as contexto:
            registrar_entrada(
                self.inventario, 1, self.trabajador, self.asignacion
            )

        self.assertIn("trabajador", contexto.exception.message_dict)
        self.inventario.refresh_from_db()
        self.assertEqual(self.inventario.cantidad, 10)

    def test_rechaza_un_usuario_que_no_es_trabajador(self):
        with self.assertRaises(ValidationError) as contexto:
            registrar_entrada(
                self.inventario, 1, self.ciudadano, self.asignacion
            )

        self.assertIn("trabajador", contexto.exception.message_dict)

    def test_rechaza_un_trabajador_sin_asignacion(self):
        sin_asignacion = User.objects.create_user(
            username="sin-asignacion",
            email="sin-asignacion@example.com",
            password="ClaveSegura-2026",
            role=User.Role.PHARMACY_WORKER,
        )

        with self.assertRaises(ValidationError) as contexto:
            registrar_entrada(
                self.inventario, 1, sin_asignacion, None
            )

        self.assertIn("asignacion", contexto.exception.message_dict)

    def test_rechaza_una_asignacion_cerrada(self):
        self.asignacion.cerrar(date(2025, 2, 28))

        with self.assertRaises(ValidationError) as contexto:
            registrar_entrada(
                self.inventario, 1, self.trabajador, self.asignacion
            )

        self.assertIn("asignacion", contexto.exception.message_dict)

    def test_rechaza_una_asignacion_cerrada_aunque_la_instancia_este_vieja(self):
        asignacion_desactualizada = AsignacionFarmacia.objects.get(
            pk=self.asignacion.pk
        )
        self.asignacion.cerrar(date(2025, 2, 28))

        with self.assertRaises(ValidationError) as contexto:
            registrar_entrada(
                self.inventario,
                1,
                self.trabajador,
                asignacion_desactualizada,
            )

        self.assertIn("asignacion", contexto.exception.message_dict)
        self.inventario.refresh_from_db()
        self.assertEqual(self.inventario.cantidad, 10)

    def test_rechaza_un_trabajador_inactivo_aunque_la_instancia_este_vieja(self):
        trabajador_desactualizado = User.objects.get(pk=self.trabajador.pk)
        asignacion_desactualizada = AsignacionFarmacia.objects.get(
            pk=self.asignacion.pk
        )
        self.trabajador.is_active = False
        self.trabajador.save(update_fields=["is_active"])

        with self.assertRaises(ValidationError) as contexto:
            registrar_entrada(
                self.inventario,
                1,
                trabajador_desactualizado,
                asignacion_desactualizada,
            )

        self.assertIn("trabajador", contexto.exception.message_dict)
        self.inventario.refresh_from_db()
        self.assertEqual(self.inventario.cantidad, 10)

    def test_rechaza_una_asignacion_de_otra_farmacia(self):
        with self.assertRaises(ValidationError) as contexto:
            registrar_entrada(
                self.inventario,
                1,
                self.otro_trabajador,
                self.asignacion_otro,
            )

        self.assertIn("asignacion", contexto.exception.message_dict)

    def test_rechaza_una_asignacion_de_otro_trabajador(self):
        with self.assertRaises(ValidationError) as contexto:
            registrar_entrada(
                self.inventario, 1, self.trabajador, self.asignacion_otro
            )

        self.assertIn("asignacion", contexto.exception.message_dict)


class FarmaciasSuspendidasTests(BaseInventarioTests):
    """Las farmacias suspendidas conservan datos pero no admiten cambios."""

    def test_no_permite_modificar_el_inventario_de_una_farmacia_suspendida(self):
        inventario = self.crear_inventario(10)
        self.farmacia.estado = Farmacia.Estado.SUSPENDIDA
        self.farmacia.save()

        with self.assertRaises(ValidationError) as contexto:
            registrar_entrada(
                inventario, 1, self.trabajador, self.asignacion
            )

        self.assertIn("inventario", contexto.exception.message_dict)
        inventario.refresh_from_db()
        self.assertEqual(inventario.cantidad, 10)
        self.assertEqual(inventario.movimientos.count(), 1)

    def test_no_permite_registrar_un_inventario_en_una_farmacia_suspendida(self):
        self.farmacia.estado = Farmacia.Estado.SUSPENDIDA
        self.farmacia.save()

        with self.assertRaises(ValidationError) as contexto:
            self.crear_inventario(
                5, medicamento=self.otro_medicamento
            )

        self.assertIn("inventario", contexto.exception.message_dict)
        self.assertFalse(
            Inventario.objects.filter(
                farmacia=self.farmacia,
                medicamento=self.otro_medicamento,
            ).exists()
        )

    def test_no_permite_crear_directamente_un_inventario_suspendido(self):
        self.farmacia.estado = Farmacia.Estado.SUSPENDIDA
        self.farmacia.save()

        with self.assertRaises(ValidationError) as contexto:
            Inventario.objects.create(
                farmacia=self.farmacia,
                medicamento=self.otro_medicamento,
                cantidad=0,
            )

        self.assertIn("farmacia", contexto.exception.message_dict)
        self.assertFalse(
            Inventario.objects.filter(
                farmacia=self.farmacia,
                medicamento=self.otro_medicamento,
            ).exists()
        )

    def test_conserva_el_inventario_y_los_movimientos(self):
        inventario = self.crear_inventario(10)
        registrar_entrada(
            inventario, 5, self.trabajador, self.asignacion
        )

        self.farmacia.estado = Farmacia.Estado.SUSPENDIDA
        self.farmacia.save()

        self.assertTrue(
            Inventario.objects.filter(pk=inventario.pk).exists()
        )
        self.assertEqual(
            MovimientoInventario.objects.filter(
                inventario=inventario
            ).count(),
            2,
        )


class ProteccionDelHistorialTests(BaseInventarioTests):
    """Los movimientos y sus relaciones no se eliminan ni se modifican."""

    def setUp(self):
        super().setUp()
        self.inventario = self.crear_inventario(10)
        self.movimiento = registrar_entrada(
            self.inventario, 5, self.trabajador, self.asignacion
        )

    def test_un_movimiento_no_puede_eliminarse(self):
        with self.assertRaises(ProtectedError):
            self.movimiento.delete()

        with self.assertRaises(ProtectedError):
            MovimientoInventario.objects.filter(
                pk=self.movimiento.pk
            ).delete()

        self.assertTrue(
            MovimientoInventario.objects.filter(
                pk=self.movimiento.pk
            ).exists()
        )

    def test_un_movimiento_no_puede_modificarse(self):
        self.movimiento.observacion = "Cambio no autorizado."

        with self.assertRaises(ValidationError) as contexto:
            self.movimiento.save()

        self.assertIn(
            "inmutables", " ".join(contexto.exception.messages)
        )
        self.movimiento.refresh_from_db()
        self.assertEqual(self.movimiento.observacion, "")

    def test_full_clean_tambien_detecta_la_modificacion(self):
        self.movimiento.observacion = "Cambio no autorizado."

        with self.assertRaises(ValidationError) as contexto:
            self.movimiento.full_clean()

        self.assertIn("observacion", contexto.exception.message_dict)

    def test_un_inventario_con_movimientos_no_se_elimina(self):
        with self.assertRaises(ProtectedError):
            self.inventario.delete()

        with self.assertRaises(ProtectedError):
            Inventario.objects.filter(pk=self.inventario.pk).delete()

        self.assertTrue(
            Inventario.objects.filter(pk=self.inventario.pk).exists()
        )

    def test_un_medicamento_con_inventario_no_se_elimina(self):
        with self.assertRaises(ProtectedError):
            self.medicamento.delete()

        self.assertTrue(
            Medicamento.objects.filter(pk=self.medicamento.pk).exists()
        )

    def test_una_farmacia_con_inventario_no_se_elimina(self):
        with self.assertRaises(ProtectedError):
            self.farmacia.delete()

        self.assertTrue(
            Farmacia.objects.filter(pk=self.farmacia.pk).exists()
        )

    def test_un_trabajador_con_movimientos_no_se_elimina(self):
        with self.assertRaises(ProtectedError):
            self.trabajador.delete()

        self.assertTrue(
            User.objects.filter(pk=self.trabajador.pk).exists()
        )

    def test_una_asignacion_con_movimientos_no_se_elimina(self):
        with self.assertRaises(ProtectedError):
            self.asignacion.delete()

        self.assertTrue(
            AsignacionFarmacia.objects.filter(
                pk=self.asignacion.pk
            ).exists()
        )

    def test_los_movimientos_conservan_los_valores_anteriores(self):
        movimiento = self.movimiento

        self.assertEqual(movimiento.cantidad_anterior, 10)
        self.assertEqual(movimiento.cantidad_nueva, 15)
        self.assertEqual(movimiento.trabajador, self.trabajador)
        self.assertEqual(movimiento.asignacion, self.asignacion)
        self.assertEqual(movimiento.inventario, self.inventario)
        self.assertIsNotNone(movimiento.fecha)


class AtomicidadYConcurrenciaTests(BaseInventarioTests):
    """Transacciones y lectura fresca de la fila bloqueada."""

    def test_si_falla_el_movimiento_el_inventario_no_cambia(self):
        inventario = self.crear_inventario(10)
        movimientos_iniciales = inventario.movimientos.count()

        with mock.patch(
            "apps.inventory.services.MovimientoInventario.objects.create",
            side_effect=RuntimeError("fallo simulado"),
        ):
            with self.assertRaises(RuntimeError):
                registrar_entrada(
                    inventario, 5, self.trabajador, self.asignacion
                )

        inventario.refresh_from_db()
        self.assertEqual(inventario.cantidad, 10)
        self.assertEqual(
            inventario.movimientos.count(), movimientos_iniciales
        )

    def test_si_falla_el_registro_inicial_no_queda_inventario(self):
        with mock.patch(
            "apps.inventory.services.MovimientoInventario.objects.create",
            side_effect=RuntimeError("fallo simulado"),
        ):
            with self.assertRaises(RuntimeError):
                self.crear_inventario(
                    5, medicamento=self.otro_medicamento
                )

        self.assertFalse(
            Inventario.objects.filter(
                farmacia=self.farmacia,
                medicamento=self.otro_medicamento,
            ).exists()
        )

    def test_dos_instancias_desactualizadas_no_pierden_el_ultimo_cambio(self):
        inventario = self.crear_inventario(10)
        primera = Inventario.objects.get(pk=inventario.pk)
        segunda = Inventario.objects.get(pk=inventario.pk)

        registrar_entrada(primera, 5, self.trabajador, self.asignacion)
        registrar_entrada(segunda, 3, self.trabajador, self.asignacion)

        inventario.refresh_from_db()
        self.assertEqual(inventario.cantidad, 18)

        valores = list(
            inventario.movimientos.order_by("pk").values_list(
                "cantidad_anterior", "cantidad_nueva"
            )
        )
        self.assertEqual(valores, [(0, 10), (10, 15), (15, 18)])

    def test_select_for_update_puede_leerse_en_la_base_de_pruebas(self):
        inventario = self.crear_inventario(10)

        with transaction.atomic():
            bloqueado = Inventario.objects.select_for_update().get(
                pk=inventario.pk
            )

        self.assertEqual(bloqueado.pk, inventario.pk)


class OperacionesMasivasProtegidasTests(BaseInventarioTests):
    """``update()`` y ``bulk_update()`` no saltan el servicio ni la historia."""

    def setUp(self):
        super().setUp()
        self.inventario = self.crear_inventario(10)

    def test_update_no_cambia_las_existencias(self):
        with self.assertRaises(ValidationError) as contexto:
            Inventario.objects.filter(pk=self.inventario.pk).update(cantidad=99)

        self.assertIn("update()", " ".join(contexto.exception.messages))
        self.inventario.refresh_from_db()
        self.assertEqual(self.inventario.cantidad, 10)
        self.assertEqual(self.inventario.movimientos.count(), 1)

    def test_bulk_update_no_cambia_las_existencias(self):
        self.inventario.cantidad = 99

        with self.assertRaises(ValidationError):
            Inventario.objects.bulk_update([self.inventario], ["cantidad"])

        self.inventario.refresh_from_db()
        self.assertEqual(self.inventario.cantidad, 10)
        self.assertEqual(self.inventario.movimientos.count(), 1)

    def test_update_no_modifica_un_movimiento_historico(self):
        movimiento = self.inventario.movimientos.get()

        with self.assertRaises(ProtectedError):
            MovimientoInventario.objects.filter(pk=movimiento.pk).update(
                observacion="Cambio no autorizado."
            )

        movimiento.refresh_from_db()
        self.assertEqual(movimiento.observacion, "")
        self.assertEqual(movimiento.cantidad_nueva, 10)

    def test_bulk_update_no_modifica_un_movimiento_historico(self):
        movimiento = self.inventario.movimientos.get()
        movimiento.observacion = "Cambio no autorizado."

        with self.assertRaises(ProtectedError):
            MovimientoInventario.objects.bulk_update(
                [movimiento], ["observacion"]
            )

        movimiento.refresh_from_db()
        self.assertEqual(movimiento.observacion, "")

    def test_el_servicio_sigue_creando_el_movimiento(self):
        movimiento = registrar_entrada(
            self.inventario, 3, self.trabajador, self.asignacion
        )

        self.assertEqual(movimiento.cantidad_anterior, 10)
        self.assertEqual(movimiento.cantidad_nueva, 13)
        self.assertEqual(self.inventario.movimientos.count(), 2)

    def test_las_consultas_de_solo_lectura_siguen_disponibles(self):
        self.assertEqual(
            Inventario.objects.filter(pk=self.inventario.pk).count(), 1
        )
        self.assertEqual(self.inventario.movimientos.entradas().count(), 0)


class FechaEfectivaDeAsignacionTests(BaseInventarioTests):
    """Solo una asignación ya iniciada autoriza cambios de inventario."""

    def setUp(self):
        super().setUp()
        self.inventario = self.crear_inventario(10)

    def _trabajador_con_asignacion_futura(self):
        trabajador = User.objects.create_user(
            username="futuro",
            email="futuro@example.com",
            password="ClaveSegura-2026",
            role=User.Role.PHARMACY_WORKER,
        )
        asignacion = AsignacionFarmacia.objects.create(
            trabajador=trabajador,
            farmacia=self.farmacia,
            fecha_inicio=timezone.localdate() + timedelta(days=5),
        )
        return trabajador, asignacion

    def test_acepta_una_asignacion_vigente(self):
        movimiento = registrar_entrada(
            self.inventario, 2, self.trabajador, self.asignacion
        )

        self.assertEqual(movimiento.cantidad_nueva, 12)

    def test_rechaza_una_asignacion_futura_en_el_servicio(self):
        trabajador, asignacion = self._trabajador_con_asignacion_futura()

        with self.assertRaises(ValidationError) as contexto:
            registrar_entrada(self.inventario, 1, trabajador, asignacion)

        self.assertIn("asignacion", contexto.exception.message_dict)
        self.inventario.refresh_from_db()
        self.assertEqual(self.inventario.cantidad, 10)
        self.assertEqual(self.inventario.movimientos.count(), 1)

    def test_rechaza_una_asignacion_futura_en_el_modelo(self):
        trabajador, asignacion = self._trabajador_con_asignacion_futura()
        movimiento = MovimientoInventario(
            inventario=self.inventario,
            trabajador=trabajador,
            asignacion=asignacion,
            cantidad_anterior=10,
            cantidad_nueva=11,
            tipo=MovimientoInventario.Tipo.ENTRADA,
        )

        with self.assertRaises(ValidationError) as contexto:
            movimiento.full_clean()

        self.assertIn("asignacion", contexto.exception.message_dict)

    def test_rechaza_una_asignacion_cerrada(self):
        self.asignacion.cerrar(date(2025, 2, 28))

        with self.assertRaises(ValidationError) as contexto:
            registrar_entrada(
                self.inventario, 1, self.trabajador, self.asignacion
            )

        self.assertIn("asignacion", contexto.exception.message_dict)


class PermisosBaseDeDatosTests(BaseInventarioTests):
    """Permisos reales del administrador, trabajador y ciudadano."""

    def test_el_administrador_solo_consulta_el_inventario(self):
        self.assertTrue(self.admin.has_module_perms("inventory"))
        for permiso in (
            "inventory.view_inventario",
            "inventory.view_movimientoinventario",
        ):
            with self.subTest(permiso=permiso):
                self.assertTrue(self.admin.has_perm(permiso))

    def test_el_administrador_no_escribe_en_el_inventario(self):
        for permiso in (
            "inventory.add_inventario",
            "inventory.change_inventario",
            "inventory.delete_inventario",
            "inventory.add_movimientoinventario",
            "inventory.change_movimientoinventario",
            "inventory.delete_movimientoinventario",
        ):
            with self.subTest(permiso=permiso):
                self.assertFalse(self.admin.has_perm(permiso))

    def test_el_administrador_sigue_gestionando_otras_aplicaciones(self):
        for permiso in (
            "accounts.add_user",
            "pharmacies.add_farmacia",
            "medicines.change_medicamento",
        ):
            with self.subTest(permiso=permiso):
                self.assertTrue(self.admin.has_perm(permiso))

    def test_el_trabajador_no_gestiona_el_inventario(self):
        self.assertFalse(self.trabajador.has_module_perms("inventory"))
        for permiso in (
            "inventory.view_inventario",
            "inventory.change_inventario",
            "inventory.change_movimientoinventario",
        ):
            with self.subTest(permiso=permiso):
                self.assertFalse(self.trabajador.has_perm(permiso))

    def test_el_ciudadano_no_gestiona_el_inventario(self):
        self.assertFalse(self.ciudadano.has_module_perms("inventory"))
        for permiso in (
            "inventory.view_inventario",
            "inventory.change_inventario",
            "inventory.change_movimientoinventario",
        ):
            with self.subTest(permiso=permiso):
                self.assertFalse(self.ciudadano.has_perm(permiso))

    def test_el_administrador_no_es_superusuario(self):
        self.assertTrue(self.admin.has_admin_access)
        self.assertFalse(self.admin.is_superuser)

    def test_el_trabajador_y_el_ciudadano_no_acceden_al_panel(self):
        self.assertFalse(self.trabajador.has_admin_access)
        self.assertFalse(self.ciudadano.has_admin_access)
