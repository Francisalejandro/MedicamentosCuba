"""Pruebas del cambio obligatorio de contraseña.

Se ejecutan con ``config.settings_tests`` (SQLite en memoria y ``syncdb``).
No crean datos permanentes ni conectan con PostgreSQL.
"""

from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import identify_hasher
from django.test import Client, TestCase
from django.urls import reverse

from apps.accounts.services import crear_administrador, crear_trabajador
from apps.pharmacies.models import (
    AsignacionFarmacia,
    Farmacia,
    Municipio,
    Provincia,
)

User = get_user_model()

PASSWORD = "Clave-Inicial-2026!"
NUEVA_CONTRASENA = "Nueva-Clave-2026!Segura"


def crear_usuario(username, rol=User.Role.CITIZEN, **extra):
    """Crea una cuenta de prueba con correo derivado del usuario."""
    return User.objects.create_user(
        username=username,
        email=f"{username}@example.com",
        password=PASSWORD,
        role=rol,
        **extra,
    )


def crear_marcado(username, rol):
    """Crea una cuenta que debe cambiar la contraseña en el primer acceso."""
    return crear_usuario(username, rol, must_change_password=True)


class BaseServiciosTests(TestCase):
    """Cuentas de administración y farmacias para probar los servicios."""

    def setUp(self):
        self.ejecutor = crear_usuario("admin_ejecutor", User.Role.ADMIN)
        provincia = Provincia.objects.create(
            codigo="23", nombre="La Habana"
        )
        municipio = Municipio.objects.create(
            codigo="2303", nombre="Centro Habana", provincia=provincia
        )
        self.farmacia = Farmacia.objects.create(
            codigo="FAR-PWD-001",
            nombre="Farmacia Prueba Password",
            municipio=municipio,
            direccion="Calle 10",
        )


class MarcaEnCreacionTests(BaseServiciosTests):
    """Comprueba el valor de la marca según el origen de la cuenta."""

    def test_campo_existe_con_valor_predeterminado_false(self):
        campo = User._meta.get_field("must_change_password")

        self.assertFalse(campo.default)
        self.assertFalse(campo.null)
        self.assertFalse(User(username="sin_guardar").must_change_password)

    def test_create_user_deja_la_marca_en_false(self):
        usuario = crear_usuario("existente")

        usuario.refresh_from_db()
        self.assertFalse(usuario.must_change_password)

    def test_create_citizen_fuerza_la_marca_en_false(self):
        usuario = User.objects.create_citizen(
            "ciudadano_publico",
            "ciudadano_publico@example.com",
            PASSWORD,
            must_change_password=True,
        )

        usuario.refresh_from_db()
        self.assertFalse(usuario.must_change_password)
        self.assertEqual(usuario.role, User.Role.CITIZEN)

    def test_registro_publico_no_exige_cambio(self):
        respuesta = self.client.post(
            reverse("register"),
            {
                "username": "registrado",
                "first_name": "Ana",
                "last_name": "Pérez",
                "email": "registrado@example.com",
                "password1": "Registro-2026!Seguro",
                "password2": "Registro-2026!Seguro",
            },
        )

        self.assertRedirects(respuesta, reverse("citizen_dashboard"))
        usuario = User.objects.get(username="registrado")
        self.assertFalse(usuario.must_change_password)

    def test_crear_trabajador_marca_la_cuenta_y_guarda_el_hash(self):
        trabajador, temporal = crear_trabajador(
            username="trabajador_temporal",
            email="trabajador_temporal@example.com",
            first_name="Luis",
            last_name="Gómez",
            farmacia=self.farmacia,
            ejecutor=self.ejecutor,
        )

        trabajador.refresh_from_db()
        self.assertTrue(trabajador.must_change_password)
        self.assertEqual(trabajador.role, User.Role.PHARMACY_WORKER)
        self.assertTrue(trabajador.check_password(temporal))
        self.assertNotEqual(trabajador.password, temporal)
        identify_hasher(trabajador.password)
        self.assertTrue(
            AsignacionFarmacia.objects.activa_de(trabajador) is not None
        )

    def test_crear_administrador_marca_la_cuenta_y_guarda_el_hash(self):
        administrador, temporal = crear_administrador(
            username="admin_temporal",
            email="admin_temporal@example.com",
            first_name="Mario",
            last_name="Ruiz",
            ejecutor=self.ejecutor,
        )

        administrador.refresh_from_db()
        self.assertTrue(administrador.must_change_password)
        self.assertEqual(administrador.role, User.Role.ADMIN)
        self.assertTrue(administrador.is_staff)
        self.assertFalse(administrador.is_superuser)
        self.assertTrue(administrador.check_password(temporal))
        self.assertNotEqual(administrador.password, temporal)
        identify_hasher(administrador.password)


class PrimerAccesoYBloqueoTests(BaseServiciosTests):
    """El login y el middleware obligan a cambiar la contraseña temporal."""

    def setUp(self):
        super().setUp()
        self.trabajador, self.temporal = crear_trabajador(
            username="trabajador_login",
            email="trabajador_login@example.com",
            first_name="Ana",
            last_name="Díaz",
            farmacia=self.farmacia,
            ejecutor=self.ejecutor,
        )
        self.client = Client()

    def iniciar_sesion(self, usuario, contrasena, next_url=None):
        datos = {"username": usuario.username, "password": contrasena}
        if next_url:
            datos["next"] = next_url
        return self.client.post(reverse("login"), datos)

    def test_login_con_contrasena_temporal_redirige_al_cambio(self):
        respuesta = self.iniciar_sesion(self.trabajador, self.temporal)

        self.assertRedirects(respuesta, reverse("cambiar_contrasena"))
        self.assertEqual(
            int(self.client.session["_auth_user_id"]), self.trabajador.pk
        )

    def test_next_se_ignora_mientras_exista_la_marca(self):
        respuesta = self.iniciar_sesion(
            self.trabajador, self.temporal, reverse("pharmacy_dashboard")
        )

        self.assertRedirects(respuesta, reverse("cambiar_contrasena"))

    def test_cuenta_autenticada_que_visita_login_va_al_cambio(self):
        self.iniciar_sesion(self.trabajador, self.temporal)

        respuesta = self.client.get(reverse("login"))

        self.assertRedirects(respuesta, reverse("cambiar_contrasena"))

    def test_pantalla_de_cambio_es_accesible_y_no_muestra_la_contrasena(self):
        self.iniciar_sesion(self.trabajador, self.temporal)

        respuesta = self.client.get(reverse("cambiar_contrasena"))

        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "Cambia tu contraseña")
        self.assertContains(respuesta, "Contraseña actual")
        self.assertNotContains(respuesta, self.temporal)
        self.assertNotContains(respuesta, self.trabajador.password)

    def test_panel_del_trabajador_queda_bloqueado(self):
        self.iniciar_sesion(self.trabajador, self.temporal)

        respuesta = self.client.get(reverse("pharmacy_dashboard"))

        self.assertRedirects(respuesta, reverse("cambiar_contrasena"))

    def test_secciones_del_trabajador_quedan_bloqueadas(self):
        self.iniciar_sesion(self.trabajador, self.temporal)

        respuesta = self.client.get(
            reverse("pharmacy_section", args=["existencias"])
        )

        self.assertRedirects(respuesta, reverse("cambiar_contrasena"))

    def test_panel_del_ciudadano_queda_bloqueado(self):
        ciudadano = crear_marcado("ciudadano_temporal", User.Role.CITIZEN)
        self.iniciar_sesion(ciudadano, PASSWORD)

        respuesta = self.client.get(reverse("citizen_dashboard"))

        self.assertRedirects(respuesta, reverse("cambiar_contrasena"))

    def test_panel_de_administracion_queda_bloqueado(self):
        administrador = crear_marcado("admin_marcado", User.Role.ADMIN)
        self.iniciar_sesion(administrador, PASSWORD)

        respuesta = self.client.get(reverse("admin_dashboard"))

        self.assertRedirects(respuesta, reverse("cambiar_contrasena"))

    def test_gestion_de_usuarios_queda_bloqueada(self):
        administrador = crear_marcado("admin_gestion", User.Role.ADMIN)
        self.iniciar_sesion(administrador, PASSWORD)

        respuesta = self.client.get(reverse("admin_user_list"))

        self.assertRedirects(respuesta, reverse("cambiar_contrasena"))

    def test_rutas_publicas_no_quedan_bloqueadas_para_anonimos(self):
        self.assertEqual(self.client.get(reverse("login")).status_code, 200)
        self.assertEqual(self.client.get(reverse("register")).status_code, 200)
        self.assertEqual(self.client.get(reverse("home")).status_code, 200)

    def test_cierre_de_sesion_esta_permitido(self):
        self.iniciar_sesion(self.trabajador, self.temporal)

        respuesta = self.client.post(reverse("logout"))

        self.assertRedirects(
            respuesta, reverse("home"), fetch_redirect_response=False
        )
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_recursos_estaticos_no_son_redirigidos(self):
        self.iniciar_sesion(self.trabajador, self.temporal)

        respuesta = self.client.get("/static/css/main.css")

        self.assertIn(respuesta.status_code, (200, 404))
        self.assertNotIn("cambiar-contrasena", respuesta.get("Location", ""))

    def test_usuario_sin_marca_conserva_el_comportamiento_anterior(self):
        trabajador = crear_usuario("trabajador_normal", User.Role.PHARMACY_WORKER)
        self.client.force_login(trabajador)

        respuesta = self.client.get(reverse("pharmacy_dashboard"))

        self.assertEqual(respuesta.status_code, 200)

    def test_administrador_tecnico_sin_marca_no_es_afectado(self):
        administrador = crear_usuario("admin_sin_marca", User.Role.ADMIN)
        self.client.force_login(administrador)

        respuesta = self.client.get(reverse("admin:index"))

        self.assertEqual(respuesta.status_code, 200)

    def test_login_de_cuenta_sin_marca_mantiene_la_redireccion_por_rol(self):
        respondedor = crear_usuario("admin_normal", User.Role.ADMIN)

        respuesta = self.iniciar_sesion(respondedor, PASSWORD)

        self.assertRedirects(respuesta, reverse("admin_dashboard"))


class CambioDeContrasenaTests(TestCase):
    """Validación, guardado y conservación de la sesión al cambiar la clave."""

    def setUp(self):
        self.usuario = crear_marcado(
            "trabajador_cambio", User.Role.PHARMACY_WORKER
        )
        self.client.force_login(self.usuario)

    def datos(self, **cambios):
        datos = {
            "old_password": PASSWORD,
            "new_password1": NUEVA_CONTRASENA,
            "new_password2": NUEVA_CONTRASENA,
        }
        datos.update(cambios)
        return datos

    def test_formulario_valida_la_contrasena_actual(self):
        respuesta = self.client.post(
            reverse("cambiar_contrasena"),
            self.datos(old_password="Clave-Equivocada-2026!"),
        )

        self.assertEqual(respuesta.status_code, 200)
        self.assertIn("old_password", respuesta.context["form"].errors)
        self.usuario.refresh_from_db()
        self.assertTrue(self.usuario.must_change_password)
        self.assertTrue(self.usuario.check_password(PASSWORD))

    def test_formulario_rechaza_contrasenas_nuevas_distintas(self):
        respuesta = self.client.post(
            reverse("cambiar_contrasena"),
            self.datos(new_password2="Otra-Clave-2026!Distinta"),
        )

        self.assertEqual(respuesta.status_code, 200)
        self.assertIn("new_password2", respuesta.context["form"].errors)
        self.usuario.refresh_from_db()
        self.assertTrue(self.usuario.must_change_password)

    def test_formulario_rechaza_una_contrasena_debil(self):
        respuesta = self.client.post(
            reverse("cambiar_contrasena"),
            self.datos(new_password1="abc", new_password2="abc"),
        )

        self.assertEqual(respuesta.status_code, 200)
        self.assertIn("new_password2", respuesta.context["form"].errors)
        self.usuario.refresh_from_db()
        self.assertTrue(self.usuario.must_change_password)

    def test_formulario_rechaza_la_misma_contrasena_que_la_actual(self):
        respuesta = self.client.post(
            reverse("cambiar_contrasena"),
            self.datos(new_password1=PASSWORD, new_password2=PASSWORD),
        )

        self.assertEqual(respuesta.status_code, 200)
        self.assertIn("new_password1", respuesta.context["form"].errors)
        self.usuario.refresh_from_db()
        self.assertTrue(self.usuario.must_change_password)
        self.assertTrue(self.usuario.check_password(PASSWORD))

    def test_cambio_correcto_actualiza_la_marca_y_el_hash(self):
        respuesta = self.client.post(
            reverse("cambiar_contrasena"), self.datos()
        )

        self.assertRedirects(respuesta, reverse("pharmacy_dashboard"))
        self.usuario.refresh_from_db()
        self.assertFalse(self.usuario.must_change_password)
        self.assertTrue(self.usuario.check_password(NUEVA_CONTRASENA))
        self.assertFalse(self.usuario.check_password(PASSWORD))
        self.assertNotEqual(self.usuario.password, NUEVA_CONTRASENA)
        identify_hasher(self.usuario.password)

    def test_la_sesion_permanece_después_del_cambio(self):
        self.client.post(reverse("cambiar_contrasena"), self.datos())

        self.assertIn("_auth_user_id", self.client.session)
        self.assertEqual(
            int(self.client.session["_auth_user_id"]), self.usuario.pk
        )
        self.assertEqual(
            self.client.get(reverse("pharmacy_dashboard")).status_code, 200
        )

    def test_el_cambio_no_expone_la_contrasena_en_la_respuesta(self):
        respuesta = self.client.post(
            reverse("cambiar_contrasena"), self.datos(), follow=True
        )

        self.assertEqual(respuesta.status_code, 200)
        self.assertNotContains(respuesta, NUEVA_CONTRASENA)
        self.assertNotContains(respuesta, PASSWORD)
        self.usuario.refresh_from_db()
        self.assertNotContains(respuesta, self.usuario.password)

    def test_csrf_es_obligatorio_para_cambiar_la_contrasena(self):
        cliente = Client(enforce_csrf_checks=True)
        cliente.force_login(self.usuario)

        respuesta = cliente.post(
            reverse("cambiar_contrasena"), self.datos()
        )

        self.assertEqual(respuesta.status_code, 403)
        self.usuario.refresh_from_db()
        self.assertTrue(self.usuario.must_change_password)
        self.assertTrue(self.usuario.check_password(PASSWORD))

    def test_usuario_sin_marca_tambiene_puede_actualizar_su_contrasena(self):
        self.usuario.must_change_password = False
        self.usuario.save(update_fields=["must_change_password"])

        respuesta = self.client.post(
            reverse("cambiar_contrasena"), self.datos()
        )

        self.assertRedirects(respuesta, reverse("pharmacy_dashboard"))
        self.usuario.refresh_from_db()
        self.assertTrue(self.usuario.check_password(NUEVA_CONTRASENA))
