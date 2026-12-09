"""Regresiones del registro de existencias con catálogo vacío y con datos."""

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.audit.models import RegistroAuditoria
from apps.inventory.models import Inventario, MovimientoInventario
from apps.medicines.models import Medicamento
from apps.pharmacies.models import AsignacionFarmacia, Farmacia, Municipio, Provincia

User = get_user_model()
PASSWORD = "Clave-Registro-2026!"
CLAVE = "clave-registro-" + "0" * 32


class RegistroExistenciasTests(TestCase):
    """Flujo completo del trabajador con y sin medicamentos en el catálogo."""

    def setUp(self):
        self.admin = User.objects.create_superuser(
            "admin_reg", "admin_reg@example.com", PASSWORD
        )
        self.trabajador = User.objects.create_user(
            "trab_reg", "trab_reg@example.com", PASSWORD,
            role=User.Role.PHARMACY_WORKER,
        )
        provincia = Provincia.objects.create(codigo="23", nombre="La Habana")
        municipio = Municipio.objects.create(
            codigo="2302", nombre="Plaza de la Revolución", provincia=provincia
        )
        self.farmacia = Farmacia.objects.create(
            codigo="F-REG-001", nombre="Farmacia Registro",
            municipio=municipio, direccion="Calle 1",
        )
        self.asignacion = AsignacionFarmacia.objects.create(
            trabajador=self.trabajador,
            farmacia=self.farmacia,
            fecha_inicio=timezone.localdate(),
        )
        self.client.force_login(self.trabajador)

    def crear_medicamento(self, **extra):
        datos = {
            "nombre": "Acetazolamida",
            "principio_activo": "Acetazolamida",
            "concentracion": "250 mg",
            "presentacion": "tabletas",
            "activo": True,
        }
        datos.update(extra)
        return Medicamento.objects.create(**datos)

    # --- Catálogo vacío ---

    def test_sin_medicamentos_el_formulario_está_vacío_y_explica_el_motivo(self):
        respuesta = self.client.get(reverse("inventario_create"))

        self.assertEqual(respuesta.status_code, 200)
        self.assertTrue(respuesta.context["sin_medicamentos"])
        self.assertEqual(
            list(respuesta.context["form"].fields["medicamento"].queryset), []
        )
        self.assertContains(respuesta, "No hay medicamentos activos disponibles")
        self.assertContains(respuesta, "disabled")

    def test_sin_medicamentos_no_se_puede_registrar(self):
        respuesta = self.client.post(
            reverse("inventario_create"),
            {
                "clave_idempotencia": CLAVE,
                "medicamento": "",
                "cantidad": "10",
                "observacion": "",
            },
        )

        self.assertEqual(respuesta.status_code, 200)
        self.assertFalse(respuesta.context["form"].is_valid())
        self.assertEqual(Inventario.objects.count(), 0)
        self.assertEqual(MovimientoInventario.objects.count(), 0)
        self.assertEqual(
            RegistroAuditoria.objects.filter(
                operacion=RegistroAuditoria.Operacion.INVENTARIO_INICIAL
            ).count(),
            0,
        )

    # --- Con medicamento disponible ---

    def test_registro_inicial_con_medicamento_válido(self):
        medicamento = self.crear_medicamento()
        respuesta = self.client.get(reverse("inventario_create"))
        self.assertFalse(respuesta.context["sin_medicamentos"])
        self.assertIn(
            medicamento,
            list(respuesta.context["form"].fields["medicamento"].queryset),
        )

        respuesta = self.client.post(
            reverse("inventario_create"),
            {
                "clave_idempotencia": CLAVE,
                "medicamento": medicamento.pk,
                "cantidad": "12",
                "observacion": "Reporte inicial",
            },
        )

        self.assertEqual(respuesta.status_code, 302)
        inventario = Inventario.objects.get()
        self.assertEqual(inventario.medicamento, medicamento)
        self.assertEqual(inventario.farmacia, self.farmacia)
        self.assertEqual(inventario.cantidad, 12)
        movimiento = MovimientoInventario.objects.get()
        self.assertEqual(movimiento.cantidad_anterior, 0)
        self.assertEqual(movimiento.cantidad_nueva, 12)
        self.assertTrue(
            RegistroAuditoria.objects.filter(
                operacion=RegistroAuditoria.Operacion.INVENTARIO_INICIAL,
                objeto_id=inventario.pk,
            ).exists()
        )

    def test_medicamento_inactivo_no_se_ofrece(self):
        self.crear_medicamento(activo=False)
        respuesta = self.client.get(reverse("inventario_create"))

        self.assertTrue(respuesta.context["sin_medicamentos"])

    def test_medicamento_con_inventario_previo_no_se_ofrece(self):
        medicamento = self.crear_medicamento()
        self.client.post(
            reverse("inventario_create"),
            {
                "clave_idempotencia": CLAVE,
                "medicamento": medicamento.pk,
                "cantidad": "1",
                "observacion": "",
            },
        )
        respuesta = self.client.get(reverse("inventario_create"))

        self.assertTrue(respuesta.context["sin_medicamentos"])

    # --- Permisos y estado de la farmacia ---

    def test_trabajador_sin_asignacion_recibe_403(self):
        self.asignacion.cerrar()
        respuesta = self.client.get(reverse("inventario_create"))

        self.assertEqual(respuesta.status_code, 403)

    def test_farmacia_suspendida_recibe_403(self):
        self.farmacia.estado = Farmacia.Estado.SUSPENDIDA
        self.farmacia.save()
        respuesta = self.client.get(reverse("inventario_create"))

        self.assertEqual(respuesta.status_code, 403)

    def test_entrada_salida_y_correccion_siguen_funcionando(self):
        medicamento = self.crear_medicamento()
        self.client.post(
            reverse("inventario_create"),
            {
                "clave_idempotencia": CLAVE,
                "medicamento": medicamento.pk,
                "cantidad": "10",
                "observacion": "",
            },
        )
        inventario = Inventario.objects.get()

        respuesta = self.client.post(
            reverse("inventario_entrada", args=[inventario.pk]),
            {
                "cantidad": "3",
                "observacion": "Entrada",
                "clave_idempotencia": CLAVE + "e",
            },
        )
        self.assertEqual(respuesta.status_code, 302)
        inventario.refresh_from_db()
        self.assertEqual(inventario.cantidad, 13)

        respuesta = self.client.post(
            reverse("inventario_salida", args=[inventario.pk]),
            {
                "cantidad": "5",
                "observacion": "Salida",
                "clave_idempotencia": CLAVE + "s",
            },
        )
        self.assertEqual(respuesta.status_code, 302)
        inventario.refresh_from_db()
        self.assertEqual(inventario.cantidad, 8)

        respuesta = self.client.post(
            reverse("inventario_correccion", args=[inventario.pk]),
            {
                "cantidad": "20",
                "observacion": "Conteo físico",
                "clave_idempotencia": CLAVE + "c",
            },
        )
        self.assertEqual(respuesta.status_code, 302)
        inventario.refresh_from_db()
        self.assertEqual(inventario.cantidad, 20)
        self.assertEqual(MovimientoInventario.objects.count(), 4)

    def test_otra_farmacia_no_accesible(self):
        medicamento = self.crear_medicamento()
        self.client.post(
            reverse("inventario_create"),
            {
                "clave_idempotencia": CLAVE,
                "medicamento": medicamento.pk,
                "cantidad": "1",
                "observacion": "",
            },
        )
        inventario = Inventario.objects.get()

        otra_provincia = Provincia.objects.create(codigo="25", nombre="Matanzas")
        otro_municipio = Municipio.objects.create(
            codigo="2501", nombre="Matanzas", provincia=otra_provincia
        )
        otra_farmacia = Farmacia.objects.create(
            codigo="F-REG-002", nombre="Otra farmacia",
            municipio=otro_municipio, direccion="Calle 2",
        )
        otro_inventario = Inventario.objects.create(
            farmacia=otra_farmacia, medicamento=medicamento, cantidad=5
        )

        self.assertEqual(
            self.client.get(
                reverse("inventario_detail", args=[otro_inventario.pk])
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.get(
                reverse("inventario_detail", args=[inventario.pk])
            ).status_code,
            200,
        )
