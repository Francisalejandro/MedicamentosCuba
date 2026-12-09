"""Pruebas del modelo ampliado de medicamentos (Subfase 12C-E)."""

import importlib

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import migrations, models
from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.inventory.models import Inventario, MovimientoInventario
from apps.inventory.services import registrar_inventario
from apps.medicines.models import (
    FuenteCatalogo,
    Medicamento,
    MedicamentoPrincipio,
    PrincipioActivo,
    RegistroProcedenciaMedicamento,
)
from apps.medicines.normalizacion import normalizar_nombre
from apps.medicines.services import crear_medicamento, actualizar_medicamento
from apps.audit.models import RegistroAuditoria
from apps.pharmacies.models import AsignacionFarmacia, Farmacia, Municipio, Provincia

PASSWORD = "Clave-Modelo-2026!"


class NormalizacionMedicamentoTests(TestCase):
    """Clave de búsqueda sin acentos, con ñ conservada."""

    def test_normaliza_tildes_y_conserva_ene(self):
        self.assertEqual(normalizar_nombre("  ÁCIDO   Acetilsalicílico "), "acido acetilsalicilico")
        self.assertEqual(normalizar_nombre("Cañada"), "cañada")

    def test_nombre_normalizado_no_es_unico(self):
        primera = Medicamento.objects.create(
            nombre="Amoxicilina", principio_activo="Amoxicilina",
            concentracion="250 mg", presentacion="cápsulas",
        )
        segunda = Medicamento.objects.create(
            nombre="Amoxicilina", principio_activo="Amoxicilina",
            concentracion="500 mg", presentacion="cápsulas",
        )
        self.assertEqual(primera.nombre_normalizado, segunda.nombre_normalizado)
        self.assertEqual(Medicamento.objects.count(), 2)


class ModeloAmpliadoTests(TestCase):
    """CUP, campos opcionales y relaciones estructuradas."""

    def crear_medicamento(self, **extra):
        datos = {
            "nombre": "Acetazolamida",
            "principio_activo": "Acetazolamida",
            "concentracion": "250 mg",
            "presentacion": "tabletas",
        }
        datos.update(extra)
        return Medicamento.objects.create(**datos)

    def test_cup_unico_cuando_no_es_nulo(self):
        self.crear_medicamento(codigo_cup="33891885350000")
        with self.assertRaises(ValidationError):
            self.crear_medicamento(codigo_cup="33891885350000")

    def test_cup_nulo_permitido_varias_veces(self):
        self.crear_medicamento(nombre="Acetazolamida", concentracion="250 mg")
        self.crear_medicamento(nombre="Acetazolamida", concentracion="500 mg")
        self.assertEqual(Medicamento.objects.filter(codigo_cup__isnull=True).count(), 2)

    def test_cup_mal_formado_rechazado(self):
        with self.assertRaises(ValidationError):
            self.crear_medicamento(codigo_cup="123")

    def test_campos_farmaceuticos_opcionales(self):
        medicamento = self.crear_medicamento(
            forma_farmaceutica="Tabletas",
            presentacion_comercial="Estuche",
            contenido_envase="20 tabletas",
        )
        self.assertEqual(medicamento.forma_farmaceutica, "Tabletas")
        self.assertEqual(medicamento.presentacion_comercial, "Estuche")
        self.assertEqual(medicamento.contenido_envase, "20 tabletas")
        otro = self.crear_medicamento(nombre="Otro")
        self.assertIsNone(otro.forma_farmaceutica)

    def test_varios_principios_con_orden_y_concentracion(self):
        amoxicilina = PrincipioActivo.objects.create(nombre="Amoxicilina")
        sulbactam = PrincipioActivo.objects.create(nombre="Sulbactam")
        medicamento = self.crear_medicamento(
            nombre="Amoxicilina + Sulbactam",
            principio_activo="Amoxicilina + Sulbactam",
            concentracion="500 mg + 250 mg",
        )
        MedicamentoPrincipio.objects.create(
            medicamento=medicamento,
            principio_activo=amoxicilina,
            orden=1,
            concentracion_componente="500 mg",
        )
        MedicamentoPrincipio.objects.create(
            medicamento=medicamento,
            principio_activo=sulbactam,
            orden=2,
            concentracion_componente="250 mg",
        )
        detalle = list(medicamento.principios_detalle.all())
        self.assertEqual([d.orden for d in detalle], [1, 2])
        self.assertEqual([d.concentracion_componente for d in detalle], ["500 mg", "250 mg"])
        self.assertEqual(
            list(medicamento.principios_activos.values_list("nombre", flat=True)),
            ["Amoxicilina", "Sulbactam"],
        )

    def test_orden_y_concentracion_componente_opcionales(self):
        principio = PrincipioActivo.objects.create(nombre="Paracetamol")
        medicamento = self.crear_medicamento()
        relacion = MedicamentoPrincipio.objects.create(
            medicamento=medicamento, principio_activo=principio
        )
        self.assertIsNone(relacion.orden)
        self.assertIsNone(relacion.concentracion_componente)


class ProcedenciaTests(TestCase):
    """Fuentes, verificación por edición y semántica de estado."""

    def setUp(self):
        self.medicamento = Medicamento.objects.create(
            nombre="Acetazolamida",
            principio_activo="Acetazolamida",
            concentracion="250 mg",
            presentacion="tabletas",
            codigo_cup="33891885350000",
        )
        self.fuente_2025 = FuenteCatalogo.objects.create(
            institucion="Ministerio de Salud Pública de Cuba (MINSAP)",
            nombre_documento="Cuadro Básico de Medicamentos 2025",
            anio=2025,
            url="https://www.who.int/",
            sha256="a" * 64,
        )
        self.fuente_2018 = FuenteCatalogo.objects.create(
            institucion="CECMED/MINSAP",
            nombre_documento="Cuadro Básico de Medicamentos 2018",
            anio=2018,
        )

    def test_registros_por_edicion(self):
        actual = RegistroProcedenciaMedicamento.objects.create(
            medicamento=self.medicamento,
            fuente=self.fuente_2025,
            codigo_cup_fuente="33891885350000",
            descripcion_original="ACETAZOLAMIDA 250 MG EST X 20 TABLETAS",
            pagina_fuente=8,
            estado_verificacion=RegistroProcedenciaMedicamento.Estado.VERIFICADO,
            metodo_verificacion=RegistroProcedenciaMedicamento.Metodo.REVISION_VISUAL,
            es_edicion_actual=True,
        )
        historico = RegistroProcedenciaMedicamento.objects.create(
            medicamento=self.medicamento,
            fuente=self.fuente_2018,
            estado_verificacion=RegistroProcedenciaMedicamento.Estado.PENDIENTE,
            metodo_verificacion=RegistroProcedenciaMedicamento.Metodo.CONTRASTE_DOCUMENTAL,
        )
        self.assertEqual(self.medicamento.procedencias.count(), 2)
        self.assertTrue(actual.es_edicion_actual)
        self.assertFalse(historico.es_edicion_actual)
        self.assertEqual(actual.estado_verificacion, "verificado")

    def test_estado_y_metodo_choices(self):
        registro = RegistroProcedenciaMedicamento.objects.create(
            medicamento=self.medicamento,
            fuente=self.fuente_2025,
            estado_verificacion="rechazado",
            metodo_verificacion="extraccion_textual",
        )
        self.assertEqual(registro.estado_verificacion, "rechazado")
        self.assertEqual(registro.metodo_verificacion, "extraccion_textual")


class ServiciosYAdministracionTests(TestCase):
    """Permisos, auditoría y administración con campos nuevos."""

    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_superuser(
            "admin_modelo", "admin_modelo@example.com", PASSWORD
        )
        cls.ciudadano = User.objects.create_user(
            "ciudadano_modelo", "ciudadano_modelo@example.com", PASSWORD,
            role=User.Role.CITIZEN,
        )

    def test_servicio_crea_con_campos_nuevos_y_audita(self):
        medicamento = crear_medicamento(
            nombre="Acetazolamida",
            principio_activo="Acetazolamida",
            concentracion="250 mg",
            presentacion="tabletas",
            codigo_cup="33891885350000",
            forma_farmaceutica="Tabletas",
            presentacion_comercial="Estuche",
            contenido_envase="20 tabletas",
            ejecutor=self.admin,
        )
        self.assertEqual(medicamento.codigo_cup, "33891885350000")
        self.assertEqual(medicamento.forma_farmaceutica, "Tabletas")
        self.assertTrue(
            RegistroAuditoria.objects.filter(
                operacion=RegistroAuditoria.Operacion.CREAR_MEDICAMENTO,
                objeto_id=medicamento.pk,
            ).exists()
        )

    def test_servicio_actualiza_campos_nuevos(self):
        medicamento = crear_medicamento(
            nombre="Acetazolamida",
            principio_activo="Acetazolamida",
            concentracion="250 mg",
            presentacion="tabletas",
            ejecutor=self.admin,
        )
        actualizado = actualizar_medicamento(
            medicamento,
            datos={"forma_farmaceutica": "Tabletas", "contenido_envase": "20 tabletas"},
            ejecutor=self.admin,
        )
        self.assertEqual(actualizado.forma_farmaceutica, "Tabletas")
        self.assertEqual(actualizado.contenido_envase, "20 tabletas")

    def test_servicio_rechaza_no_administrador(self):
        with self.assertRaises(Exception):
            crear_medicamento(
                nombre="X", concentracion="1 mg", presentacion="tabletas",
                ejecutor=self.ciudadano,
            )

    def test_admin_expone_modelos_nuevos(self):
        self.client.force_login(self.admin)
        for nombre in ("medicamento", "fuentecatalogo", "registroprocedenciamedicamento"):
            respuesta = self.client.get(
                reverse(f"admin:medicines_{nombre}_changelist")
            )
            self.assertEqual(respuesta.status_code, 200)


class InventarioCompatibilityTests(TestCase):
    """El inventario sigue apuntando al medicamento concreto."""

    def setUp(self):
        self.admin = User.objects.create_superuser(
            "admin_inv", "admin_inv@example.com", PASSWORD
        )
        self.trabajador = User.objects.create_user(
            "trab_inv", "trab_inv@example.com", PASSWORD,
            role=User.Role.PHARMACY_WORKER,
        )
        provincia = Provincia.objects.create(codigo="23", nombre="La Habana")
        municipio = Municipio.objects.create(
            codigo="2302", nombre="Plaza de la Revolución", provincia=provincia
        )
        self.farmacia = Farmacia.objects.create(
            codigo="F-12E-1", nombre="Farmacia 12E", municipio=municipio,
            direccion="Calle 1",
        )
        self.asignacion = AsignacionFarmacia.objects.create(
            trabajador=self.trabajador, farmacia=self.farmacia,
            fecha_inicio=timezone.localdate(),
        )
        self.medicamento = Medicamento.objects.create(
            nombre="Acetazolamida", principio_activo="Acetazolamida",
            concentracion="250 mg", presentacion="tabletas",
            codigo_cup="33891885350000", forma_farmaceutica="Tabletas",
        )

    def test_inventario_y_movimiento_funcionan(self):
        inventario = registrar_inventario(
            farmacia=self.farmacia,
            medicamento=self.medicamento,
            cantidad=10,
            trabajador=self.trabajador,
            asignacion=self.asignacion,
        )
        self.assertEqual(inventario.medicamento, self.medicamento)
        self.assertEqual(MovimientoInventario.objects.count(), 1)
        self.assertEqual(Inventario.objects.count(), 1)

    def test_unico_por_farmacia_y_medicamento(self):
        registrar_inventario(
            farmacia=self.farmacia, medicamento=self.medicamento, cantidad=1,
            trabajador=self.trabajador, asignacion=self.asignacion,
        )
        with self.assertRaises(ValidationError):
            Inventario.objects.create(
                farmacia=self.farmacia, medicamento=self.medicamento, cantidad=2
            )
