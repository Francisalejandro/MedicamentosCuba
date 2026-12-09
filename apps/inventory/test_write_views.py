"""Pruebas de las operaciones de escritura del inventario.

Se ejecutan con ``config.settings_tests`` (SQLite en memoria). Comprueban la
autorización, el alcance por farmacia, la delegación en los servicios
transaccionales, la creación de movimientos y auditoría, el patrón
POST-Redirect-GET y la protección CSRF.

Las cantidades y los movimientos se construyen con los servicios reales para
que las pruebas usen el mismo camino que la aplicación.
"""

from datetime import timedelta
from unittest.mock import Mock, patch

from django.core.exceptions import ValidationError
from django.db import IntegrityError
from django.test import Client, TestCase
from django.urls import resolve, reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.audit.models import RegistroAuditoria
from apps.medicines.models import Medicamento
from apps.pharmacies.models import (
    AsignacionFarmacia,
    Farmacia,
    Municipio,
    Provincia,
)

from .models import Inventario, MovimientoInventario
from .services import generar_clave_idempotencia, registrar_inventario

PASSWORD = "Clave-Fuerte-2026!"


class BaseEscrituraInventarioTests(TestCase):
    """Datos comunes para las pruebas de escritura del inventario."""

    def setUp(self):
        self.provincia = Provincia.objects.create(
            codigo="23", nombre="La Habana"
        )
        self.municipio = Municipio.objects.create(
            codigo="2302",
            nombre="Plaza de la Revolución",
            provincia=self.provincia,
        )
        self.farmacia = self._crear_farmacia("F-001", "Farmacia Central")
        self.otra_farmacia = self._crear_farmacia(
            "F-002", "Farmacia del Este"
        )

        self.trabajador = self._crear_usuario(
            "trabajador", User.Role.PHARMACY_WORKER
        )
        self.otro_trabajador = self._crear_usuario(
            "otro-trabajador", User.Role.PHARMACY_WORKER
        )
        self.ciudadano = self._crear_usuario(
            "ciudadano", User.Role.CITIZEN
        )
        self.admin = self._crear_usuario("admin", User.Role.ADMIN)

        self.asignacion = self._asignar(self.trabajador, self.farmacia)
        self.asignacion_otra = self._asignar(
            self.otro_trabajador, self.otra_farmacia
        )

        self.medicamento = self._crear_medicamento(
            "Paracetamol", "500 mg"
        )
        self.medicamento_libre = self._crear_medicamento(
            "Ibuprofeno", "400 mg"
        )
        self.medicamento_inactivo = self._crear_medicamento(
            "Amoxicilina", "500 mg", activo=False
        )
        self.medicamento_ajeno = self._crear_medicamento(
            "Loratadina", "10 mg"
        )

        self.inventario = registrar_inventario(
            farmacia=self.farmacia,
            medicamento=self.medicamento,
            cantidad=10,
            trabajador=self.trabajador,
            asignacion=self.asignacion,
            observacion="Carga inicial",
        )
        self.inventario_inactivo = registrar_inventario(
            farmacia=self.farmacia,
            medicamento=self.medicamento_inactivo,
            cantidad=5,
            trabajador=self.trabajador,
            asignacion=self.asignacion,
        )
        self.inventario_ajeno = registrar_inventario(
            farmacia=self.otra_farmacia,
            medicamento=self.medicamento_ajeno,
            cantidad=7,
            trabajador=self.otro_trabajador,
            asignacion=self.asignacion_otra,
        )

    def _crear_farmacia(
        self, codigo, nombre, estado=Farmacia.Estado.ACTIVA
    ):
        return Farmacia.objects.create(
            codigo=codigo,
            nombre=nombre,
            municipio=self.municipio,
            direccion=f"Dirección {codigo}",
            estado=estado,
        )

    def _crear_usuario(self, username, rol, **extra):
        return User.objects.create_user(
            username=username,
            email=f"{username}@example.com",
            password=PASSWORD,
            role=rol,
            **extra,
        )

    def _crear_medicamento(self, nombre, concentracion, activo=True):
        return Medicamento.objects.create(
            nombre=nombre,
            principio_activo=nombre,
            concentracion=concentracion,
            presentacion="tabletas",
            activo=activo,
        )

    def _asignar(self, trabajador, farmacia, inicio=None):
        return AsignacionFarmacia.objects.create(
            trabajador=trabajador,
            farmacia=farmacia,
            fecha_inicio=inicio or timezone.localdate(),
        )

    def _urls(self, inventario=None):
        inventario = inventario or self.inventario
        return {
            "registro_inicial": reverse("inventario_create"),
            "entrada": reverse(
                "inventario_entrada", args=[inventario.pk]
            ),
            "salida": reverse(
                "inventario_salida", args=[inventario.pk]
            ),
            "correccion": reverse(
                "inventario_correccion", args=[inventario.pk]
            ),
        }

    def _comprobar_403(self, urls):
        for nombre, url in urls.items():
            with self.subTest(operacion=nombre):
                self.assertEqual(self.client.get(url).status_code, 403)

    def _movimientos(self, inventario):
        return MovimientoInventario.objects.filter(inventario=inventario)

    def _cantidades(self):
        return list(
            Inventario.objects.order_by("pk").values_list("pk", "cantidad")
        )

    def _post(self, url, datos, **extra):
        """Publica un formulario con una clave de idempotencia nueva."""

        datos = dict(datos)
        datos.setdefault(
            "clave_idempotencia", generar_clave_idempotencia()
        )
        return self.client.post(url, datos, **extra)


class AutorizacionEscrituraTests(BaseEscrituraInventarioTests):
    """Autenticación, rol y asignación vigente en las cuatro operaciones."""

    def test_anonimo_redirigido_al_login_en_get(self):
        for url in self._urls().values():
            with self.subTest(url=url):
                respuesta = self.client.get(url)
                self.assertRedirects(
                    respuesta, f"{reverse('login')}?next={url}"
                )

    def test_anonimo_no_puede_escribir_por_post(self):
        url = reverse("inventario_entrada", args=[self.inventario.pk])
        respuesta = self._post(url, {"cantidad": "1"})

        self.assertRedirects(
            respuesta, f"{reverse('login')}?next={url}"
        )
        self.inventario.refresh_from_db()
        self.assertEqual(self.inventario.cantidad, 10)

    def test_trabajador_con_asignacion_vigente_accede(self):
        self.client.force_login(self.trabajador)

        for nombre, url in self._urls().items():
            with self.subTest(operacion=nombre):
                self.assertEqual(self.client.get(url).status_code, 200)

    def test_sin_asignacion_recibe_403(self):
        trabajador = self._crear_usuario(
            "sin-asignacion", User.Role.PHARMACY_WORKER
        )
        self.client.force_login(trabajador)

        self._comprobar_403(self._urls())

    def test_asignacion_futura_recibe_403(self):
        trabajador = self._crear_usuario(
            "asignacion-futura", User.Role.PHARMACY_WORKER
        )
        self._asignar(
            trabajador,
            self.farmacia,
            inicio=timezone.localdate() + timedelta(days=3),
        )
        self.client.force_login(trabajador)

        self._comprobar_403(self._urls())

    def test_asignacion_cerrada_recibe_403(self):
        trabajador = self._crear_usuario(
            "asignacion-cerrada", User.Role.PHARMACY_WORKER
        )
        asignacion = self._asignar(
            trabajador,
            self.farmacia,
            inicio=timezone.localdate() - timedelta(days=10),
        )
        asignacion.cerrar()
        self.client.force_login(trabajador)

        self._comprobar_403(self._urls())

    def test_farmacia_suspendida_recibe_403(self):
        trabajador = self._crear_usuario(
            "farmacia-suspendida", User.Role.PHARMACY_WORKER
        )
        farmacia = self._crear_farmacia(
            "F-003",
            "Farmacia Suspendida",
            estado=Farmacia.Estado.SUSPENDIDA,
        )
        self._asignar(trabajador, farmacia)
        self.client.force_login(trabajador)

        self._comprobar_403(self._urls())

    def test_asignaciones_inconsistentes_reciben_403(self):
        with patch(
            "apps.pharmacies.services._asignaciones_abiertas",
            return_value=[Mock(pk=1), Mock(pk=2)],
        ):
            self.client.force_login(self.trabajador)

            self._comprobar_403(self._urls())

    def test_ciudadano_recibe_403(self):
        self.client.force_login(self.ciudadano)

        self._comprobar_403(self._urls())

    def test_administrador_recibe_403(self):
        self.client.force_login(self.admin)

        self._comprobar_403(self._urls())

    def test_cambio_obligatorio_de_contrasena_bloquea_las_operaciones(self):
        trabajador = self._crear_usuario(
            "contrasena-temporal",
            User.Role.PHARMACY_WORKER,
            must_change_password=True,
        )
        self._asignar(trabajador, self.farmacia)
        self.client.force_login(trabajador)

        for nombre, url in self._urls().items():
            with self.subTest(operacion=nombre):
                respuesta = self.client.get(url)
                self.assertRedirects(
                    respuesta, reverse("cambiar_contrasena")
                )

    def test_metodos_http_no_permitidos_son_rechazados(self):
        self.client.force_login(self.trabajador)

        for nombre, url in self._urls().items():
            for metodo in ("put", "patch", "delete"):
                with self.subTest(operacion=nombre, metodo=metodo):
                    respuesta = getattr(self.client, metodo)(url)
                    self.assertEqual(respuesta.status_code, 405)

    def test_post_sin_csrf_es_rechazado(self):
        cliente = Client(enforce_csrf_checks=True)
        cliente.force_login(self.trabajador)
        url = reverse("inventario_entrada", args=[self.inventario.pk])

        respuesta = cliente.post(url, {"cantidad": "1"})

        self.assertEqual(respuesta.status_code, 403)
        self.inventario.refresh_from_db()
        self.assertEqual(self.inventario.cantidad, 10)
        self.assertEqual(self._movimientos(self.inventario).count(), 1)


class RegistroInicialTests(BaseEscrituraInventarioTests):
    """Registro inicial de existencias."""

    def setUp(self):
        super().setUp()
        self.client.force_login(self.trabajador)
        self.url = reverse("inventario_create")

    def test_registro_correcto(self):
        respuesta = self._post(
            self.url,
            {
                "medicamento": self.medicamento_libre.pk,
                "cantidad": "12",
                "observacion": "Carga inicial",
            },
        )

        inventario = Inventario.objects.get(
            farmacia=self.farmacia,
            medicamento=self.medicamento_libre,
        )
        self.assertRedirects(
            respuesta,
            reverse("inventario_detail", args=[inventario.pk]),
        )
        self.assertEqual(inventario.cantidad, 12)
        self.assertEqual(self._movimientos(inventario).count(), 1)

        movimiento = self._movimientos(inventario).get()
        self.assertEqual(
            movimiento.tipo, MovimientoInventario.Tipo.REGISTRO_INICIAL
        )
        self.assertEqual(movimiento.cantidad_anterior, 0)
        self.assertEqual(movimiento.cantidad_nueva, 12)
        self.assertEqual(movimiento.trabajador, self.trabajador)
        self.assertEqual(movimiento.asignacion, self.asignacion)
        self.assertTrue(
            RegistroAuditoria.objects.filter(
                operacion=RegistroAuditoria.Operacion.INVENTARIO_INICIAL,
                objeto_id=inventario.pk,
                actor=self.trabajador,
            ).exists()
        )

    def test_registro_con_cantidad_cero(self):
        respuesta = self._post(
            self.url,
            {
                "medicamento": self.medicamento_libre.pk,
                "cantidad": "0",
                "observacion": "Sin existencias",
            },
        )

        inventario = Inventario.objects.get(
            farmacia=self.farmacia,
            medicamento=self.medicamento_libre,
        )
        self.assertEqual(respuesta.status_code, 302)
        self.assertEqual(inventario.cantidad, 0)
        movimiento = self._movimientos(inventario).get()
        self.assertEqual(movimiento.cantidad_anterior, 0)
        self.assertEqual(movimiento.cantidad_nueva, 0)

        respuesta = self.client.get(
            reverse("inventario_detail", args=[inventario.pk])
        )
        self.assertContains(respuesta, "Agotado")

    def test_rechaza_medicamento_inactivo(self):
        respuesta = self._post(
            self.url,
            {
                "medicamento": self.medicamento_inactivo.pk,
                "cantidad": "3",
            },
        )

        self.assertEqual(respuesta.status_code, 200)
        self.assertIn("medicamento", respuesta.context["form"].errors)
        self.assertEqual(
            Inventario.objects.filter(
                farmacia=self.farmacia,
                medicamento=self.medicamento_inactivo,
            ).count(),
            1,
        )
        self.inventario_inactivo.refresh_from_db()
        self.assertEqual(self.inventario_inactivo.cantidad, 5)
        self.assertEqual(
            self._movimientos(self.inventario_inactivo).count(), 1
        )

    def test_rechaza_medicamento_que_ya_tiene_inventario(self):
        inventarios_antes = Inventario.objects.count()

        respuesta = self._post(
            self.url,
            {
                "medicamento": self.medicamento.pk,
                "cantidad": "4",
            },
        )

        self.assertEqual(respuesta.status_code, 200)
        self.assertIn("medicamento", respuesta.context["form"].errors)
        self.assertEqual(Inventario.objects.count(), inventarios_antes)
        self.assertEqual(self._movimientos(self.inventario).count(), 1)

    def test_ignora_contexto_manipulado(self):
        respuesta = self._post(
            self.url,
            {
                "medicamento": self.medicamento_libre.pk,
                "cantidad": "6",
                "farmacia": self.otra_farmacia.pk,
                "trabajador": self.otro_trabajador.pk,
                "asignacion": self.asignacion_otra.pk,
                "inventario": self.inventario_ajeno.pk,
            },
        )

        inventario = Inventario.objects.get(
            farmacia=self.farmacia,
            medicamento=self.medicamento_libre,
        )
        self.assertEqual(respuesta.status_code, 302)
        self.assertEqual(inventario.cantidad, 6)
        movimiento = self._movimientos(inventario).get()
        self.assertEqual(movimiento.trabajador, self.trabajador)
        self.assertEqual(movimiento.asignacion, self.asignacion)
        self.assertEqual(self.inventario_ajeno.cantidad, 7)
        self.assertFalse(
            Inventario.objects.filter(
                farmacia=self.otra_farmacia,
                medicamento=self.medicamento_libre,
            ).exists()
        )

    def test_conflicto_de_unicidad_se_informa_sin_duplicar(self):
        with patch(
            "apps.inventory.views.registrar_inventario",
            side_effect=IntegrityError("duplicate key"),
        ):
            respuesta = self._post(
                self.url,
                {
                    "medicamento": self.medicamento_libre.pk,
                    "cantidad": "8",
                },
            )

        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(
            respuesta,
            "No se pudo registrar el medicamento porque otra operación",
        )
        self.assertFalse(
            Inventario.objects.filter(
                farmacia=self.farmacia,
                medicamento=self.medicamento_libre,
            ).exists()
        )

    def test_error_de_validacion_del_servicio_se_muestra(self):
        with patch(
            "apps.inventory.views.registrar_inventario",
            side_effect=ValidationError(
                {
                    "medicamento": [
                        "Ya existe un inventario para este medicamento en "
                        "esta farmacia."
                    ]
                }
            ),
        ):
            respuesta = self._post(
                self.url,
                {
                    "medicamento": self.medicamento_libre.pk,
                    "cantidad": "8",
                },
            )

        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(
            respuesta,
            "Ya existe un inventario para este medicamento",
        )


class EntradaTests(BaseEscrituraInventarioTests):
    """Entrada de existencias."""

    def setUp(self):
        super().setUp()
        self.client.force_login(self.trabajador)
        self.url = reverse(
            "inventario_entrada", args=[self.inventario.pk]
        )

    def test_entrada_correcta(self):
        respuesta = self._post(
            self.url,
            {"cantidad": "5", "observacion": "Compra"},
        )

        self.assertRedirects(
            respuesta,
            reverse("inventario_detail", args=[self.inventario.pk]),
        )
        self.inventario.refresh_from_db()
        self.assertEqual(self.inventario.cantidad, 15)
        self.assertEqual(self._movimientos(self.inventario).count(), 2)

        movimiento = self._movimientos(self.inventario).latest("pk")
        self.assertEqual(
            movimiento.tipo, MovimientoInventario.Tipo.ENTRADA
        )
        self.assertEqual(movimiento.cantidad_anterior, 10)
        self.assertEqual(movimiento.cantidad_nueva, 15)
        self.assertEqual(movimiento.trabajador, self.trabajador)
        self.assertEqual(movimiento.asignacion, self.asignacion)
        self.assertTrue(
            RegistroAuditoria.objects.filter(
                operacion=RegistroAuditoria.Operacion.ENTRADA_INVENTARIO,
                objeto_id=movimiento.pk,
                actor=self.trabajador,
            ).exists()
        )

    def test_cantidades_no_validas_no_modifican_nada(self):
        for cantidad in ("0", "-1", "1.5", "abc", ""):
            with self.subTest(cantidad=cantidad):
                respuesta = self._post(
                    self.url, {"cantidad": cantidad}
                )

                self.assertEqual(respuesta.status_code, 200)
                self.inventario.refresh_from_db()
                self.assertEqual(self.inventario.cantidad, 10)
                self.assertEqual(
                    self._movimientos(self.inventario).count(), 1
                )

    def test_rechaza_entrada_de_medicamento_inactivo(self):
        url = reverse(
            "inventario_entrada", args=[self.inventario_inactivo.pk]
        )

        respuesta = self._post(url, {"cantidad": "1"})

        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(
            respuesta,
            "No se pueden registrar entradas de un medicamento inactivo.",
        )
        self.inventario_inactivo.refresh_from_db()
        self.assertEqual(self.inventario_inactivo.cantidad, 5)
        self.assertEqual(
            self._movimientos(self.inventario_inactivo).count(), 1
        )

    def test_inventario_de_otra_farmacia_devuelve_404(self):
        url = reverse(
            "inventario_entrada", args=[self.inventario_ajeno.pk]
        )

        respuesta = self._post(url, {"cantidad": "1"})

        self.assertEqual(respuesta.status_code, 404)
        self.inventario_ajeno.refresh_from_db()
        self.assertEqual(self.inventario_ajeno.cantidad, 7)
        self.assertEqual(
            self._movimientos(self.inventario_ajeno).count(), 1
        )

    def test_ignora_contexto_manipulado(self):
        respuesta = self._post(
            self.url,
            {
                "cantidad": "2",
                "farmacia": self.otra_farmacia.pk,
                "trabajador": self.otro_trabajador.pk,
                "asignacion": self.asignacion_otra.pk,
                "inventario": self.inventario_ajeno.pk,
            },
        )

        self.assertEqual(respuesta.status_code, 302)
        self.inventario.refresh_from_db()
        self.inventario_ajeno.refresh_from_db()
        self.assertEqual(self.inventario.cantidad, 12)
        self.assertEqual(self.inventario_ajeno.cantidad, 7)
        movimiento = self._movimientos(self.inventario).latest("pk")
        self.assertEqual(movimiento.trabajador, self.trabajador)
        self.assertEqual(movimiento.asignacion, self.asignacion)


class SalidaTests(BaseEscrituraInventarioTests):
    """Salida de existencias."""

    def setUp(self):
        super().setUp()
        self.client.force_login(self.trabajador)
        self.url = reverse(
            "inventario_salida", args=[self.inventario.pk]
        )

    def test_salida_parcial(self):
        respuesta = self._post(
            self.url,
            {"cantidad": "3", "observacion": "Dispensación"},
        )

        self.assertRedirects(
            respuesta,
            reverse("inventario_detail", args=[self.inventario.pk]),
        )
        self.inventario.refresh_from_db()
        self.assertEqual(self.inventario.cantidad, 7)
        self.assertEqual(self._movimientos(self.inventario).count(), 2)
        movimiento = self._movimientos(self.inventario).latest("pk")
        self.assertEqual(
            movimiento.tipo, MovimientoInventario.Tipo.SALIDA
        )
        self.assertEqual(movimiento.cantidad_anterior, 10)
        self.assertEqual(movimiento.cantidad_nueva, 7)
        self.assertTrue(
            RegistroAuditoria.objects.filter(
                operacion=RegistroAuditoria.Operacion.SALIDA_INVENTARIO,
                objeto_id=movimiento.pk,
                actor=self.trabajador,
            ).exists()
        )

    def test_salida_agota_las_existencias(self):
        respuesta = self._post(self.url, {"cantidad": "10"})

        self.assertEqual(respuesta.status_code, 302)
        self.inventario.refresh_from_db()
        self.assertEqual(self.inventario.cantidad, 0)
        movimiento = self._movimientos(self.inventario).latest("pk")
        self.assertEqual(movimiento.cantidad_anterior, 10)
        self.assertEqual(movimiento.cantidad_nueva, 0)

    def test_salida_superior_a_las_existencias_no_modifica(self):
        respuesta = self._post(self.url, {"cantidad": "11"})

        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(
            respuesta, "La salida supera las existencias disponibles."
        )
        self.inventario.refresh_from_db()
        self.assertEqual(self.inventario.cantidad, 10)
        self.assertEqual(self._movimientos(self.inventario).count(), 1)

    def test_salida_de_medicamento_inactivo_permitida(self):
        url = reverse(
            "inventario_salida", args=[self.inventario_inactivo.pk]
        )

        respuesta = self._post(url, {"cantidad": "2"})

        self.assertEqual(respuesta.status_code, 302)
        self.inventario_inactivo.refresh_from_db()
        self.assertEqual(self.inventario_inactivo.cantidad, 3)
        self.assertEqual(
            self._movimientos(self.inventario_inactivo).latest("pk").tipo,
            MovimientoInventario.Tipo.SALIDA,
        )

    def test_inventario_de_otra_farmacia_devuelve_404(self):
        url = reverse(
            "inventario_salida", args=[self.inventario_ajeno.pk]
        )

        respuesta = self._post(url, {"cantidad": "1"})

        self.assertEqual(respuesta.status_code, 404)
        self.inventario_ajeno.refresh_from_db()
        self.assertEqual(self.inventario_ajeno.cantidad, 7)

    def test_ignora_contexto_manipulado(self):
        respuesta = self._post(
            self.url,
            {
                "cantidad": "4",
                "farmacia": self.otra_farmacia.pk,
                "trabajador": self.otro_trabajador.pk,
                "asignacion": self.asignacion_otra.pk,
                "inventario": self.inventario_ajeno.pk,
            },
        )

        self.assertEqual(respuesta.status_code, 302)
        self.inventario.refresh_from_db()
        self.inventario_ajeno.refresh_from_db()
        self.assertEqual(self.inventario.cantidad, 6)
        self.assertEqual(self.inventario_ajeno.cantidad, 7)
        movimiento = self._movimientos(self.inventario).latest("pk")
        self.assertEqual(movimiento.trabajador, self.trabajador)
        self.assertEqual(movimiento.asignacion, self.asignacion)


class CorreccionTests(BaseEscrituraInventarioTests):
    """Corrección absoluta de existencias."""

    def setUp(self):
        super().setUp()
        self.client.force_login(self.trabajador)
        self.url = reverse(
            "inventario_correccion", args=[self.inventario.pk]
        )

    def test_correccion_correcta(self):
        respuesta = self._post(
            self.url,
            {"cantidad": "25", "observacion": "Conteo físico"},
        )

        self.assertRedirects(
            respuesta,
            reverse("inventario_detail", args=[self.inventario.pk]),
        )
        self.inventario.refresh_from_db()
        self.assertEqual(self.inventario.cantidad, 25)
        self.assertEqual(self._movimientos(self.inventario).count(), 2)
        movimiento = self._movimientos(self.inventario).latest("pk")
        self.assertEqual(
            movimiento.tipo, MovimientoInventario.Tipo.CORRECCION
        )
        self.assertEqual(movimiento.cantidad_anterior, 10)
        self.assertEqual(movimiento.cantidad_nueva, 25)
        self.assertEqual(movimiento.observacion, "Conteo físico")
        self.assertTrue(
            RegistroAuditoria.objects.filter(
                operacion=RegistroAuditoria.Operacion.CORRECCION_INVENTARIO,
                objeto_id=movimiento.pk,
                actor=self.trabajador,
            ).exists()
        )

    def test_observacion_obligatoria(self):
        for observacion in ("", "   "):
            with self.subTest(observacion=observacion):
                respuesta = self._post(
                    self.url,
                    {"cantidad": "8", "observacion": observacion},
                )

                self.assertEqual(respuesta.status_code, 200)
                self.assertIn(
                    "observacion", respuesta.context["form"].errors
                )
                self.inventario.refresh_from_db()
                self.assertEqual(self.inventario.cantidad, 10)
                self.assertEqual(
                    self._movimientos(self.inventario).count(), 1
                )

    def test_cantidad_invalida_no_modifica(self):
        for cantidad in ("-1", "10", "1.5", "abc", ""):
            with self.subTest(cantidad=cantidad):
                respuesta = self._post(
                    self.url,
                    {"cantidad": cantidad, "observacion": "Ajuste"},
                )

                self.assertEqual(respuesta.status_code, 200)
                self.inventario.refresh_from_db()
                self.assertEqual(self.inventario.cantidad, 10)
                self.assertEqual(
                    self._movimientos(self.inventario).count(), 1
                )

    def test_correccion_de_medicamento_inactivo_permitida(self):
        url = reverse(
            "inventario_correccion", args=[self.inventario_inactivo.pk]
        )

        respuesta = self._post(
            url,
            {"cantidad": "3", "observacion": "Conteo físico"},
        )

        self.assertEqual(respuesta.status_code, 302)
        self.inventario_inactivo.refresh_from_db()
        self.assertEqual(self.inventario_inactivo.cantidad, 3)
        self.assertEqual(
            self._movimientos(self.inventario_inactivo).latest("pk").tipo,
            MovimientoInventario.Tipo.CORRECCION,
        )

    def test_inventario_de_otra_farmacia_devuelve_404(self):
        url = reverse(
            "inventario_correccion", args=[self.inventario_ajeno.pk]
        )

        respuesta = self._post(
            url,
            {"cantidad": "2", "observacion": "Ajeno"},
        )

        self.assertEqual(respuesta.status_code, 404)
        self.inventario_ajeno.refresh_from_db()
        self.assertEqual(self.inventario_ajeno.cantidad, 7)

    def test_ignora_contexto_manipulado(self):
        respuesta = self._post(
            self.url,
            {
                "cantidad": "4",
                "observacion": "Ajuste",
                "farmacia": self.otra_farmacia.pk,
                "trabajador": self.otro_trabajador.pk,
                "asignacion": self.asignacion_otra.pk,
                "inventario": self.inventario_ajeno.pk,
            },
        )

        self.assertEqual(respuesta.status_code, 302)
        self.inventario.refresh_from_db()
        self.inventario_ajeno.refresh_from_db()
        self.assertEqual(self.inventario.cantidad, 4)
        self.assertEqual(self.inventario_ajeno.cantidad, 7)
        movimiento = self._movimientos(self.inventario).latest("pk")
        self.assertEqual(movimiento.trabajador, self.trabajador)
        self.assertEqual(movimiento.asignacion, self.asignacion)


class IntegridadEscrituraTests(BaseEscrituraInventarioTests):
    """Integridad, trazabilidad y ausencia de efectos en operaciones fallidas."""

    def setUp(self):
        super().setUp()
        self.client.force_login(self.trabajador)

    def test_get_no_modifica_existencias_ni_crea_movimientos(self):
        cantidades_antes = self._cantidades()
        movimientos_antes = MovimientoInventario.objects.count()

        for url in self._urls().values():
            self.client.get(url)

        self.assertEqual(self._cantidades(), cantidades_antes)
        self.assertEqual(
            MovimientoInventario.objects.count(), movimientos_antes
        )

    def test_operaciones_fallidas_no_alteran_existencias_ni_movimientos(self):
        cantidades_antes = self._cantidades()
        movimientos_antes = MovimientoInventario.objects.count()

        self._post(
            reverse("inventario_entrada", args=[self.inventario.pk]),
            {"cantidad": "0"},
        )
        self._post(
            reverse("inventario_salida", args=[self.inventario.pk]),
            {"cantidad": "999"},
        )
        self._post(
            reverse("inventario_correccion", args=[self.inventario.pk]),
            {"cantidad": "10", "observacion": "Sin efecto"},
        )
        self._post(
            reverse("inventario_create"),
            {"medicamento": self.medicamento.pk, "cantidad": "1"},
        )

        self.assertEqual(self._cantidades(), cantidades_antes)
        self.assertEqual(
            MovimientoInventario.objects.count(), movimientos_antes
        )

    def test_cada_movimiento_conserva_trabajador_y_asignacion(self):
        self._post(
            reverse("inventario_entrada", args=[self.inventario.pk]),
            {"cantidad": "1"},
        )
        self._post(
            reverse("inventario_salida", args=[self.inventario.pk]),
            {"cantidad": "1"},
        )
        self._post(
            reverse("inventario_correccion", args=[self.inventario.pk]),
            {"cantidad": "12", "observacion": "Ajuste"},
        )

        for movimiento in self._movimientos(self.inventario):
            with self.subTest(movimiento=movimiento.pk):
                self.assertEqual(movimiento.trabajador, self.trabajador)
                self.assertEqual(movimiento.asignacion, self.asignacion)

    def test_rutas_de_consulta_siguen_funcionando(self):
        urls = (
            reverse("inventario_list"),
            reverse("inventario_detail", args=[self.inventario.pk]),
            reverse("movimiento_list"),
        )

        for url in urls:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200)


class NavegacionEscrituraTests(BaseEscrituraInventarioTests):
    """Rutas, plantillas y enlaces de la interfaz de escritura."""

    def test_rutas_resuelven_a_las_vistas_correctas(self):
        casos = (
            (
                reverse("inventario_create"),
                "/farmacia/existencias/nuevo/",
                "inventario_create",
            ),
            (
                reverse("inventario_entrada", args=[self.inventario.pk]),
                f"/farmacia/existencias/{self.inventario.pk}/entrada/",
                "inventario_entrada",
            ),
            (
                reverse("inventario_salida", args=[self.inventario.pk]),
                f"/farmacia/existencias/{self.inventario.pk}/salida/",
                "inventario_salida",
            ),
            (
                reverse(
                    "inventario_correccion", args=[self.inventario.pk]
                ),
                f"/farmacia/existencias/{self.inventario.pk}/correccion/",
                "inventario_correccion",
            ),
        )

        for url, esperada, nombre in casos:
            with self.subTest(nombre=nombre):
                self.assertEqual(url, esperada)
                self.assertEqual(resolve(url).url_name, nombre)

    def test_plantillas_de_escritura_se_renderizan(self):
        self.client.force_login(self.trabajador)

        casos = (
            (
                reverse("inventario_create"),
                "Registrar existencias iniciales",
                "Farmacia de destino",
            ),
            (
                reverse("inventario_entrada", args=[self.inventario.pk]),
                "Registrar entrada de existencias",
                "Cantidad actual",
            ),
            (
                reverse("inventario_salida", args=[self.inventario.pk]),
                "Registrar salida de existencias",
                "Cantidad actual",
            ),
            (
                reverse("inventario_correccion", args=[self.inventario.pk]),
                "Corregir existencias",
                "Cantidad actual",
            ),
        )

        for url, titulo, contexto in casos:
            with self.subTest(url=url):
                respuesta = self.client.get(url)
                self.assertEqual(respuesta.status_code, 200)
                self.assertContains(respuesta, titulo)
                self.assertContains(respuesta, contexto)
                self.assertContains(respuesta, "Datos de la operación")

    def test_listado_y_detalle_enlazan_las_operaciones(self):
        self.client.force_login(self.trabajador)

        respuesta = self.client.get(reverse("inventario_list"))
        self.assertContains(respuesta, reverse("inventario_create"))

        respuesta = self.client.get(
            reverse("inventario_detail", args=[self.inventario.pk])
        )
        for nombre in (
            "inventario_entrada",
            "inventario_salida",
            "inventario_correccion",
        ):
            with self.subTest(nombre=nombre):
                self.assertContains(
                    respuesta,
                    reverse(nombre, args=[self.inventario.pk]),
                )

    def test_dashboard_habilita_las_tarjetas_existentes(self):
        self.client.force_login(self.trabajador)

        respuesta = self.client.get(reverse("pharmacy_dashboard"))

        self.assertContains(respuesta, reverse("inventario_list"))
        self.assertContains(respuesta, reverse("movimiento_list"))
        self.assertNotContains(respuesta, "En preparación")
        self.assertNotContains(respuesta, "No disponible todavía")
        self.assertContains(respuesta, "Entrar")

    def test_menu_lateral_enlaza_el_registro_inicial(self):
        self.client.force_login(self.trabajador)

        respuesta = self.client.get(reverse("inventario_list"))

        self.assertContains(respuesta, reverse("inventario_create"))
        self.assertContains(respuesta, "Registrar existencias")
