"""Pruebas de gestión de usuarios y asignaciones desde la administración.

Se ejecutan con ``config.settings_tests`` (SQLite en memoria) y no crean datos
permanentes ni tocan PostgreSQL.
"""

from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import identify_hasher
from django.contrib.sessions.backends.db import SessionStore
from django.core.exceptions import ValidationError
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone
from django.utils.html import escape

from apps.pharmacies.models import (
    AsignacionFarmacia,
    Farmacia,
    Municipio,
    Provincia,
)
from apps.pharmacies.services import (
    asignar_trabajador,
    cerrar_asignacion,
    transferir_trabajador,
)

User = get_user_model()

PASSWORD = "Clave-Fuerte-2026!"


def crear_cuenta(username, rol=User.Role.CITIZEN, **extra):
    """Crea una cuenta de prueba con correo derivado del nombre de usuario."""
    return User.objects.create_user(
        username=username,
        email=f"{username}@example.com",
        password=PASSWORD,
        role=rol,
        **extra,
    )


class BaseGestionUsuariosTests(TestCase):
    def setUp(self):
        self.admin = crear_cuenta("admin_plataforma", User.Role.ADMIN)
        self.client.force_login(self.admin)

        self.provincia = Provincia.objects.create(
            codigo="23", nombre="La Habana"
        )
        self.municipio = Municipio.objects.create(
            codigo="2302",
            nombre="Plaza de la Revolución",
            provincia=self.provincia,
        )
        self.farmacia = Farmacia.objects.create(
            codigo="FAR-001",
            nombre="Farmacia Central",
            municipio=self.municipio,
            direccion="Calle 1",
        )
        self.farmacia_destino = Farmacia.objects.create(
            codigo="FAR-002",
            nombre="Farmacia Vedado",
            municipio=self.municipio,
            direccion="Calle 2",
        )
        self.farmacia_inactiva = Farmacia.objects.create(
            codigo="FAR-003",
            nombre="Farmacia Suspendida",
            municipio=self.municipio,
            direccion="Calle 3",
            estado=Farmacia.Estado.SUSPENDIDA,
        )

    def datos_trabajador(self, **cambios):
        datos = {
            "first_name": "Luisa",
            "last_name": "Martínez",
            "username": "luisa",
            "email": "Luisa.Martinez@Example.COM",
            "farmacia": self.farmacia.pk,
        }
        datos.update(cambios)
        return datos

    def datos_administrador(self, **cambios):
        datos = {
            "first_name": "Mario",
            "last_name": "Ruiz",
            "username": "mario",
            "email": "Mario.Ruiz@Example.COM",
        }
        datos.update(cambios)
        return datos


class ListadoYConsultaTests(BaseGestionUsuariosTests):
    def test_listado_muestra_datos_sin_contrasena(self):
        trabajador = crear_cuenta(
            "trabajador_lista", User.Role.PHARMACY_WORKER
        )
        trabajador.first_name = "Ana"
        trabajador.last_name = "Gómez"
        trabajador.save(update_fields=["first_name", "last_name"])

        respuesta = self.client.get(reverse("admin_user_list"))

        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "trabajador_lista")
        self.assertContains(respuesta, "trabajador_lista@example.com")
        self.assertContains(respuesta, "Trabajador de farmacia")
        self.assertNotContains(respuesta, PASSWORD)
        self.assertNotContains(respuesta, trabajador.password)
        self.assertContains(respuesta, reverse("admin_user_detail", args=[trabajador.pk]))

    def test_busqueda_por_nombre_usuario_y_correo(self):
        crear_cuenta("buscado", User.Role.CITIZEN)
        crear_cuenta("otro", User.Role.CITIZEN)

        for termino in ("busca", "buscado@example.com"):
            with self.subTest(termino=termino):
                respuesta = self.client.get(
                    reverse("admin_user_list"), {"q": termino}
                )
                self.assertContains(respuesta, "buscado")
                self.assertNotContains(respuesta, ">otro<")

    def test_filtros_por_rol_y_estado(self):
        trabajador = crear_cuenta("filtro_trabajador", User.Role.PHARMACY_WORKER)
        inactivo = crear_cuenta("filtro_inactivo", User.Role.CITIZEN)
        inactivo.is_active = False
        inactivo.save(update_fields=["is_active"])

        respuesta = self.client.get(reverse("admin_user_list"), {"rol": "pharmacy_worker"})
        self.assertContains(respuesta, trabajador.username)
        self.assertNotContains(respuesta, inactivo.username)

        respuesta = self.client.get(reverse("admin_user_list"), {"estado": "inactivos"})
        self.assertContains(respuesta, inactivo.username)
        self.assertNotContains(respuesta, trabajador.username)

    def test_ficha_de_trabajador_muestra_asignacion_e_historial(self):
        trabajador = crear_cuenta("ficha_trabajador", User.Role.PHARMACY_WORKER)
        AsignacionFarmacia.objects.create(
            trabajador=trabajador,
            farmacia=self.farmacia,
            fecha_inicio=timezone.localdate(),
        )

        respuesta = self.client.get(
            reverse("admin_user_detail", args=[trabajador.pk])
        )

        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "Farmacia Central")
        self.assertContains(respuesta, "FAR-001")
        self.assertContains(respuesta, "Historial de asignaciones")
        self.assertNotContains(respuesta, trabajador.password)

    def test_ficha_de_ciudadano_no_ofrece_cambio_de_rol(self):
        ciudadano = crear_cuenta("ciudadano_ficha", User.Role.CITIZEN)

        respuesta = self.client.get(
            reverse("admin_user_detail", args=[ciudadano.pk])
        )

        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "registro público")
        self.assertNotContains(respuesta, "name=\"role\"")
        self.assertNotContains(respuesta, "name=\"is_superuser\"")


class AccesoYProteccionTests(BaseGestionUsuariosTests):
    def test_anonimo_es_redirigido_al_login(self):
        self.client.logout()

        respuesta = self.client.get(reverse("admin_user_list"))

        self.assertEqual(respuesta.status_code, 302)
        self.assertIn(reverse("login"), respuesta["Location"])

    def test_ciudadano_no_accede_a_la_gestion(self):
        self.client.force_login(crear_cuenta("ciudadano", User.Role.CITIZEN))

        for url in (
            reverse("admin_user_list"),
            reverse("admin_worker_create"),
            reverse("admin_admin_create"),
            reverse("admin_user_detail", args=[self.admin.pk]),
        ):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 403)

    def test_trabajador_no_accede_a_la_gestion(self):
        self.client.force_login(
            crear_cuenta("trabajador", User.Role.PHARMACY_WORKER)
        )

        self.assertEqual(
            self.client.get(reverse("admin_user_list")).status_code, 403
        )
        self.assertEqual(
            self.client.get(reverse("admin_worker_create")).status_code, 403
        )

    def test_trabajador_no_cambia_el_estado_de_otra_cuenta(self):
        trabajador = crear_cuenta(
            "trabajador_estado_ajeno", User.Role.PHARMACY_WORKER
        )
        self.client.force_login(trabajador)

        respuesta = self.client.post(
            reverse("admin_user_toggle_active", args=[self.admin.pk])
        )

        self.assertEqual(respuesta.status_code, 403)
        self.admin.refresh_from_db()
        self.assertTrue(self.admin.is_active)

    def test_administrador_sin_staff_no_accede(self):
        administrador = crear_cuenta("admin_sin_staff", User.Role.ADMIN)
        User.objects.filter(pk=administrador.pk).update(is_staff=False)
        administrador.refresh_from_db()

        # Sesión manual para no pasar por ``last_login``, que resincronizaría
        # ``is_staff`` al guardar una cuenta con rol admin.
        sesion = SessionStore()
        sesion["_auth_user_id"] = str(administrador.pk)
        sesion["_auth_user_backend"] = "apps.accounts.backends.PlatformAdminBackend"
        sesion["_auth_user_hash"] = administrador.get_session_auth_hash()
        sesion.save()
        self.client.cookies[settings.SESSION_COOKIE_NAME] = sesion.session_key

        self.assertEqual(
            self.client.get(reverse("admin_user_list")).status_code, 403
        )


class CreacionDeTrabajadoresTests(BaseGestionUsuariosTests):
    def test_crear_trabajador_correcto(self):
        respuesta = self.client.post(
            reverse("admin_worker_create"), self.datos_trabajador()
        )

        self.assertEqual(respuesta.status_code, 200)
        self.assertTemplateUsed(respuesta, "accounts/credentials_once.html")
        trabajador = User.objects.get(username="luisa")
        self.assertEqual(trabajador.role, User.Role.PHARMACY_WORKER)
        self.assertFalse(trabajador.is_staff)
        self.assertFalse(trabajador.is_superuser)
        self.assertEqual(trabajador.email, "luisa.martinez@example.com")
        self.assertEqual(trabajador.first_name, "Luisa")
        self.assertEqual(trabajador.last_name, "Martínez")
        asignacion = AsignacionFarmacia.objects.get(trabajador=trabajador)
        self.assertEqual(asignacion.farmacia, self.farmacia)
        self.assertTrue(asignacion.activa)

    def test_contrasena_temporal_se_muestra_y_se_guarda_con_hash(self):
        respuesta = self.client.post(
            reverse("admin_worker_create"), self.datos_trabajador()
        )

        contrasena = respuesta.context["password_temporal"]
        trabajador = User.objects.get(username="luisa")
        self.assertGreaterEqual(len(contrasena), 12)
        self.assertNotEqual(trabajador.password, contrasena)
        self.assertNotIn(contrasena, trabajador.password)
        identify_hasher(trabajador.password)
        self.assertTrue(trabajador.check_password(contrasena))
        self.assertContains(respuesta, escape(contrasena))

    def test_contrasena_temporal_no_aparece_en_el_listado_posterior(self):
        respuesta = self.client.post(
            reverse("admin_worker_create"), self.datos_trabajador()
        )
        contrasena = respuesta.context["password_temporal"]

        listado = self.client.get(reverse("admin_user_list"))

        self.assertNotContains(listado, contrasena)

    def test_duplicados_de_usuario_o_correo_no_crean_cuenta(self):
        crear_cuenta("luisa", User.Role.CITIZEN)

        respuesta = self.client.post(
            reverse("admin_worker_create"), self.datos_trabajador()
        )

        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(User.objects.filter(username="luisa").count(), 1)
        self.assertIn("username", respuesta.context["form"].errors)

        respuesta = self.client.post(
            reverse("admin_worker_create"),
            self.datos_trabajador(
                username="otra_luisa",
                email="LUISA@EXAMPLE.COM",
            ),
        )
        self.assertEqual(respuesta.status_code, 200)
        self.assertIn("email", respuesta.context["form"].errors)
        self.assertFalse(User.objects.filter(username="otra_luisa").exists())

    def test_datos_obligatorios_vacios_no_crean_cuenta(self):
        respuesta = self.client.post(
            reverse("admin_worker_create"),
            {
                "first_name": "",
                "last_name": "",
                "username": "",
                "email": "",
                "farmacia": "",
            },
        )

        self.assertEqual(respuesta.status_code, 200)
        self.assertFalse(User.objects.filter(username="luisa").exists())
        self.assertTrue(respuesta.context["form"].errors)

    def test_farmacia_inactiva_es_rechazada(self):
        respuesta = self.client.post(
            reverse("admin_worker_create"),
            self.datos_trabajador(farmacia=self.farmacia_inactiva.pk),
        )

        self.assertEqual(respuesta.status_code, 200)
        self.assertIn("farmacia", respuesta.context["form"].errors)
        self.assertFalse(User.objects.filter(username="luisa").exists())

    def test_rol_e_indicadores_enviados_por_el_usuario_se_ignoran(self):
        respuesta = self.client.post(
            reverse("admin_worker_create"),
            {
                **self.datos_trabajador(),
                "role": User.Role.ADMIN,
                "is_staff": "on",
                "is_superuser": "on",
            },
        )

        self.assertEqual(respuesta.status_code, 200)
        trabajador = User.objects.get(username="luisa")
        self.assertEqual(trabajador.role, User.Role.PHARMACY_WORKER)
        self.assertFalse(trabajador.is_staff)
        self.assertFalse(trabajador.is_superuser)

    def test_si_falla_la_asignacion_no_queda_la_cuenta(self):
        with patch(
            "apps.accounts.services.AsignacionFarmacia.objects.create",
            side_effect=ValidationError("Fallo simulado de asignación."),
        ):
            respuesta = self.client.post(
                reverse("admin_worker_create"), self.datos_trabajador()
            )

        self.assertEqual(respuesta.status_code, 200)
        self.assertFalse(User.objects.filter(username="luisa").exists())
        self.assertFalse(AsignacionFarmacia.objects.exists())
        self.assertTrue(respuesta.context["form"].errors)

    def test_csrf_es_obligatorio_para_crear(self):
        cliente = Client(enforce_csrf_checks=True)
        cliente.force_login(self.admin)

        respuesta = cliente.post(
            reverse("admin_worker_create"), self.datos_trabajador()
        )

        self.assertEqual(respuesta.status_code, 403)
        self.assertFalse(User.objects.filter(username="luisa").exists())


class CreacionDeAdministradoresTests(BaseGestionUsuariosTests):
    def test_crear_administrador_correcto_sin_superusuario(self):
        respuesta = self.client.post(
            reverse("admin_admin_create"), self.datos_administrador()
        )

        self.assertEqual(respuesta.status_code, 200)
        self.assertTemplateUsed(respuesta, "accounts/credentials_once.html")
        administrador = User.objects.get(username="mario")
        self.assertEqual(administrador.role, User.Role.ADMIN)
        self.assertTrue(administrador.is_staff)
        self.assertFalse(administrador.is_superuser)
        self.assertFalse(
            AsignacionFarmacia.objects.filter(trabajador=administrador).exists()
        )
        contrasena = respuesta.context["password_temporal"]
        self.assertTrue(administrador.check_password(contrasena))
        self.assertNotIn(contrasena, administrador.password)

    def test_rol_manipulado_no_convierte_en_ciudadano(self):
        respuesta = self.client.post(
            reverse("admin_admin_create"),
            {
                **self.datos_administrador(),
                "role": User.Role.CITIZEN,
                "is_superuser": "on",
            },
        )

        self.assertEqual(respuesta.status_code, 200)
        administrador = User.objects.get(username="mario")
        self.assertEqual(administrador.role, User.Role.ADMIN)
        self.assertFalse(administrador.is_superuser)

    def test_ciudadano_no_puede_crear_administradores(self):
        self.client.force_login(crear_cuenta("ciudadano", User.Role.CITIZEN))

        respuesta = self.client.post(
            reverse("admin_admin_create"), self.datos_administrador()
        )

        self.assertEqual(respuesta.status_code, 403)
        self.assertFalse(User.objects.filter(username="mario").exists())

    def test_trabajador_no_puede_crear_administradores(self):
        self.client.force_login(
            crear_cuenta("trabajador", User.Role.PHARMACY_WORKER)
        )

        respuesta = self.client.post(
            reverse("admin_admin_create"), self.datos_administrador()
        )

        self.assertEqual(respuesta.status_code, 403)
        self.assertFalse(User.objects.filter(username="mario").exists())


class AsignacionesTests(BaseGestionUsuariosTests):
    def setUp(self):
        super().setUp()
        self.trabajador = crear_cuenta(
            "trabajador_asignaciones", User.Role.PHARMACY_WORKER
        )

    def test_asignacion_inicial_correcta(self):
        respuesta = self.client.post(
            reverse("admin_worker_assignment", args=[self.trabajador.pk]),
            {"farmacia": self.farmacia.pk},
        )

        self.assertRedirects(
            respuesta,
            reverse("admin_user_detail", args=[self.trabajador.pk]),
        )
        asignacion = AsignacionFarmacia.objects.get(trabajador=self.trabajador)
        self.assertEqual(asignacion.farmacia, self.farmacia)
        self.assertTrue(asignacion.activa)

    def test_farmacia_inactiva_es_rechazada(self):
        respuesta = self.client.post(
            reverse("admin_worker_assignment", args=[self.trabajador.pk]),
            {"farmacia": self.farmacia_inactiva.pk},
        )

        self.assertEqual(respuesta.status_code, 200)
        self.assertIn("farmacia", respuesta.context["form"].errors)
        self.assertFalse(
            AsignacionFarmacia.objects.filter(trabajador=self.trabajador).exists()
        )

    def test_trabajador_inactivo_no_recibe_asignacion(self):
        self.trabajador.is_active = False
        self.trabajador.save(update_fields=["is_active"])

        with self.assertRaises(ValidationError):
            asignar_trabajador(
                self.trabajador, self.farmacia, self.admin
            )

        self.assertFalse(
            AsignacionFarmacia.objects.filter(trabajador=self.trabajador).exists()
        )

    def test_no_se_permiten_dos_asignaciones_activas(self):
        AsignacionFarmacia.objects.create(
            trabajador=self.trabajador,
            farmacia=self.farmacia,
            fecha_inicio=timezone.localdate(),
        )

        with self.assertRaises(ValidationError):
            asignar_trabajador(
                self.trabajador, self.farmacia_destino, self.admin
            )

        self.assertEqual(
            AsignacionFarmacia.objects.activas()
            .filter(trabajador=self.trabajador)
            .count(),
            1,
        )

    def test_transferencia_conserva_el_historial(self):
        AsignacionFarmacia.objects.create(
            trabajador=self.trabajador,
            farmacia=self.farmacia,
            fecha_inicio=timezone.localdate(),
        )

        respuesta = self.client.post(
            reverse("admin_worker_assignment", args=[self.trabajador.pk]),
            {"farmacia": self.farmacia_destino.pk},
        )

        self.assertRedirects(
            respuesta,
            reverse("admin_user_detail", args=[self.trabajador.pk]),
        )
        historial = AsignacionFarmacia.objects.de_trabajador(self.trabajador)
        self.assertEqual(historial.count(), 2)
        anterior = historial.get(farmacia=self.farmacia)
        nueva = historial.get(farmacia=self.farmacia_destino)
        self.assertFalse(anterior.activa)
        self.assertTrue(nueva.activa)
        self.assertEqual(anterior.fecha_fin, nueva.fecha_inicio)

    def test_no_se_transfiere_a_la_misma_farmacia(self):
        AsignacionFarmacia.objects.create(
            trabajador=self.trabajador,
            farmacia=self.farmacia,
            fecha_inicio=timezone.localdate(),
        )

        respuesta = self.client.post(
            reverse("admin_worker_assignment", args=[self.trabajador.pk]),
            {"farmacia": self.farmacia.pk},
        )

        self.assertEqual(respuesta.status_code, 200)
        self.assertIn("farmacia", respuesta.context["form"].errors)
        self.assertEqual(
            AsignacionFarmacia.objects.de_trabajador(self.trabajador).count(), 1
        )
        self.assertEqual(
            AsignacionFarmacia.objects.activa_de(self.trabajador).farmacia,
            self.farmacia,
        )

    def test_cierre_de_asignacion_conserva_el_registro(self):
        asignacion = AsignacionFarmacia.objects.create(
            trabajador=self.trabajador,
            farmacia=self.farmacia,
            fecha_inicio=timezone.localdate(),
        )

        respuesta = self.client.post(
            reverse(
                "admin_assignment_close",
                args=[self.trabajador.pk, asignacion.pk],
            )
        )

        self.assertRedirects(
            respuesta,
            reverse("admin_user_detail", args=[self.trabajador.pk]),
        )
        asignacion.refresh_from_db()
        self.assertFalse(asignacion.activa)
        self.assertEqual(
            AsignacionFarmacia.objects.de_trabajador(self.trabajador).count(), 1
        )

    def test_identificador_de_asignacion_ajena_devuelve_404(self):
        otro = crear_cuenta("otro_trabajador", User.Role.PHARMACY_WORKER)
        asignacion_ajena = AsignacionFarmacia.objects.create(
            trabajador=otro,
            farmacia=self.farmacia,
            fecha_inicio=timezone.localdate(),
        )

        respuesta = self.client.post(
            reverse(
                "admin_assignment_close",
                args=[self.trabajador.pk, asignacion_ajena.pk],
            )
        )

        self.assertEqual(respuesta.status_code, 404)
        asignacion_ajena.refresh_from_db()
        self.assertTrue(asignacion_ajena.activa)

    def test_asignacion_de_ciudadano_devuelve_404(self):
        ciudadano = crear_cuenta("ciudadano_asignacion", User.Role.CITIZEN)

        respuesta = self.client.get(
            reverse("admin_worker_assignment", args=[ciudadano.pk])
        )

        self.assertEqual(respuesta.status_code, 404)

    def test_cerrar_asignacion_por_get_no_modifica_datos(self):
        asignacion = AsignacionFarmacia.objects.create(
            trabajador=self.trabajador,
            farmacia=self.farmacia,
            fecha_inicio=timezone.localdate(),
        )

        respuesta = self.client.get(
            reverse(
                "admin_assignment_close",
                args=[self.trabajador.pk, asignacion.pk],
            )
        )

        self.assertEqual(respuesta.status_code, 200)
        asignacion.refresh_from_db()
        self.assertTrue(asignacion.activa)

    def test_cerrar_asignacion_sin_post_no_esta_permitido_desde_servicio(self):
        asignacion = AsignacionFarmacia.objects.create(
            trabajador=self.trabajador,
            farmacia=self.farmacia,
            fecha_inicio=timezone.localdate(),
        )
        asignacion.cerrar()

        with self.assertRaises(ValidationError):
            cerrar_asignacion(asignacion, self.admin)

    def test_transferencia_es_atomica_ante_un_error(self):
        AsignacionFarmacia.objects.create(
            trabajador=self.trabajador,
            farmacia=self.farmacia,
            fecha_inicio=timezone.localdate(),
        )

        with patch(
            "apps.pharmacies.services.AsignacionFarmacia.objects.create",
            side_effect=ValidationError("Fallo simulado de transferencia."),
        ):
            with self.assertRaises(ValidationError):
                transferir_trabajador(
                    self.trabajador, self.farmacia_destino, self.admin
                )

        activa = AsignacionFarmacia.objects.activa_de(self.trabajador)
        self.assertIsNotNone(activa)
        self.assertEqual(activa.farmacia, self.farmacia)
        self.assertEqual(
            AsignacionFarmacia.objects.de_trabajador(self.trabajador).count(), 1
        )

    def test_csrf_es_obligatorio_para_asignar(self):
        cliente = Client(enforce_csrf_checks=True)
        cliente.force_login(self.admin)

        respuesta = cliente.post(
            reverse("admin_worker_assignment", args=[self.trabajador.pk]),
            {"farmacia": self.farmacia.pk},
        )

        self.assertEqual(respuesta.status_code, 403)
        self.assertFalse(
            AsignacionFarmacia.objects.filter(trabajador=self.trabajador).exists()
        )


class ActivacionYDesactivacionTests(BaseGestionUsuariosTests):
    def setUp(self):
        super().setUp()
        self.trabajador = crear_cuenta(
            "trabajador_estado", User.Role.PHARMACY_WORKER
        )
        self.asignacion = AsignacionFarmacia.objects.create(
            trabajador=self.trabajador,
            farmacia=self.farmacia,
            fecha_inicio=timezone.localdate(),
        )

    def test_desactivar_trabajador_cierra_sus_asignaciones(self):
        respuesta = self.client.post(
            reverse("admin_user_toggle_active", args=[self.trabajador.pk])
        )

        self.assertRedirects(
            respuesta,
            reverse("admin_user_detail", args=[self.trabajador.pk]),
        )
        self.trabajador.refresh_from_db()
        self.assertFalse(self.trabajador.is_active)
        self.asignacion.refresh_from_db()
        self.assertFalse(self.asignacion.activa)
        self.assertEqual(
            AsignacionFarmacia.objects.de_trabajador(self.trabajador).count(), 1
        )

    def test_activar_cuenta_desactivada(self):
        self.trabajador.is_active = False
        self.trabajador.save(update_fields=["is_active"])

        respuesta = self.client.post(
            reverse("admin_user_toggle_active", args=[self.trabajador.pk])
        )

        self.assertRedirects(
            respuesta,
            reverse("admin_user_detail", args=[self.trabajador.pk]),
        )
        self.trabajador.refresh_from_db()
        self.assertTrue(self.trabajador.is_active)

    def test_confirmacion_por_get_no_cambia_el_estado(self):
        respuesta = self.client.get(
            reverse("admin_user_toggle_active", args=[self.trabajador.pk])
        )

        self.assertEqual(respuesta.status_code, 200)
        self.trabajador.refresh_from_db()
        self.assertTrue(self.trabajador.is_active)
        self.asignacion.refresh_from_db()
        self.assertTrue(self.asignacion.activa)

    def test_csrf_es_obligatorio_para_cambiar_el_estado(self):
        cliente = Client(enforce_csrf_checks=True)
        cliente.force_login(self.admin)

        respuesta = cliente.post(
            reverse("admin_user_toggle_active", args=[self.trabajador.pk])
        )

        self.assertEqual(respuesta.status_code, 403)
        self.trabajador.refresh_from_db()
        self.assertTrue(self.trabajador.is_active)
        self.asignacion.refresh_from_db()
        self.assertTrue(self.asignacion.activa)

    def test_campos_de_rol_manipulados_en_operaciones_de_estado_se_ignoran(self):
        respuesta = self.client.post(
            reverse("admin_user_toggle_active", args=[self.trabajador.pk]),
            {
                "role": User.Role.ADMIN,
                "is_staff": "on",
                "is_superuser": "on",
            },
        )

        self.assertRedirects(
            respuesta,
            reverse("admin_user_detail", args=[self.trabajador.pk]),
        )
        self.trabajador.refresh_from_db()
        self.assertEqual(self.trabajador.role, User.Role.PHARMACY_WORKER)
        self.assertFalse(self.trabajador.is_staff)
        self.assertFalse(self.trabajador.is_superuser)

    def test_administrador_no_puede_desactivar_su_propia_cuenta(self):
        respuesta = self.client.post(
            reverse("admin_user_toggle_active", args=[self.admin.pk])
        )

        self.assertRedirects(
            respuesta,
            reverse("admin_user_detail", args=[self.admin.pk]),
        )
        self.admin.refresh_from_db()
        self.assertTrue(self.admin.is_active)

    def test_no_se_puede_desactivar_a_un_superusuario(self):
        superusuario = User.objects.create_superuser(
            username="superusuario_tecnico",
            email="superusuario@example.com",
            password=PASSWORD,
        )

        respuesta = self.client.post(
            reverse("admin_user_toggle_active", args=[superusuario.pk])
        )

        self.assertRedirects(
            respuesta,
            reverse("admin_user_detail", args=[superusuario.pk]),
        )
        superusuario.refresh_from_db()
        self.assertTrue(superusuario.is_active)
