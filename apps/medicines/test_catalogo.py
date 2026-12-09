"""Pruebas de la gestión administrativa del catálogo de medicamentos.

Se ejecutan con ``config.settings_tests`` (SQLite en memoria). No crean datos
permanentes ni conectan con PostgreSQL.
"""

from datetime import date
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError
from django.db.models import ProtectedError
from django.test import Client, TestCase
from django.urls import NoReverseMatch, reverse

from apps.audit.models import RegistroAuditoria
from apps.inventory.services import registrar_inventario
from apps.medicines.models import Medicamento, SolicitudMedicamento
from apps.medicines.services import (
    actualizar_medicamento,
    cambiar_estado_medicamento,
    crear_medicamento,
)
from apps.pharmacies.models import (
    AsignacionFarmacia,
    Farmacia,
    Municipio,
    Provincia,
)

User = get_user_model()
PASSWORD = "Clave-Catalogo-2026!"


class BaseCatalogoMedicamentosTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            "admin_catalogo",
            "admin_catalogo@example.com",
            PASSWORD,
            role=User.Role.ADMIN,
        )
        self.trabajador = User.objects.create_user(
            "trabajador_catalogo",
            "trabajador_catalogo@example.com",
            PASSWORD,
            role=User.Role.PHARMACY_WORKER,
        )
        self.ciudadano = User.objects.create_user(
            "ciudadano_catalogo",
            "ciudadano_catalogo@example.com",
            PASSWORD,
            role=User.Role.CITIZEN,
        )
        provincia = Provincia.objects.create(
            codigo="23", nombre="La Habana"
        )
        municipio = Municipio.objects.create(
            codigo="2303", nombre="Centro Habana", provincia=provincia
        )
        self.farmacia = Farmacia.objects.create(
            codigo="FAR-CAT-001",
            nombre="Farmacia Catálogo",
            municipio=municipio,
            direccion="Calle 1",
        )
        self.asignacion = AsignacionFarmacia.objects.create(
            trabajador=self.trabajador,
            farmacia=self.farmacia,
            fecha_inicio=date(2025, 1, 10),
        )
        self.client.force_login(self.admin)

    def datos_medicamento(self, **cambios):
        datos = {
            "nombre": "Paracetamol",
            "principio_activo": "Paracetamol",
            "concentracion_modo": "simple",
            "concentracion_valor": "500",
            "unidad_opcion": "mg",
            "concentracion_completa": "",
            "presentacion_opcion": "Tableta",
            "presentacion_otra": "",
            "descripcion": "Analgésico.",
            "activo": "on",
        }
        datos.update(cambios)
        return datos


class CatalogoMedicamentosTests(BaseCatalogoMedicamentosTests):
    def test_listado_busqueda_y_filtros(self):
        crear_medicamento(
            nombre="Paracetamol",
            principio_activo="Paracetamol",
            concentracion="500 mg",
            presentacion="tabletas",
            ejecutor=self.admin,
        )
        inactivo = crear_medicamento(
            nombre="Ibuprofeno",
            principio_activo="Ibuprofeno",
            concentracion="400 mg",
            presentacion="tabletas",
            activo=False,
            ejecutor=self.admin,
        )

        respuesta = self.client.get(reverse("medicamento_list"))
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "Paracetamol")
        self.assertContains(respuesta, "Ibuprofeno")

        respuesta = self.client.get(
            reverse("medicamento_list"), {"q": "Paracetamol"}
        )
        self.assertContains(respuesta, "Paracetamol")
        self.assertNotContains(respuesta, ">Ibuprofeno<")

        respuesta = self.client.get(
            reverse("medicamento_list"), {"estado": "inactivos"}
        )
        self.assertContains(respuesta, "Ibuprofeno")
        self.assertNotContains(respuesta, ">Paracetamol<")

        respuesta = self.client.get(
            reverse("medicamento_list"), {"principio": "Ibuprofeno"}
        )
        self.assertContains(respuesta, "Ibuprofeno")
        self.assertEqual(
            respuesta.context["medicamentos"][0].pk, inactivo.pk
        )

    def test_detalle_muestra_relaciones(self):
        solicitud = SolicitudMedicamento.objects.create(
            trabajador=self.trabajador,
            farmacia=self.farmacia,
            nombre="Ibuprofeno",
            principio_activo="Ibuprofeno",
            concentracion="400 mg",
            presentacion="tabletas",
        )
        medicamento = solicitud.aprobar(self.admin)
        registrar_inventario(
            farmacia=self.farmacia,
            medicamento=medicamento,
            cantidad=5,
            trabajador=self.trabajador,
            asignacion=self.asignacion,
        )

        respuesta = self.client.get(
            reverse("medicamento_detail", args=[medicamento.pk])
        )

        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "Ibuprofeno")
        self.assertContains(respuesta, self.trabajador.username)
        self.assertContains(respuesta, self.farmacia.nombre)
        self.assertIn(solicitud, respuesta.context["solicitudes"])

    def test_creacion_por_vista_registra_auditoria(self):
        respuesta = self.client.post(
            reverse("medicamento_create"), self.datos_medicamento()
        )

        medicamento = Medicamento.objects.get(nombre="Paracetamol")
        self.assertRedirects(
            respuesta, reverse("medicamento_detail", args=[medicamento.pk])
        )
        self.assertTrue(medicamento.activo)
        registro = RegistroAuditoria.objects.filter(
            operacion=RegistroAuditoria.Operacion.CREAR_MEDICAMENTO
        ).get()
        self.assertEqual(registro.actor, self.admin)
        self.assertEqual(registro.objeto_tipo, "medicines.Medicamento")
        self.assertEqual(registro.objeto_id, medicamento.pk)

    def test_duplicado_rechazado_sin_registro_extra(self):
        self.client.post(
            reverse("medicamento_create"), self.datos_medicamento()
        )
        total_auditorias = RegistroAuditoria.objects.count()

        respuesta = self.client.post(
            reverse("medicamento_create"), self.datos_medicamento()
        )

        self.assertEqual(respuesta.status_code, 200)
        self.assertTrue(respuesta.context["form"].errors)
        self.assertEqual(Medicamento.objects.count(), 1)
        self.assertEqual(RegistroAuditoria.objects.count(), total_auditorias)

    def test_modificacion_registra_auditoria(self):
        medicamento = crear_medicamento(
            nombre="Paracetamol",
            principio_activo="Paracetamol",
            concentracion="500 mg",
            presentacion="tabletas",
            ejecutor=self.admin,
        )

        respuesta = self.client.post(
            reverse("medicamento_update", args=[medicamento.pk]),
            self.datos_medicamento(nombre="Paracetamol Extra"),
        )

        medicamento.refresh_from_db()
        self.assertRedirects(
            respuesta, reverse("medicamento_detail", args=[medicamento.pk])
        )
        self.assertEqual(medicamento.nombre, "Paracetamol Extra")
        self.assertTrue(
            RegistroAuditoria.objects.filter(
                operacion=RegistroAuditoria.Operacion.MODIFICAR_MEDICAMENTO,
                objeto_id=medicamento.pk,
            ).exists()
        )

    def test_cambio_de_estado_confirmado_y_auditado(self):
        medicamento = crear_medicamento(
            nombre="Paracetamol",
            principio_activo="Paracetamol",
            concentracion="500 mg",
            presentacion="tabletas",
            ejecutor=self.admin,
        )
        url = reverse("medicamento_toggle_estado", args=[medicamento.pk])

        respuesta = self.client.get(url)
        self.assertEqual(respuesta.status_code, 200)
        medicamento.refresh_from_db()
        self.assertTrue(medicamento.activo)

        respuesta = self.client.post(url)
        medicamento.refresh_from_db()
        self.assertRedirects(
            respuesta, reverse("medicamento_detail", args=[medicamento.pk])
        )
        self.assertFalse(medicamento.activo)
        self.assertTrue(
            RegistroAuditoria.objects.filter(
                operacion=RegistroAuditoria.Operacion.CAMBIAR_ESTADO_MEDICAMENTO,
                objeto_id=medicamento.pk,
            ).exists()
        )

    def test_eliminacion_protegida_por_inventario(self):
        medicamento = crear_medicamento(
            nombre="Paracetamol",
            principio_activo="Paracetamol",
            concentracion="500 mg",
            presentacion="tabletas",
            ejecutor=self.admin,
        )
        registrar_inventario(
            farmacia=self.farmacia,
            medicamento=medicamento,
            cantidad=2,
            trabajador=self.trabajador,
            asignacion=self.asignacion,
        )

        with self.assertRaises(ProtectedError):
            medicamento.delete()

        self.assertTrue(Medicamento.objects.filter(pk=medicamento.pk).exists())

    def test_permisos_de_roles(self):
        urls = (
            reverse("medicamento_list"),
            reverse("medicamento_create"),
            reverse("medicamento_detail", args=[1]),
        )
        self.client.logout()
        for url in urls:
            with self.subTest(url=url):
                self.assertEqual(
                    self.client.get(url).status_code,
                    302,
                )

        for usuario in (self.trabajador, self.ciudadano):
            with self.subTest(usuario=usuario.username):
                cliente = Client()
                cliente.force_login(usuario)
                self.assertEqual(
                    cliente.get(reverse("medicamento_list")).status_code, 403
                )
                self.assertEqual(
                    cliente.post(reverse("medicamento_create")).status_code,
                    403,
                )

    def test_csrf_y_get_no_modifican(self):
        cliente = Client(enforce_csrf_checks=True)
        cliente.force_login(self.admin)

        respuesta = cliente.post(
            reverse("medicamento_create"), self.datos_medicamento()
        )

        self.assertEqual(respuesta.status_code, 403)
        self.assertFalse(Medicamento.objects.exists())
        self.assertFalse(RegistroAuditoria.objects.exists())

        self.client.post(
            reverse("medicamento_create"), self.datos_medicamento()
        )
        medicamento = Medicamento.objects.get()
        total = RegistroAuditoria.objects.count()
        self.client.get(
            reverse("medicamento_toggle_estado", args=[medicamento.pk])
        )
        medicamento.refresh_from_db()
        self.assertTrue(medicamento.activo)
        self.assertEqual(RegistroAuditoria.objects.count(), total)

    def test_fallo_de_auditoria_revierte_la_creacion(self):
        with patch(
            "apps.audit.services.RegistroAuditoria.objects.create",
            side_effect=RuntimeError("Fallo de auditoría"),
        ):
            with self.assertRaises(RuntimeError):
                crear_medicamento(
                    nombre="Paracetamol",
                    principio_activo="Paracetamol",
                    concentracion="500 mg",
                    presentacion="tabletas",
                    ejecutor=self.admin,
                )

        self.assertFalse(Medicamento.objects.exists())

    def test_servicio_rechaza_a_no_administrador(self):
        with self.assertRaises(PermissionDenied):
            crear_medicamento(
                nombre="Paracetamol",
                principio_activo="Paracetamol",
                concentracion="500 mg",
                presentacion="tabletas",
                ejecutor=self.ciudadano,
            )

        self.assertFalse(Medicamento.objects.exists())

    def test_listado_de_solicitudes_con_filtros(self):
        primera = SolicitudMedicamento.objects.create(
            trabajador=self.trabajador,
            farmacia=self.farmacia,
            nombre="Ibuprofeno A",
            principio_activo="Ibuprofeno",
            concentracion="400 mg",
            presentacion="tabletas",
        )
        segunda = SolicitudMedicamento.objects.create(
            trabajador=self.trabajador,
            farmacia=self.farmacia,
            nombre="Ibuprofeno B",
            principio_activo="Ibuprofeno",
            concentracion="400 mg",
            presentacion="tabletas",
        )
        primera.aprobar(self.admin)
        segunda.rechazar(self.admin, "No disponible")

        respuesta = self.client.get(reverse("solicitud_list"))
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "Aprobada")
        self.assertContains(respuesta, "Rechazada")

        respuesta = self.client.get(
            reverse("solicitud_list"),
            {"estado": SolicitudMedicamento.Estado.APROBADA},
        )
        self.assertEqual(len(respuesta.context["solicitudes"]), 1)
        self.assertEqual(
            respuesta.context["solicitudes"][0].pk, primera.pk
        )

        respuesta = self.client.get(
            reverse("solicitud_list"), {"farmacia": self.farmacia.pk}
        )
        self.assertEqual(len(respuesta.context["solicitudes"]), 2)

    def test_listado_de_solicitudes_tiene_boton_volver_al_panel(self):
        respuesta = self.client.get(reverse("solicitud_list"))

        contenido = respuesta.content.decode()
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "Volver al panel")
        self.assertIn(f'href="{reverse("admin_dashboard")}"', contenido)
        self.assertIn('class="button button--ghost"', contenido)

    def test_no_existe_detalle_de_solicitudes_en_el_panel(self):
        with self.assertRaises(NoReverseMatch):
            reverse("solicitud_detail", args=[1])

    def test_servicios_no_crean_eventos_duplicados(self):
        medicamento = crear_medicamento(
            nombre="Paracetamol",
            principio_activo="Paracetamol",
            concentracion="500 mg",
            presentacion="tabletas",
            ejecutor=self.admin,
        )
        actualizar_medicamento(
            medicamento,
            datos={"nombre": "Paracetamol Actualizado"},
            ejecutor=self.admin,
        )
        cambiar_estado_medicamento(
            medicamento, activo=False, ejecutor=self.admin
        )

        conteos = {
            op: RegistroAuditoria.objects.filter(operacion=op).count()
            for op in (
                RegistroAuditoria.Operacion.CREAR_MEDICAMENTO,
                RegistroAuditoria.Operacion.MODIFICAR_MEDICAMENTO,
                RegistroAuditoria.Operacion.CAMBIAR_ESTADO_MEDICAMENTO,
            )
        }
        self.assertEqual(list(conteos.values()), [1, 1, 1])
