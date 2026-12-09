"""Formularios de la aplicación accounts.

Incluye:

- Los formularios del panel de administración de Django, adaptados para que
  ``email`` (obligatorio en el modelo) y ``role`` estén presentes.
- El formulario público de registro de ciudadanos.
- El formulario propio de inicio de sesión.
"""

from django import forms
from django.contrib.auth.forms import (
    AdminUserCreationForm as BaseAdminUserCreationForm,
    AuthenticationForm,
    PasswordChangeForm as BasePasswordChangeForm,
    UserChangeForm as BaseUserChangeForm,
    UserCreationForm as BaseUserCreationForm,
)
from django.contrib.auth.validators import UnicodeUsernameValidator
from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _

from apps.pharmacies.models import Farmacia

from .models import User


class UserCreationForm(BaseAdminUserCreationForm):
    """Formulario de alta de usuarios en el panel de administración."""

    class Meta(BaseAdminUserCreationForm.Meta):
        model = User
        fields = ("username", "email", "role")


class UserChangeForm(BaseUserChangeForm):
    """Formulario de edición de usuarios en el panel de administración."""

    class Meta(BaseUserChangeForm.Meta):
        model = User
        fields = "__all__"


class CitizenRegistrationForm(BaseUserCreationForm):
    """Registro público de ciudadanos.

    El formulario **no** incluye ``role`` ni ningún indicador administrativo.
    Aunque una petición manipulada envíe esos campos, ``Meta.fields`` los
    ignora y la vista crea la cuenta con ``User.objects.create_citizen()``,
    que fuerza ``role="citizen"``, ``is_staff=False`` e ``is_superuser=False``.

    Las contraseñas se validan con los validadores configurados en
    ``AUTH_PASSWORD_VALIDATORS`` y se almacenan con el hash seguro de Django.
    """

    field_order = (
        "username",
        "first_name",
        "last_name",
        "email",
        "password1",
        "password2",
    )

    class Meta(BaseUserCreationForm.Meta):
        model = User
        fields = ("username", "first_name", "last_name", "email")
        labels = {
            "username": _("Nombre de usuario"),
            "first_name": _("Nombre"),
            "last_name": _("Apellidos"),
            "email": _("Correo electrónico"),
        }
        widgets = {
            "username": forms.TextInput(
                attrs={
                    "autocomplete": "username",
                    "autofocus": True,
                    "placeholder": "Elige un nombre de usuario",
                }
            ),
            "first_name": forms.TextInput(
                attrs={
                    "autocomplete": "given-name",
                    "placeholder": "Tu nombre",
                }
            ),
            "last_name": forms.TextInput(
                attrs={
                    "autocomplete": "family-name",
                    "placeholder": "Tus apellidos",
                }
            ),
            "email": forms.EmailInput(
                attrs={
                    "autocomplete": "email",
                    "placeholder": "nombre@correo.com",
                }
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # El nombre y los apellidos son obligatorios en el registro público,
        # aunque en el modelo sean opcionales.
        for campo in ("first_name", "last_name"):
            self.fields[campo].required = True

    def clean_email(self):
        """Normaliza el correo y comprueba que no esté ya registrado."""
        email = (self.cleaned_data.get("email") or "").strip().lower()
        if User.objects.filter(email__iexact=email).exists():
            raise ValidationError(
                _("Ya existe una cuenta con este correo electrónico.")
            )
        return email


class LoginForm(AuthenticationForm):
    """Inicio de sesión propio de MedicamentosCuba.

    Mantiene la autenticación segura de Django (``authenticate`` y
    ``login``) y añade dos mejoras de interfaz:

    - Etiquetas y mensajes en español.
    - Permite escribir el correo electrónico en el campo de usuario; si el
      valor parece un correo, se resuelve al nombre de usuario antes de
      autenticar.
    """

    username = forms.CharField(
        label=_("Nombre de usuario o correo electrónico"),
        widget=forms.TextInput(
            attrs={
                "autocomplete": "username",
                "autofocus": True,
                "placeholder": "usuario o nombre@correo.com",
            }
        ),
    )
    password = forms.CharField(
        label=_("Contraseña"),
        strip=False,
        widget=forms.PasswordInput(
            attrs={
                "autocomplete": "current-password",
                "placeholder": "Tu contraseña",
            }
        ),
    )

    error_messages = {
        "invalid_login": _(
            "Nombre de usuario o contraseña incorrectos. "
            "Comprueba los datos e inténtalo de nuevo."
        ),
        "inactive": _("Esta cuenta está inactiva."),
    }

    def clean(self):
        """Resuelve el correo electrónico al nombre de usuario, si procede."""
        username = self.cleaned_data.get("username")
        if username and "@" in username:
            username = username.strip()
            # Un nombre de usuario existente tiene prioridad sobre un correo
            # de otra cuenta: así no se puede iniciar sesión como el titular
            # de un correo solo por escribir ese valor como usuario.
            if not User.objects.filter(username=username).exists():
                usuario = (
                    User.objects.filter(email__iexact=username)
                    .only("username")
                    .first()
                )
                if usuario is not None:
                    self.cleaned_data["username"] = usuario.username
        return super().clean()


class MandatoryPasswordChangeForm(BasePasswordChangeForm):
    """Cambio de contraseña con los mecanismos seguros de Django.

    Exige la contraseña actual, aplica los validadores de
    ``AUTH_PASSWORD_VALIDATORS`` al nuevo valor y comprueba además que no sea
    idéntico al actual. El guardado se realiza con ``set_password()`` en la
    vista, nunca almacenando texto plano.
    """

    old_password = forms.CharField(
        label=_("Contraseña actual"),
        strip=False,
        widget=forms.PasswordInput(
            attrs={
                "autocomplete": "current-password",
                "autofocus": True,
                "placeholder": "Tu contraseña actual",
            }
        ),
    )
    new_password1 = forms.CharField(
        label=_("Nueva contraseña"),
        strip=False,
        help_text=_(
            "Debe ser diferente de la actual y cumplir los requisitos de "
            "seguridad del sistema."
        ),
        widget=forms.PasswordInput(
            attrs={
                "autocomplete": "new-password",
                "placeholder": "Elige una contraseña personal",
            }
        ),
    )
    new_password2 = forms.CharField(
        label=_("Confirma la nueva contraseña"),
        strip=False,
        widget=forms.PasswordInput(
            attrs={
                "autocomplete": "new-password",
                "placeholder": "Repite la nueva contraseña",
            }
        ),
    )

    def clean(self):
        """Añade la regla de no repetir la contraseña actual."""
        datos = super().clean()
        actual = datos.get("old_password")
        nueva = datos.get("new_password1")
        if actual and nueva and actual == nueva:
            self.add_error(
                "new_password1",
                ValidationError(
                    _("La nueva contraseña debe ser distinta de la actual.")
                ),
            )
        return datos


class AdminAccountCreationForm(forms.Form):
    """Datos comunes para crear cuentas desde la administración.

    El formulario no incluye ``role``, ``is_staff`` ni ``is_superuser``: no son
    campos manipulables. El rol se fija en el servicio correspondiente y los
    indicadores administrativos los sincroniza el modelo. La contraseña tampoco
    se pide: el sistema genera una temporal y solo muestra su valor una vez.
    """

    first_name = forms.CharField(
        label=_("Nombre"),
        max_length=150,
        widget=forms.TextInput(
            attrs={"autocomplete": "given-name", "placeholder": "Nombre"}
        ),
    )
    last_name = forms.CharField(
        label=_("Apellidos"),
        max_length=150,
        widget=forms.TextInput(
            attrs={"autocomplete": "family-name", "placeholder": "Apellidos"}
        ),
    )
    username = forms.CharField(
        label=_("Nombre de usuario"),
        max_length=150,
        validators=[UnicodeUsernameValidator()],
        widget=forms.TextInput(
            attrs={
                "autocomplete": "off",
                "placeholder": "Nombre de usuario único",
            }
        ),
        help_text=_(
            "Puede contener letras, números y los caracteres @/./+/-/_."
        ),
    )
    email = forms.EmailField(
        label=_("Correo electrónico"),
        max_length=254,
        widget=forms.EmailInput(
            attrs={"autocomplete": "off", "placeholder": "nombre@correo.com"}
        ),
    )

    def clean_first_name(self):
        nombre = (self.cleaned_data.get("first_name") or "").strip()
        if not nombre:
            raise ValidationError(_("El nombre es obligatorio."))
        return nombre

    def clean_last_name(self):
        apellidos = (self.cleaned_data.get("last_name") or "").strip()
        if not apellidos:
            raise ValidationError(_("Los apellidos son obligatorios."))
        return apellidos

    def clean_username(self):
        username = (self.cleaned_data.get("username") or "").strip()
        if not username:
            raise ValidationError(_("El nombre de usuario es obligatorio."))
        if User.objects.filter(username=username).exists():
            raise ValidationError(_("Ya existe una cuenta con ese usuario."))
        return username

    def clean_email(self):
        email = (self.cleaned_data.get("email") or "").strip().lower()
        if User.objects.filter(email__iexact=email).exists():
            raise ValidationError(
                _("Ya existe una cuenta con este correo electrónico.")
            )
        return email


def _farmacias_activas():
    """Farmacias que pueden recibir una asignación."""
    return Farmacia.objects.filter(estado=Farmacia.Estado.ACTIVA).select_related(
        "municipio__provincia"
    )


class WorkerCreationForm(AdminAccountCreationForm):
    """Alta de un trabajador de farmacia con asignación inicial."""

    farmacia = forms.ModelChoiceField(
        label=_("Farmacia"),
        queryset=_farmacias_activas(),
        empty_label=_("Selecciona una farmacia activa"),
        help_text=_(
            "La cuenta quedará asignada a esta farmacia en la misma operación."
        ),
    )


class AdminCreationForm(AdminAccountCreationForm):
    """Alta de otra cuenta de administración de plataforma."""


class AssignmentForm(forms.Form):
    """Selección de la farmacia de destino de un trabajador."""

    farmacia = forms.ModelChoiceField(
        label=_("Farmacia de destino"),
        queryset=_farmacias_activas(),
        empty_label=_("Selecciona una farmacia activa"),
    )

