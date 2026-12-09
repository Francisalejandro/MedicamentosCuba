"""Verificación integral de la gestión administrativa de farmacias.

Cubre alta, edición, estado, asignaciones e integración con inventario usando
siempre servicios de dominio y la base aislada de ``config.settings_tests``.
"""

from datetime import timedelta
from io import StringIO

from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.audit.models import RegistroAuditoria
from apps.inventory.models import Inventario, MovimientoInventario
from apps.inventory.services import registrar_entrada, registrar_inventario
from apps.medicines.models import Medicamento
from apps.pharmacies.models import AsignacionFarmacia, Farmacia, Municipio, Provincia
from apps.pharmacies.services import (
    EstadoAsignacion,
    actualizar_farmacia,
    asignar_trabajador,
    cambiar_estado_farmacia,
    resolver_asignacion_vigente,
)

PASSWORD = "Clave-Integral-2026!"


class BaseGestionFarmaciaTests(TestCase):
    """Territorio real de prueba, usuarios y una farmacia inicial."""

    @classmethod
    def setUpTestData(cls):
        call_command(
            "cargar_catalogo_territorial",
            stdout=StringIO(),
            verbosity=0,
        )
        cls.admin = User.objects.create_superuser(
            "admin_integral", "admin_integral@example.com", PASSWORD
        )
        cls.trabajador = User.objects.create_user(
            "trabajador_integral",
            "trabajador_integral@example.com",
            PASSWORD,
            role=User.Role.PHARMACY_WORKER,
        )
        cls.otro_trabajador = User.objects.create_user(
            "otro_integral",
            "otro_integral@example.com",
            PASSWORD,
            role=User.Role.PHARMACY_WORKER,
        )
        cls.santiago = Provincia.objects.get(codigo="34")
        cls.matanzas = Provincia.objects.get(codigo="25")
        cls.municipio_santiago = Municipio.objects.get(codigo="3401")
        cls.municipio_matanzas = Municipio.objects.get(codigo="2501")
        cls.farmacia = Farmacia.objects.create(
            codigo="FAR-INT-001",
            nombre="Farmacia Integral",
            municipio=cls.municipio_santiago,
            direccion="Calle 1",
        )
        cls.medicamento = Medicamento.objects.create(
            nombre="Paracetamol Integral",
            principio_activo="Paracetamol",
            concentracion="500 mg",
            presentacion="tabletas",
        )

    def setUp(self):
        self.client = Client()

    def datos_farmacia(self, **cambios):
        datos = {
            "codigo": "FAR-INT-002",
            "nombre": "Farmacia Nueva Integral",
            "provincia": str(self.santiago.pk),
            "municipio": str(self.municipio_santiago.pk),
            "direccion": "Avenida 2",
            "punto_referencia": "",
            "latitud": "",
            "longitud": "",
            "telefono": "",
        }
        datos.update(cambios)
        return datos


class CreacionFarmaciaIntegralTests(BaseGestionFarmaciaTests):
    """Alta con validación territorial, campos obligatorios y unicidad."""

    def test_creacion_valida_almacena_y_audita(self):
        self.client.force_login(self.admin)

        respuesta = self.client.post(
            reverse("farmacia_create"), self.datos_farmacia()
        )
        farmacia = Farmacia.objects.get(codigo="FAR-INT-002")

        self.assertEqual(respuesta.status_code, 302)
        self.assertEqual(farmacia.municipio, self.municipio_santiago)
        self.assertEqual(farmacia.provincia, self.santiago)
        self.assertTrue(
            RegistroAuditoria.objects.filter(
                operacion=RegistroAuditoria.Operacion.CREAR_FARMACIA,
                objeto_id=farmacia.pk,
            ).exists()
        )

    def test_campos_obligatorios_rechazados(self):
        self.client.force_login(self.admin)

        respuesta = self.client.post(
            reverse("farmacia_create"),
            self.datos_farmacia(direccion="", nombre=""),
        )

        self.assertEqual(respuesta.status_code, 200)
        errores = respuesta.context["form"].errors
        self.assertIn("direccion", errores)
        self.assertIn("nombre", errores)
        self.assertFalse(Farmacia.objects.filter(codigo="FAR-INT-002").exists())

    def test_codigo_duplicado_rechazado(self):
        self.client.force_login(self.admin)

        respuesta = self.client.post(
            reverse("farmacia_create"),
            self.datos_farmacia(codigo="FAR-INT-001"),
        )

        self.assertEqual(respuesta.status_code, 200)
        self.assertIn("codigo", respuesta.context["form"].errors)
        self.assertEqual(Farmacia.objects.count(), 1)

    def test_municipio_ajeno_a_la_provincia_rechazado(self):
        self.client.force_login(self.admin)

        respuesta = self.client.post(
            reverse("farmacia_create"),
            self.datos_farmacia(municipio=str(self.municipio_matanzas.pk)),
        )

        self.assertEqual(respuesta.status_code, 200)
        self.assertIn("municipio", respuesta.context["form"].errors)
        self.assertFalse(Farmacia.objects.filter(codigo="FAR-INT-002").exists())


class EdicionFarmaciaIntegralTests(BaseGestionFarmaciaTests):
    """Edición de datos, traslado territorial y protección de códigos."""

    def test_edicion_guarda_nombre_direccion_y_municipio(self):
        self.client.force_login(self.admin)

        respuesta = self.client.post(
            reverse("farmacia_update", args=[self.farmacia.pk]),
            self.datos_farmacia(
                codigo="FAR-INT-001",
                nombre="Farmacia Renombrada",
                direccion="Calle Nueva",
                provincia=str(self.matanzas.pk),
                municipio=str(self.municipio_matanzas.pk),
            ),
        )
        self.farmacia.refresh_from_db()

        self.assertEqual(respuesta.status_code, 302)
        self.assertEqual(self.farmacia.nombre, "Farmacia Renombrada")
        self.assertEqual(self.farmacia.direccion, "Calle Nueva")
        self.assertEqual(self.farmacia.municipio, self.municipio_matanzas)
        self.assertEqual(self.farmacia.provincia, self.matanzas)
        self.assertTrue(
            RegistroAuditoria.objects.filter(
                operacion=RegistroAuditoria.Operacion.MODIFICAR_FARMACIA,
                objeto_id=self.farmacia.pk,
            ).exists()
        )

    def test_edicion_con_campos_obligatorios_vacios_no_modifica(self):
        self.client.force_login(self.admin)

        respuesta = self.client.post(
            reverse("farmacia_update", args=[self.farmacia.pk]),
            self.datos_farmacia(
                codigo="FAR-INT-001", nombre="", direccion=""
            ),
        )
        self.farmacia.refresh_from_db()

        self.assertEqual(respuesta.status_code, 200)
        self.assertIn("nombre", respuesta.context["form"].errors)
        self.assertEqual(self.farmacia.nombre, "Farmacia Integral")
        self.assertEqual(self.farmacia.direccion, "Calle 1")

    def test_no_se_cambia_el_codigo_de_un_municipio_con_farmacias(self):
        from apps.pharmacies.services import actualizar_municipio

        with self.assertRaises(ValidationError) as contexto:
            actualizar_municipio(
                self.municipio_santiago,
                codigo="3499",
                nombre="Contramaestre",
                provincia=self.santiago,
                ejecutor=self.admin,
            )

        self.assertIn("codigo", contexto.exception.message_dict)
        self.municipio_santiago.refresh_from_db()
        self.assertEqual(self.municipio_santiago.codigo, "3401")


class EstadoFarmaciaIntegralTests(BaseGestionFarmaciaTests):
    """Transiciones de estado centralizadas y auditadas."""

    def test_suspension_y_reactivacion_por_el_servicio(self):
        suspendida = cambiar_estado_farmacia(
            self.farmacia, activa=False, ejecutor=self.admin
        )
        self.assertEqual(suspendida.estado, Farmacia.Estado.SUSPENDIDA)

        activa = cambiar_estado_farmacia(
            self.farmacia, activa=True, ejecutor=self.admin
        )
        self.assertEqual(activa.estado, Farmacia.Estado.ACTIVA)
        self.assertEqual(
            RegistroAuditoria.objects.filter(
                operacion=RegistroAuditoria.Operacion.CAMBIAR_ESTADO_FARMACIA,
                objeto_id=self.farmacia.pk,
            ).count(),
            2,
        )

    def test_un_cambio_repetido_no_genera_auditoria(self):
        with self.assertRaises(ValidationError):
            cambiar_estado_farmacia(
                self.farmacia, activa=True, ejecutor=self.admin
            )

        self.assertEqual(
            RegistroAuditoria.objects.filter(
                operacion=RegistroAuditoria.Operacion.CAMBIAR_ESTADO_FARMACIA
            ).count(),
            0,
        )

    def test_el_formulario_y_el_servicio_ordinario_no_cambian_el_estado(self):
        from apps.pharmacies.forms import FarmaciaForm

        self.assertNotIn("estado", FarmaciaForm().fields)
        with self.assertRaises(ValidationError) as contexto:
            actualizar_farmacia(
                self.farmacia,
                datos={"estado": Farmacia.Estado.SUSPENDIDA},
                ejecutor=self.admin,
            )

        self.assertIn("estado", contexto.exception.message_dict)
        self.farmacia.refresh_from_db()
        self.assertEqual(self.farmacia.estado, Farmacia.Estado.ACTIVA)


class AsignacionesIntegradasTests(BaseGestionFarmaciaTests):
    """Asignaciones vigentes, futuras, cerradas e inconsistentes."""

    def asignar(self, trabajador=None, inicio=None):
        return asignar_trabajador(
            trabajador or self.trabajador,
            self.farmacia,
            ejecutor=self.admin,
            fecha_inicio=inicio or timezone.localdate(),
        )

    def test_asignacion_vigente_y_auditoria(self):
        asignacion = self.asignar()

        self.assertTrue(
            resolver_asignacion_vigente(self.trabajador).vigente
        )
        self.assertTrue(
            RegistroAuditoria.objects.filter(
                operacion=RegistroAuditoria.Operacion.ASIGNAR_TRABAJADOR,
                objeto_id=asignacion.pk,
            ).exists()
        )

    def test_asignacion_futura_y_cerrada_no_son_operativas(self):
        futura = self.asignar(inicio=timezone.localdate() + timedelta(days=5))
        resultado = resolver_asignacion_vigente(self.trabajador)
        self.assertEqual(resultado.estado, EstadoAsignacion.FUTURA)

        futura.fecha_inicio = timezone.localdate()
        futura.save()
        futura.cerrar(timezone.localdate())
        self.assertEqual(
            resolver_asignacion_vigente(self.trabajador).estado,
            EstadoAsignacion.CERRADA,
        )

    def test_no_se_asigna_a_una_farmacia_suspendida(self):
        cambiar_estado_farmacia(
            self.farmacia, activa=False, ejecutor=self.admin
        )

        with self.assertRaises(ValidationError) as contexto:
            self.asignar()

        self.assertIn("farmacia", contexto.exception.message_dict)
        self.assertEqual(
            AsignacionFarmacia.objects.filter(farmacia=self.farmacia).count(), 0
        )

    def test_no_se_transfiere_a_una_farmacia_suspendida_con_instancia_obsoleta(self):
        from apps.pharmacies.services import transferir_trabajador

        destino = Farmacia.objects.create(
            codigo="FAR-INT-DEST",
            nombre="Farmacia Destino",
            municipio=self.municipio_matanzas,
            direccion="Calle 3",
        )
        self.asignar(trabajador=self.otro_trabajador)
        cambiar_estado_farmacia(
            destino, activa=False, ejecutor=self.admin
        )

        with self.assertRaises(ValidationError) as contexto:
            transferir_trabajador(
                self.otro_trabajador, destino, ejecutor=self.admin
            )

        self.assertIn("farmacia", contexto.exception.message_dict)
        self.assertFalse(
            AsignacionFarmacia.objects.filter(farmacia=destino).exists()
        )

    def test_no_se_permiten_dos_asignaciones_activas(self):
        self.asignar()

        with self.assertRaises(ValidationError):
            self.asignar()

        self.assertEqual(
            AsignacionFarmacia.objects.filter(
                trabajador=self.trabajador, fecha_fin__isnull=True
            ).count(),
            1,
        )

    def test_la_suspension_conserva_la_asignacion_y_el_historial(self):
        asignacion = self.asignar(
            inicio=timezone.localdate() - timedelta(days=2)
        )
        asignacion.cerrar(timezone.localdate() - timedelta(days=1))
        vigente = self.asignar()

        cambiar_estado_farmacia(
            self.farmacia, activa=False, ejecutor=self.admin
        )

        vigente.refresh_from_db()
        asignacion.refresh_from_db()
        self.assertTrue(vigente.activa)
        self.assertFalse(asignacion.activa)
        self.assertEqual(
            resolver_asignacion_vigente(self.trabajador).estado,
            EstadoAsignacion.FARMACIA_SUSPENDIDA,
        )


class InventarioYEstadoTests(BaseGestionFarmaciaTests):
    """Integración real entre estado de farmacia, asignación e inventario."""

    def setUp(self):
        super().setUp()
        self.asignacion = asignar_trabajador(
            self.trabajador,
            self.farmacia,
            ejecutor=self.admin,
            fecha_inicio=timezone.localdate(),
        )
        self.inventario = registrar_inventario(
            farmacia=self.farmacia,
            medicamento=self.medicamento,
            cantidad=10,
            trabajador=self.trabajador,
            asignacion=self.asignacion,
        )

    def test_asignacion_vigente_permite_operaciones_autorizadas(self):
        movimiento = registrar_entrada(
            self.inventario, 2, self.trabajador, self.asignacion
        )

        self.inventario.refresh_from_db()
        self.assertEqual(self.inventario.cantidad, 12)
        self.assertEqual(movimiento.cantidad_nueva, 12)

        self.client.force_login(self.trabajador)
        self.assertEqual(
            self.client.get(reverse("inventario_list")).status_code, 200
        )

    def test_suspension_bloquea_y_conserva_inventario_y_movimientos(self):
        cantidad_antes = self.inventario.cantidad
        movimientos_antes = MovimientoInventario.objects.count()
        inventarios_antes = Inventario.objects.count()

        cambiar_estado_farmacia(
            self.farmacia, activa=False, ejecutor=self.admin
        )

        with self.assertRaises(ValidationError) as contexto:
            registrar_entrada(
                self.inventario, 1, self.trabajador, self.asignacion
            )
        self.assertIn("inventario", contexto.exception.message_dict)

        self.client.force_login(self.trabajador)
        self.assertEqual(
            self.client.get(reverse("inventario_list")).status_code, 403
        )

        self.inventario.refresh_from_db()
        self.assertEqual(self.inventario.cantidad, cantidad_antes)
        self.assertEqual(Inventario.objects.count(), inventarios_antes)
        self.assertEqual(MovimientoInventario.objects.count(), movimientos_antes)
        self.asignacion.refresh_from_db()
        self.assertTrue(self.asignacion.activa)

    def test_reactivacion_recupera_las_operaciones_con_la_asignacion_vigente(self):
        cambiar_estado_farmacia(
            self.farmacia, activa=False, ejecutor=self.admin
        )
        cambiar_estado_farmacia(
            self.farmacia, activa=True, ejecutor=self.admin
        )

        self.assertTrue(
            resolver_asignacion_vigente(self.trabajador).vigente
        )
        movimiento = registrar_entrada(
            self.inventario, 3, self.trabajador, self.asignacion
        )
        self.inventario.refresh_from_db()
        self.assertEqual(self.inventario.cantidad, 13)
        self.assertEqual(movimiento.cantidad_nueva, 13)

        self.client.force_login(self.trabajador)
        self.assertEqual(
            self.client.get(reverse("inventario_list")).status_code, 200
        )
