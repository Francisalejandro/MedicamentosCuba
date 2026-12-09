"""Pruebas de la resolución centralizada de la asignación vigente.

La función ``resolver_asignacion_vigente`` es la única fuente de verdad para
decidir si un trabajador puede operar sobre una farmacia. Estas pruebas cubren
todos los estados y las situaciones de datos inconsistentes.

Se ejecutan con ``config.settings_tests`` (SQLite en memoria).
"""

from datetime import timedelta
from unittest.mock import Mock, patch

from django.contrib.auth.models import AnonymousUser
from django.test import TestCase
from django.utils import timezone

from apps.accounts.models import User
from apps.pharmacies.models import (
    AsignacionFarmacia,
    Farmacia,
    Municipio,
    Provincia,
)
from apps.pharmacies.services import (
    EstadoAsignacion,
    resolver_asignacion_vigente,
)

PASSWORD = "Clave-Fuerte-2026!"


def crear_usuario(username, rol=User.Role.PHARMACY_WORKER, **extra):
    return User.objects.create_user(
        username=username,
        email=f"{username}@example.com",
        password=PASSWORD,
        role=rol,
        **extra,
    )


def _codigos_sinteticos(codigo):
    """Códigos de prueba estables derivados del código de la farmacia."""
    sufijo = "".join(caracter for caracter in codigo if caracter.isdigit())[-2:]
    sufijo = sufijo.zfill(2)
    return sufijo, f"{sufijo}01"


def crear_farmacia(codigo="F-RES-01", estado=Farmacia.Estado.ACTIVA):
    codigo_provincia, codigo_municipio = _codigos_sinteticos(codigo)
    provincia = Provincia.objects.create(
        codigo=codigo_provincia, nombre=f"Provincia {codigo}"
    )
    municipio = Municipio.objects.create(
        codigo=codigo_municipio,
        nombre=f"Municipio {codigo}",
        provincia=provincia,
    )
    return Farmacia.objects.create(
        codigo=codigo,
        nombre=f"Farmacia {codigo}",
        municipio=municipio,
        direccion="Calle de Prueba 1",
        estado=estado,
    )


class ResolverAsignacionVigenteTests(TestCase):
    def setUp(self):
        self.trabajador = crear_usuario("trabajador_resolver")
        self.otro_trabajador = crear_usuario("trabajador_otro")
        self.farmacia = crear_farmacia()
        self.hoy = timezone.localdate()

    def _asignar(self, trabajador=None, farmacia=None, inicio=None):
        return AsignacionFarmacia.objects.create(
            trabajador=trabajador or self.trabajador,
            farmacia=farmacia or self.farmacia,
            fecha_inicio=inicio or self.hoy,
        )

    def test_sin_asignacion(self):
        resultado = resolver_asignacion_vigente(self.trabajador)

        self.assertEqual(resultado.estado, EstadoAsignacion.SIN_ASIGNACION)
        self.assertFalse(resultado.vigente)
        self.assertIsNone(resultado.asignacion)

    def test_asignacion_vigente(self):
        asignacion = self._asignar()

        resultado = resolver_asignacion_vigente(self.trabajador)

        self.assertEqual(resultado.estado, EstadoAsignacion.VIGENTE)
        self.assertTrue(resultado.vigente)
        self.assertEqual(resultado.asignacion, asignacion)

    def test_asignacion_futura(self):
        inicio = self.hoy + timedelta(days=5)
        asignacion = self._asignar(inicio=inicio)

        resultado = resolver_asignacion_vigente(self.trabajador)

        self.assertEqual(resultado.estado, EstadoAsignacion.FUTURA)
        self.assertFalse(resultado.vigente)
        self.assertEqual(resultado.asignacion, asignacion)

    def test_la_fecha_de_hoy_se_puede_inyectar(self):
        inicio = self.hoy + timedelta(days=5)
        self._asignar(inicio=inicio)

        resultado = resolver_asignacion_vigente(
            self.trabajador, hoy=inicio
        )

        self.assertEqual(resultado.estado, EstadoAsignacion.VIGENTE)

    def test_asignacion_cerrada(self):
        asignacion = self._asignar()
        asignacion.cerrar()

        resultado = resolver_asignacion_vigente(self.trabajador)

        self.assertEqual(resultado.estado, EstadoAsignacion.CERRADA)
        self.assertFalse(resultado.vigente)
        self.assertIsNone(resultado.asignacion)

    def test_farmacia_suspendida(self):
        asignacion = self._asignar()
        Farmacia.objects.filter(pk=self.farmacia.pk).update(
            estado=Farmacia.Estado.SUSPENDIDA
        )

        resultado = resolver_asignacion_vigente(self.trabajador)

        self.assertEqual(
            resultado.estado, EstadoAsignacion.FARMACIA_SUSPENDIDA
        )
        self.assertFalse(resultado.vigente)
        self.assertEqual(resultado.asignacion.pk, asignacion.pk)

    def test_la_asignacion_futura_tiene_precedencia_sobre_la_suspension(self):
        inicio = self.hoy + timedelta(days=5)
        self._asignar(inicio=inicio)
        Farmacia.objects.filter(pk=self.farmacia.pk).update(
            estado=Farmacia.Estado.SUSPENDIDA
        )

        resultado = resolver_asignacion_vigente(self.trabajador)

        self.assertEqual(resultado.estado, EstadoAsignacion.FUTURA)

    def test_cuenta_inactiva(self):
        self._asignar()
        User.objects.filter(pk=self.trabajador.pk).update(is_active=False)
        self.trabajador.refresh_from_db()

        resultado = resolver_asignacion_vigente(self.trabajador)

        self.assertEqual(resultado.estado, EstadoAsignacion.NO_AUTORIZADO)
        self.assertFalse(resultado.vigente)

    def test_rol_incorrecto(self):
        ciudadano = crear_usuario("ciudadano_resolver", User.Role.CITIZEN)

        resultado = resolver_asignacion_vigente(ciudadano)

        self.assertEqual(resultado.estado, EstadoAsignacion.NO_AUTORIZADO)

    def test_usuario_anonimo(self):
        resultado = resolver_asignacion_vigente(AnonymousUser())

        self.assertEqual(resultado.estado, EstadoAsignacion.NO_AUTORIZADO)

    def test_usuario_nulo(self):
        resultado = resolver_asignacion_vigente(None)

        self.assertEqual(resultado.estado, EstadoAsignacion.NO_AUTORIZADO)

    def test_asignacion_de_otro_trabajador_no_concede_acceso(self):
        self._asignar(trabajador=self.otro_trabajador)

        resultado = resolver_asignacion_vigente(self.trabajador)

        self.assertEqual(resultado.estado, EstadoAsignacion.SIN_ASIGNACION)
        self.assertIsNone(resultado.asignacion)

    def test_multiples_asignaciones_abiertas_son_inconsistentes(self):
        with patch(
            "apps.pharmacies.services._asignaciones_abiertas",
            return_value=[Mock(pk=1), Mock(pk=2)],
        ):
            resultado = resolver_asignacion_vigente(self.trabajador)

        self.assertEqual(resultado.estado, EstadoAsignacion.INCONSISTENTE)
        self.assertFalse(resultado.vigente)
        self.assertIsNone(resultado.asignacion)

    def test_historial_cerrado_no_impide_una_asignacion_vigente(self):
        anterior = self._asignar()
        anterior.cerrar()
        actual = self._asignar(farmacia=crear_farmacia("F-RES-02"))

        resultado = resolver_asignacion_vigente(self.trabajador)

        self.assertEqual(resultado.estado, EstadoAsignacion.VIGENTE)
        self.assertEqual(resultado.asignacion, actual)
