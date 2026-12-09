"""Pruebas de extremo a extremo del inventario con el catálogo piloto.

Reproducen el flujo autenticado del trabajador de farmacia con los 20
medicamentos importados por ``importar_catalogo_piloto``, usando el mismo JSON
que la base real. Todo se ejecuta en el entorno de pruebas
(``config.settings_tests``, SQLite en memoria): nunca escriben en PostgreSQL.

Escenario equivalente a producción: una farmacia activa (FARM-SCU-001 de
Santiago de Cuba), un trabajador de farmacia con asignación vigente y el
catálogo piloto importado mediante el comando real.
"""

from io import StringIO

from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.audit.models import RegistroAuditoria
from apps.medicines.models import (
    FuenteCatalogo,
    Medicamento,
    MedicamentoPrincipio,
    PrincipioActivo,
    RegistroProcedenciaMedicamento,
)
from apps.pharmacies.models import (
    AsignacionFarmacia,
    Farmacia,
    Municipio,
    Provincia,
)

from .models import Inventario, MovimientoInventario, OperacionInventario
from .services import (
    generar_clave_idempotencia,
    registrar_entrada,
    registrar_inventario,
)

PASSWORD = "Clave-Fuerte-2026!"
CUP_ACETAZOLAMIDA = "33891885350000"


class BaseCatalogoPilotoInventarioTests(TestCase):
    """Escenario común: catálogo piloto importado y farmacia con trabajador."""

    @classmethod
    def setUpTestData(cls):
        salida = StringIO()
        call_command("importar_catalogo_piloto", "--escribir", stdout=salida)
        cls.salida_importador = salida.getvalue()
        cls._crear_escenario_laboral()

    @classmethod
    def _crear_escenario_laboral(cls):
        cls.provincia = Provincia.objects.create(
            codigo="12", nombre="Santiago de Cuba"
        )
        cls.municipio = Municipio.objects.create(
            codigo="1201", nombre="Santiago de Cuba", provincia=cls.provincia
        )
        cls.farmacia = Farmacia.objects.create(
            codigo="FARM-SCU-001",
            nombre="Farmacia Santo Tomás",
            municipio=cls.municipio,
            direccion="Santo Tomás #776",
            estado=Farmacia.Estado.ACTIVA,
        )
        cls.farmacia_suspendida = Farmacia.objects.create(
            codigo="FARM-SCU-002",
            nombre="Farmacia Suspendida",
            municipio=cls.municipio,
            direccion="Enramadas #1",
            estado=Farmacia.Estado.SUSPENDIDA,
        )

        cls.trabajador = cls._crear_usuario(
            "trabajador-scu", User.Role.PHARMACY_WORKER
        )
        cls.trabajador_suspendido = cls._crear_usuario(
            "trabajador-suspendido", User.Role.PHARMACY_WORKER
        )
        cls.trabajador_sin_asignacion = cls._crear_usuario(
            "trabajador-sin-asignacion", User.Role.PHARMACY_WORKER
        )
        cls.ciudadano = cls._crear_usuario("ciudadano", User.Role.CITIZEN)

        cls.asignacion = AsignacionFarmacia.objects.create(
            trabajador=cls.trabajador,
            farmacia=cls.farmacia,
            fecha_inicio=timezone.localdate(),
        )
        cls.asignacion_suspendida = AsignacionFarmacia.objects.create(
            trabajador=cls.trabajador_suspendido,
            farmacia=cls.farmacia_suspendida,
            fecha_inicio=timezone.localdate(),
        )

    @classmethod
    def _crear_usuario(cls, username, rol):
        return User.objects.create_user(
            username=username,
            email=f"{username}@example.com",
            password=PASSWORD,
            role=rol,
        )

    @classmethod
    def _medicamento_piloto(cls, cup=CUP_ACETAZOLAMIDA):
        return Medicamento.objects.get(codigo_cup=cup)

    def _ingresar(self):
        self.client.force_login(self.trabajador)

    def _url(self, nombre, **kwargs):
        return reverse(nombre, kwargs=kwargs)

    def _post_registro_inicial(self, *, cup=CUP_ACETAZOLAMIDA, cantidad=15,
                               clave=None, observacion="Carga inicial"):
        medicamento = self._medicamento_piloto(cup)
        datos = {
            "medicamento": medicamento.pk,
            "cantidad": cantidad,
            "observacion": observacion,
            "clave_idempotencia": clave or generar_clave_idempotencia(),
        }
        return self.client.post(self._url("inventario_create"), datos)

    def _registrar_acetazolamida(self, cantidad=15):
        return registrar_inventario(
            farmacia=self.farmacia,
            medicamento=self._medicamento_piloto(),
            cantidad=cantidad,
            trabajador=self.trabajador,
            asignacion=self.asignacion,
            observacion="Carga inicial",
        )


class EquivalenciaCatalogoPilotoTests(BaseCatalogoPilotoInventarioTests):
    """El entorno de pruebas contiene el mismo catálogo que la base real."""

    def test_importador_creo_el_catalogo_completo(self):
        self.assertIn("Importación terminada", self.salida_importador)
        self.assertEqual(Medicamento.objects.count(), 20)
        self.assertEqual(PrincipioActivo.objects.count(), 21)
        self.assertEqual(MedicamentoPrincipio.objects.count(), 23)
        self.assertEqual(FuenteCatalogo.objects.count(), 1)
        self.assertEqual(
            RegistroProcedenciaMedicamento.objects.count(), 20
        )
        self.assertEqual(Inventario.objects.count(), 0)
        self.assertEqual(MovimientoInventario.objects.count(), 0)
        self.assertEqual(RegistroAuditoria.objects.count(), 0)

    def test_acetazolamida_esta_disponible_y_activa(self):
        medicamento = self._medicamento_piloto()
        self.assertEqual(medicamento.nombre, "Acetazolamida")
        self.assertEqual(medicamento.concentracion, "250 mg")
        self.assertEqual(medicamento.forma_farmaceutica, "Tabletas")
        self.assertEqual(medicamento.presentacion, "Tabletas")
        self.assertTrue(medicamento.activo)
        self.assertEqual(medicamento.principio_activo, "Acetazolamida")


class FlujoTrabajadorCatalogoPilotoTests(BaseCatalogoPilotoInventarioTests):
    """El trabajador registrado opera existencias con el catálogo piloto."""

    def test_selector_ofrece_los_veinte_medicamentos_piloto(self):
        self._ingresar()
        respuesta = self.client.get(self._url("inventario_create"))

        self.assertEqual(respuesta.status_code, 200)
        formulario = respuesta.context["form"]
        self.assertEqual(formulario.fields["medicamento"].queryset.count(), 20)
        self.assertIn(
            self._medicamento_piloto(),
            formulario.fields["medicamento"].queryset,
        )
        self.assertContains(respuesta, "Acetazolamida 250 mg (Tabletas)")
        self.assertFalse(respuesta.context["sin_medicamentos"])

    def test_variantes_con_el_mismo_principio_aparecen_por_separado(self):
        self._ingresar()
        respuesta = self.client.get(self._url("inventario_create"))
        opciones = respuesta.context["form"].fields[
            "medicamento"
        ].queryset.filter(nombre="Aciclovir")

        self.assertEqual(opciones.count(), 2)
        self.assertEqual(
            {str(opcion) for opcion in opciones},
            {"Aciclovir 200 mg (Tabletas)", "Aciclovir 5% (Crema)"},
        )

    def test_trabajador_accede_a_su_farmacia_asignada(self):
        self._ingresar()

        for nombre in ("inventario_list", "inventario_create",
                       "movimiento_list"):
            respuesta = self.client.get(self._url(nombre))
            with self.subTest(vista=nombre):
                self.assertEqual(respuesta.status_code, 200)
                self.assertEqual(respuesta.context["farmacia"], self.farmacia)

    def test_registro_inicial_de_acetazolamida(self):
        self._ingresar()
        respuesta = self._post_registro_inicial(cantidad=15)

        inventario = Inventario.objects.get()
        self.assertRedirects(
            respuesta, self._url("inventario_detail", pk=inventario.pk)
        )
        self.assertEqual(inventario.farmacia, self.farmacia)
        self.assertEqual(inventario.medicamento, self._medicamento_piloto())
        self.assertEqual(inventario.cantidad, 15)

        movimiento = MovimientoInventario.objects.get()
        self.assertEqual(movimiento.inventario, inventario)
        self.assertEqual(
            movimiento.tipo, MovimientoInventario.Tipo.REGISTRO_INICIAL
        )
        self.assertEqual(movimiento.cantidad_anterior, 0)
        self.assertEqual(movimiento.cantidad_nueva, 15)
        self.assertEqual(movimiento.trabajador, self.trabajador)
        self.assertEqual(movimiento.asignacion, self.asignacion)
        self.assertEqual(movimiento.observacion, "Carga inicial")

        auditoria = RegistroAuditoria.objects.get()
        self.assertEqual(
            auditoria.operacion,
            RegistroAuditoria.Operacion.INVENTARIO_INICIAL,
        )
        self.assertEqual(auditoria.objeto_id, inventario.pk)
        self.assertEqual(auditoria.actor, self.trabajador)
        self.assertIn("Acetazolamida", auditoria.descripcion)

        self.assertEqual(OperacionInventario.objects.count(), 1)

    def test_inventario_consultable_tras_el_registro(self):
        inventario = self._registrar_acetazolamida(cantidad=15)
        self._ingresar()

        detalle = self.client.get(
            self._url("inventario_detail", pk=inventario.pk)
        )
        listado = self.client.get(self._url("inventario_list"))
        busqueda = self.client.get(
            self._url("inventario_list"), {"q": "Acetazolamida"}
        )

        self.assertEqual(detalle.status_code, 200)
        self.assertContains(detalle, "Acetazolamida")
        self.assertContains(detalle, "Cantidad actual")
        self.assertContains(detalle, "<dd>15</dd>")
        self.assertEqual(listado.status_code, 200)
        self.assertEqual(
            list(busqueda.context["page_obj"].object_list), [inventario]
        )

    def test_entrada_y_salida_con_movimientos_y_auditoria(self):
        inventario = self._registrar_acetazolamida(cantidad=15)
        self._ingresar()

        entrada = self.client.post(
            self._url("inventario_entrada", pk=inventario.pk),
            {
                "cantidad": 5,
                "clave_idempotencia": generar_clave_idempotencia(),
            },
        )
        self.assertRedirects(
            entrada, self._url("inventario_detail", pk=inventario.pk)
        )
        inventario.refresh_from_db()
        self.assertEqual(inventario.cantidad, 20)

        salida = self.client.post(
            self._url("inventario_salida", pk=inventario.pk),
            {
                "cantidad": 4,
                "clave_idempotencia": generar_clave_idempotencia(),
            },
        )
        self.assertRedirects(
            salida, self._url("inventario_detail", pk=inventario.pk)
        )
        inventario.refresh_from_db()
        self.assertEqual(inventario.cantidad, 16)

        tipos = list(
            MovimientoInventario.objects.order_by("pk").values_list(
                "tipo", "cantidad_anterior", "cantidad_nueva"
            )
        )
        self.assertEqual(
            tipos,
            [
                ("registro_inicial", 0, 15),
                ("entrada", 15, 20),
                ("salida", 20, 16),
            ],
        )
        operaciones = set(
            RegistroAuditoria.objects.values_list("operacion", flat=True)
        )
        self.assertEqual(
            operaciones,
            {
                RegistroAuditoria.Operacion.INVENTARIO_INICIAL,
                RegistroAuditoria.Operacion.ENTRADA_INVENTARIO,
                RegistroAuditoria.Operacion.SALIDA_INVENTARIO,
            },
        )

    def test_cantidad_negativa_rechazada(self):
        self._ingresar()
        respuesta = self._post_registro_inicial(cantidad=-1)

        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "La cantidad no puede ser negativa.")
        self.assertEqual(Inventario.objects.count(), 0)
        self.assertEqual(MovimientoInventario.objects.count(), 0)

        with self.assertRaises(ValidationError):
            registrar_inventario(
                farmacia=self.farmacia,
                medicamento=self._medicamento_piloto(),
                cantidad=-5,
                trabajador=self.trabajador,
                asignacion=self.asignacion,
            )
        self.assertEqual(Inventario.objects.count(), 0)

    def test_medicamento_inexistente_rechazado(self):
        self._ingresar()
        datos = {
            "medicamento": 999999,
            "cantidad": 10,
            "clave_idempotencia": generar_clave_idempotencia(),
        }
        respuesta = self.client.post(self._url("inventario_create"), datos)

        self.assertEqual(respuesta.status_code, 200)
        formulario = respuesta.context["form"]
        self.assertIn("medicamento", formulario.errors)
        self.assertEqual(Inventario.objects.count(), 0)

    def test_usuario_sin_permisos_rechazado(self):
        url = self._url("inventario_create")

        respuesta_anonima = self.client.get(url)
        self.assertRedirects(
            respuesta_anonima, f"{reverse('login')}?next={url}"
        )

        self.client.force_login(self.ciudadano)
        for metodo, respuesta in (
            ("GET", self.client.get(url)),
            ("POST", self._post_registro_inicial()),
        ):
            with self.subTest(metodo=metodo):
                self.assertEqual(respuesta.status_code, 403)
        self.assertEqual(Inventario.objects.count(), 0)

    def test_trabajador_sin_asignacion_valida_rechazado(self):
        self.client.force_login(self.trabajador_sin_asignacion)
        self.assertEqual(
            self.client.get(self._url("inventario_create")).status_code, 403
        )
        self.assertEqual(self._post_registro_inicial().status_code, 403)
        self.assertEqual(Inventario.objects.count(), 0)

    def test_reenvio_web_con_la_misma_clave_no_duplica(self):
        inventario = self._registrar_acetazolamida(cantidad=15)
        self._ingresar()
        clave = generar_clave_idempotencia()
        datos = {"cantidad": 5, "clave_idempotencia": clave}

        primera = self.client.post(
            self._url("inventario_entrada", pk=inventario.pk), datos
        )
        segunda = self.client.post(
            self._url("inventario_entrada", pk=inventario.pk), datos
        )

        self.assertRedirects(
            primera, self._url("inventario_detail", pk=inventario.pk)
        )
        self.assertRedirects(
            segunda, self._url("inventario_detail", pk=inventario.pk)
        )
        inventario.refresh_from_db()
        self.assertEqual(inventario.cantidad, 20)
        self.assertEqual(MovimientoInventario.objects.count(), 2)
        self.assertEqual(OperacionInventario.objects.count(), 1)

    def test_reenvio_idempotente_devuelve_el_mismo_movimiento(self):
        inventario = self._registrar_acetazolamida(cantidad=15)
        self._ingresar()
        clave = generar_clave_idempotencia()

        primero = registrar_entrada(
            inventario, 5, self.trabajador, self.asignacion,
            clave_idempotencia=clave,
        )
        reenvio = registrar_entrada(
            inventario, 5, self.trabajador, self.asignacion,
            clave_idempotencia=clave,
        )

        self.assertEqual(reenvio.pk, primero.pk)
        self.assertTrue(getattr(reenvio, "_idempotencia_reenvio", False))
        inventario.refresh_from_db()
        self.assertEqual(inventario.cantidad, 20)
        self.assertEqual(MovimientoInventario.objects.count(), 2)
        self.assertEqual(OperacionInventario.objects.count(), 1)

    def test_registro_inicial_duplicado_rechazado(self):
        self._ingresar()
        self._post_registro_inicial()
        self.assertEqual(Inventario.objects.count(), 1)

        respuesta = self._post_registro_inicial()

        self.assertEqual(respuesta.status_code, 200)
        formulario = respuesta.context["form"]
        self.assertIn("medicamento", formulario.errors)
        self.assertEqual(Inventario.objects.count(), 1)
        self.assertEqual(MovimientoInventario.objects.count(), 1)

    def test_farmacia_inactiva_rechaza_operaciones(self):
        self.client.force_login(self.trabajador_suspendido)
        for nombre in ("inventario_list", "inventario_create",
                       "movimiento_list"):
            with self.subTest(vista=nombre):
                self.assertEqual(
                    self.client.get(self._url(nombre)).status_code, 403
                )

        self.client.force_login(self.trabajador)
        with self.assertRaises(ValidationError) as captura:
            registrar_inventario(
                farmacia=self.farmacia_suspendida,
                medicamento=self._medicamento_piloto(),
                cantidad=5,
                trabajador=self.trabajador_suspendido,
                asignacion=self.asignacion_suspendida,
            )
        self.assertIn("inventario", captura.exception.message_dict)
        self.assertEqual(Inventario.objects.count(), 0)

    def test_selector_deja_de_ofrecer_el_medicamento_con_inventario(self):
        self._registrar_acetazolamida()
        self._ingresar()

        respuesta = self.client.get(self._url("inventario_create"))

        self.assertEqual(respuesta.status_code, 200)
        queryset = respuesta.context["form"].fields["medicamento"].queryset
        self.assertEqual(queryset.count(), 19)
        self.assertNotIn(self._medicamento_piloto(), queryset)

    def test_movimientos_consultables_con_el_filtro_piloto(self):
        inventario = self._registrar_acetazolamida(cantidad=15)
        self._ingresar()

        respuesta = self.client.get(
            self._url("movimiento_list"),
            {"medicamento": str(self._medicamento_piloto().pk)},
        )

        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(respuesta.context["page_obj"].object_list.count(), 1)
        self.assertContains(respuesta, "Acetazolamida")
        self.assertTrue(
            Inventario.objects.filter(
                farmacia=self.farmacia,
                medicamento=self._medicamento_piloto(),
                pk=inventario.pk,
            ).exists()
        )
