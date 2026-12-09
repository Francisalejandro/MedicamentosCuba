"""Pruebas de las vistas de consulta del inventario.

Se ejecutan con ``config.settings_tests`` (SQLite en memoria). Comprueban el
control de acceso, el alcance por farmacia, la búsqueda, los filtros, la
paginación y que las consultas no modifiquen existencias ni movimientos.
"""

from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.inventory.models import Inventario, MovimientoInventario
from apps.inventory.services import (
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

PASSWORD = "Clave-Fuerte-2026!"


class BaseVistasInventarioTests(TestCase):
    """Datos comunes para las pruebas de las vistas de consulta."""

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
        self.medicamento_agotado = self._crear_medicamento(
            "Ibuprofeno", "400 mg"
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
        registrar_entrada(
            self.inventario,
            5,
            self.trabajador,
            self.asignacion,
            observacion="Compra",
        )
        registrar_salida(
            self.inventario,
            3,
            self.trabajador,
            self.asignacion,
            observacion="Dispensación",
        )
        self.inventario.refresh_from_db()

        self.inventario_agotado = registrar_inventario(
            farmacia=self.farmacia,
            medicamento=self.medicamento_agotado,
            cantidad=0,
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

    def _crear_medicamento(self, nombre, concentracion):
        return Medicamento.objects.create(
            nombre=nombre,
            principio_activo=nombre,
            concentracion=concentracion,
            presentacion="tabletas",
        )

    def _asignar(self, trabajador, farmacia, inicio=None):
        return AsignacionFarmacia.objects.create(
            trabajador=trabajador,
            farmacia=farmacia,
            fecha_inicio=inicio or timezone.localdate(),
        )

    def _urls(self, inventario=None):
        inventario = inventario or self.inventario
        return (
            reverse("inventario_list"),
            reverse("inventario_detail", args=[inventario.pk]),
            reverse("movimiento_list"),
        )

    def _comprobar_403(self, urls):
        for url in urls:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 403)


class AccesoVistasInventarioTests(BaseVistasInventarioTests):
    """Autenticación, rol y asignación vigente."""

    def test_anonimo_redirigido_al_login(self):
        for url in self._urls():
            with self.subTest(url=url):
                respuesta = self.client.get(url)
                self.assertRedirects(
                    respuesta, f"{reverse('login')}?next={url}"
                )

    def test_trabajador_con_asignacion_vigente_accede(self):
        self.client.force_login(self.trabajador)

        for url in self._urls():
            with self.subTest(url=url):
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

    def test_ciudadano_recibe_403(self):
        self.client.force_login(self.ciudadano)

        self._comprobar_403(self._urls())

    def test_administrador_recibe_403(self):
        self.client.force_login(self.admin)

        self._comprobar_403(self._urls())

    def test_cambio_obligatorio_de_contrasena_bloquea_las_vistas(self):
        trabajador = self._crear_usuario(
            "contrasena-temporal",
            User.Role.PHARMACY_WORKER,
            must_change_password=True,
        )
        self._asignar(trabajador, self.farmacia)
        self.client.force_login(trabajador)

        for url in self._urls():
            with self.subTest(url=url):
                respuesta = self.client.get(url)
                self.assertRedirects(
                    respuesta, reverse("cambiar_contrasena")
                )

    def test_las_vistas_solo_admiten_get(self):
        self.client.force_login(self.trabajador)

        for url in self._urls():
            with self.subTest(url=url):
                self.assertEqual(self.client.post(url).status_code, 405)


class ConsultaInventarioTests(BaseVistasInventarioTests):
    """Listado, detalle e historial limitados a la farmacia asignada."""

    def setUp(self):
        super().setUp()
        self.client.force_login(self.trabajador)

    def test_listado_limitado_a_la_farmacia_asignada(self):
        respuesta = self.client.get(reverse("inventario_list"))

        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "Paracetamol")
        self.assertContains(respuesta, "Ibuprofeno")
        self.assertNotContains(respuesta, "Loratadina")
        for inventario in respuesta.context["inventarios"]:
            self.assertEqual(inventario.farmacia_id, self.farmacia.pk)

    def test_listado_muestra_cantidad_estado_y_fecha(self):
        respuesta = self.client.get(reverse("inventario_list"))

        self.assertContains(respuesta, "Disponible")
        self.assertContains(respuesta, "Agotado")
        self.assertContains(respuesta, "Última actualización")
        self.assertContains(respuesta, "12")

    def test_detalle_de_inventario_propio(self):
        respuesta = self.client.get(
            reverse("inventario_detail", args=[self.inventario.pk])
        )

        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(respuesta.context["inventario"], self.inventario)
        self.assertEqual(respuesta.context["inventario"].cantidad, 12)
        self.assertContains(respuesta, "Paracetamol")
        self.assertContains(respuesta, "Farmacia Central")
        self.assertContains(respuesta, "Disponible")
        self.assertContains(respuesta, "Registro inicial")
        self.assertContains(respuesta, "Entrada")
        self.assertContains(respuesta, "Salida")
        self.assertContains(
            respuesta,
            "La cantidad no se modifica desde esta vista.",
        )

    def test_detalle_de_inventario_de_otra_farmacia_devuelve_404(self):
        respuesta = self.client.get(
            reverse("inventario_detail", args=[self.inventario_ajeno.pk])
        )

        self.assertEqual(respuesta.status_code, 404)
        self.assertNotContains(respuesta, "Loratadina", status_code=404)

    def test_historial_limitado_a_la_farmacia_asignada(self):
        respuesta = self.client.get(reverse("movimiento_list"))

        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "Paracetamol")
        for movimiento in respuesta.context["movimientos"]:
            self.assertEqual(
                movimiento.inventario.farmacia_id, self.farmacia.pk
            )

    def test_historial_no_incluye_movimientos_de_otra_farmacia(self):
        respuesta = self.client.get(reverse("movimiento_list"))
        inventarios = {
            movimiento.inventario_id
            for movimiento in respuesta.context["movimientos"]
        }

        self.assertNotIn(self.inventario_ajeno.pk, inventarios)

    def test_busqueda_por_nombre_de_medicamento(self):
        respuesta = self.client.get(
            reverse("inventario_list"), {"q": "Ibuprofeno"}
        )

        self.assertContains(respuesta, "Ibuprofeno")
        self.assertNotContains(respuesta, "Paracetamol")
        self.assertEqual(respuesta.context["filtros"]["q"], "Ibuprofeno")

    def test_filtro_de_existencias_disponibles(self):
        respuesta = self.client.get(
            reverse("inventario_list"), {"estado": "disponibles"}
        )

        self.assertContains(respuesta, "Paracetamol")
        self.assertNotContains(respuesta, "Ibuprofeno")
        self.assertEqual(
            respuesta.context["filtros"]["estado"], "disponibles"
        )

    def test_filtro_de_existencias_agotadas(self):
        respuesta = self.client.get(
            reverse("inventario_list"), {"estado": "agotados"}
        )

        self.assertContains(respuesta, "Ibuprofeno")
        self.assertNotContains(respuesta, "Paracetamol")
        self.assertEqual(respuesta.context["filtros"]["estado"], "agotados")

    def test_filtro_por_tipo_de_movimiento(self):
        respuesta = self.client.get(
            reverse("movimiento_list"),
            {"tipo": MovimientoInventario.Tipo.ENTRADA},
        )
        movimientos = list(respuesta.context["movimientos"])

        self.assertTrue(movimientos)
        self.assertTrue(
            all(
                movimiento.tipo == MovimientoInventario.Tipo.ENTRADA
                for movimiento in movimientos
            )
        )
        self.assertEqual(respuesta.context["filtros"]["tipo"], "entrada")

    def test_filtro_por_medicamento(self):
        respuesta = self.client.get(
            reverse("movimiento_list"),
            {"medicamento": self.medicamento.pk},
        )
        movimientos = list(respuesta.context["movimientos"])

        self.assertTrue(movimientos)
        self.assertTrue(
            all(
                movimiento.inventario.medicamento_id == self.medicamento.pk
                for movimiento in movimientos
            )
        )
        self.assertEqual(
            respuesta.context["filtros"]["medicamento"],
            str(self.medicamento.pk),
        )

    def test_filtro_por_medicamento_ajeno_no_devuelve_movimientos(self):
        respuesta = self.client.get(
            reverse("movimiento_list"),
            {"medicamento": self.medicamento_ajeno.pk},
        )

        self.assertEqual(list(respuesta.context["movimientos"]), [])

    def test_historial_ordena_del_mas_reciente_al_mas_antiguo(self):
        respuesta = self.client.get(
            reverse("movimiento_list"),
            {"medicamento": self.medicamento.pk},
        )
        movimientos = list(respuesta.context["movimientos"])

        self.assertEqual(
            movimientos[0].tipo, MovimientoInventario.Tipo.SALIDA
        )
        self.assertEqual(
            movimientos[-1].tipo,
            MovimientoInventario.Tipo.REGISTRO_INICIAL,
        )

    def test_paginacion_del_listado(self):
        for indice in range(26):
            medicamento = self._crear_medicamento(
                f"Medicamento {indice:02d}", "1 mg"
            )
            Inventario.objects.create(
                farmacia=self.farmacia,
                medicamento=medicamento,
                cantidad=indice,
            )

        respuesta = self.client.get(reverse("inventario_list"))
        self.assertEqual(
            respuesta.context["page_obj"].paginator.num_pages, 2
        )
        self.assertEqual(len(respuesta.context["inventarios"]), 25)

        respuesta = self.client.get(
            reverse("inventario_list"), {"page": 2}
        )
        self.assertEqual(len(respuesta.context["inventarios"]), 3)

    def test_paginacion_del_historial(self):
        for _ in range(26):
            registrar_entrada(
                self.inventario,
                1,
                self.trabajador,
                self.asignacion,
            )

        respuesta = self.client.get(reverse("movimiento_list"))
        self.assertEqual(
            respuesta.context["page_obj"].paginator.num_pages, 2
        )
        self.assertEqual(len(respuesta.context["movimientos"]), 25)

        respuesta = self.client.get(
            reverse("movimiento_list"), {"page": 2}
        )
        self.assertEqual(len(respuesta.context["movimientos"]), 5)

    def test_estado_vacio_del_listado(self):
        farmacia = self._crear_farmacia("F-VACIA", "Farmacia Vacía")
        trabajador = self._crear_usuario(
            "trabajador-vacio", User.Role.PHARMACY_WORKER
        )
        self._asignar(trabajador, farmacia)
        self.client.force_login(trabajador)

        respuesta = self.client.get(reverse("inventario_list"))

        self.assertContains(
            respuesta,
            "Todavía no hay existencias registradas en tu farmacia.",
        )

    def test_estado_vacio_del_historial(self):
        farmacia = self._crear_farmacia("F-VACIA", "Farmacia Vacía")
        trabajador = self._crear_usuario(
            "trabajador-vacio", User.Role.PHARMACY_WORKER
        )
        self._asignar(trabajador, farmacia)
        self.client.force_login(trabajador)

        respuesta = self.client.get(reverse("movimiento_list"))

        self.assertContains(
            respuesta,
            "Todavía no hay movimientos registrados en tu farmacia.",
        )

    def test_estado_vacio_con_filtros(self):
        respuesta = self.client.get(
            reverse("inventario_list"), {"q": "No existe"}
        )

        self.assertContains(
            respuesta,
            "No se encontraron existencias con los filtros seleccionados.",
        )

    def test_consultar_no_modifica_cantidades_ni_movimientos(self):
        cantidades_antes = list(
            Inventario.objects.order_by("pk").values_list("pk", "cantidad")
        )
        movimientos_antes = MovimientoInventario.objects.count()

        for url in self._urls():
            self.client.get(url)

        cantidades_despues = list(
            Inventario.objects.order_by("pk").values_list("pk", "cantidad")
        )
        self.assertEqual(cantidades_antes, cantidades_despues)
        self.assertEqual(
            MovimientoInventario.objects.count(), movimientos_antes
        )

    def test_parametros_de_contexto_manipulados_se_ignoran(self):
        datos = {
            "farmacia": self.otra_farmacia.pk,
            "trabajador": self.otro_trabajador.pk,
            "asignacion": self.asignacion_otra.pk,
        }

        respuesta = self.client.get(reverse("inventario_list"), datos)
        self.assertContains(respuesta, "Farmacia Central")
        self.assertNotContains(respuesta, "Loratadina")

        respuesta = self.client.get(
            reverse("inventario_detail", args=[self.inventario.pk]), datos
        )
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(respuesta.context["inventario"], self.inventario)

        respuesta = self.client.get(reverse("movimiento_list"), datos)
        for movimiento in respuesta.context["movimientos"]:
            self.assertEqual(
                movimiento.inventario.farmacia_id, self.farmacia.pk
            )
