"""Pruebas de integración de medicamentos y solicitudes con base de datos.

No se descubren con el patrón habitual ``test*.py``. Se ejecutan con una base
temporal en memoria porque el proyecto todavía no tiene migraciones propias:

    py manage.py test apps.medicines.integration_tests \
        --settings=config.settings_tests -v 1

``config.settings_tests`` marca las aplicaciones propias como no migradas para
que Django cree sus tablas con ``syncdb``. No se genera ninguna migración ni se
toca ``db.sqlite3``.
"""

from datetime import date
from unittest import mock

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import ProtectedError
from django.test import TestCase
from django.utils import timezone

from apps.accounts.models import User
from apps.medicines.models import Medicamento, SolicitudMedicamento
from apps.pharmacies.models import (
    AsignacionFarmacia,
    Farmacia,
    Municipio,
    Provincia,
)

FECHA_INICIO = date(2025, 1, 10)


class BaseMedicamentosTests(TestCase):
    """Datos comunes: territorio, farmacias, usuarios y asignación."""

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
        self.ciudadano = User.objects.create_user(
            username="ciudadano",
            email="ciudadano@example.com",
            password="ClaveSegura-2026",
            role=User.Role.CITIZEN,
        )

    def crear_medicamento(self, **kwargs):
        datos = {
            "nombre": "Paracetamol",
            "principio_activo": "Paracetamol",
            "concentracion": "500 mg",
            "presentacion": "tabletas",
            "descripcion": "Analgésico y antipirético.",
        }
        datos.update(kwargs)
        return Medicamento.objects.create(**datos)

    def crear_solicitud(self, **kwargs):
        datos = {
            "trabajador": self.trabajador,
            "farmacia": self.farmacia,
            "nombre": "Ibuprofeno",
            "principio_activo": "Ibuprofeno",
            "concentracion": "400 mg",
            "presentacion": "tabletas",
            "descripcion": "Antiinflamatorio.",
        }
        datos.update(kwargs)
        return SolicitudMedicamento.objects.create(**datos)


class MedicamentoBaseDeDatosTests(BaseMedicamentosTests):
    """Catálogo general y restricciones de identidad."""

    def test_crea_un_medicamento_completo(self):
        medicamento = self.crear_medicamento()

        self.assertTrue(medicamento.activo)
        self.assertEqual(medicamento.fecha_registro, timezone.localdate())
        self.assertEqual(
            str(medicamento), "Paracetamol 500 mg (tabletas)"
        )

    def test_permite_distintas_concentraciones(self):
        self.crear_medicamento(concentracion="500 mg")
        self.crear_medicamento(concentracion="1 g")

        self.assertEqual(
            Medicamento.objects.filter(principio_activo="Paracetamol").count(), 2
        )

    def test_permite_distintas_presentaciones(self):
        self.crear_medicamento(presentacion="tabletas")
        self.crear_medicamento(presentacion="jarabe")

        self.assertEqual(
            Medicamento.objects.filter(principio_activo="Paracetamol").count(), 2
        )

    def test_permite_el_mismo_nombre_con_otro_principio_activo(self):
        self.crear_medicamento(nombre="Comprimido", principio_activo="Paracetamol")
        self.crear_medicamento(nombre="Comprimido", principio_activo="Ibuprofeno")

        self.assertEqual(Medicamento.objects.count(), 2)

    def test_rechaza_un_duplicado_exacto(self):
        self.crear_medicamento()

        with self.assertRaises(ValidationError) as contexto:
            self.crear_medicamento()

        self.assertIn("__all__", contexto.exception.message_dict)
        self.assertEqual(Medicamento.objects.count(), 1)

    def test_la_restriccion_de_base_de_datos_impide_el_duplicado_exacto(self):
        self.crear_medicamento()

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Medicamento.objects.bulk_create(
                    [
                        Medicamento(
                            nombre="Paracetamol",
                            principio_activo="Paracetamol",
                            concentracion="500 mg",
                            presentacion="tabletas",
                        )
                    ]
                )

    def test_rechaza_los_campos_obligatorios_vacios(self):
        for campo in (
            "nombre",
            "principio_activo",
            "concentracion",
            "presentacion",
        ):
            with self.subTest(campo=campo):
                with self.assertRaises(ValidationError) as contexto:
                    self.crear_medicamento(**{campo: "   "})

                self.assertIn(campo, contexto.exception.message_dict)

        self.assertEqual(Medicamento.objects.count(), 0)

    def test_normaliza_los_espacios_al_guardar(self):
        medicamento = self.crear_medicamento(
            nombre="  Paracetamol  ",
            principio_activo="  Paracetamol  ",
            concentracion="  500   mg  ",
            presentacion="  tabletas  ",
        )

        self.assertEqual(medicamento.nombre, "Paracetamol")
        self.assertEqual(medicamento.concentracion, "500 mg")

    def test_se_ordena_por_nombre_concentracion_y_presentacion(self):
        self.crear_medicamento(nombre="Zinc", concentracion="50 mg")
        self.crear_medicamento(nombre="Aspirina", concentracion="100 mg")

        nombres = list(Medicamento.objects.values_list("nombre", flat=True))

        self.assertEqual(nombres, ["Aspirina", "Zinc"])

    def test_un_medicamento_inactivo_se_conserva(self):
        medicamento = self.crear_medicamento(activo=False)

        self.assertTrue(Medicamento.objects.filter(pk=medicamento.pk).exists())


class SolicitudCreacionTests(BaseMedicamentosTests):
    """Reglas de presentación de solicitudes."""

    def test_crea_una_solicitud_pendiente(self):
        solicitud = self.crear_solicitud()

        self.assertEqual(
            solicitud.estado, SolicitudMedicamento.Estado.PENDIENTE
        )
        self.assertTrue(solicitud.pendiente)
        self.assertFalse(solicitud.revisada)
        self.assertIsNotNone(solicitud.fecha_solicitud)
        self.assertIsNone(solicitud.revisado_por)
        self.assertIsNone(solicitud.fecha_revision)
        self.assertIsNone(solicitud.medicamento)

    def test_un_ciudadano_no_puede_presentar_solicitud(self):
        with self.assertRaises(ValidationError) as contexto:
            self.crear_solicitud(trabajador=self.ciudadano)

        self.assertIn("trabajador", contexto.exception.message_dict)

    def test_un_trabajador_inactivo_no_puede_presentar_solicitud(self):
        inactivo = User.objects.create_user(
            username="inactivo",
            email="inactivo@example.com",
            password="ClaveSegura-2026",
            role=User.Role.PHARMACY_WORKER,
            is_active=False,
        )

        with self.assertRaises(ValidationError) as contexto:
            self.crear_solicitud(trabajador=inactivo)

        self.assertIn("trabajador", contexto.exception.message_dict)

    def test_un_trabajador_sin_asignacion_no_puede_presentar_solicitud(self):
        sin_asignacion = User.objects.create_user(
            username="sin-asignacion",
            email="sin-asignacion@example.com",
            password="ClaveSegura-2026",
            role=User.Role.PHARMACY_WORKER,
        )

        with self.assertRaises(ValidationError) as contexto:
            self.crear_solicitud(trabajador=sin_asignacion)

        self.assertIn("farmacia", contexto.exception.message_dict)

    def test_un_trabajador_no_puede_solicitar_para_otra_farmacia(self):
        with self.assertRaises(ValidationError) as contexto:
            self.crear_solicitud(farmacia=self.otra_farmacia)

        self.assertIn("farmacia", contexto.exception.message_dict)

    def test_un_trabajador_con_asignacion_cerrada_no_puede_solicitar(self):
        self.asignacion.cerrar(date(2025, 2, 28))

        with self.assertRaises(ValidationError) as contexto:
            self.crear_solicitud()

        self.assertIn("farmacia", contexto.exception.message_dict)

    def test_los_datos_obligatorios_no_pueden_quedar_vacios(self):
        for campo in (
            "nombre",
            "principio_activo",
            "concentracion",
            "presentacion",
        ):
            with self.subTest(campo=campo):
                with self.assertRaises(ValidationError) as contexto:
                    self.crear_solicitud(**{campo: "   "})

                self.assertIn(campo, contexto.exception.message_dict)


class RevisionSolicitudesTests(BaseMedicamentosTests):
    """Aprobación, rechazo, historial y atomicidad."""

    def test_el_administrador_aprueba_y_crea_el_medicamento(self):
        solicitud = self.crear_solicitud()

        medicamento = solicitud.aprobar(self.admin, "Aprobada por el comité.")

        self.assertEqual(
            solicitud.estado, SolicitudMedicamento.Estado.APROBADA
        )
        self.assertFalse(solicitud.pendiente)
        self.assertEqual(solicitud.medicamento, medicamento)
        self.assertEqual(solicitud.revisado_por, self.admin)
        self.assertIsNotNone(solicitud.fecha_revision)
        self.assertEqual(solicitud.observacion_revision, "Aprobada por el comité.")
        self.assertEqual(medicamento.nombre, solicitud.nombre)
        self.assertEqual(
            medicamento.principio_activo, solicitud.principio_activo
        )
        self.assertEqual(medicamento.concentracion, solicitud.concentracion)
        self.assertEqual(medicamento.presentacion, solicitud.presentacion)
        self.assertTrue(medicamento.activo)
        self.assertEqual(
            medicamento.solicitudes_origen.get(), solicitud
        )
        self.assertEqual(Medicamento.objects.count(), 1)

    def test_una_solicitud_aprobada_no_puede_aprobarse_de_nuevo(self):
        solicitud = self.crear_solicitud()
        solicitud.aprobar(self.admin)

        with self.assertRaises(ValidationError):
            solicitud.aprobar(self.admin)

        self.assertEqual(Medicamento.objects.count(), 1)

    def test_una_solicitud_aprobada_no_puede_rechazarse(self):
        solicitud = self.crear_solicitud()
        solicitud.aprobar(self.admin)

        with self.assertRaises(ValidationError):
            solicitud.rechazar(self.admin, "Cambio de criterio.")

        self.assertEqual(
            solicitud.estado, SolicitudMedicamento.Estado.APROBADA
        )

    def test_el_administrador_rechaza_y_conserva_el_motivo(self):
        solicitud = self.crear_solicitud()

        solicitud.rechazar(self.admin, "No hay existencia en el país.")

        self.assertEqual(
            solicitud.estado, SolicitudMedicamento.Estado.RECHAZADA
        )
        self.assertEqual(
            solicitud.observacion_revision, "No hay existencia en el país."
        )
        self.assertEqual(solicitud.revisado_por, self.admin)
        self.assertIsNotNone(solicitud.fecha_revision)
        self.assertIsNone(solicitud.medicamento)
        self.assertEqual(Medicamento.objects.count(), 0)
        self.assertTrue(
            SolicitudMedicamento.objects.filter(pk=solicitud.pk).exists()
        )

    def test_rechazar_sin_motivo_no_es_valido(self):
        solicitud = self.crear_solicitud()

        with self.assertRaises(ValidationError) as contexto:
            solicitud.rechazar(self.admin, "   ")

        self.assertIn(
            "observacion_revision", contexto.exception.message_dict
        )
        self.assertTrue(
            SolicitudMedicamento.objects.filter(
                pk=solicitud.pk,
                estado=SolicitudMedicamento.Estado.PENDIENTE,
            ).exists()
        )

    def test_una_solicitud_rechazada_no_puede_aprobarse(self):
        solicitud = self.crear_solicitud()
        solicitud.rechazar(self.admin, "Duplicado.")

        with self.assertRaises(ValidationError):
            solicitud.aprobar(self.admin)

        self.assertEqual(Medicamento.objects.count(), 0)

    def test_un_trabajador_no_puede_aprobar(self):
        solicitud = self.crear_solicitud()

        with self.assertRaises(ValidationError):
            solicitud.aprobar(self.trabajador)

        solicitud.refresh_from_db()
        self.assertTrue(solicitud.pendiente)

    def test_un_ciudadano_no_puede_aprobar(self):
        solicitud = self.crear_solicitud()

        with self.assertRaises(ValidationError):
            solicitud.aprobar(self.ciudadano)

        solicitud.refresh_from_db()
        self.assertTrue(solicitud.pendiente)

    def test_un_trabajador_no_puede_rechazar(self):
        solicitud = self.crear_solicitud()

        with self.assertRaises(ValidationError):
            solicitud.rechazar(self.trabajador, "No procede.")

        solicitud.refresh_from_db()
        self.assertTrue(solicitud.pendiente)

    def test_un_administrador_inactivo_no_puede_aprobar(self):
        administrador = User.objects.create_user(
            username="admin-inactivo",
            email="admin-inactivo@example.com",
            password="ClaveSegura-2026",
            role=User.Role.ADMIN,
            is_active=False,
        )
        solicitud = self.crear_solicitud()

        with self.assertRaises(ValidationError):
            solicitud.aprobar(administrador)

        solicitud.refresh_from_db()
        self.assertTrue(solicitud.pendiente)

    def test_una_solicitud_revisada_no_admite_cambios_ordinarios(self):
        solicitud = self.crear_solicitud()
        solicitud.aprobar(self.admin)

        solicitud.nombre = "Otro nombre"

        with self.assertRaises(ValidationError) as contexto:
            solicitud.save()

        self.assertIn("nombre", contexto.exception.message_dict)
        self.assertEqual(
            SolicitudMedicamento.objects.get(pk=solicitud.pk).nombre,
            "Ibuprofeno",
        )

    def test_una_solicitud_aprobada_no_se_elimina(self):
        solicitud = self.crear_solicitud()
        solicitud.aprobar(self.admin)

        with self.assertRaises(ProtectedError):
            solicitud.delete()

        with self.assertRaises(ProtectedError):
            SolicitudMedicamento.objects.filter(pk=solicitud.pk).delete()

        self.assertTrue(
            SolicitudMedicamento.objects.filter(pk=solicitud.pk).exists()
        )

    def test_una_solicitud_rechazada_no_se_elimina(self):
        solicitud = self.crear_solicitud()
        solicitud.rechazar(self.admin, "No procede.")

        with self.assertRaises(ProtectedError):
            solicitud.delete()

        self.assertTrue(
            SolicitudMedicamento.objects.filter(pk=solicitud.pk).exists()
        )

    def test_una_solicitud_pendiente_puede_eliminarse(self):
        solicitud = self.crear_solicitud()

        solicitud.delete()

        self.assertFalse(
            SolicitudMedicamento.objects.filter(pk=solicitud.pk).exists()
        )

    def test_la_aprobacion_es_atomica_si_falla_la_creacion(self):
        solicitud = self.crear_solicitud()

        with mock.patch(
            "apps.medicines.models.Medicamento.objects.create",
            side_effect=RuntimeError("fallo simulado"),
        ):
            with self.assertRaises(RuntimeError):
                solicitud.aprobar(self.admin)

        solicitud.refresh_from_db()
        self.assertTrue(solicitud.pendiente)
        self.assertIsNone(solicitud.medicamento)
        self.assertIsNone(solicitud.revisado_por)
        self.assertEqual(Medicamento.objects.count(), 0)

    def test_la_aprobacion_falla_si_el_medicamento_ya_existe(self):
        self.crear_medicamento(
            nombre="Ibuprofeno",
            principio_activo="Ibuprofeno",
            concentracion="400 mg",
            presentacion="tabletas",
        )
        solicitud = self.crear_solicitud()

        with self.assertRaises(ValidationError):
            solicitud.aprobar(self.admin)

        solicitud.refresh_from_db()
        self.assertTrue(solicitud.pendiente)
        self.assertIsNone(solicitud.medicamento)
        self.assertEqual(Medicamento.objects.count(), 1)

    def test_el_medicamento_creado_no_puede_eliminarse_si_tiene_solicitud(self):
        solicitud = self.crear_solicitud()
        medicamento = solicitud.aprobar(self.admin)

        with self.assertRaises(ProtectedError):
            medicamento.delete()

        self.assertTrue(Medicamento.objects.filter(pk=medicamento.pk).exists())

    def test_la_farmacia_con_solicitudes_no_se_elimina(self):
        self.crear_solicitud()

        with self.assertRaises(ProtectedError):
            self.farmacia.delete()

    def test_el_trabajador_con_solicitudes_no_se_elimina(self):
        self.crear_solicitud()

        with self.assertRaises(ProtectedError):
            self.trabajador.delete()


class PermisosBaseDeDatosTests(BaseMedicamentosTests):
    """Comprueba los permisos reales del administrador, trabajador y ciudadano."""

    def test_el_administrador_gestiona_el_catalogo_y_las_solicitudes(self):
        self.assertTrue(self.admin.has_module_perms("medicines"))
        for permiso in (
            "medicines.add_medicamento",
            "medicines.change_medicamento",
            "medicines.delete_medicamento",
            "medicines.add_solicitudmedicamento",
            "medicines.change_solicitudmedicamento",
            "medicines.delete_solicitudmedicamento",
        ):
            with self.subTest(permiso=permiso):
                self.assertTrue(self.admin.has_perm(permiso))

    def test_el_trabajador_no_gestiona_el_catalogo(self):
        self.assertFalse(self.trabajador.has_module_perms("medicines"))
        for permiso in (
            "medicines.add_medicamento",
            "medicines.change_medicamento",
            "medicines.delete_medicamento",
            "medicines.change_solicitudmedicamento",
        ):
            with self.subTest(permiso=permiso):
                self.assertFalse(self.trabajador.has_perm(permiso))

    def test_el_ciudadano_no_gestiona_el_catalogo(self):
        self.assertFalse(self.ciudadano.has_module_perms("medicines"))
        for permiso in (
            "medicines.add_medicamento",
            "medicines.change_medicamento",
            "medicines.delete_medicamento",
            "medicines.change_solicitudmedicamento",
        ):
            with self.subTest(permiso=permiso):
                self.assertFalse(self.ciudadano.has_perm(permiso))

    def test_el_trabajador_no_accede_al_panel(self):
        self.assertFalse(self.trabajador.has_admin_access)
        self.assertFalse(self.trabajador.is_staff)

    def test_el_ciudadano_no_accede_al_panel(self):
        self.assertFalse(self.ciudadano.has_admin_access)
        self.assertFalse(self.ciudadano.is_staff)

    def test_el_administrador_no_es_superusuario(self):
        self.assertTrue(self.admin.has_admin_access)
        self.assertFalse(self.admin.is_superuser)
