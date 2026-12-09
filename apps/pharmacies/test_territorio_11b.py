"""Pruebas de la Subfase 11B: territorio CoDPA, formularios y estado.

Cubren la normalización de nombres, la integridad de códigos y relaciones, los
formularios dependientes provincia→municipio, la centralización del estado de
las farmacias y las acciones del panel de administración.

Se ejecutan con ``config.settings_tests`` (SQLite en memoria).
"""

from datetime import date
from unittest import mock

from django.contrib.admin.sites import AdminSite
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import RequestFactory, SimpleTestCase, TestCase

from apps.audit.models import RegistroAuditoria
from apps.pharmacies.admin import FarmaciaAdmin
from apps.pharmacies.forms import FarmaciaForm, MunicipioForm, ProvinciaForm
from apps.pharmacies.models import (
    AsignacionFarmacia,
    Farmacia,
    Municipio,
    Provincia,
)
from apps.pharmacies.normalizacion import normalizar_nombre
from apps.pharmacies.services import (
    actualizar_farmacia,
    actualizar_municipio,
    actualizar_provincia,
    cambiar_estado_farmacia,
)

User = get_user_model()
PASSWORD = "Clave-Territorio-2026!"


class NormalizacionTests(SimpleTestCase):
    """Reglas de la clave de comparación de nombres territoriales."""

    def test_elimina_tildes_y_conserva_la_ene(self):
        self.assertEqual(normalizar_nombre("Guantánamo"), "guantanamo")
        self.assertEqual(normalizar_nombre("Cañada"), "cañada")
        self.assertEqual(normalizar_nombre("Güines"), "guines")

    def test_no_distingue_mayusculas(self):
        self.assertEqual(normalizar_nombre("LA HABANA"), "la habana")

    def test_colapsa_espacios_sobrantes(self):
        self.assertEqual(normalizar_nombre("  La   Habana  "), "la habana")

    def test_conserva_los_guiones_sin_espacios_alrededor(self):
        self.assertEqual(
            normalizar_nombre("Songo - La Maya"), "songo-la-maya"
        )
        self.assertEqual(
            normalizar_nombre("Songo-La Maya"), "songo-la-maya"
        )

    def test_un_texto_vacio_o_nulo_produce_una_clave_vacia(self):
        self.assertEqual(normalizar_nombre(None), "")
        self.assertEqual(normalizar_nombre("   "), "")


class TerritorioModeloTests(TestCase):
    """Integridad de códigos, normalización y relaciones territoriales."""

    def setUp(self):
        self.la_habana = Provincia.objects.create(
            codigo="23", nombre="La Habana"
        )
        self.matanzas = Provincia.objects.create(
            codigo="25", nombre="Matanzas"
        )
        self.centro_habana = Municipio.objects.create(
            codigo="2303", nombre="Centro Habana", provincia=self.la_habana
        )
        self.cardenas = Municipio.objects.create(
            codigo="2502", nombre="Cárdenas", provincia=self.matanzas
        )

    def test_la_clave_normalizada_se_calcula_al_crear(self):
        self.assertEqual(self.la_habana.nombre_normalizado, "la habana")
        self.assertEqual(self.cardenas.nombre_normalizado, "cardenas")

    def test_el_codigo_de_provincia_es_unico(self):
        with self.assertRaises(ValidationError) as contexto:
            Provincia.objects.create(codigo="23", nombre="Otra Habana")

        self.assertIn("codigo", contexto.exception.message_dict)

    def test_el_nombre_normalizado_impide_duplicados_por_tildes_o_mayusculas(self):
        with self.assertRaises(ValidationError) as contexto:
            Provincia.objects.create(codigo="24", nombre="la habana")

        self.assertIn(
            "nombre_normalizado", contexto.exception.message_dict
        )

    def test_el_codigo_de_municipio_debe_coincidir_con_la_provincia(self):
        with self.assertRaises(ValidationError) as contexto:
            Municipio.objects.create(
                codigo="2501", nombre="Playa", provincia=self.la_habana
            )

        self.assertIn("codigo", contexto.exception.message_dict)

    def test_el_codigo_de_municipio_es_unico(self):
        with self.assertRaises(ValidationError) as contexto:
            Municipio.objects.create(
                codigo="2303", nombre="Otro", provincia=self.la_habana
            )

        self.assertIn("codigo", contexto.exception.message_dict)

    def test_el_nombre_normalizado_es_unico_por_provincia(self):
        with self.assertRaises(ValidationError) as contexto:
            Municipio.objects.create(
                codigo="2304",
                nombre="CENTRO HABANA",
                provincia=self.la_habana,
            )

        self.assertIn("__all__", contexto.exception.message_dict)

    def test_el_mismo_nombre_puede_repetirse_en_provincias_distintas(self):
        repetido = Municipio.objects.create(
            codigo="2501", nombre="Centro Habana", provincia=self.matanzas
        )

        self.assertEqual(repetido.nombre_normalizado, "centro habana")
        self.assertEqual(
            Municipio.objects.filter(
                nombre_normalizado="centro habana"
            ).count(),
            2,
        )

    def test_la_isla_de_la_juventud_usa_40_y_4001(self):
        isla = Provincia.objects.create(
            codigo="40", nombre="Isla de la Juventud"
        )
        municipio = Municipio.objects.create(
            codigo="4001", nombre="Isla de la Juventud", provincia=isla
        )

        self.assertEqual(isla.tipo, Provincia.Tipo.MUNICIPIO_ESPECIAL)
        self.assertEqual(municipio.provincia, isla)

    def test_el_municipio_especial_no_admite_otro_codigo(self):
        isla = Provincia.objects.create(
            codigo="40", nombre="Isla de la Juventud"
        )

        with self.assertRaises(ValidationError) as contexto:
            Municipio.objects.create(
                codigo="4002", nombre="Isla de la Juventud", provincia=isla
            )

        self.assertIn("codigo", contexto.exception.message_dict)

    def test_la_farmacia_hereda_la_provincia_del_municipio(self):
        farmacia = Farmacia.objects.create(
            codigo="FAR-11B-001",
            nombre="Farmacia 11B",
            municipio=self.centro_habana,
            direccion="Calle 1",
        )

        self.assertEqual(farmacia.provincia, self.la_habana)


class FormularioProvinciaTests(TestCase):
    """Validación del formulario de provincias."""

    def test_un_codigo_de_un_digito_es_rechazado(self):
        formulario = ProvinciaForm(data={"codigo": "2", "nombre": "Falsa"})

        self.assertFalse(formulario.is_valid())
        self.assertIn("codigo", formulario.errors)

    def test_el_nombre_se_normaliza_y_se_guarda(self):
        formulario = ProvinciaForm(
            data={"codigo": "26", "nombre": "  Villa   Clara  "}
        )

        self.assertTrue(formulario.is_valid(), formulario.errors)
        provincia = formulario.save()

        self.assertEqual(provincia.nombre, "Villa Clara")
        self.assertEqual(provincia.nombre_normalizado, "villa clara")

    def test_el_codigo_40_crea_un_municipio_especial(self):
        formulario = ProvinciaForm(
            data={"codigo": "40", "nombre": "Isla de la Juventud"}
        )

        self.assertTrue(formulario.is_valid(), formulario.errors)
        provincia = formulario.save()

        self.assertEqual(provincia.tipo, Provincia.Tipo.MUNICIPIO_ESPECIAL)


class FormularioMunicipioTests(TestCase):
    """Validación del formulario de municipios."""

    def setUp(self):
        self.la_habana = Provincia.objects.create(
            codigo="23", nombre="La Habana"
        )

    def test_un_codigo_con_prefijo_ajeno_es_rechazado(self):
        formulario = MunicipioForm(
            data={
                "codigo": "2501",
                "nombre": "Cárdenas",
                "provincia": self.la_habana.pk,
            }
        )

        self.assertFalse(formulario.is_valid())
        self.assertIn("codigo", formulario.errors)

    def test_un_municipio_valido_se_guarda_con_su_provincia(self):
        formulario = MunicipioForm(
            data={
                "codigo": "2304",
                "nombre": "La Habana Vieja",
                "provincia": self.la_habana.pk,
            }
        )

        self.assertTrue(formulario.is_valid(), formulario.errors)
        municipio = formulario.save()

        self.assertEqual(municipio.provincia, self.la_habana)
        self.assertEqual(municipio.nombre_normalizado, "la habana vieja")

    def test_la_provincia_es_obligatoria(self):
        formulario = MunicipioForm(
            data={"codigo": "2304", "nombre": "La Habana Vieja"}
        )

        self.assertFalse(formulario.is_valid())
        self.assertIn("provincia", formulario.errors)


class FormularioFarmaciaTests(TestCase):
    """Selección dependiente provincia→municipio y ausencia de estado."""

    def setUp(self):
        self.la_habana = Provincia.objects.create(
            codigo="23", nombre="La Habana"
        )
        self.matanzas = Provincia.objects.create(
            codigo="25", nombre="Matanzas"
        )
        self.centro_habana = Municipio.objects.create(
            codigo="2303", nombre="Centro Habana", provincia=self.la_habana
        )
        self.cardenas = Municipio.objects.create(
            codigo="2502", nombre="Cárdenas", provincia=self.matanzas
        )
        self.farmacia = Farmacia.objects.create(
            codigo="FAR-FORM-001",
            nombre="Farmacia Formulario",
            municipio=self.centro_habana,
            direccion="Calle 1",
        )

    def datos(self, **cambios):
        datos = {
            "codigo": "FAR-FORM-002",
            "nombre": "Farmacia Nueva",
            "provincia": str(self.la_habana.pk),
            "municipio": str(self.centro_habana.pk),
            "direccion": "Calle 2",
            "punto_referencia": "",
            "latitud": "",
            "longitud": "",
            "telefono": "",
        }
        datos.update(cambios)
        return datos

    def test_el_estado_no_es_un_campo_del_formulario(self):
        formulario = FarmaciaForm()

        self.assertNotIn("estado", formulario.fields)
        self.assertNotIn("estado", formulario.Meta.fields)

    def test_sin_provincia_no_se_ofrecen_municipios(self):
        formulario = FarmaciaForm()

        self.assertEqual(list(formulario.fields["municipio"].queryset), [])

    def test_al_editar_solo_se_ofrecen_los_municipios_de_su_provincia(self):
        formulario = FarmaciaForm(instance=self.farmacia)

        self.assertEqual(
            list(formulario.fields["municipio"].queryset),
            [self.centro_habana],
        )
        self.assertEqual(formulario.initial["provincia"], self.la_habana.pk)

    def test_al_cambiar_la_provincia_se_filtran_sus_municipios(self):
        formulario = FarmaciaForm(
            data=self.datos(
                provincia=str(self.matanzas.pk),
                municipio=str(self.cardenas.pk),
            )
        )

        self.assertTrue(formulario.is_valid(), formulario.errors)
        self.assertEqual(
            list(formulario.fields["municipio"].queryset),
            [self.cardenas],
        )

    def test_un_municipio_de_otra_provincia_es_rechazado(self):
        formulario = FarmaciaForm(
            data=self.datos(
                provincia=str(self.la_habana.pk),
                municipio=str(self.cardenas.pk),
            )
        )

        self.assertFalse(formulario.is_valid())
        self.assertIn("municipio", formulario.errors)

    def test_un_municipio_coherente_es_valido(self):
        formulario = FarmaciaForm(data=self.datos())

        self.assertTrue(formulario.is_valid(), formulario.errors)


class EstadoFarmaciaTests(TestCase):
    """El estado solo cambia por el servicio de dominio."""

    def setUp(self):
        self.admin = User.objects.create_user(
            "admin_estado",
            "admin_estado@example.com",
            PASSWORD,
            role=User.Role.ADMIN,
        )
        self.trabajador = User.objects.create_user(
            "trabajador_estado",
            "trabajador_estado@example.com",
            PASSWORD,
            role=User.Role.PHARMACY_WORKER,
        )
        self.provincia = Provincia.objects.create(
            codigo="23", nombre="La Habana"
        )
        self.municipio = Municipio.objects.create(
            codigo="2303", nombre="Centro Habana", provincia=self.provincia
        )
        self.farmacia = Farmacia.objects.create(
            codigo="FAR-EST-001",
            nombre="Farmacia Estado",
            municipio=self.municipio,
            direccion="Calle 1",
        )

    def test_actualizar_farmacia_rechaza_el_estado(self):
        with self.assertRaises(ValidationError) as contexto:
            actualizar_farmacia(
                self.farmacia,
                datos={"estado": Farmacia.Estado.SUSPENDIDA},
                ejecutor=self.admin,
            )

        self.assertIn("estado", contexto.exception.message_dict)
        self.farmacia.refresh_from_db()
        self.assertEqual(self.farmacia.estado, Farmacia.Estado.ACTIVA)

    def test_cambiar_estado_suspende_y_audita(self):
        cambiar_estado_farmacia(
            self.farmacia, activa=False, ejecutor=self.admin
        )

        self.farmacia.refresh_from_db()
        self.assertEqual(self.farmacia.estado, Farmacia.Estado.SUSPENDIDA)
        self.assertTrue(
            RegistroAuditoria.objects.filter(
                operacion=RegistroAuditoria.Operacion.CAMBIAR_ESTADO_FARMACIA,
                objeto_id=self.farmacia.pk,
            ).exists()
        )

    def test_un_cambio_de_estado_repetido_es_rechazado(self):
        with self.assertRaises(ValidationError) as contexto:
            cambiar_estado_farmacia(
                self.farmacia, activa=True, ejecutor=self.admin
            )

        self.assertIn("estado", contexto.exception.message_dict)

    def test_la_suspension_conserva_la_asignacion_activa(self):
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


class AdminFarmaciaTests(TestCase):
    """El panel no puede eludir el servicio de cambio de estado."""

    def setUp(self):
        self.admin = User.objects.create_superuser(
            "super_estado", "super_estado@example.com", PASSWORD
        )
        self.provincia = Provincia.objects.create(
            codigo="23", nombre="La Habana"
        )
        self.municipio = Municipio.objects.create(
            codigo="2303", nombre="Centro Habana", provincia=self.provincia
        )
        self.farmacia = Farmacia.objects.create(
            codigo="FAR-ADM-001",
            nombre="Farmacia Admin",
            municipio=self.municipio,
            direccion="Calle 1",
        )
        self.model_admin = FarmaciaAdmin(Farmacia, AdminSite())

    def test_el_estado_es_de_solo_lectura(self):
        self.assertIn("estado", self.model_admin.readonly_fields)

    def test_la_accion_suspende_y_audita(self):
        request = RequestFactory().post("/admin/")
        request.user = self.admin

        with mock.patch.object(self.model_admin, "message_user"):
            self.model_admin.suspender_farmacias(
                request, Farmacia.objects.filter(pk=self.farmacia.pk)
            )

        self.farmacia.refresh_from_db()
        self.assertEqual(self.farmacia.estado, Farmacia.Estado.SUSPENDIDA)
        self.assertTrue(
            RegistroAuditoria.objects.filter(
                operacion=RegistroAuditoria.Operacion.CAMBIAR_ESTADO_FARMACIA,
                objeto_id=self.farmacia.pk,
            ).exists()
        )

    def test_save_model_no_permite_cambiar_el_estado(self):
        request = RequestFactory().post("/admin/")
        request.user = self.admin
        obj = Farmacia.objects.get(pk=self.farmacia.pk)
        obj.estado = Farmacia.Estado.SUSPENDIDA

        self.model_admin.save_model(request, obj, form=None, change=True)

        obj.refresh_from_db()
        self.assertEqual(obj.estado, Farmacia.Estado.ACTIVA)


class IntegridadTerritorialTests(TestCase):
    """Los cambios de código no rompen las relaciones existentes."""

    def setUp(self):
        self.admin = User.objects.create_user(
            "admin_integridad",
            "admin_integridad@example.com",
            PASSWORD,
            role=User.Role.ADMIN,
        )
        self.provincia = Provincia.objects.create(
            codigo="23", nombre="La Habana"
        )
        self.municipio = Municipio.objects.create(
            codigo="2303", nombre="Centro Habana", provincia=self.provincia
        )
        self.farmacia = Farmacia.objects.create(
            codigo="FAR-INT-001",
            nombre="Farmacia Integridad",
            municipio=self.municipio,
            direccion="Calle 1",
        )

    def test_no_se_cambia_el_codigo_de_una_provincia_con_municipios(self):
        with self.assertRaises(ValidationError) as contexto:
            actualizar_provincia(
                self.provincia,
                codigo="24",
                nombre="La Habana",
                ejecutor=self.admin,
            )

        self.assertIn("codigo", contexto.exception.message_dict)

    def test_no_se_cambia_el_codigo_de_un_municipio_con_farmacias(self):
        with self.assertRaises(ValidationError) as contexto:
            actualizar_municipio(
                self.municipio,
                codigo="2304",
                nombre="Centro Habana",
                provincia=self.provincia,
                ejecutor=self.admin,
            )

        self.assertIn("codigo", contexto.exception.message_dict)

    def test_no_se_cambia_la_provincia_de_un_municipio_con_farmacias(self):
        otra = Provincia.objects.create(codigo="25", nombre="Matanzas")

        with self.assertRaises(ValidationError) as contexto:
            actualizar_municipio(
                self.municipio,
                codigo="2303",
                nombre="Centro Habana",
                provincia=otra,
                ejecutor=self.admin,
            )

        self.assertIn("codigo", contexto.exception.message_dict)
