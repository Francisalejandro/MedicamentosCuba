"""Pruebas de regeneración de contraseñas temporales.

Se ejecutan con ``config.settings_tests`` (SQLite en memoria). No crean datos
permanentes ni conectan con PostgreSQL. Los superusuarios que aparecen aquí
existen solo dentro de la base temporal de pruebas.
"""

import re
from html import unescape
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import check_password, identify_hasher
from django.contrib.auth.password_validation import validate_password
from django.contrib.messages import get_messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.services import regenerar_contrasena_temporal
from apps.pharmacies.models import (
    AsignacionFarmacia,
    Farmacia,
    Municipio,
    Provincia,
)

User = get_user_model()

PASSWORD = "Clave-Inicial-2026!"


def crear_cuenta(username, rol=User.Role.CITIZEN, **extra):
    """Crea una cuenta de prueba con correo derivado del usuario."""
    return User.objects.create_user(
        username=username,
        email=f"{username}@example.com",
        password=PASSWORD,
        role=rol,
        **extra,
    )


def extraer_temporal(contenido):
    """Obtiene el valor mostrado en la pantalla de entrega de credenciales."""
    coincidencia = re.search(r'class="secret">([^<]+)</code>', contenido)
    return unescape(coincidencia.group(1)) if coincidencia else None


class BaseRegeneracionTests(TestCase):
    """Cuentas y farmacia compartidas por las pruebas de regeneración."""

    def setUp(self):
        self.admin = crear_cuenta("admin_regenerador", User.Role.ADMIN)
        self.otro_admin = crear_cuenta("admin_destino", User.Role.ADMIN)
        self.ciudadano = crear_cuenta("ciudadano_regeneracion")
        self.superusuario = User.objects.create_superuser(
            "super_regeneracion", "super_regeneracion@example.com", PASSWORD
        )

        provincia = Provincia.objects.create(
            codigo="23", nombre="La Habana"
        )
        municipio = Municipio.objects.create(
            codigo="2302", nombre="Plaza de la Revolución", provincia=provincia
        )
        self.farmacia = Farmacia.objects.create(
            codigo="FAR-REG-001",
            nombre="Farmacia Regeneración",
            municipio=municipio,
            direccion="Calle 1",
        )
        self.trabajador = crear_cuenta(
            "trabajador_regeneracion", User.Role.PHARMACY_WORKER
        )
        self.asignacion = AsignacionFarmacia.objects.create(
            trabajador=self.trabajador,
            farmacia=self.farmacia,
            fecha_inicio=timezone.localdate(),
        )

    def url(self, usuario):
        return reverse("admin_password_reset", args=[usuario.pk])


class ServicioDeRegeneracionTests(BaseRegeneracionTests):
    """Comprobaciones directas del servicio, sin pasar por la vista."""

    def test_regenera_trabajador_sin_tocar_rol_permisos_ni_asignacion(self):
        hash_anterior = self.trabajador.password

        actualizado, temporal = regenerar_contrasena_temporal(
            self.trabajador, ejecutor=self.admin
        )

        self.assertNotEqual(temporal, PASSWORD)
        validate_password(temporal)
        self.trabajador.refresh_from_db()
        self.assertNotEqual(self.trabajador.password, hash_anterior)
        self.assertNotEqual(self.trabajador.password, temporal)
        identify_hasher(self.trabajador.password)
        self.assertFalse(self.trabajador.check_password(PASSWORD))
        self.assertTrue(self.trabajador.check_password(temporal))
        self.assertTrue(self.trabajador.must_change_password)
        self.assertEqual(self.trabajador.role, User.Role.PHARMACY_WORKER)
        self.assertFalse(self.trabajador.is_staff)
        self.assertFalse(self.trabajador.is_superuser)
        self.assertEqual(
            self.trabajador.email, "trabajador_regeneracion@example.com"
        )
        self.asignacion.refresh_from_db()
        self.assertTrue(self.asignacion.activa)
        self.assertEqual(self.asignacion.farmacia, self.farmacia)
        self.assertEqual(
            AsignacionFarmacia.objects.de_trabajador(self.trabajador).count(), 1
        )
        self.assertEqual(actualizado.pk, self.trabajador.pk)

    def test_regenera_otro_administrador_sin_conceder_superusuario(self):
        _, temporal = regenerar_contrasena_temporal(
            self.otro_admin, ejecutor=self.admin
        )

        self.otro_admin.refresh_from_db()
        self.assertFalse(self.otro_admin.check_password(PASSWORD))
        self.assertTrue(self.otro_admin.check_password(temporal))
        self.assertTrue(self.otro_admin.must_change_password)
        self.assertEqual(self.otro_admin.role, User.Role.ADMIN)
        self.assertTrue(self.otro_admin.is_staff)
        self.assertFalse(self.otro_admin.is_superuser)

    def test_no_regenera_ciudadano(self):
        with self.assertRaises(PermissionDenied):
            regenerar_contrasena_temporal(self.ciudadano, ejecutor=self.admin)

        self.ciudadano.refresh_from_db()
        self.assertTrue(self.ciudadano.check_password(PASSWORD))
        self.assertFalse(self.ciudadano.must_change_password)

    def test_no_regenera_superusuario_tecnico(self):
        with self.assertRaises(PermissionDenied):
            regenerar_contrasena_temporal(
                self.superusuario, ejecutor=self.admin
            )

        self.superusuario.refresh_from_db()
        self.assertTrue(self.superusuario.check_password(PASSWORD))

    def test_un_administrador_no_regenera_su_propia_contraseña(self):
        with self.assertRaises(PermissionDenied):
            regenerar_contrasena_temporal(self.admin, ejecutor=self.admin)

        self.admin.refresh_from_db()
        self.assertTrue(self.admin.check_password(PASSWORD))

    def test_un_no_administrador_no_puede_regenerar(self):
        for ejecutor in (self.ciudadano, self.trabajador):
            with self.subTest(ejecutor=ejecutor.username):
                with self.assertRaises(PermissionDenied):
                    regenerar_contrasena_temporal(
                        self.otro_admin, ejecutor=ejecutor
                    )

        self.otro_admin.refresh_from_db()
        self.assertTrue(self.otro_admin.check_password(PASSWORD))

    def test_rechaza_cuenta_sin_guardar(self):
        usuario = User(username="sin_guardar", email="sin@example.com")

        with self.assertRaises(ValidationError):
            regenerar_contrasena_temporal(usuario, ejecutor=self.admin)

    def test_fallo_al_generar_la_contraseña_no_deja_cambios(self):
        with patch(
            "apps.accounts.services.generar_contrasena_temporal",
            side_effect=ValidationError("Fallo simulado."),
        ):
            with self.assertRaises(ValidationError):
                regenerar_contrasena_temporal(
                    self.trabajador, ejecutor=self.admin
                )

        self.trabajador.refresh_from_db()
        self.assertTrue(self.trabajador.check_password(PASSWORD))
        self.assertFalse(self.trabajador.must_change_password)

    def test_fallo_al_guardar_revierte_la_operacion(self):
        with patch(
            "apps.accounts.services.User.save",
            side_effect=RuntimeError("Fallo simulado al guardar."),
        ):
            with self.assertRaises(RuntimeError):
                regenerar_contrasena_temporal(
                    self.trabajador, ejecutor=self.admin
                )

        self.trabajador.refresh_from_db()
        self.assertTrue(self.trabajador.check_password(PASSWORD))
        self.assertFalse(self.trabajador.must_change_password)


class VistaDeRegeneracionTests(BaseRegeneracionTests):
    """Permisos, confirmación y entrega única desde el panel."""

    def setUp(self):
        super().setUp()
        self.client.force_login(self.admin)

    def test_ficha_ofrece_la_accion_solo_para_cuentas_permitidas(self):
        casos = (
            (self.trabajador, True),
            (self.otro_admin, True),
            (self.ciudadano, False),
            (self.superusuario, False),
            (self.admin, False),
        )

        for usuario, esperado in casos:
            with self.subTest(usuario=usuario.username):
                respuesta = self.client.get(
                    reverse("admin_user_detail", args=[usuario.pk])
                )
                contenido = respuesta.content.decode()
                self.assertEqual(respuesta.status_code, 200)
                self.assertEqual(
                    "Regenerar contraseña temporal" in contenido, esperado
                )

    def test_confirmacion_por_get_no_modifica_la_contraseña(self):
        respuesta = self.client.get(self.url(self.trabajador))

        self.assertEqual(respuesta.status_code, 200)
        contenido = respuesta.content.decode()
        self.assertIn("La contraseña actual dejará de funcionar", contenido)
        self.assertIn("se mostrará una sola vez", contenido)
        self.assertNotIn("password_temporal", contenido)
        self.trabajador.refresh_from_db()
        self.assertTrue(self.trabajador.check_password(PASSWORD))
        self.assertFalse(self.trabajador.must_change_password)

    def test_regeneracion_de_trabajador_muestra_la_contraseña_una_vez(self):
        respuesta = self.client.post(self.url(self.trabajador))

        contenido = respuesta.content.decode()
        temporal = extraer_temporal(contenido)
        self.assertEqual(respuesta.status_code, 200)
        self.assertIn("Contraseña regenerada", contenido)
        self.assertIn("Guarda esta contraseña ahora", contenido)
        self.assertIsNotNone(temporal)

        self.trabajador.refresh_from_db()
        self.assertFalse(self.trabajador.check_password(PASSWORD))
        self.assertTrue(self.trabajador.check_password(temporal))
        self.assertTrue(self.trabajador.must_change_password)
        self.assertIn("no-store", respuesta["Cache-Control"])
        self.assertNotIn(temporal, respuesta.wsgi_request.get_full_path())

        mensajes = [str(mensaje) for mensaje in get_messages(respuesta.wsgi_request)]
        self.assertFalse(any(temporal in mensaje for mensaje in mensajes))

        for url in (
            self.url(self.trabajador),
            reverse("admin_user_detail", args=[self.trabajador.pk]),
            reverse("admin_user_list"),
        ):
            with self.subTest(url=url):
                self.assertNotIn(temporal, self.client.get(url).content.decode())

    def test_regeneracion_de_administrador_mantiene_sus_permisos(self):
        respuesta = self.client.post(self.url(self.otro_admin))

        self.assertEqual(respuesta.status_code, 200)
        self.otro_admin.refresh_from_db()
        self.assertTrue(self.otro_admin.must_change_password)
        self.assertEqual(self.otro_admin.role, User.Role.ADMIN)
        self.assertTrue(self.otro_admin.is_staff)
        self.assertFalse(self.otro_admin.is_superuser)
        self.assertEqual(self.otro_admin.email, "admin_destino@example.com")

    def test_ciudadano_y_trabajador_no_pueden_regenerar(self):
        for usuario in (self.ciudadano, self.trabajador):
            with self.subTest(usuario=usuario.username):
                cliente = Client()
                cliente.force_login(usuario)

                self.assertEqual(
                    cliente.get(self.url(self.otro_admin)).status_code, 403
                )
                self.assertEqual(
                    cliente.post(self.url(self.otro_admin)).status_code, 403
                )

        self.otro_admin.refresh_from_db()
        self.assertTrue(self.otro_admin.check_password(PASSWORD))

    def test_no_se_puede_regenerar_un_superusuario_desde_la_vista(self):
        self.assertEqual(
            self.client.get(self.url(self.superusuario)).status_code, 403
        )
        self.assertEqual(
            self.client.post(self.url(self.superusuario)).status_code, 403
        )
        self.superusuario.refresh_from_db()
        self.assertTrue(self.superusuario.check_password(PASSWORD))

    def test_no_se_puede_regenerar_la_propia_cuenta_desde_la_vista(self):
        self.assertEqual(self.client.get(self.url(self.admin)).status_code, 403)
        self.assertEqual(self.client.post(self.url(self.admin)).status_code, 403)
        self.admin.refresh_from_db()
        self.assertTrue(self.admin.check_password(PASSWORD))

    def test_metodo_no_permitido(self):
        respuesta = self.client.put(self.url(self.trabajador))

        self.assertEqual(respuesta.status_code, 405)
        self.trabajador.refresh_from_db()
        self.assertTrue(self.trabajador.check_password(PASSWORD))

    def test_csrf_es_obligatorio(self):
        cliente = Client(enforce_csrf_checks=True)
        cliente.force_login(self.admin)

        respuesta = cliente.post(self.url(self.trabajador))

        self.assertEqual(respuesta.status_code, 403)
        self.trabajador.refresh_from_db()
        self.assertTrue(self.trabajador.check_password(PASSWORD))
        self.assertFalse(self.trabajador.must_change_password)

    def test_sesion_abierta_queda_invalidada_y_el_login_exige_el_cambio(self):
        cliente_trabajador = Client()
        cliente_trabajador.force_login(self.trabajador)
        self.assertEqual(
            cliente_trabajador.get(reverse("pharmacy_dashboard")).status_code, 200
        )

        respuesta_admin = self.client.post(self.url(self.trabajador))
        temporal = extraer_temporal(respuesta_admin.content.decode())
        self.assertIsNotNone(temporal)
        self.trabajador.refresh_from_db()
        self.assertTrue(self.trabajador.must_change_password)

        # Django invalida las sesiones porque el hash de la contraseña cambia.
        # No se ha modificado el sistema de sesiones ni se afirma lo contrario.
        self.assertRedirects(
            cliente_trabajador.get(reverse("pharmacy_dashboard")),
            f"{reverse('login')}?next={reverse('pharmacy_dashboard')}",
            fetch_redirect_response=False,
        )

        respuesta = cliente_trabajador.post(
            reverse("login"),
            {"username": self.trabajador.username, "password": temporal},
        )
        self.assertRedirects(respuesta, reverse("cambiar_contrasena"))

        respuesta = cliente_trabajador.post(
            reverse("cambiar_contrasena"),
            {
                "old_password": temporal,
                "new_password1": "Clave-Final-2026!Segura",
                "new_password2": "Clave-Final-2026!Segura",
            },
        )
        self.assertRedirects(respuesta, reverse("pharmacy_dashboard"))
        self.trabajador.refresh_from_db()
        self.assertFalse(self.trabajador.must_change_password)
        self.assertEqual(
            cliente_trabajador.get(reverse("pharmacy_dashboard")).status_code,
            200,
        )

    def test_middleware_bloquea_al_usuario_marcado_con_sesion_vigente(self):
        self.client.post(self.url(self.trabajador))
        self.trabajador.refresh_from_db()
        self.assertTrue(self.trabajador.must_change_password)

        cliente_trabajador = Client()
        cliente_trabajador.force_login(self.trabajador)

        self.assertRedirects(
            cliente_trabajador.get(reverse("pharmacy_dashboard")),
            reverse("cambiar_contrasena"),
        )
        self.assertEqual(
            cliente_trabajador.get(reverse("cambiar_contrasena")).status_code,
            200,
        )

    def test_nueva_contraseña_obliga_a_cambiar_en_el_primer_acceso(self):
        respuesta_admin = self.client.post(self.url(self.trabajador))
        temporal = extraer_temporal(respuesta_admin.content.decode())
        self.assertIsNotNone(temporal)
        self.trabajador.refresh_from_db()
        self.assertTrue(check_password(temporal, self.trabajador.password))
        self.assertTrue(self.trabajador.must_change_password)

        cliente = Client()
        respuesta = cliente.post(
            reverse("login"),
            {"username": self.trabajador.username, "password": temporal},
        )
        self.assertRedirects(respuesta, reverse("cambiar_contrasena"))
        self.assertRedirects(
            cliente.get(reverse("pharmacy_dashboard")),
            reverse("cambiar_contrasena"),
        )

        respuesta = cliente.post(
            reverse("cambiar_contrasena"),
            {
                "old_password": temporal,
                "new_password1": "Clave-Nueva-2026!Personal",
                "new_password2": "Clave-Nueva-2026!Personal",
            },
        )
        self.assertRedirects(respuesta, reverse("pharmacy_dashboard"))
        self.trabajador.refresh_from_db()
        self.assertFalse(self.trabajador.must_change_password)
        self.assertTrue(
            self.trabajador.check_password("Clave-Nueva-2026!Personal")
        )
        self.assertEqual(
            cliente.get(reverse("pharmacy_dashboard")).status_code, 200
        )
