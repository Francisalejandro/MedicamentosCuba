"""Formularios de territorio y farmacias."""

from django import forms
from django.core.validators import RegexValidator
from django.utils.translation import gettext_lazy as _

from .models import Farmacia, Municipio, Provincia
from .normalizacion import normalizar_espacios

_CODIGO_PROVINCIA = RegexValidator(
    r"^\d{2}$",
    _("El código territorial debe tener exactamente dos dígitos."),
)
_CODIGO_MUNICIPIO = RegexValidator(
    r"^\d{4}$",
    _("El código territorial debe tener exactamente cuatro dígitos."),
)


class ProvinciaForm(forms.ModelForm):
    """Alta y edición de provincias."""

    codigo = forms.CharField(
        max_length=2,
        required=True,
        label=_("Código CoDPA"),
        validators=[_CODIGO_PROVINCIA],
        widget=forms.TextInput(
            attrs={"placeholder": "Ej.: 21", "inputmode": "numeric"}
        ),
        help_text=_(
            "Código oficial de dos dígitos. El código 40 corresponde al "
            "Municipio Especial Isla de la Juventud."
        ),
    )

    class Meta:
        model = Provincia
        fields = ("codigo", "nombre", "habilitado")
        labels = {
            "nombre": _("Nombre de la provincia"),
            "habilitado": _("Habilitada"),
        }
        widgets = {
            "nombre": forms.TextInput(
                attrs={"placeholder": "Ej.: La Habana"}
            )
        }

    def clean_codigo(self):
        return (self.cleaned_data.get("codigo") or "").strip()

    def clean_nombre(self):
        return normalizar_espacios(self.cleaned_data.get("nombre"))


class MunicipioForm(forms.ModelForm):
    """Alta y edición de municipios, siempre asociados a una provincia."""

    codigo = forms.CharField(
        max_length=4,
        required=True,
        label=_("Código CoDPA"),
        validators=[_CODIGO_MUNICIPIO],
        widget=forms.TextInput(
            attrs={"placeholder": "Ej.: 2101", "inputmode": "numeric"}
        ),
        help_text=_(
            "Código oficial de cuatro dígitos. Los dos primeros deben coincidir "
            "con el código de la provincia."
        ),
    )

    class Meta:
        model = Municipio
        fields = ("codigo", "nombre", "provincia")
        labels = {
            "nombre": _("Nombre del municipio"),
            "provincia": _("Provincia"),
        }

    def clean_codigo(self):
        return (self.cleaned_data.get("codigo") or "").strip()

    def clean_nombre(self):
        return normalizar_espacios(self.cleaned_data.get("nombre"))

    def clean(self):
        datos = super().clean()
        codigo = datos.get("codigo")
        provincia = datos.get("provincia")
        if not codigo or provincia is None:
            return datos

        if codigo[:2] != provincia.codigo:
            self.add_error(
                "codigo",
                _(
                    "Los dos primeros dígitos del municipio deben coincidir con "
                    "el código de la provincia seleccionada."
                ),
            )
        if provincia.codigo == "40" and codigo != "4001":
            self.add_error(
                "codigo",
                _(
                    "El municipio especial Isla de la Juventud debe usar el "
                    "código 4001."
                ),
            )
        return datos


class MunicipioSelect(forms.Select):
    """Selector de municipios que expone su provincia a JavaScript.

    Cada opción lleva ``data-provincia-id`` para que el formulario pueda
    ocultar los municipios que no pertenecen a la provincia elegida. La
    validación definitiva sigue siendo del servidor.
    """

    def create_option(
        self, name, value, label, selected, index, subindex=None, attrs=None
    ):
        opcion = super().create_option(
            name,
            value,
            label,
            selected,
            index,
            subindex=subindex,
            attrs=attrs,
        )
        if value:
            municipio = getattr(value, "instance", None)
            if municipio is not None:
                opcion["attrs"]["data-provincia-id"] = str(
                    municipio.provincia_id
                )
        return opcion


class FarmaciaForm(forms.ModelForm):
    """Alta y edición de farmacias.

    La provincia no se guarda en la farmacia: se deriva del municipio. Se
    incluye como campo auxiliar para filtrar los municipios y se descarta antes
    de llamar al servicio. El estado no es editable aquí: se cambia únicamente
    con la acción específica de activación o suspensión.
    """

    provincia = forms.ModelChoiceField(
        queryset=Provincia.objects.all(),
        label=_("Provincia"),
        required=True,
        empty_label=_("Seleccione una provincia"),
        widget=forms.Select(attrs={"data-provincia-select": ""}),
    )

    class Meta:
        model = Farmacia
        fields = (
            "codigo",
            "nombre",
            "provincia",
            "municipio",
            "direccion",
            "punto_referencia",
            "latitud",
            "longitud",
            "telefono",
        )
        labels = {
            "codigo": _("Código interno"),
            "nombre": _("Nombre"),
            "municipio": _("Municipio"),
            "direccion": _("Dirección"),
            "punto_referencia": _("Punto de referencia"),
            "latitud": _("Latitud"),
            "longitud": _("Longitud"),
            "telefono": _("Teléfono"),
        }
        widgets = {
            "codigo": forms.TextInput(attrs={"placeholder": "Ej.: FAR-001"}),
            "nombre": forms.TextInput(
                attrs={"placeholder": "Nombre de la farmacia"}
            ),
            "municipio": MunicipioSelect(
                attrs={"data-municipio-select": ""}
            ),
            "direccion": forms.TextInput(
                attrs={"placeholder": "Calle y número"}
            ),
            "punto_referencia": forms.TextInput(
                attrs={"placeholder": "Referencia opcional"}
            ),
            "telefono": forms.TextInput(
                attrs={"placeholder": "Teléfono opcional"}
            ),
            "latitud": forms.NumberInput(
                attrs={"step": "0.000001", "placeholder": "Ej.: 23.113600"}
            ),
            "longitud": forms.NumberInput(
                attrs={"step": "0.000001", "placeholder": "Ej.: -82.366600"}
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["municipio"].queryset = Municipio.objects.none()
        self.fields["municipio"].empty_label = _("Seleccione un municipio")
        self.fields["municipio"].error_messages["invalid_choice"] = _(
            "Seleccione un municipio de la provincia indicada."
        )
        self.fields["provincia"].error_messages["required"] = _(
            "Seleccione una provincia."
        )

        provincia_id = self._provincia_inicial()
        if provincia_id is None:
            # Sin provincia no hay municipios que ofrecer. El campo queda
            # deshabilitado también en el servidor: el JavaScript lo habilita
            # cuando obtiene los municipios de la provincia elegida.
            self.fields["municipio"].disabled = True
            return

        self.fields["municipio"].queryset = (
            Municipio.objects.filter(provincia_id=provincia_id)
            .select_related("provincia")
            .order_by("nombre")
        )
        if not self.is_bound:
            self.initial.setdefault("provincia", provincia_id)

    def _provincia_inicial(self):
        """Obtiene el identificador de provincia del POST, initial o instancia."""
        if self.is_bound:
            valor = self.data.get(self.add_prefix("provincia"))
        else:
            valor = self.initial.get("provincia")
            if valor is None and self.instance and self.instance.pk:
                if self.instance.municipio_id:
                    valor = self.instance.municipio.provincia_id

        if valor is None or valor == "":
            return None
        valor = getattr(valor, "pk", valor)
        try:
            return int(valor)
        except (TypeError, ValueError):
            return None

    def clean_codigo(self):
        return (self.cleaned_data.get("codigo") or "").strip()

    def clean_nombre(self):
        return (self.cleaned_data.get("nombre") or "").strip()

    def clean_direccion(self):
        return (self.cleaned_data.get("direccion") or "").strip()

    def clean(self):
        datos = super().clean()
        provincia = datos.get("provincia")
        municipio = datos.get("municipio")
        if (
            provincia is not None
            and municipio is not None
            and municipio.provincia_id != provincia.pk
        ):
            self.add_error(
                "municipio",
                _("El municipio no pertenece a la provincia seleccionada."),
            )
        return datos
