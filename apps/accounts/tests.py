"""Pruebas del modelo de usuario personalizado.

Todas las pruebas son ``SimpleTestCase``: no acceden a la base de datos y, por
tanto, pueden ejecutarse antes de crear la primera migración. La unicidad del
correo a nivel de base de datos y el flujo completo de autenticación contra
tablas reales se comprobarán después de la primera migración (ver el informe).
"""

from unittest import mock

from django.conf import settings
from django.contrib import admin
from django.contrib.auth import authenticate, get_user_model
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
from django.contrib.auth.hashers import identify_hasher
from django.contrib.auth.models import AbstractUser
from django.core.exceptions import ValidationError
from django.test import SimpleTestCase

from apps.accounts.admin import UserAdmin
from apps.accounts.backends import PLATFORM_ADMIN_APPS, PlatformAdminBackend
from apps.accounts.forms import UserChangeForm, UserCreationForm
from apps.accounts.models import User, UserManager

PASSWORD = "ClaveSegura-2026"


class ModeloDeUsuarioTests(SimpleTestCase):
    """Comprueba la configuración del modelo."""

    def test_auth_user_model_apunta_al_modelo_personalizado(self):
        self.assertEqual(settings.AUTH_USER_MODEL, "accounts.User")
        self.assertIs(get_user_model(), User)
        self.assertEqual(User._meta.label_lower, "accounts.user")

    def test_hereda_de_abstract_user(self):
        self.assertTrue(issubclass(User, AbstractUser))

    def test_conserva_los_campos_de_autenticacion(self):
        for nombre in (
            "password",
            "last_login",
            "is_superuser",
            "is_staff",
            "is_active",
            "groups",
            "user_permissions",
        ):
            with self.subTest(campo=nombre):
                self.assertIsNotNone(User._meta.get_field(nombre))

        self.assertEqual(User.USERNAME_FIELD, "username")
        self.assertEqual(User.REQUIRED_FIELDS, ["email"])
        self.assertEqual(User.EMAIL_FIELD, "email")

    def test_email_obligatorio_y_unico(self):
        campo = User._meta.get_field("email")

        self.assertTrue(campo.unique)
        self.assertFalse(campo.blank)
        self.assertFalse(campo.null)

    def test_email_vacio_no_es_valido(self):
        usuario = User(username="ana", email="")

        with self.assertRaises(ValidationError) as contexto:
            usuario.full_clean(validate_unique=False)

        self.assertIn("email", contexto.exception.message_dict)

    def test_email_se_normaliza_a_minusculas(self):
        usuario = User(username="ana", email="  Ana.Perez@Example.COM  ")

        usuario.clean()

        self.assertEqual(usuario.email, "ana.perez@example.com")

    @mock.patch("django.db.models.Model.save")
    def test_guardar_normaliza_el_email(self, guardado_simulado):
        usuario = User(username="ana", email="ANA@Example.COM")

        usuario.save()

        self.assertEqual(usuario.email, "ana@example.com")
        self.assertTrue(guardado_simulado.called)


class RolesTests(SimpleTestCase):
    """Comprueba los roles disponibles y el rol predeterminado."""

    def test_roles_disponibles(self):
        self.assertEqual(
            [valor for valor, _ in User.Role.choices],
            ["citizen", "pharmacy_worker", "admin"],
        )

        etiquetas = {valor: str(etiqueta) for valor, etiqueta in User.Role.choices}
        self.assertEqual(etiquetas["citizen"], "Ciudadano")
        self.assertEqual(etiquetas["pharmacy_worker"], "Trabajador de farmacia")
        self.assertEqual(etiquetas["admin"], "Administrador")

    def test_rol_predeterminado_es_ciudadano(self):
        campo = User._meta.get_field("role")

        self.assertEqual(campo.default, User.Role.CITIZEN)
        self.assertEqual(User(username="ana").role, User.Role.CITIZEN)

    def test_el_campo_rol_admite_los_valores_definidos(self):
        campo = User._meta.get_field("role")
        valores = {valor for valor, _ in campo.choices}

        self.assertEqual(valores, {"citizen", "pharmacy_worker", "admin"})
        self.assertGreaterEqual(campo.max_length, max(len(v) for v in valores))

    def test_propiedades_de_rol(self):
        self.assertTrue(User(role=User.Role.CITIZEN).is_citizen)
        self.assertFalse(User(role=User.Role.CITIZEN).is_pharmacy_worker)

        self.assertTrue(User(role=User.Role.PHARMACY_WORKER).is_pharmacy_worker)
        self.assertFalse(User(role=User.Role.PHARMACY_WORKER).is_platform_admin)

        self.assertTrue(User(role=User.Role.ADMIN).is_platform_admin)

    def test_el_rol_no_depende_de_is_superuser(self):
        self.assertFalse(
            User(role=User.Role.CITIZEN, is_superuser=True).is_platform_admin
        )
        self.assertTrue(User(role=User.Role.ADMIN, is_superuser=False).is_platform_admin)


class PermisosAdministrativosTests(SimpleTestCase):
    """Comprueba la separación entre rol, is_staff e is_superuser."""

    def test_cuenta_nueva_no_tiene_permisos_administrativos(self):
        usuario = User(username="ana", email="ana@example.com")

        self.assertEqual(usuario.role, User.Role.CITIZEN)
        self.assertFalse(usuario.is_staff)
        self.assertFalse(usuario.is_superuser)
        self.assertFalse(usuario.has_admin_access)

    @mock.patch("django.db.models.Model.save")
    def test_ciudadano_no_conserva_is_staff(self, guardado_simulado):
        usuario = User(username="ana", email="ana@example.com", is_staff=True)

        usuario.save()

        self.assertFalse(usuario.is_staff)
        self.assertFalse(usuario.has_admin_access)

    @mock.patch("django.db.models.Model.save")
    def test_trabajador_no_conserva_is_staff(self, guardado_simulado):
        usuario = User(
            username="trabajador",
            email="trabajador@example.com",
            role=User.Role.PHARMACY_WORKER,
            is_staff=True,
        )

        usuario.save()

        self.assertFalse(usuario.is_staff)
        self.assertFalse(usuario.has_admin_access)

    @mock.patch("django.db.models.Model.save")
    def test_rol_admin_activa_is_staff_sin_superusuario(self, guardado_simulado):
        usuario = User(
            username="gestor",
            email="gestor@example.com",
            role=User.Role.ADMIN,
        )

        usuario.save()

        self.assertTrue(usuario.is_platform_admin)
        self.assertTrue(usuario.is_staff)
        self.assertFalse(usuario.is_superuser)
        self.assertTrue(usuario.has_admin_access)

    @mock.patch("django.db.models.Model.save")
    def test_superusuario_se_guarda_como_administrador(self, guardado_simulado):
        usuario = User(
            username="root",
            email="root@example.com",
            role=User.Role.CITIZEN,
            is_superuser=True,
        )

        usuario.save()

        self.assertEqual(usuario.role, User.Role.ADMIN)
        self.assertTrue(usuario.is_staff)
        self.assertTrue(usuario.is_superuser)

    def test_has_admin_access_requiere_cuenta_activa(self):
        self.assertTrue(User(is_staff=True, is_active=True).has_admin_access)
        self.assertFalse(User(is_staff=True, is_active=False).has_admin_access)
        self.assertFalse(User(is_staff=False, is_active=True).has_admin_access)

    @mock.patch("django.db.models.Model.save")
    def test_save_con_update_fields_mantiene_la_coherencia(self, guardado_simulado):
        usuario = User(
            username="gestor",
            email="gestor@example.com",
            role=User.Role.ADMIN,
        )

        usuario.save(update_fields=["role"])

        campos_guardados = guardado_simulado.call_args.kwargs["update_fields"]
        self.assertEqual(campos_guardados, {"role", "is_staff"})

    def test_no_permite_cambiar_el_rol_con_asignacion_activa(self):
        usuario = User(
            pk=10,
            username="trabajador",
            email="trabajador@example.com",
            role=User.Role.ADMIN,
        )
        usuario._state.adding = False
        consulta_rol = mock.MagicMock()
        consulta_rol.values_list.return_value.first.return_value = (
            User.Role.PHARMACY_WORKER
        )
        consulta_asignaciones = mock.MagicMock()
        consulta_asignaciones.exists.return_value = True

        with (
            mock.patch.object(
                User._default_manager, "filter", return_value=consulta_rol
            ),
            mock.patch(
                "apps.pharmacies.models.AsignacionFarmacia.objects.filter",
                return_value=consulta_asignaciones,
            ),
        ):
            with self.assertRaises(ValidationError) as contexto:
                usuario.clean()

        self.assertIn("role", contexto.exception.message_dict)

    def test_permite_cambiar_el_rol_sin_asignacion_activa(self):
        usuario = User(
            pk=10,
            username="trabajador",
            email="trabajador@example.com",
            role=User.Role.ADMIN,
        )
        usuario._state.adding = False
        consulta_rol = mock.MagicMock()
        consulta_rol.values_list.return_value.first.return_value = (
            User.Role.PHARMACY_WORKER
        )
        consulta_asignaciones = mock.MagicMock()
        consulta_asignaciones.exists.return_value = False

        with (
            mock.patch.object(
                User._default_manager, "filter", return_value=consulta_rol
            ),
            mock.patch(
                "apps.pharmacies.models.AsignacionFarmacia.objects.filter",
                return_value=consulta_asignaciones,
            ),
        ):
            usuario.clean()

    def test_no_consulta_asignaciones_si_el_rol_no_cambia(self):
        usuario = User(
            pk=10,
            username="trabajador",
            email="trabajador@example.com",
            role=User.Role.PHARMACY_WORKER,
        )
        usuario._state.adding = False
        consulta_rol = mock.MagicMock()
        consulta_rol.values_list.return_value.first.return_value = (
            User.Role.PHARMACY_WORKER
        )

        with (
            mock.patch.object(
                User._default_manager, "filter", return_value=consulta_rol
            ),
            mock.patch(
                "apps.pharmacies.models.AsignacionFarmacia.objects.filter",
                side_effect=AssertionError("No debe consultar asignaciones"),
            ),
        ):
            usuario.clean()


class PermisosDelAdministradorDePlataformaTests(SimpleTestCase):
    """Comprueba la autorización del administrador sin superusuario."""

    def setUp(self):
        self.backend = PlatformAdminBackend()
        self.administrador = User(
            username="gestor",
            email="gestor@example.com",
            role=User.Role.ADMIN,
            is_staff=True,
        )
        self.ciudadano = User(username="ana", email="ana@example.com")
        self.trabajador = User(
            username="trabajador",
            email="trabajador@example.com",
            role=User.Role.PHARMACY_WORKER,
        )

    def test_administrador_es_admin_sin_superusuario(self):
        self.assertTrue(self.administrador.is_platform_admin)
        self.assertTrue(self.administrador.is_staff)
        self.assertFalse(self.administrador.is_superuser)
        self.assertTrue(self.administrador.has_admin_access)

    def test_backend_configurado(self):
        self.assertEqual(
            settings.AUTHENTICATION_BACKENDS,
            ["apps.accounts.backends.PlatformAdminBackend"],
        )

    def test_administrador_tiene_permisos_de_los_modulos_gestionados(self):
        for app_label in PLATFORM_ADMIN_APPS:
            with self.subTest(app=app_label):
                self.assertTrue(
                    self.backend.has_module_perms(self.administrador, app_label)
                )

        self.assertTrue(
            self.backend.has_perm(self.administrador, "accounts.add_user")
        )
        self.assertTrue(
            self.backend.has_perm(self.administrador, "accounts.change_user")
        )

    def test_administrador_mantiene_escritura_en_otras_aplicaciones(self):
        """La restricción de solo lectura afecta únicamente a inventory."""

        for permiso in (
            "accounts.add_user",
            "pharmacies.add_farmacia",
            "pharmacies.change_asignacionfarmacia",
            "medicines.add_medicamento",
            "medicines.change_solicitudmedicamento",
        ):
            with self.subTest(permiso=permiso):
                self.assertTrue(self.backend.has_perm(self.administrador, permiso))

    def test_administrador_puede_gestionar_cuentas_de_trabajadores(self):
        for permiso in (
            "accounts.add_user",
            "accounts.view_user",
            "accounts.change_user",
        ):
            with self.subTest(permiso=permiso):
                self.assertTrue(self.backend.has_perm(self.administrador, permiso))

    def test_administrador_no_recibe_permisos_de_otros_modulos(self):
        self.assertFalse(self.backend.has_module_perms(self.administrador, "auth"))
        self.assertFalse(self.backend.has_module_perms(self.administrador, "admin"))

    def test_ciudadano_y_trabajador_no_tienen_permisos_administrativos(self):
        for usuario in (self.ciudadano, self.trabajador):
            with self.subTest(rol=usuario.role):
                self.assertFalse(self.backend.has_module_perms(usuario, "accounts"))
                self.assertFalse(self.backend.has_module_perms(usuario, "pharmacies"))
                self.assertFalse(
                    self.backend.has_perm(usuario, "accounts.add_user")
                )

    def test_rol_admin_sin_staff_no_recibe_permisos(self):
        usuario = User(role=User.Role.ADMIN, is_staff=False)

        self.assertFalse(self.backend.has_module_perms(usuario, "pharmacies"))
        self.assertFalse(self.backend.has_perm(usuario, "accounts.add_user"))

    def test_administrador_inactivo_pierde_permisos(self):
        self.administrador.is_active = False

        self.assertFalse(
            self.backend.has_module_perms(self.administrador, "medicines")
        )
        self.assertFalse(
            self.backend.has_perm(self.administrador, "accounts.change_user")
        )

    def test_el_acceso_al_panel_requiere_staff(self):
        self.assertTrue(admin.site.has_permission(mock.Mock(user=self.administrador)))
        self.assertFalse(admin.site.has_permission(mock.Mock(user=self.ciudadano)))
        self.assertFalse(admin.site.has_permission(mock.Mock(user=self.trabajador)))

    def test_el_administrador_funciona_sin_superusuario(self):
        """Los permisos del admin no consultan ni dependen de un superusuario."""
        self.assertFalse(self.administrador.is_superuser)

        with mock.patch.object(
            User._default_manager,
            "filter",
            side_effect=AssertionError("No debe consultarse la tabla de usuarios"),
        ):
            self.assertTrue(
                self.backend.has_module_perms(self.administrador, "inventory")
            )
            self.assertTrue(
                self.backend.has_perm(self.administrador, "accounts.change_user")
            )

    def test_superusuario_tecnico_conserva_sus_permisos(self):
        superusuario = User(
            username="tecnico",
            email="tecnico@example.com",
            role=User.Role.ADMIN,
            is_staff=True,
            is_superuser=True,
        )

        self.assertTrue(self.backend.has_perm(superusuario, "auth.change_group"))
        self.assertTrue(self.backend.has_module_perms(superusuario, "auth"))

    def test_los_modulos_de_consulta_quedan_fuera_de_la_gestion(self):
        self.assertNotIn("search", PLATFORM_ADMIN_APPS)
        self.assertNotIn("assistant", PLATFORM_ADMIN_APPS)


class CreacionDeUsuariosTests(SimpleTestCase):
    """Comprueba la creación de cuentas sin tocar la base de datos."""

    def test_manager_personalizado(self):
        self.assertIsInstance(User.objects, UserManager)
        for metodo in (
            "create_user",
            "create_superuser",
            "create_citizen",
            "acreate_user",
            "acreate_superuser",
            "acreate_citizen",
        ):
            with self.subTest(metodo=metodo):
                self.assertTrue(hasattr(User.objects, metodo))

    @mock.patch("django.db.models.Model.save")
    def test_create_user_asigna_rol_ciudadano(self, guardado_simulado):
        usuario = User.objects.create_user(
            username="ana",
            email="Ana@Example.COM",
            password=PASSWORD,
        )

        self.assertEqual(usuario.role, User.Role.CITIZEN)
        self.assertFalse(usuario.is_staff)
        self.assertFalse(usuario.is_superuser)
        self.assertFalse(usuario.has_admin_access)
        self.assertEqual(usuario.email, "ana@example.com")
        guardado_simulado.assert_called_once()

    @mock.patch("django.db.models.Model.save")
    def test_create_user_exige_email(self, guardado_simulado):
        with self.assertRaisesMessage(
            ValueError, "El correo electrónico es obligatorio."
        ):
            User.objects.create_user(username="ana", email="", password=PASSWORD)

        guardado_simulado.assert_not_called()

    @mock.patch("django.db.models.Model.save")
    def test_create_superuser_asigna_rol_administrador(self, guardado_simulado):
        usuario = User.objects.create_superuser(
            username="root",
            email="ROOT@Example.COM",
            password=PASSWORD,
        )

        self.assertEqual(usuario.role, User.Role.ADMIN)
        self.assertTrue(usuario.is_staff)
        self.assertTrue(usuario.is_superuser)
        self.assertTrue(usuario.has_admin_access)
        self.assertEqual(usuario.email, "root@example.com")

    @mock.patch("django.db.models.Model.save")
    def test_create_superuser_exige_email(self, guardado_simulado):
        with self.assertRaisesMessage(
            ValueError, "El correo electrónico es obligatorio."
        ):
            User.objects.create_superuser(username="root", password=PASSWORD)

        guardado_simulado.assert_not_called()

    @mock.patch("django.db.models.Model.save")
    def test_create_citizen_fuerza_rol_ciudadano(self, guardado_simulado):
        usuario = User.objects.create_citizen(
            username="ana",
            email="ana@example.com",
            password=PASSWORD,
            role=User.Role.ADMIN,
            is_staff=True,
            is_superuser=True,
        )

        self.assertEqual(usuario.role, User.Role.CITIZEN)
        self.assertFalse(usuario.is_staff)
        self.assertFalse(usuario.is_superuser)
        self.assertFalse(usuario.has_admin_access)
        guardado_simulado.assert_called_once()

    @mock.patch("django.db.models.Model.save")
    def test_create_user_con_rol_admin_es_staff_sin_superusuario(
        self, guardado_simulado
    ):
        usuario = User.objects.create_user(
            username="gestor",
            email="gestor@example.com",
            password=PASSWORD,
            role=User.Role.ADMIN,
        )

        self.assertTrue(usuario.is_platform_admin)
        self.assertTrue(usuario.is_staff)
        self.assertTrue(usuario.has_admin_access)
        self.assertFalse(usuario.is_superuser)
        guardado_simulado.assert_called_once()


class CreacionAsincronaTests(SimpleTestCase):
    """Comprueba la creación asíncrona sin acceder a la base de datos."""

    @mock.patch("django.db.models.Model.asave", new_callable=mock.AsyncMock)
    async def test_acreate_user_asigna_rol_ciudadano(self, guardado_simulado):
        usuario = await User.objects.acreate_user(
            username="ana",
            email="Ana@Example.COM",
            password=PASSWORD,
        )

        self.assertEqual(usuario.role, User.Role.CITIZEN)
        self.assertEqual(usuario.email, "ana@example.com")
        self.assertFalse(usuario.is_staff)
        self.assertFalse(usuario.is_superuser)
        self.assertTrue(usuario.check_password(PASSWORD))
        guardado_simulado.assert_awaited_once()

    @mock.patch("django.db.models.Model.asave", new_callable=mock.AsyncMock)
    async def test_acreate_superuser_asigna_rol_administrador(self, guardado_simulado):
        usuario = await User.objects.acreate_superuser(
            username="root",
            email="root@example.com",
            password=PASSWORD,
        )

        self.assertEqual(usuario.role, User.Role.ADMIN)
        self.assertTrue(usuario.is_staff)
        self.assertTrue(usuario.is_superuser)
        guardado_simulado.assert_awaited_once()

    @mock.patch("django.db.models.Model.asave", new_callable=mock.AsyncMock)
    async def test_acreate_citizen_fuerza_rol_ciudadano(self, guardado_simulado):
        usuario = await User.objects.acreate_citizen(
            username="ana",
            email="ana@example.com",
            password=PASSWORD,
            role=User.Role.ADMIN,
            is_staff=True,
            is_superuser=True,
        )

        self.assertEqual(usuario.role, User.Role.CITIZEN)
        self.assertFalse(usuario.is_staff)
        self.assertFalse(usuario.is_superuser)
        guardado_simulado.assert_awaited_once()

    async def test_acreate_user_exige_email(self):
        with self.assertRaisesMessage(
            ValueError, "El correo electrónico es obligatorio."
        ):
            await User.objects.acreate_user(
                username="ana",
                email="",
                password=PASSWORD,
            )


class AlmacenamientoDeContrasenasTests(SimpleTestCase):
    """Comprueba el hash y la verificación de contraseñas sin base de datos."""

    def _crear_usuario(self):
        usuario = User(username="ana", email="ana@example.com")
        usuario.set_password(PASSWORD)
        return usuario

    def test_la_contrasena_no_se_guarda_en_texto_plano(self):
        usuario = self._crear_usuario()

        self.assertNotEqual(usuario.password, PASSWORD)
        self.assertNotIn(PASSWORD, usuario.password)
        self.assertTrue(usuario.has_usable_password())
        # identify_hasher falla si el valor no tiene un formato de hash conocido.
        identify_hasher(usuario.password)

    def test_check_password_valida_la_contrasena(self):
        usuario = self._crear_usuario()

        self.assertTrue(usuario.check_password(PASSWORD))
        self.assertFalse(usuario.check_password("otra-clave"))


class AutenticacionTests(SimpleTestCase):
    """Comprueba el backend de autenticación usando el modelo personalizado."""

    def _crear_usuario(self):
        usuario = User(username="ana", email="ana@example.com")
        usuario.set_password(PASSWORD)
        return usuario

    def test_authenticate_con_credenciales_correctas(self):
        usuario = self._crear_usuario()

        with mock.patch.object(
            User._default_manager,
            "get_by_natural_key",
            return_value=usuario,
        ):
            autenticado = authenticate(username="ana", password=PASSWORD)

        self.assertEqual(autenticado, usuario)

    def test_authenticate_con_contrasena_incorrecta(self):
        usuario = self._crear_usuario()

        with mock.patch.object(
            User._default_manager,
            "get_by_natural_key",
            return_value=usuario,
        ):
            autenticado = authenticate(username="ana", password="incorrecta")

        self.assertIsNone(autenticado)


class AdministracionTests(SimpleTestCase):
    """Comprueba el registro del modelo y los formularios del admin."""

    def test_modelo_registrado_en_el_admin(self):
        self.assertTrue(admin.site.is_registered(User))
        self.assertIsInstance(admin.site._registry[User], UserAdmin)

    def test_el_admin_hereda_del_user_admin_de_django(self):
        self.assertTrue(issubclass(UserAdmin, BaseUserAdmin))

    def test_los_formularios_incluyen_email_y_rol(self):
        formulario_alta = UserCreationForm()
        formulario_edicion = UserChangeForm()

        self.assertIn("email", formulario_alta.fields)
        self.assertIn("role", formulario_alta.fields)
        self.assertIn("email", formulario_edicion.fields)
        self.assertIn("role", formulario_edicion.fields)

    def test_el_alta_de_usuarios_no_permite_conceder_superusuario(self):
        formulario_alta = UserCreationForm()

        self.assertNotIn("is_superuser", formulario_alta.fields)
        self.assertNotIn("is_staff", formulario_alta.fields)

    def test_listado_y_filtros_muestran_el_rol(self):
        self.assertIn("role", UserAdmin.list_display)
        self.assertIn("role", UserAdmin.list_filter)

    def test_listado_muestra_is_staff_e_is_superuser(self):
        self.assertIn("is_staff", UserAdmin.list_display)
        self.assertIn("is_superuser", UserAdmin.list_display)

    def test_solo_superusuarios_pueden_editar_is_superuser(self):
        administrador = admin.site._registry[User]
        peticion = mock.Mock()
        peticion.user = mock.Mock(is_superuser=False)

        campos_bloqueados = administrador.get_readonly_fields(peticion)

        self.assertIn("is_superuser", campos_bloqueados)
        self.assertNotIn("role", campos_bloqueados)
        self.assertNotIn("is_staff", campos_bloqueados)

        peticion.user.is_superuser = True
        self.assertNotIn(
            "is_superuser", administrador.get_readonly_fields(peticion)
        )

    def test_los_fieldsets_incluyen_el_rol(self):
        campos = [
            campo
            for _, opciones in UserAdmin.fieldsets
            for campo in opciones.get("fields", ())
        ]

        self.assertIn("role", campos)
