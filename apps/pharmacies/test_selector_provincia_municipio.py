"""Pruebas del selector dependiente provincia → municipio en farmacias.

Cubren el endpoint de carga, la validación del servidor, la conservación de
valores tras errores y el comportamiento en alta y edición. Se ejecutan con
``config.settings_tests`` (SQLite en memoria); nunca usan la base real.
"""

from io import StringIO

from django.core.management import call_command
from django.test import Client, TestCase
from django.urls import reverse

from apps.accounts.models import User
from apps.pharmacies.forms import FarmaciaForm
from apps.pharmacies.models import Farmacia, Municipio, Provincia

PASSWORD = "Clave-Selector-2026!"


class SelectorProvinciaMunicipioTests(TestCase):
    """Selector dependiente y validación territorial del formulario."""

    @classmethod
    def setUpTestData(cls):
        call_command(
            "cargar_catalogo_territorial",
            stdout=StringIO(),
            verbosity=0,
        )
        cls.admin = User.objects.create_superuser(
            "admin_selector", "admin_selector@example.com", PASSWORD
        )
        cls.santiago = Provincia.objects.get(codigo="34")
        cls.matanzas = Provincia.objects.get(codigo="25")
        cls.municipio_santiago = Municipio.objects.filter(
            provincia=cls.santiago
        ).first()
        cls.municipio_matanzas = Municipio.objects.filter(
            provincia=cls.matanzas
        ).first()
        cls.farmacia = Farmacia.objects.create(
            codigo="FAR-SEL-001",
            nombre="Farmacia Selector",
            municipio=cls.municipio_santiago,
            direccion="Calle 1",
        )

    def setUp(self):
        self.client = Client()
        self.client.force_login(self.admin)

    def datos(self, **cambios):
        datos = {
            "codigo": "FAR-SEL-002",
            "nombre": "Farmacia Nueva",
            "provincia": str(self.santiago.pk),
            "municipio": str(self.municipio_santiago.pk),
            "direccion": "Calle 2",
            "punto_referencia": "",
            "latitud": "",
            "longitud": "",
            "telefono": "",
        }
        datos.update(cambios)
        return datos

    def test_endpoint_devuelve_solo_los_municipios_de_la_provincia(self):
        respuesta = self.client.get(
            reverse("municipios_por_provincia"),
            {"provincia": self.santiago.pk},
        )

        self.assertEqual(respuesta.status_code, 200)
        datos = respuesta.json()
        self.assertEqual(datos["provincia_id"], self.santiago.pk)
        self.assertEqual(len(datos["municipios"]), 9)
        identificadores = {m["id"] for m in datos["municipios"]}
        self.assertEqual(
            identificadores,
            set(
                self.santiago.municipios.values_list("id", flat=True)
            ),
        )
        self.assertNotIn(self.municipio_matanzas.pk, identificadores)

    def test_endpoint_rechaza_un_identificador_no_numerico(self):
        respuesta = self.client.get(
            reverse("municipios_por_provincia"), {"provincia": "abc"}
        )

        self.assertEqual(respuesta.status_code, 400)
        self.assertIn("error", respuesta.json())

    def test_endpoint_rechaza_una_provincia_inexistente(self):
        respuesta = self.client.get(
            reverse("municipios_por_provincia"), {"provincia": 999999}
        )

        self.assertEqual(respuesta.status_code, 404)
        self.assertIn("error", respuesta.json())

    def test_endpoint_requiere_administrador(self):
        self.client.logout()

        respuesta = self.client.get(
            reverse("municipios_por_provincia"),
            {"provincia": self.santiago.pk},
        )

        self.assertEqual(respuesta.status_code, 302)

    def test_alta_sin_provincia_no_ofrece_municipios(self):
        formulario = FarmaciaForm()

        self.assertEqual(
            list(formulario.fields["municipio"].queryset), []
        )
        self.assertTrue(formulario.fields["municipio"].disabled)

    def test_la_plantilla_incluye_el_endpoint_y_los_selectores(self):
        respuesta = self.client.get(reverse("farmacia_create"))
        contenido = respuesta.content.decode()

        self.assertEqual(respuesta.status_code, 200)
        self.assertIn('data-provincia-select=""', contenido)
        self.assertIn('data-municipio-select=""', contenido)
        self.assertIn(reverse("municipios_por_provincia"), contenido)
        self.assertIn("Seleccione un municipio", contenido)
        self.assertIn("disabled", contenido)

    def test_creacion_con_provincia_y_municipio_validos(self):
        respuesta = self.client.post(
            reverse("farmacia_create"), self.datos()
        )

        self.assertEqual(respuesta.status_code, 302)
        farmacia = Farmacia.objects.get(codigo="FAR-SEL-002")
        self.assertEqual(farmacia.municipio, self.municipio_santiago)
        self.assertEqual(farmacia.provincia, self.santiago)

    def test_se_rechaza_un_municipio_de_otra_provincia(self):
        respuesta = self.client.post(
            reverse("farmacia_create"),
            self.datos(municipio=str(self.municipio_matanzas.pk)),
        )

        self.assertEqual(respuesta.status_code, 200)
        self.assertIn("municipio", respuesta.context["form"].errors)
        self.assertFalse(
            Farmacia.objects.filter(codigo="FAR-SEL-002").exists()
        )

    def test_los_errores_conservan_la_provincia_y_el_municipio_validos(self):
        respuesta = self.client.post(
            reverse("farmacia_create"),
            self.datos(codigo="FAR-SEL-001"),
        )
        formulario = respuesta.context["form"]

        self.assertEqual(respuesta.status_code, 200)
        self.assertIn("codigo", formulario.errors)
        self.assertEqual(
            formulario["provincia"].value(), str(self.santiago.pk)
        )
        self.assertEqual(
            formulario["municipio"].value(), str(self.municipio_santiago.pk)
        )
        self.assertEqual(
            list(formulario.fields["municipio"].queryset),
            list(self.santiago.municipios.all()),
        )

    def test_edicion_muestra_la_provincia_y_el_municipio_actuales(self):
        respuesta = self.client.get(
            reverse("farmacia_update", args=[self.farmacia.pk])
        )
        formulario = respuesta.context["form"]

        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(
            formulario["provincia"].value(), self.santiago.pk
        )
        self.assertEqual(
            formulario["municipio"].value(), self.municipio_santiago.pk
        )
        self.assertIn(
            self.municipio_santiago,
            list(formulario.fields["municipio"].queryset),
        )

    def test_edicion_rechaza_una_combinacion_incorrecta(self):
        respuesta = self.client.post(
            reverse("farmacia_update", args=[self.farmacia.pk]),
            self.datos(
                codigo="FAR-SEL-001",
                provincia=str(self.matanzas.pk),
                municipio=str(self.municipio_santiago.pk),
            ),
        )
        self.farmacia.refresh_from_db()

        self.assertEqual(respuesta.status_code, 200)
        self.assertIn("municipio", respuesta.context["form"].errors)
        self.assertEqual(self.farmacia.municipio, self.municipio_santiago)

    def test_edicion_acepta_otra_provincia_con_su_municipio(self):
        respuesta = self.client.post(
            reverse("farmacia_update", args=[self.farmacia.pk]),
            self.datos(
                codigo="FAR-SEL-001",
                provincia=str(self.matanzas.pk),
                municipio=str(self.municipio_matanzas.pk),
            ),
        )
        self.farmacia.refresh_from_db()

        self.assertEqual(respuesta.status_code, 302)
        self.assertEqual(self.farmacia.municipio, self.municipio_matanzas)
        self.assertEqual(self.farmacia.provincia, self.matanzas)
