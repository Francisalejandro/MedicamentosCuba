"""Formularios del catálogo de medicamentos.

Los campos `presentacion` y `concentracion` del modelo se mantienen como texto.
El formulario ofrece selectores y campos auxiliares para construir esos valores
de forma consistente; los valores finales se escriben siempre en los campos
originales, por lo que no hace falta modificar el modelo ni migrar la base.
"""

from django import forms
from django.db.models import Q

from .models import Medicamento, PrincipioActivo

PRESENTACIONES = (
    "Tableta",
    "Cápsula",
    "Jarabe",
    "Suspensión oral",
    "Solución oral",
    "Solución inyectable",
    "Ampolla",
    "Vial",
    "Crema",
    "Ungüento",
    "Gel",
    "Gotas",
    "Supositorio",
    "Polvo para suspensión oral",
    "Polvo para solución",
)

UNIDADES = (
    "mg",
    "g",
    "mcg",
    "mg/mL",
    "g/L",
    "mcg/mL",
    "UI",
    "UI/mL",
    "%",
    "mEq",
    "mmol",
)

OTRA = "otra"
MODO_SIMPLE = "simple"
MODO_COMPLETA = "completa"


def _presentacion_inicial(valor):
    """Traduce una presentación guardada a selector + valor personalizado."""
    texto = (valor or "").strip()
    if not texto:
        return "", ""
    for opcion in PRESENTACIONES:
        if texto == opcion:
            return opcion, ""
    return OTRA, texto


def _concentracion_inicial(valor):
    """Traduce una concentración guardada a los componentes del formulario.

    Las concentraciones compuestas o con unidades desconocidas se envían al
    campo de texto completo para no perder ni transformar el valor original.
    """
    texto = (valor or "").strip()
    if not texto:
        return MODO_SIMPLE, "", "", "", ""

    if "+" in texto:
        return MODO_COMPLETA, "", "", "", texto

    unidades = sorted(UNIDADES, key=len, reverse=True)
    for unidad in unidades:
        if texto.endswith(unidad):
            cantidad = texto[: -len(unidad)].rstrip()
            if cantidad:
                return MODO_SIMPLE, cantidad, unidad, "", ""

    return MODO_COMPLETA, "", "", "", texto


def _principios_queryset(instancia=None):
    """Incluye habilitados y, al editar, los que ya usa el medicamento."""
    filtro = Q(habilitado=True)
    if instancia is not None and getattr(instancia, "pk", None):
        filtro |= Q(pk__in=instancia.principios_activos.values_list("pk", flat=True))
        for parte in str(instancia.principio_activo or "").split("+"):
            texto = " ".join(parte.split())
            if not texto:
                continue
            coincidencias = [
                p.pk
                for p in PrincipioActivo.objects.all()
                if p.nombre.casefold() == texto.casefold()
            ]
            if coincidencias:
                filtro |= Q(pk__in=coincidencias)
    return PrincipioActivo.objects.filter(filtro).distinct().order_by("nombre")


class MedicamentoAdminForm(forms.ModelForm):
    """Formulario del admin: campos nuevos e historiales sincronizados."""

    principios_activos = forms.ModelMultipleChoiceField(
        label="Principios activos",
        queryset=PrincipioActivo.objects.none(),
    )

    class Meta:
        model = Medicamento
        fields = (
            "codigo_cup",
            "nombre",
            "principios_activos",
            "concentracion",
            "forma_farmaceutica",
            "presentacion_comercial",
            "contenido_envase",
            "presentacion",
            "descripcion",
            "activo",
        )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        instancia = getattr(self, "instance", None)
        self.fields["principios_activos"].queryset = _principios_queryset(
            instancia
        )
        if instancia is not None and getattr(instancia, "pk", None):
            self.fields["principios_activos"].initial = list(
                instancia.principios_activos.all()
            )

    def clean_codigo_cup(self):
        valor = (self.cleaned_data.get("codigo_cup") or "").strip()
        return valor or None

    def clean(self):
        datos = super().clean()
        seleccionados = list(datos.get("principios_activos") or [])
        if not seleccionados:
            self.add_error(
                "principios_activos",
                "Seleccione al menos un principio activo.",
            )
            return datos
        nombres = [
            principio.nombre
            for principio in sorted(
                seleccionados, key=lambda item: item.pk or 0
            )
        ]
        texto = " + ".join(nombres)
        datos["principio_activo"] = texto
        self.instance.principio_activo = texto
        return datos


class PrincipioActivoForm(forms.ModelForm):
    """Alta y edición de principios activos del catálogo."""

    class Meta:
        model = PrincipioActivo
        fields = ("nombre",)
        labels = {"nombre": "Nombre del principio activo"}
        widgets = {
            "nombre": forms.TextInput(
                attrs={"placeholder": "Ej.: Ácido clavulánico"}
            )
        }

    def clean_nombre(self):
        return (self.cleaned_data.get("nombre") or "").strip()


class MedicamentoForm(forms.ModelForm):
    """Alta y edición de medicamentos con presentación y concentración guiadas."""

    principio_activo = forms.CharField(
        label="Principio activo (compatibilidad)",
        required=False,
        widget=forms.HiddenInput(),
    )
    principios_activos = forms.ModelMultipleChoiceField(
        label="Principios activos",
        queryset=PrincipioActivo.objects.none(),
        required=False,
        widget=forms.SelectMultiple(
            attrs={"data-principios-activos": "", "size": 6}
        ),
        help_text=(
            "Busque por nombre y seleccione uno o varios principios activos."
        ),
    )
    buscar_principio = forms.CharField(
        label="Buscar principio activo",
        required=False,
        widget=forms.TextInput(
            attrs={
                "data-principio-buscar": "",
                "placeholder": "Escriba para filtrar la lista",
            }
        ),
    )
    principio_activo_nuevo = forms.CharField(
        label="Principio activo nuevo",
        required=False,
        widget=forms.TextInput(
            attrs={"placeholder": "Ej.: Ácido clavulánico"}
        ),
        help_text=(
            "Si no existe en el catálogo, se registrará automáticamente "
            "habilitado."
        ),
    )

    presentacion_opcion = forms.ChoiceField(
        label="Presentación",
        choices=[
            ("", "Seleccione una presentación"),
            *((valor, valor) for valor in PRESENTACIONES),
            (OTRA, "Otra"),
        ],
    )
    presentacion_otra = forms.CharField(
        label="Presentación personalizada",
        required=False,
        widget=forms.TextInput(
            attrs={
                "data-dynamic": "presentacion-otra",
                "placeholder": "Escriba la presentación",
            }
        ),
    )
    concentracion_modo = forms.ChoiceField(
        label="Forma de indicar la concentración",
        choices=[
            (MODO_SIMPLE, "Valor y unidad"),
            (MODO_COMPLETA, "Concentración completa"),
        ],
        initial=MODO_SIMPLE,
    )
    concentracion_valor = forms.CharField(
        label="Valor o cantidad",
        required=False,
        widget=forms.TextInput(
            attrs={
                "data-dynamic": "concentracion-simple",
                "placeholder": "Ej.: 500 o 0,9",
            }
        ),
    )
    unidad_opcion = forms.ChoiceField(
        label="Unidad de medida",
        required=False,
        choices=[
            ("", "Seleccione una unidad"),
            *((valor, valor) for valor in UNIDADES),
            (OTRA, "Otra"),
        ],
        widget=forms.Select(attrs={"data-dynamic": "concentracion-simple"}),
    )
    unidad_otra = forms.CharField(
        label="Unidad personalizada",
        required=False,
        widget=forms.TextInput(
            attrs={
                "data-dynamic": "concentracion-simple",
                "data-dynamic-unit": "unidad-otra",
                "placeholder": "Ej.: mcg/100 mL",
            }
        ),
    )
    concentracion_completa = forms.CharField(
        label="Concentración completa",
        required=False,
        widget=forms.TextInput(
            attrs={
                "data-dynamic": "concentracion-completa",
                "placeholder": "Ej.: 500 mg + 125 mg",
            }
        ),
    )

    field_order = (
        "codigo_cup",
        "nombre",
        "principio_activo",
        "principios_activos",
        "buscar_principio",
        "principio_activo_nuevo",
        "concentracion_modo",
        "concentracion_valor",
        "unidad_opcion",
        "unidad_otra",
        "concentracion_completa",
        "presentacion_opcion",
        "presentacion_otra",
        "forma_farmaceutica",
        "presentacion_comercial",
        "contenido_envase",
        "descripcion",
        "activo",
    )

    class Meta:
        model = Medicamento
        fields = (
            "codigo_cup",
            "nombre",
            "forma_farmaceutica",
            "presentacion_comercial",
            "contenido_envase",
            "descripcion",
            "activo",
        )
        labels = {
            "nombre": "Nombre",
            "descripcion": "Descripción",
            "activo": "Disponible en el catálogo",
        }
        widgets = {
            "nombre": forms.TextInput(
                attrs={"placeholder": "Nombre comercial o denominación"}
            ),
            "descripcion": forms.Textarea(
                attrs={"rows": 3, "placeholder": "Información adicional"}
            ),
        }
        help_texts = {
            "activo": (
                "Los medicamentos inactivos se conservan en el historial pero "
                "no se ofrecen como disponibles."
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        instancia = getattr(self, "instance", None)
        self.fields["principios_activos"].queryset = _principios_queryset(
            instancia
        )
        if instancia is not None and getattr(instancia, "pk", None):
            seleccionados = list(instancia.principios_activos.all())
            if not seleccionados:
                for parte in str(instancia.principio_activo or "").split("+"):
                    texto = " ".join(parte.split())
                    if not texto:
                        continue
                    principio = next(
                        (
                            p
                            for p in PrincipioActivo.objects.all()
                            if p.nombre.casefold() == texto.casefold()
                        ),
                        None,
                    )
                    if principio is not None and principio not in seleccionados:
                        seleccionados.append(principio)
            self.fields["principios_activos"].initial = seleccionados
            (
                self.fields["presentacion_opcion"].initial,
                self.fields["presentacion_otra"].initial,
            ) = _presentacion_inicial(instancia.presentacion)
            (
                self.fields["concentracion_modo"].initial,
                self.fields["concentracion_valor"].initial,
                self.fields["unidad_opcion"].initial,
                self.fields["unidad_otra"].initial,
                self.fields["concentracion_completa"].initial,
            ) = _concentracion_inicial(instancia.concentracion)

    def clean_nombre(self):
        return (self.cleaned_data.get("nombre") or "").strip()

    def clean_codigo_cup(self):
        valor = (self.cleaned_data.get("codigo_cup") or "").strip()
        return valor or None

    def _get_validation_exclusions(self):
        """Excluye los campos calculados: el formulario ya los valida."""
        exclusiones = super()._get_validation_exclusions()
        return set(exclusiones) | {
            "concentracion",
            "presentacion",
            "principio_activo",
        }

    def clean(self):
        datos = super().clean()

        seleccionados = list(datos.get("principios_activos") or [])
        nuevo = " ".join((datos.get("principio_activo_nuevo") or "").split())
        nombres = [" ".join(p.nombre.split()) for p in seleccionados]
        if nuevo and not any(n.lower() == nuevo.lower() for n in nombres):
            nombres.append(nuevo)
        if not nombres:
            legacy = " ".join((datos.get("principio_activo") or "").split())
            nombres = [
                " ".join(parte.split())
                for parte in legacy.split("+")
                if parte.strip()
            ]
        if not nombres:
            self.add_error(
                "principios_activos",
                "Seleccione al menos un principio activo o indique uno nuevo.",
            )
        datos["principio_activo"] = " + ".join(nombres)

        opcion = datos.get("presentacion_opcion")
        personalizada = (datos.get("presentacion_otra") or "").strip()
        if opcion == OTRA:
            if not personalizada:
                self.add_error(
                    "presentacion_otra",
                    "Indique la presentación personalizada.",
                )
            else:
                datos["presentacion"] = personalizada
        elif opcion:
            datos["presentacion"] = opcion

        modo = datos.get("concentracion_modo")
        if modo == MODO_COMPLETA:
            completa = (datos.get("concentracion_completa") or "").strip()
            if not completa:
                self.add_error(
                    "concentracion_completa",
                    "Indique la concentración completa.",
                )
            else:
                datos["concentracion"] = completa
        else:
            valor = (datos.get("concentracion_valor") or "").strip()
            if not valor:
                self.add_error(
                    "concentracion_valor",
                    "Indique el valor de la concentración.",
                )

            unidad_opcion = datos.get("unidad_opcion")
            unidad = ""
            if not unidad_opcion:
                self.add_error(
                    "unidad_opcion", "Seleccione una unidad de medida."
                )
            elif unidad_opcion == OTRA:
                unidad = (datos.get("unidad_otra") or "").strip()
                if not unidad:
                    self.add_error(
                        "unidad_otra", "Indique la unidad personalizada."
                    )
            else:
                unidad = unidad_opcion

            if valor and unidad:
                datos["concentracion"] = f"{valor} {unidad}"

        # Medicamento.clean() valida todos sus campos aunque el ModelForm los
        # excluya. Se asigna un valor provisional cuando la validación del
        # formulario no pudo construir el valor final; ese valor nunca se guarda
        # porque las vistas usan datos_para_servicio().
        self.instance.concentracion = datos.get("concentracion") or "sin definir"
        self.instance.presentacion = datos.get("presentacion") or "sin definir"
        self.instance.principio_activo = (
            datos.get("principio_activo") or "sin definir"
        )
        return datos

    def datos_para_servicio(self):
        """Devuelve solo los campos que el modelo/servicio esperan."""
        campos = (
            "codigo_cup",
            "nombre",
            "principio_activo",
            "concentracion",
            "presentacion",
            "forma_farmaceutica",
            "presentacion_comercial",
            "contenido_envase",
            "descripcion",
            "activo",
            "principios_activos",
            "principio_activo_nuevo",
        )
        return {
            campo: self.cleaned_data[campo]
            for campo in campos
            if campo in self.cleaned_data
        }
