"""Pruebas de la gestión administrativa de territorio y farmacias.

Se ejecutan con ``config.settings_tests`` (SQLite en memoria). No crean datos
permanentes ni conectan con PostgreSQL.
"""

from datetime import date
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.db.models import ProtectedError
from django.test import Client, TestCase
from django.urls import reverse

from apps.audit.models import RegistroAuditoria
from apps.pharmacies.models import (
    AsignacionFarmacia,
    Farmacia,
    Municipio,
    Provincia,
)
from apps.pharmacies.services import (
    actualizar_farmacia,
    actualizar_municipio,
    actualizar_provincia,
    cambiar_estado_farmacia,
    crear_farmacia,
    crear_municipio,
    crear_provincia,
)

User = get_user_model()
PASSWORD = "Clave-Catalogo-2026!"


class BaseCatalogoFarmaciasTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            "admin_farmacias",
            "admin_farmacias@example.com",
            PASSWORD,
            role=User.Role.ADMIN,
        )
        self.trabajador = User.objects.create_user(
            "trabajador_farmacias",
            "trabajador_farmacias@example.com",
            PASSWORD,
            role=User.Role.PHARMACY_WORKER,
        )
        self.ciudadano = User.objects.create_user(
            "ciudadano_farmacias",
            "ciudadano_farmacias@example.com",
            PASSWORD,
            role=User.Role.CITIZEN,
        )
        self.provincia = Provincia.objects.create(
            codigo="23", nombre="La Habana"
        )
        self.otra_provincia = Provincia.objects.create(
            codigo="25", nombre="Matanzas"
        )
        self.municipio = Municipio.objects.create(
            codigo="2303", nombre="Centro Habana", provincia=self.provincia
        )
        self.otro_municipio = Municipio.objects.create(
            codigo="2502", nombre="Cárdenas", provincia=self.otra_provincia
        )
        self.farmacia = Farmacia.objects.create(
            codigo="FAR-CAT-002",
            nombre="Farmacia Centro",
            municipio=self.municipio,
            direccion="Calle 2",
        )
        self.client.force_login(self.admin)

    def datos_farmacia(self, **cambios):
        datos = {
            "codigo": "FAR-NUEVA-001",
            "nombre": "Farmacia Nueva",
            "provincia": self.provincia.pk,
            "municipio": self.municipio.pk,
            "direccion": "Avenida 1",
            "punto_referencia": "",
            "latitud": "23.113600",
            "longitud": "-82.366600",
            "telefono": "",
        }
        datos.update(cambios)
        return datos


class TerritorioTests(BaseCatalogoFarmaciasTests):
    def test_listado_y_detalle_de_provincias(self):
        respuesta = self.client.get(reverse("provincia_list"))
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "La Habana")

        respuesta = self.client.get(
            reverse("provincia_list"), {"q": "Matanzas"}
        )
        self.assertContains(respuesta, "Matanzas")
        self.assertNotContains(respuesta, ">La Habana<")

        respuesta = self.client.get(
            reverse("provincia_detail", args=[self.provincia.pk])
        )
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "Centro Habana")

    def test_creacion_y_modificacion_de_provincia_con_auditoria(self):
        respuesta = self.client.post(
            reverse("provincia_create"),
            {"codigo": "26", "nombre": "Villa Clara"},
        )
        provincia = Provincia.objects.get(nombre="Villa Clara")
        self.assertRedirects(
            respuesta, reverse("provincia_detail", args=[provincia.pk])
        )
        self.assertTrue(
            RegistroAuditoria.objects.filter(
                operacion=RegistroAuditoria.Operacion.CREAR_PROVINCIA,
                objeto_id=provincia.pk,
                actor=self.admin,
            ).exists()
        )

        respuesta = self.client.post(
            reverse("provincia_update", args=[provincia.pk]),
            {"codigo": "26", "nombre": "Villa Clara Actualizada"},
        )
        provincia.refresh_from_db()
        self.assertEqual(provincia.nombre, "Villa Clara Actualizada")
        self.assertTrue(
            RegistroAuditoria.objects.filter(
                operacion=RegistroAuditoria.Operacion.MODIFICAR_PROVINCIA,
                objeto_id=provincia.pk,
            ).exists()
        )

    def test_provincia_duplicada_rechazada(self):
        respuesta = self.client.post(
            reverse("provincia_create"),
            {"codigo": "23", "nombre": "La Habana"},
        )
        self.assertEqual(respuesta.status_code, 200)
        self.assertTrue(respuesta.context["form"].errors)
        self.assertEqual(Provincia.objects.count(), 2)

    def test_listado_filtro_y_detalle_de_municipios(self):
        respuesta = self.client.get(reverse("municipio_list"))
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "Centro Habana")

        respuesta = self.client.get(
            reverse("municipio_list"), {"provincia": self.otra_provincia.pk}
        )
        self.assertContains(respuesta, "Cárdenas")
        self.assertNotContains(respuesta, ">Centro Habana<")

        respuesta = self.client.get(
            reverse("municipio_detail", args=[self.municipio.pk])
        )
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "Farmacia Centro")

    def test_creacion_y_modificacion_de_municipio_con_auditoria(self):
        respuesta = self.client.post(
            reverse("municipio_create"),
            {
                "codigo": "2304",
                "nombre": "Habana Vieja",
                "provincia": self.provincia.pk,
            },
        )
        municipio = Municipio.objects.get(nombre="Habana Vieja")
        self.assertRedirects(
            respuesta, reverse("municipio_detail", args=[municipio.pk])
        )
        self.assertEqual(municipio.provincia, self.provincia)
        self.assertTrue(
            RegistroAuditoria.objects.filter(
                operacion=RegistroAuditoria.Operacion.CREAR_MUNICIPIO,
                objeto_id=municipio.pk,
            ).exists()
        )

        respuesta = self.client.post(
            reverse("municipio_update", args=[municipio.pk]),
            {
                "codigo": "2304",
                "nombre": "Habana Vieja Norte",
                "provincia": self.provincia.pk,
            },
        )
        municipio.refresh_from_db()
        self.assertEqual(municipio.nombre, "Habana Vieja Norte")
        self.assertTrue(
            RegistroAuditoria.objects.filter(
                operacion=RegistroAuditoria.Operacion.MODIFICAR_MUNICIPIO,
                objeto_id=municipio.pk,
            ).exists()
        )

    def test_municipio_duplicado_en_la_misma_provincia_rechazado(self):
        respuesta = self.client.post(
            reverse("municipio_create"),
            {
                "codigo": "2305",
                "nombre": "Centro Habana",
                "provincia": self.provincia.pk,
            },
        )
        self.assertEqual(respuesta.status_code, 200)
        self.assertTrue(respuesta.context["form"].errors)
        self.assertEqual(Municipio.objects.count(), 2)

    def test_la_provincia_se_deriva_del_municipio(self):
        farms = crear_farmacia(
            ejecutor=self.admin,
            codigo="FAR-DER-001",
            nombre="Farmacia Derivada",
            municipio=self.otro_municipio,
            direccion="Calle 3",
        )
        self.assertEqual(farms.provincia, self.otra_provincia)
        self.assertEqual(farms.municipio.provincia, self.otra_provincia)

        actualizada = actualizar_farmacia(
            farms,
            datos={"municipio": self.municipio},
            ejecutor=self.admin,
        )
        self.assertEqual(actualizada.provincia, self.provincia)


class FarmaciasTests(BaseCatalogoFarmaciasTests):
    def test_listado_busqueda_y_filtros(self):
        crear_farmacia(
            ejecutor=self.admin,
            codigo="FAR-FIL-001",
            nombre="Farmacia Norte",
            municipio=self.municipio,
            direccion="Calle Norte",
            estado=Farmacia.Estado.SUSPENDIDA,
        )

        respuesta = self.client.get(reverse("farmacia_list"))
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "Farmacia Centro")
        self.assertContains(respuesta, "Farmacia Norte")

        respuesta = self.client.get(
            reverse("farmacia_list"), {"q": "Farmacia Norte"}
        )
        self.assertContains(respuesta, "Farmacia Norte")
        self.assertNotContains(respuesta, ">Farmacia Centro<")

        respuesta = self.client.get(
            reverse("farmacia_list"), {"provincia": self.provincia.pk}
        )
        self.assertEqual(len(respuesta.context["farmacias"]), 2)

        respuesta = self.client.get(
            reverse("farmacia_list"),
            {"municipio": self.otro_municipio.pk},
        )
        self.assertEqual(len(respuesta.context["farmacias"]), 0)

        respuesta = self.client.get(
            reverse("farmacia_list"), {"estado": "suspendida"}
        )
        self.assertEqual(len(respuesta.context["farmacias"]), 1)

    def test_creacion_y_modificacion_por_vista_con_auditoria(self):
        respuesta = self.client.post(
            reverse("farmacia_create"), self.datos_farmacia()
        )
        farmacia = Farmacia.objects.get(codigo="FAR-NUEVA-001")
        self.assertRedirects(
            respuesta, reverse("farmacia_detail", args=[farmacia.pk])
        )
        self.assertEqual(farmacia.municipio, self.municipio)
        self.assertTrue(
            RegistroAuditoria.objects.filter(
                operacion=RegistroAuditoria.Operacion.CREAR_FARMACIA,
                objeto_id=farmacia.pk,
            ).exists()
        )

        respuesta = self.client.post(
            reverse("farmacia_update", args=[farmacia.pk]),
            self.datos_farmacia(nombre="Farmacia Nueva Dos"),
        )
        farmacia.refresh_from_db()
        self.assertEqual(farmacia.nombre, "Farmacia Nueva Dos")
        self.assertTrue(
            RegistroAuditoria.objects.filter(
                operacion=RegistroAuditoria.Operacion.MODIFICAR_FARMACIA,
                objeto_id=farmacia.pk,
            ).exists()
        )

    def test_codigo_duplicado_rechazado(self):
        respuesta = self.client.post(
            reverse("farmacia_create"),
            self.datos_farmacia(codigo="FAR-CAT-002"),
        )
        self.assertEqual(respuesta.status_code, 200)
        self.assertTrue(respuesta.context["form"].errors)
        self.assertEqual(Farmacia.objects.count(), 1)

    def test_coordenadas_incompletas_rechazadas(self):
        respuesta = self.client.post(
            reverse("farmacia_create"),
            self.datos_farmacia(latitud="23.113600", longitud=""),
        )
        self.assertEqual(respuesta.status_code, 200)
        self.assertTrue(respuesta.context["form"].errors)
        self.assertEqual(Farmacia.objects.count(), 1)

    def test_cambio_de_estado_confirmado_y_auditado(self):
        url = reverse(
            "farmacia_toggle_estado", args=[self.farmacia.pk]
        )
        respuesta = self.client.get(url)
        self.assertEqual(respuesta.status_code, 200)
        self.farmacia.refresh_from_db()
        self.assertTrue(self.farmacia.activa)

        respuesta = self.client.post(url)
        self.farmacia.refresh_from_db()
        self.assertRedirects(
            respuesta, reverse("farmacia_detail", args=[self.farmacia.pk])
        )
        self.assertEqual(self.farmacia.estado, Farmacia.Estado.SUSPENDIDA)
        self.assertTrue(
            RegistroAuditoria.objects.filter(
                operacion=RegistroAuditoria.Operacion.CAMBIAR_ESTADO_FARMACIA,
                objeto_id=self.farmacia.pk,
            ).exists()
        )

        self.client.post(url)
        self.farmacia.refresh_from_db()
        self.assertTrue(self.farmacia.activa)

    def test_historial_y_asignaciones_se_conservan_al_suspender(self):
        asignacion = AsignacionFarmacia.objects.create(
            trabajador=self.trabajador,
            farmacia=self.farmacia,
            fecha_inicio=date(2025, 1, 10),
        )
        cambiar_estado_farmacia(
            self.farmacia, activa=False, ejecutor=self.admin
        )

        asignacion.refresh_from_db()
        self.assertTrue(asignacion.activa)
        self.assertTrue(
            Farmacia.objects.filter(pk=self.farmacia.pk).exists()
        )

        with self.assertRaises(ProtectedError):
            self.farmacia.delete()

    def test_detalle_muestra_asignaciones(self):
        AsignacionFarmacia.objects.create(
            trabajador=self.trabajador,
            farmacia=self.farmacia,
            fecha_inicio=date(2025, 1, 10),
        )
        respuesta = self.client.get(
            reverse("farmacia_detail", args=[self.farmacia.pk])
        )
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, self.trabajador.username)
        self.assertContains(respuesta, "La Habana")

    def test_permisos_de_roles(self):
        urls = (
            reverse("farmacia_list"),
            reverse("farmacia_create"),
            reverse("provincia_list"),
            reverse("municipio_list"),
        )
        self.client.logout()
        for url in urls:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 302)

        for usuario in (self.trabajador, self.ciudadano):
            with self.subTest(usuario=usuario.username):
                cliente = Client()
                cliente.force_login(usuario)
                for url in urls:
                    self.assertEqual(cliente.get(url).status_code, 403)
                self.assertEqual(
                    cliente.post(reverse("farmacia_create")).status_code, 403
                )

    def test_csrf_y_get_no_modifican(self):
        cliente = Client(enforce_csrf_checks=True)
        cliente.force_login(self.admin)

        respuesta = cliente.post(
            reverse("farmacia_create"), self.datos_farmacia()
        )

        self.assertEqual(respuesta.status_code, 403)
        self.assertEqual(Farmacia.objects.count(), 1)
        self.assertEqual(
            RegistroAuditoria.objects.filter(
                operacion=RegistroAuditoria.Operacion.CREAR_FARMACIA
            ).count(),
            0,
        )

        self.client.get(
            reverse("farmacia_toggle_estado", args=[self.farmacia.pk])
        )
        self.farmacia.refresh_from_db()
        self.assertTrue(self.farmacia.activa)

    def test_fallo_de_auditoria_revierte_la_creacion(self):
        with patch(
            "apps.audit.services.RegistroAuditoria.objects.create",
            side_effect=RuntimeError("Fallo de auditoría"),
        ):
            with self.assertRaises(RuntimeError):
                crear_farmacia(
                    ejecutor=self.admin,
                    codigo="FAR-FALLO-001",
                    nombre="Farmacia Fallo",
                    municipio=self.municipio,
                    direccion="Calle 9",
                )

        self.assertFalse(
            Farmacia.objects.filter(codigo="FAR-FALLO-001").exists()
        )

    def test_servicios_rechazan_a_no_administrador(self):
        with self.assertRaises(PermissionDenied):
            crear_provincia(
                codigo="99", nombre="Falsa", ejecutor=self.ciudadano
            )
        with self.assertRaises(PermissionDenied):
            crear_municipio(
                codigo="9901",
                nombre="Falso",
                provincia=self.provincia,
                ejecutor=self.trabajador,
            )
        with self.assertRaises(PermissionDenied):
            actualizar_provincia(
                self.provincia,
                codigo="23",
                nombre="Falsa",
                ejecutor=self.ciudadano,
            )
        with self.assertRaises(PermissionDenied):
            actualizar_municipio(
                self.municipio,
                codigo="2303",
                nombre="Falso",
                provincia=self.provincia,
                ejecutor=self.ciudadano,
            )
        with self.assertRaises(PermissionDenied):
            actualizar_farmacia(
                self.farmacia, datos={}, ejecutor=self.ciudadano
            )
        with self.assertRaises(PermissionDenied):
            cambiar_estado_farmacia(
                self.farmacia, activa=False, ejecutor=self.ciudadano
            )

        self.assertEqual(Provincia.objects.count(), 2)
        self.assertEqual(Municipio.objects.count(), 2)
