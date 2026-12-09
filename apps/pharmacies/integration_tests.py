"""Pruebas de integración con base de datos para las asignaciones de farmacia.

Este módulo no se descubre con el patrón habitual ``test*.py``. Se ejecuta
aparte para comprobar las restricciones reales de la base de datos sin alterar
el comando estándar ``py manage.py test``, que debe funcionar sin migraciones:

    py manage.py test apps.pharmacies.integration_tests --settings=config.settings_tests

``config.settings_tests`` marca las aplicaciones propias como no migradas, de
modo que Django crea sus tablas con ``syncdb`` en una base de datos temporal en
memoria. No se genera ninguna migración ni se toca ``db.sqlite3``.
"""

from datetime import date, timedelta
from decimal import Decimal
from unittest import mock

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import ProtectedError
from django.test import TestCase
from django.utils import timezone

from apps.accounts.models import User
from apps.accounts.services import desactivar_trabajador
from apps.pharmacies.models import (
    AsignacionFarmacia,
    Farmacia,
    Municipio,
    Provincia,
)

FECHA_INICIO = date(2025, 1, 10)


class AsignacionFarmaciaBaseDeDatosTests(TestCase):
    """Comprueba el ciclo de vida y las restricciones SQL de las asignaciones."""

    def setUp(self):
        self.provincia = Provincia.objects.create(
            codigo="23", nombre="La Habana"
        )
        self.municipio = Municipio.objects.create(
            codigo="2302",
            nombre="Plaza de la Revolución",
            provincia=self.provincia,
        )
        self.otro_municipio = Municipio.objects.create(
            codigo="2303",
            nombre="Centro Habana",
            provincia=self.provincia,
        )
        self.trabajador = User.objects.create_user(
            username="trabajador",
            email="trabajador@example.com",
            password="ClaveSegura-2026",
            role=User.Role.PHARMACY_WORKER,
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

    def crear_asignacion(self, **kwargs):
        datos = {
            "trabajador": self.trabajador,
            "farmacia": self.farmacia,
            "fecha_inicio": FECHA_INICIO,
        }
        datos.update(kwargs)
        return AsignacionFarmacia.objects.create(**datos)

    def test_crea_una_asignacion_activa(self):
        asignacion = self.crear_asignacion()

        self.assertTrue(asignacion.activa)
        self.assertIsNone(asignacion.fecha_fin)
        self.assertEqual(
            AsignacionFarmacia.objects.activa_de(self.trabajador), asignacion
        )

    def test_cerrar_conserva_la_asignacion_y_la_marca_inactiva(self):
        asignacion = self.crear_asignacion()

        asignacion.cerrar(date(2025, 3, 31))

        self.assertFalse(asignacion.activa)
        self.assertEqual(asignacion.fecha_fin, date(2025, 3, 31))
        self.assertTrue(
            AsignacionFarmacia.objects.filter(pk=asignacion.pk).exists()
        )
        self.assertIsNone(AsignacionFarmacia.objects.activa_de(self.trabajador))

    def test_cerrar_sin_fecha_usa_la_fecha_local_actual(self):
        asignacion = self.crear_asignacion()

        asignacion.cerrar()

        self.assertEqual(asignacion.fecha_fin, timezone.localdate())

    def test_un_trabajador_no_puede_tener_dos_asignaciones_activas(self):
        self.crear_asignacion()

        with self.assertRaises(ValidationError) as contexto:
            self.crear_asignacion(farmacia=self.otra_farmacia)

        self.assertIn("trabajador", contexto.exception.message_dict)

    def test_la_restriccion_de_base_de_datos_impide_dos_activas(self):
        """Se salta ``save()`` con ``bulk_create`` para probar la restricción SQL."""
        self.crear_asignacion()

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                AsignacionFarmacia.objects.bulk_create(
                    [
                        AsignacionFarmacia(
                            trabajador=self.trabajador,
                            farmacia=self.otra_farmacia,
                            fecha_inicio=FECHA_INICIO,
                        )
                    ]
                )

    def test_permite_varias_asignaciones_cerradas_y_una_activa(self):
        primera = self.crear_asignacion()
        primera.cerrar(date(2025, 2, 28))

        segunda = self.crear_asignacion(
            farmacia=self.otra_farmacia,
            fecha_inicio=date(2025, 3, 1),
        )
        segunda.cerrar(date(2025, 4, 30))

        tercera = self.crear_asignacion(
            farmacia=self.farmacia,
            fecha_inicio=date(2025, 5, 1),
        )

        historial = AsignacionFarmacia.objects.de_trabajador(self.trabajador)
        self.assertEqual(historial.count(), 3)
        self.assertEqual(historial.activas().count(), 1)
        self.assertEqual(historial.historicas().count(), 2)
        self.assertEqual(AsignacionFarmacia.objects.activa_de(self.trabajador), tercera)
        self.assertEqual(primera.farmacia, self.farmacia)
        self.assertEqual(segunda.farmacia, self.otra_farmacia)

    def test_el_traslado_cierra_la_anterior_y_crea_una_nueva(self):
        anterior = self.crear_asignacion()

        anterior.cerrar(date(2025, 2, 28))
        nueva = self.crear_asignacion(
            farmacia=self.otra_farmacia,
            fecha_inicio=date(2025, 3, 1),
        )

        self.assertFalse(anterior.activa)
        self.assertTrue(nueva.activa)
        self.assertEqual(anterior.fecha_fin, date(2025, 2, 28))
        self.assertTrue(
            AsignacionFarmacia.objects.filter(pk=anterior.pk).exists()
        )

    def test_ciudadano_no_puede_recibir_asignacion(self):
        ciudadano = User.objects.create_user(
            username="ciudadano",
            email="ciudadano@example.com",
            password="ClaveSegura-2026",
        )

        with self.assertRaises(ValidationError) as contexto:
            self.crear_asignacion(trabajador=ciudadano)

        self.assertIn("trabajador", contexto.exception.message_dict)

    def test_administrador_no_puede_recibir_asignacion(self):
        administrador = User.objects.create_user(
            username="administrador",
            email="administrador@example.com",
            password="ClaveSegura-2026",
            role=User.Role.ADMIN,
        )

        with self.assertRaises(ValidationError) as contexto:
            self.crear_asignacion(trabajador=administrador)

        self.assertIn("trabajador", contexto.exception.message_dict)

    def test_fecha_fin_anterior_al_inicio_no_es_valida(self):
        with self.assertRaises(ValidationError) as contexto:
            self.crear_asignacion(fecha_fin=date(2025, 1, 9))

        self.assertIn("fecha_fin", contexto.exception.message_dict)

    def test_fecha_fin_igual_al_inicio_es_valida(self):
        asignacion = self.crear_asignacion(fecha_fin=FECHA_INICIO)

        self.assertFalse(asignacion.activa)
        self.assertEqual(asignacion.fecha_fin, FECHA_INICIO)

    def test_la_restriccion_de_base_de_datos_impide_fechas_incoherentes(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                AsignacionFarmacia.objects.bulk_create(
                    [
                        AsignacionFarmacia(
                            trabajador=self.trabajador,
                            farmacia=self.farmacia,
                            fecha_inicio=FECHA_INICIO,
                            fecha_fin=date(2025, 1, 9),
                        )
                    ]
                )

    def test_no_se_puede_reabrir_una_asignacion_si_ya_hay_otra_activa(self):
        anterior = self.crear_asignacion()
        anterior.cerrar(date(2025, 2, 28))
        self.crear_asignacion(
            farmacia=self.otra_farmacia,
            fecha_inicio=date(2025, 3, 1),
        )

        anterior.fecha_fin = None
        with self.assertRaises(ValidationError) as contexto:
            anterior.save()

        self.assertIn("trabajador", contexto.exception.message_dict)

    def test_no_se_puede_cerrar_una_asignacion_ya_cerrada(self):
        asignacion = self.crear_asignacion(fecha_fin=date(2025, 1, 31))

        with self.assertRaises(ValidationError):
            asignacion.cerrar(date(2025, 2, 1))

    def test_cerrar_no_permite_una_fecha_anterior_al_inicio(self):
        asignacion = self.crear_asignacion()

        with self.assertRaises(ValidationError) as contexto:
            asignacion.cerrar(date(2025, 1, 9))

        self.assertIn("fecha_fin", contexto.exception.message_dict)

    def test_no_se_puede_eliminar_una_asignacion_historica(self):
        asignacion = self.crear_asignacion()
        asignacion.cerrar(date(2025, 2, 28))

        with self.assertRaises(ProtectedError):
            asignacion.delete()

        self.assertTrue(
            AsignacionFarmacia.objects.filter(pk=asignacion.pk).exists()
        )

    def test_el_borrado_masivo_no_elimina_asignaciones_historicas(self):
        asignacion = self.crear_asignacion()
        asignacion.cerrar(date(2025, 2, 28))

        with self.assertRaises(ProtectedError):
            AsignacionFarmacia.objects.filter(trabajador=self.trabajador).delete()

        self.assertTrue(
            AsignacionFarmacia.objects.filter(pk=asignacion.pk).exists()
        )

    def test_no_se_puede_eliminar_un_trabajador_con_asignaciones(self):
        self.crear_asignacion()

        with self.assertRaises(ProtectedError):
            self.trabajador.delete()

        self.assertTrue(User.objects.filter(pk=self.trabajador.pk).exists())

    def test_no_se_puede_eliminar_una_farmacia_con_asignaciones(self):
        self.crear_asignacion()

        with self.assertRaises(ProtectedError):
            self.farmacia.delete()

        self.assertTrue(Farmacia.objects.filter(pk=self.farmacia.pk).exists())

    def test_varios_trabajadores_pueden_estar_en_la_misma_farmacia(self):
        otro_trabajador = User.objects.create_user(
            username="otro",
            email="otro@example.com",
            password="ClaveSegura-2026",
            role=User.Role.PHARMACY_WORKER,
        )

        self.crear_asignacion()
        self.crear_asignacion(trabajador=otro_trabajador)

        self.assertEqual(
            AsignacionFarmacia.objects.filter(farmacia=self.farmacia).count(), 2
        )

    def test_desactivar_el_trabajador_cierra_su_asignacion_activa(self):
        asignacion = self.crear_asignacion()

        self.trabajador.is_active = False
        self.trabajador.save()

        asignacion.refresh_from_db()
        self.assertFalse(self.trabajador.is_active)
        self.assertEqual(asignacion.fecha_fin, timezone.localdate())
        self.assertFalse(asignacion.activa)
        self.assertTrue(
            AsignacionFarmacia.objects.filter(pk=asignacion.pk).exists()
        )

    def test_desactivar_con_update_fields_cierra_la_asignacion(self):
        asignacion = self.crear_asignacion()

        self.trabajador.is_active = False
        self.trabajador.save(update_fields=["is_active"])

        asignacion.refresh_from_db()
        self.assertFalse(asignacion.activa)

    def test_desactivar_cierra_una_asignacion_futura_en_su_fecha_de_inicio(self):
        inicio = timezone.localdate() + timedelta(days=5)
        asignacion = self.crear_asignacion(fecha_inicio=inicio)

        self.trabajador.is_active = False
        self.trabajador.save()

        asignacion.refresh_from_db()
        self.assertEqual(asignacion.fecha_fin, inicio)
        self.assertFalse(asignacion.activa)

    def test_el_servicio_desactiva_y_cierra_la_asignacion(self):
        asignacion = self.crear_asignacion()

        actualizado = desactivar_trabajador(self.trabajador)

        self.assertFalse(actualizado.is_active)
        self.assertFalse(self.trabajador.is_active)
        asignacion.refresh_from_db()
        self.assertEqual(asignacion.fecha_fin, timezone.localdate())
        self.assertFalse(asignacion.activa)
        self.assertTrue(
            AsignacionFarmacia.objects.filter(pk=asignacion.pk).exists()
        )

    def test_el_servicio_conserva_el_historial_cerrado(self):
        historica = self.crear_asignacion(fecha_fin=date(2025, 2, 28))
        activa = self.crear_asignacion(fecha_inicio=date(2025, 3, 1))

        desactivar_trabajador(self.trabajador)

        historica.refresh_from_db()
        activa.refresh_from_db()
        self.assertEqual(historica.fecha_fin, date(2025, 2, 28))
        self.assertEqual(activa.fecha_fin, timezone.localdate())

    def test_el_servicio_revierte_todo_si_falla_el_guardado(self):
        asignacion = self.crear_asignacion()

        with mock.patch.object(User, "save", side_effect=RuntimeError("fallo")):
            with self.assertRaises(RuntimeError):
                desactivar_trabajador(self.trabajador)

        self.trabajador.refresh_from_db()
        self.assertTrue(self.trabajador.is_active)
        asignacion.refresh_from_db()
        self.assertIsNone(asignacion.fecha_fin)
        self.assertTrue(asignacion.activa)

    def test_el_servicio_rechaza_un_usuario_sin_guardar(self):
        nuevo = User(
            username="nuevo",
            email="nuevo@example.com",
            role=User.Role.PHARMACY_WORKER,
        )

        with self.assertRaises(ValidationError) as contexto:
            desactivar_trabajador(nuevo)

        self.assertIn("usuario", contexto.exception.message_dict)

    def test_el_servicio_rechaza_un_usuario_inexistente(self):
        inexistente = User(
            pk=999999,
            username="inexistente",
            email="inexistente@example.com",
            role=User.Role.PHARMACY_WORKER,
        )

        with self.assertRaises(ValidationError) as contexto:
            desactivar_trabajador(inexistente)

        self.assertIn("usuario", contexto.exception.message_dict)

    def test_el_servicio_rechaza_un_usuario_ya_inactivo(self):
        self.trabajador.is_active = False
        self.trabajador.save(update_fields=["is_active"])

        with self.assertRaises(ValidationError) as contexto:
            desactivar_trabajador(self.trabajador)

        self.assertIn("usuario", contexto.exception.message_dict)

    def test_el_servicio_rechaza_a_quien_no_es_trabajador(self):
        administrador = User.objects.create_user(
            username="admin-baja",
            email="admin-baja@example.com",
            password="ClaveSegura-2026",
            role=User.Role.ADMIN,
        )

        with self.assertRaises(ValidationError) as contexto:
            desactivar_trabajador(administrador)

        self.assertIn("usuario", contexto.exception.message_dict)

    def test_un_trabajador_inactivo_no_puede_recibir_una_asignacion_activa(self):
        inactivo = User.objects.create_user(
            username="inactivo",
            email="inactivo@example.com",
            password="ClaveSegura-2026",
            role=User.Role.PHARMACY_WORKER,
            is_active=False,
        )

        with self.assertRaises(ValidationError) as contexto:
            self.crear_asignacion(trabajador=inactivo)

        self.assertIn("trabajador", contexto.exception.message_dict)

    def test_un_trabajador_inactivo_conserva_su_historial_cerrado(self):
        inactivo = User.objects.create_user(
            username="inactivo",
            email="inactivo@example.com",
            password="ClaveSegura-2026",
            role=User.Role.PHARMACY_WORKER,
            is_active=False,
        )

        asignacion = self.crear_asignacion(
            trabajador=inactivo,
            fecha_inicio=date(2024, 1, 1),
            fecha_fin=date(2024, 12, 31),
        )

        self.assertFalse(asignacion.activa)

    def test_no_se_puede_cambiar_el_rol_con_asignacion_activa(self):
        self.crear_asignacion()
        self.trabajador.role = User.Role.ADMIN

        with self.assertRaises(ValidationError) as contexto:
            self.trabajador.full_clean()

        self.assertIn("role", contexto.exception.message_dict)

        with self.assertRaises(ValidationError):
            self.trabajador.save()

        self.trabajador.refresh_from_db()
        self.assertEqual(self.trabajador.role, User.Role.PHARMACY_WORKER)

    def test_no_se_puede_cambiar_el_rol_con_update_fields(self):
        self.crear_asignacion()
        self.trabajador.role = User.Role.ADMIN

        with self.assertRaises(ValidationError):
            self.trabajador.save(update_fields=["role"])

        self.trabajador.refresh_from_db()
        self.assertEqual(self.trabajador.role, User.Role.PHARMACY_WORKER)

    def test_se_puede_cambiar_el_rol_despues_de_cerrar_la_asignacion(self):
        asignacion = self.crear_asignacion()
        asignacion.cerrar(date(2025, 2, 28))

        self.trabajador.role = User.Role.ADMIN
        self.trabajador.full_clean()
        self.trabajador.save()

        self.trabajador.refresh_from_db()
        self.assertEqual(self.trabajador.role, User.Role.ADMIN)
        self.assertTrue(self.trabajador.is_staff)

    def test_no_se_puede_desactivar_y_cambiar_rol_en_la_misma_operacion(self):
        asignacion = self.crear_asignacion()
        self.trabajador.role = User.Role.ADMIN
        self.trabajador.is_active = False

        with self.assertRaises(ValidationError):
            self.trabajador.save()

        self.trabajador.refresh_from_db()
        asignacion.refresh_from_db()
        self.assertTrue(self.trabajador.is_active)
        self.assertEqual(self.trabajador.role, User.Role.PHARMACY_WORKER)
        self.assertTrue(asignacion.activa)

    def test_no_se_puede_modificar_una_asignacion_cerrada(self):
        otro_trabajador = User.objects.create_user(
            username="otro",
            email="otro@example.com",
            password="ClaveSegura-2026",
            role=User.Role.PHARMACY_WORKER,
        )
        otra_farmacia = Farmacia.objects.create(
            codigo="F-003",
            nombre="Farmacia del Oeste",
            municipio=self.otro_municipio,
            direccion="Calle 5 #6",
        )

        casos = [
            ("trabajador", otro_trabajador),
            ("farmacia", otra_farmacia),
            ("fecha_inicio", date(2025, 1, 1)),
            ("fecha_fin", date(2025, 3, 1)),
            ("fecha_fin", None),
        ]

        for campo, valor in casos:
            with self.subTest(campo=campo, valor=valor):
                asignacion = self.crear_asignacion()
                asignacion.cerrar(date(2025, 2, 28))
                setattr(asignacion, campo, valor)

                with self.assertRaises(ValidationError) as contexto:
                    asignacion.save()

                self.assertIn(campo, contexto.exception.message_dict)

                guardada = AsignacionFarmacia.objects.get(pk=asignacion.pk)
                self.assertEqual(guardada.trabajador_id, self.trabajador.pk)
                self.assertEqual(guardada.farmacia_id, self.farmacia.pk)
                self.assertEqual(guardada.fecha_inicio, FECHA_INICIO)
                self.assertEqual(guardada.fecha_fin, date(2025, 2, 28))

    def test_una_asignacion_cerrada_puede_guardarse_sin_cambios(self):
        asignacion = self.crear_asignacion()
        asignacion.cerrar(date(2025, 2, 28))

        asignacion.save()

        self.assertEqual(asignacion.fecha_fin, date(2025, 2, 28))

class ModeloTerritorialBaseDeDatosTests(TestCase):
    """Comprueba la creación y las restricciones de provincias y municipios."""

    def setUp(self):
        self.provincia = Provincia.objects.create(
            codigo="23", nombre="La Habana"
        )

    def test_crea_provincia_y_municipio(self):
        municipio = Municipio.objects.create(
            codigo="2302",
            nombre="Plaza de la Revolución",
            provincia=self.provincia,
        )

        self.assertEqual(Provincia.objects.count(), 1)
        self.assertEqual(Municipio.objects.count(), 1)
        self.assertEqual(municipio.provincia, self.provincia)
        self.assertEqual(str(municipio), "Plaza de la Revolución (La Habana)")

    def test_una_provincia_tiene_muchos_municipios(self):
        Municipio.objects.create(
            codigo="2303", nombre="Centro Habana", provincia=self.provincia
        )
        Municipio.objects.create(
            codigo="2302",
            nombre="Plaza de la Revolución",
            provincia=self.provincia,
        )

        self.assertEqual(self.provincia.municipios.count(), 2)

    def test_no_se_puede_repetir_un_municipio_en_la_misma_provincia(self):
        Municipio.objects.create(
            codigo="2303", nombre="Centro Habana", provincia=self.provincia
        )

        with self.assertRaises(ValidationError) as contexto:
            Municipio.objects.create(
                codigo="2304",
                nombre="Centro Habana",
                provincia=self.provincia,
            )

        self.assertIn("__all__", contexto.exception.message_dict)

    def test_la_restriccion_de_base_de_datos_impide_duplicados(self):
        Municipio.objects.create(
            codigo="2303", nombre="Centro Habana", provincia=self.provincia
        )

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Municipio.objects.bulk_create(
                    [
                        Municipio(
                            codigo="2304",
                            nombre="Centro Habana",
                            provincia=self.provincia,
                        )
                    ]
                )

    def test_el_mismo_nombre_puede_existir_en_otra_provincia(self):
        otra_provincia = Provincia.objects.create(
            codigo="25", nombre="Matanzas"
        )

        Municipio.objects.create(
            codigo="2303", nombre="Centro Habana", provincia=self.provincia
        )
        repetido = Municipio.objects.create(
            codigo="2501", nombre="Centro Habana", provincia=otra_provincia
        )

        self.assertEqual(Municipio.objects.filter(nombre="Centro Habana").count(), 2)
        self.assertEqual(repetido.provincia, otra_provincia)

    def test_no_se_puede_repetir_una_provincia(self):
        with self.assertRaises(ValidationError):
            Provincia.objects.create(codigo="23", nombre="La Habana")

    def test_no_se_puede_eliminar_una_provincia_con_municipios(self):
        Municipio.objects.create(
            codigo="2303", nombre="Centro Habana", provincia=self.provincia
        )

        with self.assertRaises(ProtectedError):
            self.provincia.delete()

        self.assertTrue(Provincia.objects.filter(pk=self.provincia.pk).exists())


class FarmaciaBaseDeDatosTests(TestCase):
    """Comprueba la ficha definitiva de Farmacia y sus protecciones."""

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
            punto_referencia="Frente al parque",
            telefono="+53 7 1234567",
        )

    def test_crea_una_farmacia_asociada_a_su_municipio(self):
        self.assertEqual(self.farmacia.municipio, self.municipio)
        self.assertEqual(self.farmacia.estado, Farmacia.Estado.ACTIVA)
        self.assertTrue(self.farmacia.activa)
        self.assertEqual(str(self.farmacia), "Farmacia Central (F-001)")

    def test_la_provincia_se_obtiene_a_traves_del_municipio(self):
        self.assertEqual(self.farmacia.provincia, self.provincia)
        self.assertEqual(self.farmacia.municipio.provincia, self.provincia)
        self.assertEqual(
            Farmacia.objects.filter(municipio__provincia=self.provincia).count(),
            1,
        )

    def test_un_municipio_puede_tener_muchas_farmacias(self):
        Farmacia.objects.create(
            codigo="F-002",
            nombre="Farmacia del Este",
            municipio=self.municipio,
            direccion="Calle 3 #4",
        )

        self.assertEqual(self.municipio.farmacias.count(), 2)

    def test_el_codigo_interno_es_unico(self):
        with self.assertRaises(ValidationError) as contexto:
            Farmacia.objects.create(
                codigo="F-001",
                nombre="Farmacia Duplicada",
                municipio=self.municipio,
                direccion="Calle 5 #6",
            )

        self.assertIn("codigo", contexto.exception.message_dict)

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Farmacia.objects.bulk_create(
                    [
                        Farmacia(
                            codigo="F-001",
                            nombre="Farmacia Duplicada",
                            municipio=self.municipio,
                            direccion="Calle 5 #6",
                        )
                    ]
                )

    def test_el_codigo_interno_normaliza_los_espacios(self):
        farmacia = Farmacia.objects.create(
            codigo="  F-010  ",
            nombre="  Farmacia Normalizada  ",
            municipio=self.municipio,
            direccion="  Calle 7 #8  ",
        )

        self.assertEqual(farmacia.codigo, "F-010")
        self.assertEqual(farmacia.nombre, "Farmacia Normalizada")
        self.assertEqual(farmacia.direccion, "Calle 7 #8")

    def test_guarda_las_coordenadas(self):
        self.farmacia.latitud = Decimal("23.113600")
        self.farmacia.longitud = Decimal("-82.366600")
        self.farmacia.save()

        self.farmacia.refresh_from_db()

        self.assertEqual(self.farmacia.latitud, Decimal("23.113600"))
        self.assertEqual(self.farmacia.longitud, Decimal("-82.366600"))

    def test_coordenadas_incompletas_no_se_guardan(self):
        with self.assertRaises(ValidationError) as contexto:
            Farmacia.objects.create(
                codigo="F-020",
                nombre="Farmacia Sin Longitud",
                municipio=self.municipio,
                direccion="Calle 9 #10",
                latitud=Decimal("23.113600"),
            )

        self.assertIn("latitud", contexto.exception.message_dict)
        self.assertIn("longitud", contexto.exception.message_dict)

    def test_coordenadas_fuera_de_rango_no_se_guardan(self):
        casos = [
            ("latitud", Decimal("90.000001"), Decimal("0")),
            ("longitud", Decimal("0"), Decimal("180.000001")),
        ]

        for campo, latitud, longitud in casos:
            with self.subTest(campo=campo):
                with self.assertRaises(ValidationError) as contexto:
                    Farmacia.objects.create(
                        codigo=f"F-{campo}",
                        nombre="Farmacia Fuera de Rango",
                        municipio=self.municipio,
                        direccion="Calle 11 #12",
                        latitud=latitud,
                        longitud=longitud,
                    )

                self.assertIn(campo, contexto.exception.message_dict)

    def test_la_fecha_de_registro_se_asigna_automaticamente(self):
        self.assertEqual(self.farmacia.fecha_registro, timezone.localdate())

    def test_se_puede_suspender_una_farmacia(self):
        self.farmacia.estado = Farmacia.Estado.SUSPENDIDA
        self.farmacia.save()

        self.farmacia.refresh_from_db()

        self.assertFalse(self.farmacia.activa)
        self.assertEqual(self.farmacia.estado, Farmacia.Estado.SUSPENDIDA)

    def test_no_se_puede_eliminar_un_municipio_con_farmacias(self):
        with self.assertRaises(ProtectedError):
            self.municipio.delete()

        self.assertTrue(Municipio.objects.filter(pk=self.municipio.pk).exists())

    def test_se_puede_eliminar_una_farmacia_sin_asignaciones(self):
        farmacia = Farmacia.objects.create(
            codigo="F-030",
            nombre="Farmacia Temporal",
            municipio=self.municipio,
            direccion="Calle 13 #14",
        )

        farmacia.delete()

        self.assertFalse(Farmacia.objects.filter(pk=farmacia.pk).exists())

    def test_no_se_puede_eliminar_una_farmacia_con_historial_cerrado(self):
        trabajador = User.objects.create_user(
            username="historial",
            email="historial@example.com",
            password="ClaveSegura-2026",
            role=User.Role.PHARMACY_WORKER,
        )
        asignacion = AsignacionFarmacia.objects.create(
            trabajador=trabajador,
            farmacia=self.farmacia,
            fecha_inicio=FECHA_INICIO,
        )
        asignacion.cerrar(date(2025, 2, 28))

        with self.assertRaises(ProtectedError):
            self.farmacia.delete()

        self.assertTrue(Farmacia.objects.filter(pk=self.farmacia.pk).exists())

    def test_las_asignaciones_conservan_su_farmacia(self):
        trabajador = User.objects.create_user(
            username="conserva",
            email="conserva@example.com",
            password="ClaveSegura-2026",
            role=User.Role.PHARMACY_WORKER,
        )
        asignacion = AsignacionFarmacia.objects.create(
            trabajador=trabajador,
            farmacia=self.farmacia,
            fecha_inicio=FECHA_INICIO,
        )

        self.farmacia.nombre = "Farmacia Central Renombrada"
        self.farmacia.save()

        asignacion.refresh_from_db()

        self.assertEqual(asignacion.farmacia_id, self.farmacia.pk)
        self.assertEqual(asignacion.farmacia, self.farmacia)
        self.assertEqual(self.farmacia.asignaciones.count(), 1)
