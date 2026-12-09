"""Pruebas de idempotencia y protección contra inserciones masivas.

Se ejecutan con ``config.settings_tests`` (SQLite en memoria). Las pruebas de
concurrencia real con PostgreSQL se documentan en el informe de la Subfase 6.
"""

from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db.models import ProtectedError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.audit.models import RegistroAuditoria
from apps.medicines.models import Medicamento
from apps.pharmacies.models import (
    AsignacionFarmacia,
    Farmacia,
    Municipio,
    Provincia,
)

from .models import (
    Inventario,
    MovimientoInventario,
    OperacionInventario,
)
from .services import (
    corregir_existencias,
    generar_clave_idempotencia,
    registrar_entrada,
    registrar_inventario,
    registrar_salida,
)

PASSWORD = "Clave-Fuerte-2026!"


class BaseIdempotenciaTests(TestCase):
    """Contexto mínimo de farmacia, trabajador y medicamento."""

    def setUp(self):
        provincia = Provincia.objects.create(
            codigo="23", nombre="La Habana"
        )
        municipio = Municipio.objects.create(
            codigo="2302", nombre="Plaza", provincia=provincia
        )
        self.farmacia = Farmacia.objects.create(
            codigo="F-001",
            nombre="Farmacia Central",
            municipio=municipio,
            direccion="Calle 1",
            estado=Farmacia.Estado.ACTIVA,
        )
        self.trabajador = self._crear_usuario("trabajador")
        self.otro_trabajador = self._crear_usuario("otro-trabajador")
        self.asignacion = self._asignar(self.trabajador)
        self.asignacion_otra = self._asignar(self.otro_trabajador)
        self.medicamento = Medicamento.objects.create(
            nombre="Paracetamol",
            principio_activo="Paracetamol",
            concentracion="500 mg",
            presentacion="tabletas",
            activo=True,
        )
        self.medicamento_libre = Medicamento.objects.create(
            nombre="Ibuprofeno",
            principio_activo="Ibuprofeno",
            concentracion="400 mg",
            presentacion="tabletas",
            activo=True,
        )

    def _crear_usuario(self, username):
        return get_user_model().objects.create_user(
            username=username,
            email=f"{username}@example.com",
            password=PASSWORD,
            role=get_user_model().Role.PHARMACY_WORKER,
        )

    def _asignar(self, trabajador):
        return AsignacionFarmacia.objects.create(
            trabajador=trabajador,
            farmacia=self.farmacia,
            fecha_inicio=timezone.localdate(),
        )

    def crear_inventario(self, cantidad=10, clave=None, medicamento=None):
        return registrar_inventario(
            farmacia=self.farmacia,
            medicamento=medicamento or self.medicamento,
            cantidad=cantidad,
            trabajador=self.trabajador,
            asignacion=self.asignacion,
            observacion="Carga inicial",
            clave_idempotencia=clave or generar_clave_idempotencia(),
        )

    def movimientos(self, inventario):
        return list(
            MovimientoInventario.objects.filter(
                inventario=inventario
            ).order_by("pk")
        )


class IdempotenciaServiciosTests(BaseIdempotenciaTests):
    def test_formato_de_clave_invalido_es_rechazado(self):
        inventario = self.crear_inventario()

        for clave in ("corta", "!@#$%^&*" * 6, 12345):
            with self.subTest(clave=clave):
                with self.assertRaises(ValidationError) as contexto:
                    registrar_entrada(
                        inventario,
                        1,
                        self.trabajador,
                        self.asignacion,
                        clave_idempotencia=clave,
                    )
                self.assertIn(
                    "clave_idempotencia", contexto.exception.message_dict
                )

    def test_registro_inicial_reenvio_no_duplica(self):
        clave = generar_clave_idempotencia()
        primero = self.crear_inventario(12, clave=clave)
        segundo = self.crear_inventario(12, clave=clave)

        self.assertEqual(segundo.pk, primero.pk)
        self.assertTrue(segundo._idempotencia_reenvio)
        self.assertEqual(Inventario.objects.count(), 1)
        self.assertEqual(len(self.movimientos(primero)), 1)
        self.assertEqual(
            RegistroAuditoria.objects.filter(
                operacion=RegistroAuditoria.Operacion.INVENTARIO_INICIAL
            ).count(),
            1,
        )

    def test_registro_inicial_misma_clave_contenido_distinto(self):
        clave = generar_clave_idempotencia()
        self.crear_inventario(12, clave=clave)

        with self.assertRaises(ValidationError) as contexto:
            self.crear_inventario(
                20, clave=clave, medicamento=self.medicamento_libre
            )
        self.assertIn(
            "clave_idempotencia", contexto.exception.message_dict
        )
        self.assertEqual(Inventario.objects.count(), 1)

    def test_registro_inicial_clave_de_otro_usuario(self):
        clave = generar_clave_idempotencia()
        self.crear_inventario(12, clave=clave)

        with self.assertRaises(ValidationError) as contexto:
            registrar_inventario(
                farmacia=self.farmacia,
                medicamento=self.medicamento_libre,
                cantidad=5,
                trabajador=self.otro_trabajador,
                asignacion=self.asignacion_otra,
                clave_idempotencia=clave,
            )
        self.assertIn("pertenece a otro usuario", str(contexto.exception))
        self.assertEqual(Inventario.objects.count(), 1)

    def test_entrada_reenvio_no_duplica_y_clave_nueva_si_aplica(self):
        inventario = self.crear_inventario(10)
        clave = generar_clave_idempotencia()

        primero = registrar_entrada(
            inventario,
            5,
            self.trabajador,
            self.asignacion,
            clave_idempotencia=clave,
        )
        reenvio = registrar_entrada(
            inventario,
            5,
            self.trabajador,
            self.asignacion,
            clave_idempotencia=clave,
        )
        self.assertEqual(reenvio.pk, primero.pk)
        inventario.refresh_from_db()
        self.assertEqual(inventario.cantidad, 15)
        self.assertEqual(len(self.movimientos(inventario)), 2)

        registrar_entrada(
            inventario,
            5,
            self.trabajador,
            self.asignacion,
            clave_idempotencia=generar_clave_idempotencia(),
        )
        inventario.refresh_from_db()
        self.assertEqual(inventario.cantidad, 20)
        self.assertEqual(len(self.movimientos(inventario)), 3)

    def test_entrada_misma_clave_cantidad_distinta_se_rechaza(self):
        inventario = self.crear_inventario(10)
        clave = generar_clave_idempotencia()
        registrar_entrada(
            inventario,
            5,
            self.trabajador,
            self.asignacion,
            clave_idempotencia=clave,
        )

        with self.assertRaises(ValidationError) as contexto:
            registrar_entrada(
                inventario,
                7,
                self.trabajador,
                self.asignacion,
                clave_idempotencia=clave,
            )
        self.assertIn("operación diferente", str(contexto.exception))
        inventario.refresh_from_db()
        self.assertEqual(inventario.cantidad, 15)
        self.assertEqual(len(self.movimientos(inventario)), 2)

    def test_salida_reenvio_no_descuenta_dos_veces(self):
        inventario = self.crear_inventario(10)
        clave = generar_clave_idempotencia()
        registrar_salida(
            inventario,
            7,
            self.trabajador,
            self.asignacion,
            clave_idempotencia=clave,
        )
        reenvio = registrar_salida(
            inventario,
            7,
            self.trabajador,
            self.asignacion,
            clave_idempotencia=clave,
        )

        self.assertTrue(reenvio._idempotencia_reenvio)
        inventario.refresh_from_db()
        self.assertEqual(inventario.cantidad, 3)
        self.assertEqual(len(self.movimientos(inventario)), 2)

    def test_salida_misma_clave_cantidad_distinta_se_rechaza(self):
        inventario = self.crear_inventario(10)
        clave = generar_clave_idempotencia()
        registrar_salida(
            inventario,
            3,
            self.trabajador,
            self.asignacion,
            clave_idempotencia=clave,
        )

        with self.assertRaises(ValidationError):
            registrar_salida(
                inventario,
                4,
                self.trabajador,
                self.asignacion,
                clave_idempotencia=clave,
            )
        inventario.refresh_from_db()
        self.assertEqual(inventario.cantidad, 7)

    def test_correction_reenvio_y_clave_nueva(self):
        inventario = self.crear_inventario(10)
        clave = generar_clave_idempotencia()
        primero = corregir_existencias(
            inventario,
            25,
            self.trabajador,
            self.asignacion,
            "Conteo físico",
            clave_idempotencia=clave,
        )
        reenvio = corregir_existencias(
            inventario,
            25,
            self.trabajador,
            self.asignacion,
            "Conteo físico",
            clave_idempotencia=clave,
        )
        self.assertEqual(reenvio.pk, primero.pk)
        inventario.refresh_from_db()
        self.assertEqual(inventario.cantidad, 25)
        self.assertEqual(len(self.movimientos(inventario)), 2)

        corregir_existencias(
            inventario,
            30,
            self.trabajador,
            self.asignacion,
            "Ajuste",
            clave_idempotencia=generar_clave_idempotencia(),
        )
        inventario.refresh_from_db()
        self.assertEqual(inventario.cantidad, 30)
        self.assertEqual(len(self.movimientos(inventario)), 3)

    def test_correction_misma_clave_cantidad_distinta_se_rechaza(self):
        inventario = self.crear_inventario(10)
        clave = generar_clave_idempotencia()
        corregir_existencias(
            inventario,
            5,
            self.trabajador,
            self.asignacion,
            "Conteo",
            clave_idempotencia=clave,
        )

        with self.assertRaises(ValidationError):
            corregir_existencias(
                inventario,
                6,
                self.trabajador,
                self.asignacion,
                "Conteo",
                clave_idempotencia=clave,
            )
        inventario.refresh_from_db()
        self.assertEqual(inventario.cantidad, 5)

    def test_fallo_de_validacion_deja_la_clave_libre(self):
        inventario = self.crear_inventario(10)
        clave = generar_clave_idempotencia()

        with self.assertRaises(ValidationError):
            registrar_entrada(
                inventario,
                0,
                self.trabajador,
                self.asignacion,
                clave_idempotencia=clave,
            )
        # Solo queda la reserva del registro inicial: la operación fallida
        # revirtió la suya, por lo que la clave puede reutilizarse.
        self.assertEqual(OperacionInventario.objects.count(), 1)

        registrar_entrada(
            inventario,
            2,
            self.trabajador,
            self.asignacion,
            clave_idempotencia=clave,
        )
        inventario.refresh_from_db()
        self.assertEqual(inventario.cantidad, 12)
        self.assertEqual(OperacionInventario.objects.count(), 2)

    def test_fallo_al_crear_movimiento_revierte_y_permite_reintento(self):
        inventario = self.crear_inventario(10)
        clave = generar_clave_idempotencia()

        with patch(
            "apps.inventory.services.MovimientoInventario.objects.create",
            side_effect=ValidationError("movimiento fallido"),
        ):
            with self.assertRaises(ValidationError):
                registrar_entrada(
                    inventario,
                    5,
                    self.trabajador,
                    self.asignacion,
                    clave_idempotencia=clave,
                )

        inventario.refresh_from_db()
        self.assertEqual(inventario.cantidad, 10)
        self.assertEqual(MovimientoInventario.objects.count(), 1)
        self.assertEqual(
            OperacionInventario.objects.filter(
                clave_hash__isnull=False
            ).count(),
            1,
        )

        registrar_entrada(
            inventario,
            5,
            self.trabajador,
            self.asignacion,
            clave_idempotencia=clave,
        )
        inventario.refresh_from_db()
        self.assertEqual(inventario.cantidad, 15)

    def test_fallo_en_auditoria_revierte_y_permite_reintento(self):
        inventario = self.crear_inventario(10)
        clave = generar_clave_idempotencia()
        auditorias_antes = RegistroAuditoria.objects.count()

        with patch(
            "apps.inventory.services.registrar_auditoria",
            side_effect=ValidationError("auditoría fallida"),
        ):
            with self.assertRaises(ValidationError):
                registrar_entrada(
                    inventario,
                    5,
                    self.trabajador,
                    self.asignacion,
                    clave_idempotencia=clave,
                )

        inventario.refresh_from_db()
        self.assertEqual(inventario.cantidad, 10)
        self.assertEqual(MovimientoInventario.objects.count(), 1)
        self.assertEqual(
            RegistroAuditoria.objects.count(), auditorias_antes
        )

        registrar_entrada(
            inventario,
            5,
            self.trabajador,
            self.asignacion,
            clave_idempotencia=clave,
        )
        inventario.refresh_from_db()
        self.assertEqual(inventario.cantidad, 15)
        self.assertEqual(
            RegistroAuditoria.objects.count(), auditorias_antes + 1
        )

    def test_clave_no_aparece_en_texto_plano(self):
        clave = generar_clave_idempotencia()
        self.crear_inventario(3, clave=clave)

        self.assertFalse(
            OperacionInventario.objects.filter(clave_hash=clave).exists()
        )
        operacion = OperacionInventario.objects.get()
        self.assertEqual(len(operacion.clave_hash), 64)
        self.assertNotIn(clave, operacion.clave_hash)


class IdempotenciaWebTests(BaseIdempotenciaTests):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.trabajador)

    def _reenviar(self, nombre_url, datos, inventario=None):
        clave = generar_clave_idempotencia()
        url = reverse(
            nombre_url, args=[inventario.pk] if inventario else []
        )
        cuerpo = dict(datos, clave_idempotencia=clave)
        primera = self.client.post(url, cuerpo)
        segunda = self.client.post(url, cuerpo)
        return primera, segunda

    def test_doble_post_de_entrada_aplica_una_sola_vez(self):
        inventario = self.crear_inventario(10)
        primera, segunda = self._reenviar(
            "inventario_entrada", {"cantidad": "5"}, inventario
        )

        self.assertEqual(primera.status_code, 302)
        self.assertEqual(segunda.status_code, 302)
        self.assertContains(
            self.client.get(segunda.url), "ya estaba registrada"
        )
        inventario.refresh_from_db()
        self.assertEqual(inventario.cantidad, 15)
        self.assertEqual(len(self.movimientos(inventario)), 2)
        self.assertEqual(
            RegistroAuditoria.objects.filter(
                operacion=RegistroAuditoria.Operacion.ENTRADA_INVENTARIO
            ).count(),
            1,
        )

    def test_doble_post_de_salida_aplica_una_sola_vez(self):
        inventario = self.crear_inventario(10)
        primera, segunda = self._reenviar(
            "inventario_salida", {"cantidad": "3"}, inventario
        )

        self.assertEqual(primera.status_code, 302)
        self.assertEqual(segunda.status_code, 302)
        inventario.refresh_from_db()
        self.assertEqual(inventario.cantidad, 7)
        self.assertEqual(len(self.movimientos(inventario)), 2)

    def test_doble_post_de_correccion_aplica_una_sola_vez(self):
        inventario = self.crear_inventario(10)
        primera, segunda = self._reenviar(
            "inventario_correccion",
            {"cantidad": "4", "observacion": "Conteo"},
            inventario,
        )

        self.assertEqual(primera.status_code, 302)
        # El formulario rechaza la cantidad ya aplicada antes de llegar al
        # servicio: es un reenvío seguro, sin segunda operación.
        self.assertEqual(segunda.status_code, 200)
        inventario.refresh_from_db()
        self.assertEqual(inventario.cantidad, 4)
        self.assertEqual(len(self.movimientos(inventario)), 2)

    def test_doble_post_de_registro_inicial_aplica_una_sola_vez(self):
        primera, segunda = self._reenviar(
            "inventario_create",
            {
                "medicamento": self.medicamento_libre.pk,
                "cantidad": "8",
                "observacion": "Inicial",
            },
        )

        self.assertEqual(primera.status_code, 302)
        # El formulario ya no ofrece el medicamento registrado: el reenvío se
        # rechaza en validación, sin duplicar inventario ni movimiento.
        self.assertEqual(segunda.status_code, 200)
        self.assertEqual(
            Inventario.objects.filter(
                medicamento=self.medicamento_libre
            ).count(),
            1,
        )
        self.assertEqual(MovimientoInventario.objects.count(), 1)

    def test_formulario_muestra_clave_oculta_generada_por_servidor(self):
        for nombre_url, inventario in (
            ("inventario_create", None),
            ("inventario_entrada", self.crear_inventario(10)),
        ):
            with self.subTest(url=nombre_url):
                url = reverse(
                    nombre_url, args=[inventario.pk] if inventario else []
                )
                primera = self.client.get(url)
                segunda = self.client.get(url)
                self.assertContains(primera, 'type="hidden"')
                self.assertNotEqual(
                    primera.context["form"].initial["clave_idempotencia"],
                    segunda.context["form"].initial["clave_idempotencia"],
                )

    def test_post_sin_clave_es_rechazado(self):
        inventario = self.crear_inventario(10)
        url = reverse("inventario_entrada", args=[inventario.pk])

        respuesta = self.client.post(url, {"cantidad": "5"})

        self.assertEqual(respuesta.status_code, 200)
        self.assertIn(
            "clave_idempotencia", respuesta.context["form"].errors
        )
        inventario.refresh_from_db()
        self.assertEqual(inventario.cantidad, 10)
        self.assertEqual(MovimientoInventario.objects.count(), 1)


class ProteccionBulkCreateTests(BaseIdempotenciaTests):
    def test_bulk_create_de_inventarios_esta_prohibido(self):
        with self.assertRaises(ValidationError) as contexto:
            Inventario.objects.bulk_create(
                [
                    Inventario(
                        farmacia=self.farmacia,
                        medicamento=self.medicamento_libre,
                        cantidad=99,
                    )
                ]
            )
        self.assertIn("bulk_create", str(contexto.exception))
        self.assertEqual(Inventario.objects.count(), 0)

    def test_bulk_create_de_movimientos_esta_prohibido(self):
        inventario = self.crear_inventario(10)

        with self.assertRaises(ProtectedError) as contexto:
            MovimientoInventario.objects.bulk_create(
                [
                    MovimientoInventario(
                        inventario=inventario,
                        trabajador=self.trabajador,
                        asignacion=self.asignacion,
                        cantidad_anterior=999,
                        cantidad_nueva=1,
                        tipo=MovimientoInventario.Tipo.SALIDA,
                    )
                ]
            )
        self.assertIn("bulk_create", str(contexto.exception))
        self.assertEqual(MovimientoInventario.objects.count(), 1)

    def test_servicios_autorizados_siguen_funcionando(self):
        inventario = self.crear_inventario(10)
        registrar_entrada(
            inventario,
            2,
            self.trabajador,
            self.asignacion,
            clave_idempotencia=generar_clave_idempotencia(),
        )
        inventario.refresh_from_db()
        self.assertEqual(inventario.cantidad, 12)
        self.assertEqual(len(self.movimientos(inventario)), 2)
