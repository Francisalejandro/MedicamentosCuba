"""Pruebas unitarias de los modelos de medicamentos, sin base de datos.

Las reglas que dependen de asignaciones, revisión y restricciones SQL se
comprueban en ``apps/medicines/integration_tests.py`` con
``config.settings_tests``.
"""

from unittest import mock

from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import ProtectedError
from django.test import SimpleTestCase

from apps.accounts.backends import PlatformAdminBackend
from apps.accounts.models import User
from apps.medicines.models import Medicamento, SolicitudMedicamento


class MedicamentoModeloTests(SimpleTestCase):
    """Estructura declarativa de Medicamento."""

    def test_campos_del_modelo(self):
        nombres = [campo.name for campo in Medicamento._meta.fields]

        self.assertEqual(
            nombres,
            [
                "id",
                "codigo_cup",
                "nombre",
                "nombre_normalizado",
                "principio_activo",
                "concentracion",
                "forma_farmaceutica",
                "presentacion_comercial",
                "contenido_envase",
                "presentacion",
                "descripcion",
                "activo",
                "fecha_registro",
            ],
        )

    def test_campos_obligatorios(self):
        for nombre in ("nombre", "principio_activo", "concentracion", "presentacion"):
            with self.subTest(campo=nombre):
                self.assertFalse(Medicamento._meta.get_field(nombre).blank)

    def test_descripcion_es_opcional(self):
        self.assertTrue(Medicamento._meta.get_field("descripcion").blank)

    def test_activo_es_verdadero_por_defecto(self):
        campo = Medicamento._meta.get_field("activo")

        self.assertTrue(campo.default)
        self.assertTrue(campo.db_index)

    def test_la_fecha_de_registro_es_automatica_y_no_editable(self):
        campo = Medicamento._meta.get_field("fecha_registro")

        self.assertFalse(campo.editable)
        self.assertTrue(callable(campo.default))

    def test_ordenamiento_por_nombre_concentracion_y_presentacion(self):
        self.assertEqual(
            Medicamento._meta.ordering,
            ("nombre", "concentracion", "presentacion"),
        )

    def test_restriccion_de_identidad_unica(self):
        restriccion = next(
            restriccion
            for restriccion in Medicamento._meta.constraints
            if isinstance(restriccion, models.UniqueConstraint)
        )

        self.assertEqual(restriccion.name, "medicamento_identidad_unica")
        self.assertEqual(
            restriccion.fields,
            ("nombre", "principio_activo", "concentracion", "presentacion"),
        )

    def test_representacion_textual(self):
        medicamento = Medicamento(
            nombre="Paracetamol",
            principio_activo="Paracetamol",
            concentracion="500 mg",
            presentacion="tabletas",
        )

        self.assertEqual(str(medicamento), "Paracetamol 500 mg (tabletas)")

    def test_pertenece_a_medicines(self):
        self.assertEqual(Medicamento._meta.app_label, "medicines")


class MedicamentoValidacionTests(SimpleTestCase):
    """Validaciones de Medicamento que no requieren base de datos."""

    def _medicamento(self, **extra):
        datos = {
            "nombre": "Paracetamol",
            "principio_activo": "Paracetamol",
            "concentracion": "500 mg",
            "presentacion": "tabletas",
        }
        datos.update(extra)
        return Medicamento(**datos)

    def _validar(self, medicamento):
        medicamento.full_clean(
            validate_unique=False,
            validate_constraints=False,
        )

    def test_un_medicamento_completo_es_valido(self):
        self._validar(self._medicamento(descripcion="Analgésico y antipirético."))

    def test_los_campos_obligatorios_no_pueden_quedar_vacios(self):
        for campo in ("nombre", "principio_activo", "concentracion", "presentacion"):
            with self.subTest(campo=campo):
                with self.assertRaises(ValidationError) as contexto:
                    self._validar(self._medicamento(**{campo: ""}))

                self.assertIn(campo, contexto.exception.message_dict)

    def test_los_campos_obligatorios_no_pueden_ser_solo_espacios(self):
        for campo in ("nombre", "principio_activo", "concentracion", "presentacion"):
            with self.subTest(campo=campo):
                with self.assertRaises(ValidationError) as contexto:
                    self._validar(self._medicamento(**{campo: "   "}))

                self.assertIn(campo, contexto.exception.message_dict)

    def test_normaliza_espacios(self):
        medicamento = self._medicamento(
            nombre="  Paracetamol  ",
            principio_activo="  Paracetamol  ",
            concentracion="  500   mg  ",
            presentacion="  tabletas  ",
            descripcion="  Analgésico.  ",
        )

        self._validar(medicamento)

        self.assertEqual(medicamento.nombre, "Paracetamol")
        self.assertEqual(medicamento.principio_activo, "Paracetamol")
        self.assertEqual(medicamento.concentracion, "500 mg")
        self.assertEqual(medicamento.presentacion, "tabletas")
        self.assertEqual(medicamento.descripcion, "Analgésico.")

    def test_save_valida_antes_de_guardar(self):
        medicamento = self._medicamento()

        with (
            mock.patch.object(medicamento, "full_clean") as validacion,
            mock.patch.object(models.Model, "save") as guardado,
        ):
            medicamento.save()

        validacion.assert_called_once_with()
        guardado.assert_called_once()


class SolicitudMedicamentoModeloTests(SimpleTestCase):
    """Estructura declarativa de SolicitudMedicamento."""

    def test_campos_del_modelo(self):
        nombres = [campo.name for campo in SolicitudMedicamento._meta.fields]

        self.assertEqual(
            nombres,
            [
                "id",
                "trabajador",
                "farmacia",
                "nombre",
                "principio_activo",
                "concentracion",
                "presentacion",
                "descripcion",
                "estado",
                "fecha_solicitud",
                "revisado_por",
                "fecha_revision",
                "observacion_revision",
                "medicamento",
            ],
        )

    def test_estados_disponibles(self):
        campo = SolicitudMedicamento._meta.get_field("estado")

        self.assertEqual(
            [valor for valor, _ in campo.choices],
            [
                SolicitudMedicamento.Estado.PENDIENTE,
                SolicitudMedicamento.Estado.APROBADA,
                SolicitudMedicamento.Estado.RECHAZADA,
            ],
        )
        self.assertEqual(
            campo.default, SolicitudMedicamento.Estado.PENDIENTE
        )

    def test_relaciones_protegidas(self):
        trabajador = SolicitudMedicamento._meta.get_field("trabajador")
        farmacia = SolicitudMedicamento._meta.get_field("farmacia")
        revisor = SolicitudMedicamento._meta.get_field("revisado_por")
        medicamento = SolicitudMedicamento._meta.get_field("medicamento")

        self.assertIs(trabajador.remote_field.on_delete, models.PROTECT)
        self.assertIs(farmacia.remote_field.on_delete, models.PROTECT)
        self.assertIs(revisor.remote_field.on_delete, models.PROTECT)
        self.assertIs(medicamento.remote_field.on_delete, models.PROTECT)

    def test_nombres_inversos(self):
        self.assertEqual(
            SolicitudMedicamento._meta.get_field(
                "trabajador"
            ).remote_field.related_name,
            "solicitudes_medicamento",
        )
        self.assertEqual(
            SolicitudMedicamento._meta.get_field(
                "farmacia"
            ).remote_field.related_name,
            "solicitudes_medicamento",
        )
        self.assertEqual(
            SolicitudMedicamento._meta.get_field(
                "revisado_por"
            ).remote_field.related_name,
            "solicitudes_medicamento_revisadas",
        )
        self.assertEqual(
            SolicitudMedicamento._meta.get_field(
                "medicamento"
            ).remote_field.related_name,
            "solicitudes_origen",
        )

    def test_revisado_por_y_medicamento_son_opcionales(self):
        for nombre in ("revisado_por", "medicamento", "fecha_revision"):
            with self.subTest(campo=nombre):
                campo = SolicitudMedicamento._meta.get_field(nombre)
                self.assertTrue(campo.null)
                self.assertTrue(campo.blank)

    def test_fecha_de_solicitud_es_automatica(self):
        campo = SolicitudMedicamento._meta.get_field("fecha_solicitud")

        self.assertFalse(campo.editable)
        self.assertTrue(callable(campo.default))

    def test_ordenamiento_de_la_mas_reciente_a_la_mas_antigua(self):
        self.assertEqual(
            SolicitudMedicamento._meta.ordering,
            ("-fecha_solicitud", "-pk"),
        )

    def test_representacion_textual(self):
        solicitud = SolicitudMedicamento(
            nombre="Paracetamol",
            concentracion="500 mg",
            presentacion="tabletas",
            estado=SolicitudMedicamento.Estado.PENDIENTE,
        )

        self.assertIn("Paracetamol 500 mg", str(solicitud))
        self.assertIn("Pendiente", str(solicitud))

    def test_una_solicitud_revisada_no_puede_eliminarse(self):
        solicitud = SolicitudMedicamento(
            pk=1,
            estado=SolicitudMedicamento.Estado.APROBADA,
        )

        with self.assertRaises(ProtectedError):
            solicitud.delete()


class PermisosDeMedicinasTests(SimpleTestCase):
    """Comprueba el backend de permisos sin consultar la base de datos."""

    def setUp(self):
        self.backend = PlatformAdminBackend()

    def _usuario(self, **extra):
        datos = {
            "username": "usuario",
            "email": "usuario@example.com",
            "is_active": True,
        }
        datos.update(extra)
        return User(**datos)

    def test_el_administrador_puede_gestionar_medicinas(self):
        administrador = self._usuario(
            role=User.Role.ADMIN,
            is_staff=True,
        )

        self.assertTrue(self.backend.has_module_perms(administrador, "medicines"))
        for permiso in (
            "medicines.add_medicamento",
            "medicines.change_medicamento",
            "medicines.delete_medicamento",
            "medicines.change_solicitudmedicamento",
        ):
            with self.subTest(permiso=permiso):
                self.assertTrue(self.backend.has_perm(administrador, permiso))

    def test_el_trabajador_no_puede_gestionar_medicinas(self):
        trabajador = self._usuario(role=User.Role.PHARMACY_WORKER)

        self.assertFalse(self.backend.has_module_perms(trabajador, "medicines"))
        self.assertFalse(
            self.backend.has_perm(trabajador, "medicines.add_medicamento")
        )
        self.assertFalse(
            self.backend.has_perm(trabajador, "medicines.change_medicamento")
        )

    def test_el_ciudadano_no_puede_gestionar_medicinas(self):
        ciudadano = self._usuario(role=User.Role.CITIZEN)

        self.assertFalse(self.backend.has_module_perms(ciudadano, "medicines"))
        self.assertFalse(
            self.backend.has_perm(ciudadano, "medicines.change_medicamento")
        )

    def test_un_administrador_inactivo_pierde_los_permisos(self):
        administrador = self._usuario(
            role=User.Role.ADMIN,
            is_staff=True,
            is_active=False,
        )

        self.assertFalse(self.backend.has_module_perms(administrador, "medicines"))
        self.assertFalse(
            self.backend.has_perm(administrador, "medicines.change_medicamento")
        )
