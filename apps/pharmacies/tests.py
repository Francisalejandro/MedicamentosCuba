"""Pruebas unitarias del historial de asignaciones entre trabajadores y farmacias.

Estas pruebas son ``SimpleTestCase``: no acceden a la base de datos. Comprueban
la estructura del modelo, las validaciones de ``clean()``, el cierre del
historial y la protección de las asignaciones cerradas.

Las restricciones reales de la base de datos se verifican en
``apps/pharmacies/integration_tests.py``, que se ejecuta aparte porque requiere
una base de datos temporal y todavía no existen migraciones del proyecto.
"""

from datetime import date
from decimal import Decimal
from unittest import mock

from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import ProtectedError
from django.test import SimpleTestCase
from django.utils import timezone

from apps.accounts.models import User
from apps.pharmacies.models import (
    AsignacionFarmacia,
    Farmacia,
    Municipio,
    Provincia,
)

FECHA_INICIO = date(2025, 1, 10)


def crear_provincia(**extra):
    datos = {"pk": 1, "codigo": "23", "nombre": "La Habana"}
    datos.update(extra)
    return Provincia(**datos)


def crear_municipio(**extra):
    datos = {
        "pk": 1,
        "codigo": "2302",
        "nombre": "Plaza de la Revolución",
        "provincia": crear_provincia(),
    }
    datos.update(extra)
    return Municipio(**datos)


def crear_trabajador(**extra):
    datos = {
        # ``pk`` ficticio: las pruebas no guardan en la base de datos, pero la
        # validación necesita distinguir una relación asignada de una vacía.
        "pk": 1,
        "username": "trabajador",
        "email": "trabajador@example.com",
        "role": User.Role.PHARMACY_WORKER,
    }
    datos.update(extra)
    return User(**datos)


def crear_asignacion(**extra):
    datos = {
        "trabajador": crear_trabajador(),
        "farmacia": Farmacia(pk=1, nombre="Farmacia Central"),
        "fecha_inicio": FECHA_INICIO,
    }
    datos.update(extra)
    return AsignacionFarmacia(**datos)


def consulta_de_conflicto(existe):
    """Simula la consulta de asignaciones activas del mismo trabajador."""
    consulta = mock.MagicMock()
    consulta.exists.return_value = existe
    consulta.exclude.return_value.exists.return_value = existe
    return consulta


def instantanea(asignacion):
    """Valores que tendría la fila original antes de una modificación."""
    return {
        "trabajador_id": asignacion.trabajador_id,
        "farmacia_id": asignacion.farmacia_id,
        "fecha_inicio": asignacion.fecha_inicio,
        "fecha_fin": asignacion.fecha_fin,
    }


class ValidacionDeAsignacionFarmaciaTests(SimpleTestCase):
    """Comprueba las validaciones del modelo sin consultar la base de datos."""

    def _validar_con_original(self, asignacion, original):
        consulta = mock.MagicMock()
        consulta.values.return_value.first.return_value = original
        # No existe otra asignación activa compitiendo.
        consulta.exists.return_value = False
        consulta.exclude.return_value.exists.return_value = False
        with mock.patch.object(
            AsignacionFarmacia.objects, "filter", return_value=consulta
        ):
            asignacion.clean()

    def _crear_historica_cargada(self):
        asignacion = crear_asignacion(fecha_fin=date(2025, 2, 28))
        asignacion.pk = 10
        asignacion._state.adding = False
        return asignacion

    def test_un_trabajador_de_farmacia_es_valido(self):
        asignacion = crear_asignacion()

        with mock.patch.object(
            AsignacionFarmacia.objects,
            "filter",
            return_value=consulta_de_conflicto(False),
        ):
            asignacion.clean()

        self.assertTrue(asignacion.activa)

    def test_un_ciudadano_no_puede_recibir_asignacion(self):
        ciudadano = User(
            pk=2,
            username="ciudadano",
            email="ciudadano@example.com",
            role=User.Role.CITIZEN,
        )
        asignacion = crear_asignacion(
            trabajador=ciudadano,
            fecha_fin=date(2025, 2, 28),
        )

        with self.assertRaises(ValidationError) as contexto:
            asignacion.clean()

        self.assertIn("trabajador", contexto.exception.message_dict)

    def test_un_administrador_no_puede_recibir_asignacion(self):
        administrador = User(
            pk=3,
            username="administrador",
            email="administrador@example.com",
            role=User.Role.ADMIN,
        )
        asignacion = crear_asignacion(
            trabajador=administrador,
            fecha_fin=date(2025, 2, 28),
        )

        with self.assertRaises(ValidationError) as contexto:
            asignacion.clean()

        self.assertIn("trabajador", contexto.exception.message_dict)

    def test_un_trabajador_inactivo_no_puede_mantener_asignacion_activa(self):
        asignacion = crear_asignacion(
            trabajador=crear_trabajador(is_active=False)
        )

        with self.assertRaises(ValidationError) as contexto:
            asignacion.clean()

        self.assertIn("trabajador", contexto.exception.message_dict)

    def test_un_trabajador_inactivo_conserva_su_historial_cerrado(self):
        asignacion = crear_asignacion(
            trabajador=crear_trabajador(is_active=False),
            fecha_fin=date(2025, 2, 28),
        )

        asignacion.clean()

        self.assertFalse(asignacion.activa)

    def test_fecha_fin_anterior_al_inicio_no_es_valida(self):
        asignacion = crear_asignacion(fecha_fin=date(2025, 1, 9))

        with self.assertRaises(ValidationError) as contexto:
            asignacion.clean()

        self.assertIn("fecha_fin", contexto.exception.message_dict)

    def test_fecha_fin_igual_al_inicio_es_valida(self):
        asignacion = crear_asignacion(fecha_fin=FECHA_INICIO)

        asignacion.clean()

        self.assertFalse(asignacion.activa)

    def test_una_segunda_asignacion_activa_es_rechazada(self):
        asignacion = crear_asignacion()

        with mock.patch.object(
            AsignacionFarmacia.objects,
            "filter",
            return_value=consulta_de_conflicto(True),
        ):
            with self.assertRaises(ValidationError) as contexto:
                asignacion.clean()

        self.assertIn("trabajador", contexto.exception.message_dict)

    def test_una_asignacion_cerrada_no_comprueba_conflictos_activos(self):
        asignacion = crear_asignacion(fecha_fin=date(2025, 2, 28))

        with mock.patch.object(
            AsignacionFarmacia.objects,
            "filter",
            side_effect=AssertionError("No debe consultarse el historial activo"),
        ):
            asignacion.clean()

    def test_al_comprobar_conflictos_se_excluye_la_propia_asignacion(self):
        asignacion = crear_asignacion()
        asignacion.pk = 7
        consulta = consulta_de_conflicto(False)

        with mock.patch.object(
            AsignacionFarmacia.objects, "filter", return_value=consulta
        ):
            asignacion.clean()

        consulta.exclude.assert_called_once_with(pk=7)

    def test_una_asignacion_cerrada_no_permite_cambiar_el_trabajador(self):
        asignacion = self._crear_historica_cargada()
        original = instantanea(asignacion)
        asignacion.trabajador = crear_trabajador(
            pk=2,
            username="otro",
            email="otro@example.com",
        )

        with self.assertRaises(ValidationError) as contexto:
            self._validar_con_original(asignacion, original)

        self.assertIn("trabajador", contexto.exception.message_dict)

    def test_una_asignacion_cerrada_no_permite_cambiar_la_farmacia(self):
        asignacion = self._crear_historica_cargada()
        original = instantanea(asignacion)
        asignacion.farmacia = Farmacia(pk=2, nombre="Farmacia del Este")

        with self.assertRaises(ValidationError) as contexto:
            self._validar_con_original(asignacion, original)

        self.assertIn("farmacia", contexto.exception.message_dict)

    def test_una_asignacion_cerrada_no_permite_cambiar_la_fecha_de_inicio(self):
        asignacion = self._crear_historica_cargada()
        original = instantanea(asignacion)
        asignacion.fecha_inicio = date(2025, 1, 1)

        with self.assertRaises(ValidationError) as contexto:
            self._validar_con_original(asignacion, original)

        self.assertIn("fecha_inicio", contexto.exception.message_dict)

    def test_una_asignacion_cerrada_no_permite_cambiar_la_fecha_de_fin(self):
        for valor in (date(2025, 3, 1), None):
            with self.subTest(valor=valor):
                asignacion = self._crear_historica_cargada()
                original = instantanea(asignacion)
                asignacion.fecha_fin = valor

                with self.assertRaises(ValidationError) as contexto:
                    self._validar_con_original(asignacion, original)

                self.assertIn("fecha_fin", contexto.exception.message_dict)

    def test_una_asignacion_cerrada_sin_cambios_es_valida(self):
        asignacion = self._crear_historica_cargada()
        original = instantanea(asignacion)

        self._validar_con_original(asignacion, original)

    def test_una_asignacion_activa_puede_cerrarse(self):
        asignacion = crear_asignacion()
        asignacion.pk = 10
        asignacion._state.adding = False
        original = instantanea(asignacion)
        asignacion.fecha_fin = date(2025, 2, 28)

        self._validar_con_original(asignacion, original)

    def test_save_valida_antes_de_guardar(self):
        asignacion = crear_asignacion()

        with (
            mock.patch.object(asignacion, "full_clean") as validacion,
            mock.patch.object(models.Model, "save") as guardado,
        ):
            asignacion.save()

        validacion.assert_called_once_with()
        guardado.assert_called_once()

    def test_cerrar_establece_la_fecha_y_guarda_solo_ese_campo(self):
        asignacion = crear_asignacion()

        with mock.patch.object(asignacion, "save") as guardado:
            resultado = asignacion.cerrar(date(2025, 2, 28))

        self.assertIs(resultado, asignacion)
        self.assertEqual(asignacion.fecha_fin, date(2025, 2, 28))
        guardado.assert_called_once_with(update_fields=["fecha_fin"])

    def test_cerrar_sin_fecha_usa_la_fecha_local_actual(self):
        asignacion = crear_asignacion()

        with (
            mock.patch(
                "apps.pharmacies.models.timezone.localdate",
                return_value=date(2026, 11, 20),
            ) as fecha_actual,
            mock.patch.object(asignacion, "save"),
        ):
            asignacion.cerrar()

        fecha_actual.assert_called_once_with()
        self.assertEqual(asignacion.fecha_fin, date(2026, 11, 20))

    def test_no_se_puede_cerrar_una_asignacion_ya_cerrada(self):
        asignacion = crear_asignacion(fecha_fin=date(2025, 1, 31))

        with mock.patch.object(asignacion, "save") as guardado:
            with self.assertRaises(ValidationError):
                asignacion.cerrar(date(2025, 2, 1))

        guardado.assert_not_called()

    def test_no_se_puede_eliminar_una_asignacion_historica(self):
        asignacion = crear_asignacion(fecha_fin=date(2025, 2, 28))
        asignacion.pk = 9

        with self.assertRaises(ProtectedError):
            asignacion.delete()

    def test_la_propiedad_activa_se_deriva_de_la_fecha_fin(self):
        self.assertTrue(crear_asignacion().activa)
        self.assertFalse(
            crear_asignacion(fecha_fin=date(2025, 2, 28)).activa
        )

    def test_representacion_textual(self):
        asignacion = crear_asignacion()

        texto = str(asignacion)

        self.assertIn("trabajador", texto)
        self.assertIn("Farmacia Central", texto)
        self.assertIn("actual", texto)

    def test_representacion_textual_de_una_asignacion_cerrada(self):
        asignacion = crear_asignacion(fecha_fin=date(2025, 2, 28))

        self.assertIn("2025-02-28", str(asignacion))


class ConfiguracionDeAsignacionFarmaciaTests(SimpleTestCase):
    """Comprueba la estructura declarativa del modelo, sin base de datos."""

    def test_el_modelo_pertenece_a_la_aplicacion_pharmacies(self):
        self.assertEqual(AsignacionFarmacia._meta.app_label, "pharmacies")
        self.assertEqual(
            AsignacionFarmacia._meta.label_lower, "pharmacies.asignacionfarmacia"
        )

    def test_campos_del_modelo(self):
        nombres = [campo.name for campo in AsignacionFarmacia._meta.fields]

        self.assertEqual(
            nombres,
            ["id", "trabajador", "farmacia", "fecha_inicio", "fecha_fin"],
        )
        self.assertNotIn("activa", nombres)

    def test_fecha_fin_es_opcional(self):
        campo = AsignacionFarmacia._meta.get_field("fecha_fin")

        self.assertTrue(campo.null)
        self.assertTrue(campo.blank)
        self.assertFalse(AsignacionFarmacia._meta.get_field("fecha_inicio").null)

    def test_relaciones_protegidas(self):
        trabajador = AsignacionFarmacia._meta.get_field("trabajador")
        farmacia = AsignacionFarmacia._meta.get_field("farmacia")

        self.assertIs(trabajador.remote_field.on_delete, models.PROTECT)
        self.assertIs(farmacia.remote_field.on_delete, models.PROTECT)
        self.assertEqual(trabajador.remote_field.related_name, "asignaciones_farmacia")
        self.assertEqual(farmacia.remote_field.related_name, "asignaciones")
        self.assertEqual(
            trabajador.remote_field.limit_choices_to, {"role": "pharmacy_worker"}
        )

    def test_restriccion_unica_parcial_para_la_asignacion_activa(self):
        restriccion = next(
            restriccion
            for restriccion in AsignacionFarmacia._meta.constraints
            if isinstance(restriccion, models.UniqueConstraint)
        )

        self.assertEqual(restriccion.name, "asignacion_activa_unica")
        self.assertEqual(restriccion.fields, ("trabajador",))
        self.assertEqual(restriccion.condition, models.Q(fecha_fin__isnull=True))

    def test_restriccion_de_fechas_coherentes(self):
        restriccion = next(
            restriccion
            for restriccion in AsignacionFarmacia._meta.constraints
            if isinstance(restriccion, models.CheckConstraint)
        )

        self.assertEqual(restriccion.name, "asignacion_fechas_coherentes")
        self.assertEqual(
            restriccion.condition,
            models.Q(fecha_fin__isnull=True)
            | models.Q(fecha_fin__gte=models.F("fecha_inicio")),
        )

    def test_la_farmacia_pertenece_a_la_aplicacion_pharmacies(self):
        self.assertEqual(Farmacia._meta.app_label, "pharmacies")

    def test_el_manager_expone_los_accesos_al_historial(self):
        for metodo in ("activa_de", "activas", "historicas", "de_trabajador"):
            with self.subTest(metodo=metodo):
                self.assertTrue(hasattr(AsignacionFarmacia.objects, metodo))

    def test_las_asignaciones_se_ordenan_de_la_mas_reciente_a_la_mas_antigua(self):
        self.assertEqual(AsignacionFarmacia._meta.ordering, ("-fecha_inicio", "-pk"))

class ProvinciaModeloTests(SimpleTestCase):
    """Estructura de Provincia, sin base de datos."""

    def test_campos_del_modelo(self):
        nombres = [campo.name for campo in Provincia._meta.fields]

        self.assertEqual(
            nombres,
            [
                "id",
                "codigo",
                "nombre",
                "nombre_normalizado",
                "tipo",
                "habilitado",
            ],
        )

    def test_el_nombre_es_obligatorio_y_unico(self):
        campo = Provincia._meta.get_field("nombre")

        self.assertFalse(campo.blank)
        self.assertTrue(campo.unique)
        self.assertEqual(campo.max_length, 120)

    def test_el_codigo_es_obligatorio_unico_y_de_dos_digitos(self):
        campo = Provincia._meta.get_field("codigo")

        self.assertFalse(campo.blank)
        self.assertTrue(campo.unique)
        self.assertEqual(campo.max_length, 2)
        self.assertTrue(
            any(
                getattr(
                    getattr(validador, "regex", None), "pattern", None
                )
                == r"^\d{2}$"
                for validador in campo.validators
            )
        )

    def test_la_clave_normalizada_es_unica_y_no_editable(self):
        campo = Provincia._meta.get_field("nombre_normalizado")

        self.assertTrue(campo.unique)
        self.assertFalse(campo.editable)
        self.assertEqual(campo.max_length, 120)

    def test_el_codigo_40_se_marca_como_municipio_especial(self):
        provincia = crear_provincia(
            codigo="40", nombre="Isla de la Juventud"
        )
        provincia.clean()

        self.assertEqual(provincia.tipo, Provincia.Tipo.MUNICIPIO_ESPECIAL)

    def test_el_tipo_se_deriva_del_codigo(self):
        normal = crear_provincia(codigo="21", nombre="Las Tunas")
        normal.clean()
        especial = crear_provincia(
            codigo="40", nombre="Isla de la Juventud"
        )
        especial.clean()

        self.assertEqual(normal.tipo, Provincia.Tipo.PROVINCIA)
        self.assertEqual(
            especial.tipo, Provincia.Tipo.MUNICIPIO_ESPECIAL
        )

    def test_un_codigo_normal_corrige_un_tipo_especial_previo(self):
        provincia = crear_provincia(
            codigo="21",
            nombre="Las Tunas",
            tipo=Provincia.Tipo.MUNICIPIO_ESPECIAL,
        )
        provincia.clean()

        self.assertEqual(provincia.tipo, Provincia.Tipo.PROVINCIA)

    def test_save_calcula_la_clave_normalizada(self):
        provincia = crear_provincia(nombre="  Guantánamo  ")

        with (
            mock.patch.object(provincia, "full_clean"),
            mock.patch.object(models.Model, "save"),
        ):
            provincia.save()

        self.assertEqual(provincia.nombre, "Guantánamo")
        self.assertEqual(provincia.nombre_normalizado, "guantanamo")

    def test_se_ordena_por_nombre(self):
        self.assertEqual(Provincia._meta.ordering, ("nombre",))

    def test_representacion_textual(self):
        provincia = crear_provincia(nombre="  La Habana  ")
        provincia.clean()

        self.assertEqual(provincia.nombre, "La Habana")
        self.assertEqual(str(provincia), "La Habana")

    def test_un_nombre_en_blanco_no_es_valido(self):
        provincia = crear_provincia(nombre="   ")

        with self.assertRaises(ValidationError) as contexto:
            provincia.clean()

        self.assertIn("nombre", contexto.exception.message_dict)


class MunicipioModeloTests(SimpleTestCase):
    """Estructura y relaciones de Municipio, sin base de datos."""

    def test_campos_del_modelo(self):
        nombres = [campo.name for campo in Municipio._meta.fields]

        self.assertEqual(
            nombres,
            ["id", "codigo", "nombre", "nombre_normalizado", "provincia"],
        )

    def test_el_codigo_es_obligatorio_unico_y_de_cuatro_digitos(self):
        campo = Municipio._meta.get_field("codigo")

        self.assertFalse(campo.blank)
        self.assertTrue(campo.unique)
        self.assertEqual(campo.max_length, 4)

    def test_la_clave_normalizada_no_es_editable(self):
        campo = Municipio._meta.get_field("nombre_normalizado")

        self.assertFalse(campo.editable)
        self.assertEqual(campo.max_length, 120)

    def test_pertenece_a_una_provincia_protegida(self):
        campo = Municipio._meta.get_field("provincia")

        self.assertIs(campo.remote_field.on_delete, models.PROTECT)
        self.assertEqual(campo.remote_field.related_name, "municipios")
        self.assertFalse(campo.null)

    def test_restriccion_de_municipio_unico_por_provincia(self):
        restriccion = next(
            restriccion
            for restriccion in Municipio._meta.constraints
            if isinstance(restriccion, models.UniqueConstraint)
        )

        self.assertEqual(restriccion.name, "municipio_unico_por_provincia")
        self.assertEqual(restriccion.fields, ("nombre", "provincia"))

    def test_se_ordena_por_provincia_y_nombre(self):
        self.assertEqual(
            Municipio._meta.ordering, ("provincia__nombre", "nombre")
        )

    def test_representacion_textual(self):
        municipio = crear_municipio()

        self.assertEqual(
            str(municipio), "Plaza de la Revolución (La Habana)"
        )

    def test_normaliza_el_nombre(self):
        municipio = crear_municipio(nombre="  Centro Habana  ")
        municipio.clean()

        self.assertEqual(municipio.nombre, "Centro Habana")

    def test_un_nombre_en_blanco_no_es_valido(self):
        municipio = crear_municipio(nombre="   ")

        with self.assertRaises(ValidationError) as contexto:
            municipio.clean()

        self.assertIn("nombre", contexto.exception.message_dict)

    def test_el_codigo_debe_coincidir_con_la_provincia(self):
        municipio = crear_municipio(codigo="2501")

        with self.assertRaises(ValidationError) as contexto:
            municipio.clean()

        self.assertIn("codigo", contexto.exception.message_dict)

    def test_el_municipio_especial_debe_usar_el_codigo_4001(self):
        provincia = crear_provincia(
            codigo="40", nombre="Isla de la Juventud"
        )
        municipio = crear_municipio(
            codigo="4002",
            nombre="Isla de la Juventud",
            provincia=provincia,
        )

        with self.assertRaises(ValidationError) as contexto:
            municipio.clean()

        self.assertIn("codigo", contexto.exception.message_dict)

    def test_el_municipio_especial_4001_es_valido(self):
        provincia = crear_provincia(
            codigo="40", nombre="Isla de la Juventud"
        )
        municipio = crear_municipio(
            codigo="4001",
            nombre="Isla de la Juventud",
            provincia=provincia,
        )

        municipio.clean()

        self.assertEqual(municipio.codigo, "4001")


class FarmaciaModeloTests(SimpleTestCase):
    """Estructura de la ficha definitiva de Farmacia, sin base de datos."""

    def test_campos_del_modelo(self):
        nombres = [campo.name for campo in Farmacia._meta.fields]

        self.assertEqual(
            nombres,
            [
                "id",
                "codigo",
                "nombre",
                "municipio",
                "direccion",
                "punto_referencia",
                "latitud",
                "longitud",
                "telefono",
                "estado",
                "fecha_registro",
            ],
        )

    def test_el_codigo_interno_es_obligatorio_y_unico(self):
        campo = Farmacia._meta.get_field("codigo")

        self.assertFalse(campo.blank)
        self.assertTrue(campo.unique)
        self.assertEqual(campo.max_length, 30)

    def test_pertenece_a_un_municipio_protegido(self):
        campo = Farmacia._meta.get_field("municipio")

        self.assertIs(campo.remote_field.on_delete, models.PROTECT)
        self.assertEqual(campo.remote_field.related_name, "farmacias")
        self.assertFalse(campo.null)

    def test_campos_obligatorios(self):
        for nombre in ("nombre", "direccion"):
            with self.subTest(campo=nombre):
                self.assertFalse(Farmacia._meta.get_field(nombre).blank)

    def test_campos_opcionales(self):
        for nombre in ("punto_referencia", "telefono"):
            with self.subTest(campo=nombre):
                self.assertTrue(Farmacia._meta.get_field(nombre).blank)

    def test_las_coordenadas_son_opcionales(self):
        for nombre in ("latitud", "longitud"):
            with self.subTest(campo=nombre):
                campo = Farmacia._meta.get_field(nombre)
                self.assertTrue(campo.null)
                self.assertTrue(campo.blank)

    def test_estado_limitado_a_las_opciones_definidas(self):
        campo = Farmacia._meta.get_field("estado")

        self.assertEqual(
            [valor for valor, _ in campo.choices],
            [Farmacia.Estado.ACTIVA, Farmacia.Estado.SUSPENDIDA],
        )
        self.assertEqual(campo.default, Farmacia.Estado.ACTIVA)

    def test_la_fecha_de_registro_no_es_editable(self):
        campo = Farmacia._meta.get_field("fecha_registro")

        self.assertFalse(campo.editable)
        self.assertTrue(callable(campo.default))

    def test_se_ordena_por_nombre(self):
        self.assertEqual(Farmacia._meta.ordering, ("nombre",))

    def test_la_farmacia_pertenece_a_pharmacies(self):
        self.assertEqual(Farmacia._meta.app_label, "pharmacies")

    def test_la_provincia_se_obtiene_del_municipio(self):
        municipio = crear_municipio()
        farmacia = Farmacia(
            codigo="F-001",
            nombre="Farmacia Central",
            municipio=municipio,
            direccion="Calle 1 #2",
        )

        self.assertIs(farmacia.provincia, municipio.provincia)

    def test_sin_municipio_no_hay_provincia(self):
        self.assertIsNone(Farmacia().provincia)

    def test_representacion_textual(self):
        farmacia = Farmacia(
            codigo="F-001",
            nombre="Farmacia Central",
            municipio=crear_municipio(),
            direccion="Calle 1 #2",
        )

        self.assertEqual(str(farmacia), "Farmacia Central (F-001)")


class ValidacionDeFarmaciaTests(SimpleTestCase):
    """Validaciones de Farmacia sin consultar la base de datos."""

    def _farmacia(self, **extra):
        datos = {
            "codigo": "F-001",
            "nombre": "Farmacia Central",
            "municipio": crear_municipio(),
            "direccion": "Calle 1 #2",
        }
        datos.update(extra)
        return Farmacia(**datos)

    def _validar(self, farmacia):
        # Se excluye el municipio para no consultar su existencia en la base
        # de datos; el resto de campos y ``clean()`` sí se validan.
        farmacia.full_clean(
            exclude=["municipio"],
            validate_unique=False,
            validate_constraints=False,
        )

    def test_una_farmacia_completa_es_valida(self):
        farmacia = self._farmacia(
            punto_referencia="Frente al parque",
            telefono="+53 7 1234567",
        )

        self._validar(farmacia)

        self.assertTrue(farmacia.activa)

    def test_el_codigo_interno_es_obligatorio(self):
        with self.assertRaises(ValidationError) as contexto:
            self._validar(self._farmacia(codigo=""))

        self.assertIn("codigo", contexto.exception.message_dict)

    def test_un_codigo_de_solo_espacios_no_es_valido(self):
        farmacia = self._farmacia(codigo="   ")

        with self.assertRaises(ValidationError) as contexto:
            self._validar(farmacia)

        self.assertIn("codigo", contexto.exception.message_dict)

    def test_el_nombre_es_obligatorio(self):
        with self.assertRaises(ValidationError) as contexto:
            self._validar(self._farmacia(nombre=""))

        self.assertIn("nombre", contexto.exception.message_dict)

    def test_la_direccion_es_obligatoria(self):
        with self.assertRaises(ValidationError) as contexto:
            self._validar(self._farmacia(direccion=""))

        self.assertIn("direccion", contexto.exception.message_dict)

    def test_el_telefono_es_opcional(self):
        self._validar(self._farmacia(telefono=""))

    def test_el_punto_de_referencia_es_opcional(self):
        self._validar(self._farmacia(punto_referencia=""))

    def test_coordenadas_ambas_vacias_son_validas(self):
        self._validar(self._farmacia(latitud=None, longitud=None))

    def test_coordenadas_completas_son_validas(self):
        self._validar(
            self._farmacia(
                latitud=Decimal("23.113600"),
                longitud=Decimal("-82.366600"),
            )
        )

    def test_latitud_sin_longitud_no_es_valida(self):
        with self.assertRaises(ValidationError) as contexto:
            self._validar(self._farmacia(latitud=Decimal("23.113600")))

        self.assertIn("latitud", contexto.exception.message_dict)
        self.assertIn("longitud", contexto.exception.message_dict)

    def test_longitud_sin_latitud_no_es_valida(self):
        with self.assertRaises(ValidationError) as contexto:
            self._validar(self._farmacia(longitud=Decimal("-82.366600")))

        self.assertIn("latitud", contexto.exception.message_dict)
        self.assertIn("longitud", contexto.exception.message_dict)

    def test_latitud_en_los_limites_es_valida(self):
        for valor in (Decimal("-90"), Decimal("90")):
            with self.subTest(latitud=valor):
                self._validar(
                    self._farmacia(
                        latitud=valor,
                        longitud=Decimal("0"),
                    )
                )

    def test_longitud_en_los_limites_es_valida(self):
        for valor in (Decimal("-180"), Decimal("180")):
            with self.subTest(longitud=valor):
                self._validar(
                    self._farmacia(
                        latitud=Decimal("0"),
                        longitud=valor,
                    )
                )

    def test_latitud_fuera_de_rango_no_es_valida(self):
        for valor in (Decimal("-90.000001"), Decimal("90.000001")):
            with self.subTest(latitud=valor):
                with self.assertRaises(ValidationError) as contexto:
                    self._validar(
                        self._farmacia(latitud=valor, longitud=Decimal("0"))
                    )

                self.assertIn("latitud", contexto.exception.message_dict)

    def test_longitud_fuera_de_rango_no_es_valida(self):
        for valor in (Decimal("-180.000001"), Decimal("180.000001")):
            with self.subTest(longitud=valor):
                with self.assertRaises(ValidationError) as contexto:
                    self._validar(
                        self._farmacia(latitud=Decimal("0"), longitud=valor)
                    )

                self.assertIn("longitud", contexto.exception.message_dict)

    def test_el_estado_debe_ser_una_opcion_definida(self):
        with self.assertRaises(ValidationError) as contexto:
            self._validar(self._farmacia(estado="cerrada"))

        self.assertIn("estado", contexto.exception.message_dict)

    def test_el_estado_admite_suspendida(self):
        farmacia = self._farmacia(estado=Farmacia.Estado.SUSPENDIDA)

        self._validar(farmacia)

        self.assertFalse(farmacia.activa)

    def test_save_valida_antes_de_guardar(self):
        farmacia = self._farmacia()

        with (
            mock.patch.object(farmacia, "full_clean") as validacion,
            mock.patch.object(models.Model, "save") as guardado,
        ):
            farmacia.save()

        validacion.assert_called_once_with()
        guardado.assert_called_once()

    def test_provincia_y_municipio_validan_antes_de_guardar(self):
        for instancia in (crear_provincia(), crear_municipio()):
            with self.subTest(modelo=type(instancia).__name__):
                with (
                    mock.patch.object(instancia, "full_clean") as validacion,
                    mock.patch.object(models.Model, "save") as guardado,
                ):
                    instancia.save()

                validacion.assert_called_once_with()
                guardado.assert_called_once()
