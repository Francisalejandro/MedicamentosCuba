"""Pruebas de registro, autenticación, cierre de sesión y paneles por rol.

Se ejecutan con ``config.settings_tests`` (SQLite en memoria). No crean datos
permanentes ni tocan PostgreSQL.
"""

from datetime import timedelta
from unittest.mock import Mock, patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import identify_hasher
from django.contrib.sessions.backends.db import SessionStore
from django.db import IntegrityError
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from apps.pharmacies.models import (
    AsignacionFarmacia,
    Farmacia,
    Municipio,
    Provincia,
)

User = get_user_model()

PASSWORD = "Clave-Fuerte-2026!"
DATOS_REGISTRO = {
    "username": "ana",
    "first_name": "Ana",
    "last_name": "Pérez",
    "email": "Ana.Perez@Example.COM",
    "password1": PASSWORD,
    "password2": PASSWORD,
}


def crear_usuario(username="ciudadano", rol=User.Role.CITIZEN, **extra):
    """Crea una cuenta de prueba con correo derivado del nombre de usuario."""
    return User.objects.create_user(
        username=username,
        email=f"{username}@example.com",
        password=PASSWORD,
        role=rol,
        **extra,
    )


def _codigos_sinteticos(codigo):
    """Códigos de prueba estables derivados del código de la farmacia.

    Las pruebas no cargan el catálogo CoDPA: usan códigos sintéticos para que
    cada provincia y municipio creado en un mismo caso sea único.
    """
    sufijo = "".join(caracter for caracter in codigo if caracter.isdigit())[-2:]
    sufijo = sufijo.zfill(2)
    return sufijo, f"{sufijo}01"


def crear_farmacia(
    codigo="F-TEST-01",
    nombre="Farmacia de Prueba",
    estado=Farmacia.Estado.ACTIVA,
):
    """Crea territorio y farmacia con datos únicos a partir del código."""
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
        nombre=nombre,
        municipio=municipio,
        direccion="Calle de Prueba 1",
        estado=estado,
    )


class RegistroDeCiudadanosTests(TestCase):
    def test_registro_correcto_crea_ciudadano(self):
        respuesta = self.client.post(reverse("register"), DATOS_REGISTRO)

        self.assertRedirects(respuesta, reverse("citizen_dashboard"))
        usuario = User.objects.get(username="ana")
        self.assertEqual(usuario.role, User.Role.CITIZEN)
        self.assertFalse(usuario.is_staff)
        self.assertFalse(usuario.is_superuser)
        self.assertEqual(usuario.email, "ana.perez@example.com")
        self.assertEqual(usuario.first_name, "Ana")
        self.assertEqual(usuario.last_name, "Pérez")
        self.assertTrue(usuario.check_password(PASSWORD))

    def test_contrasena_se_almacena_con_hash(self):
        self.client.post(reverse("register"), DATOS_REGISTRO)

        usuario = User.objects.get(username="ana")
        self.assertNotEqual(usuario.password, PASSWORD)
        self.assertNotIn(PASSWORD, usuario.password)
        identify_hasher(usuario.password)
        self.assertTrue(usuario.check_password(PASSWORD))

    def test_contrasenas_diferentes_no_crean_cuenta(self):
        datos = {**DATOS_REGISTRO, "password2": "Otra-Clave-2026!"}

        respuesta = self.client.post(reverse("register"), datos)

        self.assertEqual(respuesta.status_code, 200)
        self.assertFalse(User.objects.exists())
        self.assertTrue(respuesta.context["form"].errors)

    def test_correo_duplicado_no_crea_cuenta(self):
        User.objects.create_user(
            username="existente",
            email="ana@example.com",
            password=PASSWORD,
        )
        datos = {
            **DATOS_REGISTRO,
            "email": "ANA@EXAMPLE.COM",
        }

        respuesta = self.client.post(reverse("register"), datos)

        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(User.objects.count(), 1)
        self.assertIn("email", respuesta.context["form"].errors)
        self.assertContains(
            respuesta, "Ya existe una cuenta con este correo electrónico."
        )

    def test_nombre_de_usuario_duplicado_no_crea_cuenta(self):
        crear_usuario("ana")
        datos = {**DATOS_REGISTRO, "email": "otra@example.com"}

        respuesta = self.client.post(reverse("register"), datos)

        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(User.objects.count(), 1)
        self.assertIn("username", respuesta.context["form"].errors)

    def test_intento_de_registrar_un_administrador_crea_un_ciudadano(self):
        datos = {
            **DATOS_REGISTRO,
            "role": User.Role.ADMIN,
            "is_staff": "on",
            "is_superuser": "on",
        }

        respuesta = self.client.post(reverse("register"), datos)

        self.assertRedirects(respuesta, reverse("citizen_dashboard"))
        usuario = User.objects.get(username="ana")
        self.assertEqual(usuario.role, User.Role.CITIZEN)
        self.assertFalse(usuario.is_staff)
        self.assertFalse(usuario.is_superuser)

    def test_intento_de_registrar_un_trabajador_crea_un_ciudadano(self):
        datos = {**DATOS_REGISTRO, "role": User.Role.PHARMACY_WORKER}

        respuesta = self.client.post(reverse("register"), datos)

        self.assertRedirects(respuesta, reverse("citizen_dashboard"))
        usuario = User.objects.get(username="ana")
        self.assertEqual(usuario.role, User.Role.CITIZEN)
        self.assertFalse(usuario.is_staff)

    def test_registro_exige_nombre_y_apellidos(self):
        datos = {**DATOS_REGISTRO, "first_name": "", "last_name": ""}

        respuesta = self.client.post(reverse("register"), datos)

        self.assertEqual(respuesta.status_code, 200)
        errores = respuesta.context["form"].errors
        self.assertIn("first_name", errores)
        self.assertIn("last_name", errores)
        self.assertFalse(User.objects.exists())

    @patch(
        "apps.accounts.views.User.objects.create_citizen",
        side_effect=IntegrityError("conflicto de unicidad"),
    )
    def test_conflicto_de_unicidad_al_guardar_muestra_mensaje(self, _mock):
        respuesta = self.client.post(reverse("register"), DATOS_REGISTRO)

        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(
            respuesta,
            "No se pudo crear la cuenta. Es posible que el nombre de usuario "
            "o el correo electrónico ya estén registrados.",
        )
        self.assertFalse(User.objects.exists())


class InicioYFinDeSesionTests(TestCase):
    def setUp(self):
        self.ciudadano = crear_usuario("ciudadano")
        self.trabajador = crear_usuario(
            "trabajador", User.Role.PHARMACY_WORKER
        )
        self.admin = crear_usuario("admin", User.Role.ADMIN)

    def test_login_ciudadano_redirige_a_su_panel(self):
        respuesta = self.client.post(
            reverse("login"),
            {"username": "ciudadano", "password": PASSWORD},
        )

        self.assertRedirects(respuesta, reverse("citizen_dashboard"))
        self.assertEqual(
            int(self.client.session["_auth_user_id"]), self.ciudadano.pk
        )

    def test_login_trabajador_redirige_a_su_panel(self):
        respuesta = self.client.post(
            reverse("login"),
            {"username": "trabajador", "password": PASSWORD},
        )

        self.assertRedirects(respuesta, reverse("pharmacy_dashboard"))

    def test_login_administrador_redirige_a_su_panel(self):
        respuesta = self.client.post(
            reverse("login"),
            {"username": "admin", "password": PASSWORD},
        )

        self.assertRedirects(respuesta, reverse("admin_dashboard"))

    def test_login_con_correo_electronico(self):
        respuesta = self.client.post(
            reverse("login"),
            {
                "username": "CIUDADANO@example.com",
                "password": PASSWORD,
            },
        )

        self.assertRedirects(respuesta, reverse("citizen_dashboard"))

    def test_un_nombre_de_usuario_con_arroba_tiene_prioridad_sobre_el_correo(self):
        usuario = User.objects.create_user(
            username="raro@example.com",
            email="raro-otro@example.com",
            password=PASSWORD,
        )
        User.objects.create_user(
            username="otro",
            email="raro@example.com",
            password=PASSWORD,
        )

        respuesta = self.client.post(
            reverse("login"),
            {"username": "raro@example.com", "password": PASSWORD},
        )

        self.assertRedirects(respuesta, reverse("citizen_dashboard"))
        self.assertEqual(
            int(self.client.session["_auth_user_id"]), usuario.pk
        )

    def test_credenciales_incorrectas_no_inician_sesion(self):
        respuesta = self.client.post(
            reverse("login"),
            {"username": "ciudadano", "password": "incorrecta"},
        )

        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(
            respuesta,
            "Nombre de usuario o contraseña incorrectos.",
        )
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_usuario_inactivo_no_puede_iniciar_sesion(self):
        self.ciudadano.is_active = False
        self.ciudadano.save(update_fields=["is_active"])

        respuesta = self.client.post(
            reverse("login"),
            {"username": "ciudadano", "password": PASSWORD},
        )

        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(
            respuesta,
            "Nombre de usuario o contraseña incorrectos.",
        )
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_login_autenticado_redirige_sin_mostrar_formulario(self):
        self.client.force_login(self.admin)

        respuesta = self.client.get(reverse("login"))

        self.assertRedirects(respuesta, reverse("admin_dashboard"))

    def test_next_seguro_se_respeta(self):
        destino = reverse("citizen_section", args=["perfil"])

        respuesta = self.client.post(
            reverse("login"),
            {
                "username": "ciudadano",
                "password": PASSWORD,
                "next": destino,
            },
        )

        self.assertRedirects(respuesta, destino)

    def test_next_externo_se_ignora(self):
        respuesta = self.client.post(
            reverse("login"),
            {
                "username": "ciudadano",
                "password": PASSWORD,
                "next": "https://sitio-externo.example/robar",
            },
        )

        self.assertRedirects(respuesta, reverse("citizen_dashboard"))

    def test_cierre_de_sesion_por_post(self):
        self.client.force_login(self.ciudadano)

        respuesta = self.client.post(reverse("logout"))

        self.assertRedirects(
            respuesta, reverse("home"), fetch_redirect_response=False
        )
        self.assertNotIn("_auth_user_id", self.client.session)
        self.assertContains(
            self.client.get(reverse("home")),
            "Has cerrado sesión correctamente.",
        )

    def test_cierre_de_sesion_por_get_no_esta_permitido(self):
        self.client.force_login(self.ciudadano)

        respuesta = self.client.get(reverse("logout"))

        self.assertEqual(respuesta.status_code, 405)
        self.assertIn("_auth_user_id", self.client.session)


class ProteccionCsrfTests(TestCase):
    def setUp(self):
        self.client = Client(enforce_csrf_checks=True)
        self.usuario = crear_usuario("ciudadano")

    def test_login_sin_token_csrf_es_rechazado(self):
        respuesta = self.client.post(
            reverse("login"),
            {"username": "ciudadano", "password": PASSWORD},
        )

        self.assertEqual(respuesta.status_code, 403)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_registro_sin_token_csrf_es_rechazado(self):
        respuesta = self.client.post(reverse("register"), DATOS_REGISTRO)

        self.assertEqual(respuesta.status_code, 403)
        self.assertEqual(User.objects.count(), 1)
        self.assertFalse(User.objects.filter(username="ana").exists())

    def test_logout_sin_token_csrf_es_rechazado(self):
        self.client.force_login(self.usuario)

        respuesta = self.client.post(reverse("logout"))

        self.assertEqual(respuesta.status_code, 403)
        self.assertIn("_auth_user_id", self.client.session)

    def test_login_con_token_csrf_funciona(self):
        self.client.get(reverse("login"))
        token = self.client.cookies["csrftoken"].value

        respuesta = self.client.post(
            reverse("login"),
            {
                "username": "ciudadano",
                "password": PASSWORD,
                "csrfmiddlewaretoken": token,
            },
        )

        self.assertRedirects(respuesta, reverse("citizen_dashboard"))


class PanelesYPermisosTests(TestCase):
    def setUp(self):
        self.ciudadano = crear_usuario("ciudadano")
        self.trabajador = crear_usuario(
            "trabajador", User.Role.PHARMACY_WORKER
        )
        self.admin = crear_usuario("admin", User.Role.ADMIN)

    def test_paneles_requieren_sesion(self):
        for url in (
            reverse("citizen_dashboard"),
            reverse("pharmacy_dashboard"),
            reverse("admin_dashboard"),
        ):
            with self.subTest(url=url):
                respuesta = self.client.get(url)
                self.assertRedirects(
                    respuesta, f"{reverse('login')}?next={url}"
                )

    def test_cada_rol_accede_a_su_panel(self):
        for usuario, url in (
            (self.ciudadano, reverse("citizen_dashboard")),
            (self.trabajador, reverse("pharmacy_dashboard")),
            (self.admin, reverse("admin_dashboard")),
        ):
            with self.subTest(rol=usuario.role):
                self.client.force_login(usuario)
                respuesta = self.client.get(url)
                self.assertEqual(respuesta.status_code, 200)
                self.client.logout()

    def test_un_rol_no_accede_al_panel_de_otro(self):
        combinaciones = (
            (self.ciudadano, reverse("pharmacy_dashboard")),
            (self.ciudadano, reverse("admin_dashboard")),
            (self.trabajador, reverse("citizen_dashboard")),
            (self.trabajador, reverse("admin_dashboard")),
            (self.admin, reverse("citizen_dashboard")),
            (self.admin, reverse("pharmacy_dashboard")),
        )
        for usuario, url in combinaciones:
            with self.subTest(rol=usuario.role, url=url):
                self.client.force_login(usuario)
                respuesta = self.client.get(url)
                self.assertEqual(respuesta.status_code, 403)
                self.assertContains(
                    respuesta,
                    "No puedes acceder a esta sección",
                    status_code=403,
                )
                self.client.logout()

    def test_administrador_sin_staff_no_accede_a_administracion(self):
        User.objects.filter(pk=self.admin.pk).update(is_staff=False)
        self.admin.refresh_from_db()

        # Se crea la sesión directamente para no pasar por el guardado de
        # ``last_login``, que resincronizaría ``is_staff`` por el rol admin.
        sesion = SessionStore()
        sesion["_auth_user_id"] = str(self.admin.pk)
        sesion["_auth_user_backend"] = "apps.accounts.backends.PlatformAdminBackend"
        sesion["_auth_user_hash"] = self.admin.get_session_auth_hash()
        sesion.save()
        self.client.cookies[settings.SESSION_COOKIE_NAME] = sesion.session_key

        respuesta = self.client.get(reverse("admin_dashboard"))

        self.assertEqual(respuesta.status_code, 403)

    def test_usuario_desactivado_pierde_la_sesion(self):
        self.client.force_login(self.ciudadano)
        User.objects.filter(pk=self.ciudadano.pk).update(is_active=False)

        respuesta = self.client.get(reverse("citizen_dashboard"))

        self.assertRedirects(
            respuesta,
            f"{reverse('login')}?next={reverse('citizen_dashboard')}",
        )

    def test_trabajador_sin_asignacion_ve_aviso(self):
        self.client.force_login(self.trabajador)

        respuesta = self.client.get(reverse("pharmacy_dashboard"))

        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "No tienes una asignación activa.")

    def test_trabajador_con_asignacion_ve_su_farmacia(self):
        provincia = Provincia.objects.create(
            codigo="23", nombre="La Habana"
        )
        municipio = Municipio.objects.create(
            codigo="2302",
            nombre="Plaza de la Revolución",
            provincia=provincia,
        )
        farmacia = Farmacia.objects.create(
            codigo="F-TEST-01",
            nombre="Farmacia de Prueba",
            municipio=municipio,
            direccion="Calle de Prueba 1",
        )
        AsignacionFarmacia.objects.create(
            trabajador=self.trabajador,
            farmacia=farmacia,
            fecha_inicio=timezone.localdate(),
        )
        self.client.force_login(self.trabajador)

        respuesta = self.client.get(reverse("pharmacy_dashboard"))

        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "Farmacia de Prueba")
        self.assertContains(respuesta, "F-TEST-01")

    def test_secciones_iniciales_respetan_el_rol(self):
        # El trabajador de este caso no tiene asignación: además del rol, la
        # sección exige una asignación vigente, por eso recibe 403. El acceso
        # con asignación vigente se comprueba en
        # ``AsignacionVigentePanelesTests``.
        casos = (
            (self.ciudadano, "citizen_section", "medicamentos", 200),
            (self.trabajador, "pharmacy_section", "existencias", 403),
            (self.admin, "admin_section", "usuarios", 200),
            (self.ciudadano, "admin_section", "usuarios", 403),
            (self.trabajador, "citizen_section", "medicamentos", 403),
            (self.admin, "pharmacy_section", "existencias", 403),
        )
        for usuario, nombre_ruta, seccion, esperado in casos:
            with self.subTest(rol=usuario.role, seccion=seccion):
                self.client.force_login(usuario)
                respuesta = self.client.get(
                    reverse(nombre_ruta, args=[seccion])
                )
                self.assertEqual(respuesta.status_code, esperado)
                self.client.logout()

    def test_seccion_inexistente_devuelve_404(self):
        self.client.force_login(self.ciudadano)

        respuesta = self.client.get(
            reverse("citizen_section", args=["no-existe"])
        )

        self.assertEqual(respuesta.status_code, 404)

    def test_seccion_requiere_sesion(self):
        url = reverse("citizen_section", args=["perfil"])

        respuesta = self.client.get(url)

        self.assertRedirects(respuesta, f"{reverse('login')}?next={url}")


class AsignacionVigentePanelesTests(TestCase):
    """El dashboard y las secciones respetan el estado de la asignación."""

    def setUp(self):
        self.trabajador = crear_usuario(
            "trabajador_asignado", User.Role.PHARMACY_WORKER
        )
        self.otro_trabajador = crear_usuario(
            "trabajador_ajeno", User.Role.PHARMACY_WORKER
        )
        self.ciudadano = crear_usuario("ciudadano_asignacion")
        self.admin = crear_usuario("admin_asignacion", User.Role.ADMIN)
        self.farmacia = crear_farmacia()

    def _asignar(self, trabajador=None, farmacia=None, inicio=None):
        return AsignacionFarmacia.objects.create(
            trabajador=trabajador or self.trabajador,
            farmacia=farmacia or self.farmacia,
            fecha_inicio=inicio or timezone.localdate(),
        )

    def _comprobar_secciones_denegadas(self):
        for seccion in ("existencias", "movimientos"):
            with self.subTest(seccion=seccion):
                respuesta = self.client.get(
                    reverse("pharmacy_section", args=[seccion])
                )
                self.assertEqual(respuesta.status_code, 403)

    def test_asignacion_vigente_accede_al_dashboard_y_a_las_secciones(self):
        self._asignar()
        self.client.force_login(self.trabajador)

        respuesta = self.client.get(reverse("pharmacy_dashboard"))

        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "Farmacia de Prueba")
        self.assertContains(respuesta, "F-TEST-01")
        self.assertNotContains(respuesta, "No tienes una asignación activa.")
        for seccion in ("existencias", "movimientos"):
            with self.subTest(seccion=seccion):
                respuesta = self.client.get(
                    reverse("pharmacy_section", args=[seccion])
                )
                self.assertEqual(respuesta.status_code, 200)

    def test_sin_asignacion_no_accede_a_las_secciones(self):
        self.client.force_login(self.trabajador)

        respuesta = self.client.get(reverse("pharmacy_dashboard"))

        self.assertContains(respuesta, "No tienes una asignación activa.")
        self._comprobar_secciones_denegadas()

    def test_asignacion_futura_no_concede_acceso(self):
        self._asignar(inicio=timezone.localdate() + timedelta(days=3))
        self.client.force_login(self.trabajador)

        respuesta = self.client.get(reverse("pharmacy_dashboard"))

        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "Tu asignación todavía no está vigente.")
        self.assertContains(respuesta, "Farmacia de Prueba")
        self._comprobar_secciones_denegadas()

    def test_asignacion_cerrada_no_concede_acceso(self):
        asignacion = self._asignar()
        asignacion.cerrar()
        self.client.force_login(self.trabajador)

        respuesta = self.client.get(reverse("pharmacy_dashboard"))

        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "Tu asignación está cerrada.")
        self._comprobar_secciones_denegadas()

    def test_farmacia_suspendida_no_concede_acceso_operativo(self):
        self._asignar()
        Farmacia.objects.filter(pk=self.farmacia.pk).update(
            estado=Farmacia.Estado.SUSPENDIDA
        )
        self.client.force_login(self.trabajador)

        respuesta = self.client.get(reverse("pharmacy_dashboard"))

        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "está suspendida")
        self._comprobar_secciones_denegadas()

    def test_asignacion_de_otro_trabajador_no_concede_acceso(self):
        self._asignar(trabajador=self.otro_trabajador)
        self.client.force_login(self.trabajador)

        respuesta = self.client.get(reverse("pharmacy_dashboard"))

        self.assertContains(respuesta, "No tienes una asignación activa.")
        self._comprobar_secciones_denegadas()

    def test_asignaciones_multiples_no_conceden_acceso(self):
        # Se simulan dos asignaciones abiertas, dato que la restricción de base
        # de datos debería impedir. La resolución no debe elegir una farmacia.
        with patch(
            "apps.pharmacies.services._asignaciones_abiertas",
            return_value=[Mock(pk=1), Mock(pk=2)],
        ):
            self.client.force_login(self.trabajador)

            respuesta = self.client.get(reverse("pharmacy_dashboard"))

            self.assertContains(
                respuesta, "No se pudo determinar tu farmacia asignada."
            )
            self._comprobar_secciones_denegadas()

    def test_trabajador_inactivo_no_accede(self):
        self._asignar()
        User.objects.filter(pk=self.trabajador.pk).update(is_active=False)
        self.client.force_login(self.trabajador)

        respuesta = self.client.get(reverse("pharmacy_dashboard"))

        self.assertRedirects(
            respuesta,
            f"{reverse('login')}?next={reverse('pharmacy_dashboard')}",
        )

    def test_ciudadano_y_administrador_reciben_403_en_las_secciones(self):
        for usuario in (self.ciudadano, self.admin):
            with self.subTest(rol=usuario.role):
                self.client.force_login(usuario)
                self._comprobar_secciones_denegadas()
                self.client.logout()


class InterfazPublicaTests(TestCase):
    def test_portada_publica(self):
        respuesta = self.client.get(reverse("home"))

        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "MedicamentosCuba")
        self.assertContains(respuesta, "Crear una cuenta")

    def test_pantalla_de_login_propia(self):
        respuesta = self.client.get(reverse("login"))

        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "Accede a tu cuenta")
        self.assertContains(respuesta, "Iniciar sesión")
        self.assertContains(respuesta, "Crear una cuenta")
        self.assertContains(respuesta, "csrfmiddlewaretoken")

    def test_pantalla_de_registro_incluye_los_campos(self):
        respuesta = self.client.get(reverse("register"))

        self.assertEqual(respuesta.status_code, 200)
        for campo in (
            "username",
            "first_name",
            "last_name",
            "email",
            "password1",
            "password2",
        ):
            with self.subTest(campo=campo):
                self.assertContains(respuesta, f'name="{campo}"')
