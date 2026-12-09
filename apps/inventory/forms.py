"""Formularios de gestión de existencias de inventario.

Los formularios solo validan los datos que introduce el trabajador. La farmacia,
el trabajador, la asignación y el inventario se reciben por ``__init__`` desde
la vista, nunca como campos del formulario, y las operaciones se ejecutan con
los servicios transaccionales de ``apps.inventory.services``.

Las reglas de cantidad y de contexto laboral siguen siendo responsabilidad de
los servicios y de los modelos. Los formularios añaden comprobaciones tempranas
para mostrar errores comprensibles, pero no las sustituyen.
"""

from django import forms
from django.core.validators import RegexValidator

from apps.medicines.models import Medicamento

MENSAJE_CANTIDAD_NO_NEGATIVA = "La cantidad no puede ser negativa."
MENSAJE_CANTIDAD_POSITIVA = "La cantidad debe ser mayor que cero."
PATRON_CLAVE_IDEMPOTENCIA = r"^[A-Za-z0-9_-]{32,128}$"


def _campo_clave_idempotencia():
    """Campo oculto con la clave generada por el servidor."""

    return forms.CharField(
        label="Clave de la operación",
        required=True,
        widget=forms.HiddenInput(),
        validators=[
            RegexValidator(
                PATRON_CLAVE_IDEMPOTENCIA,
                "La clave de la operación no es válida.",
            )
        ],
        error_messages={
            "required": (
                "La operación no incluyó una clave válida. "
                "Vuelve a abrir el formulario."
            )
        },
    )


def _campo_cantidad(*, etiqueta, minimo, ayuda):
    """Crea un campo entero con el mínimo indicado y mensajes en español."""
    mensaje_minimo = (
        MENSAJE_CANTIDAD_NO_NEGATIVA
        if minimo == 0
        else MENSAJE_CANTIDAD_POSITIVA
    )
    return forms.IntegerField(
        label=etiqueta,
        min_value=minimo,
        help_text=ayuda,
        widget=forms.NumberInput(
            attrs={
                "min": minimo,
                "step": "1",
                "inputmode": "numeric",
            }
        ),
        error_messages={
            "required": "Indica una cantidad.",
            "invalid": "Introduce un número entero.",
            "min_value": mensaje_minimo,
        },
    )


def _campo_observacion(*, obligatoria, ayuda):
    """Crea el campo de observación con la obligatoriedad indicada."""
    errores = {}
    if obligatoria:
        errores["required"] = "Indica el motivo de la corrección."

    return forms.CharField(
        label="Observación" if not obligatoria else "Motivo de la corrección",
        required=obligatoria,
        help_text=ayuda,
        widget=forms.Textarea(
            attrs={
                "rows": 3,
                "placeholder": (
                    "Explica el motivo de la corrección"
                    if obligatoria
                    else "Observación opcional"
                ),
            }
        ),
        error_messages=errores,
    )


class InventarioInicialForm(forms.Form):
    """Registro inicial de existencias de un medicamento en una farmacia.

    La farmacia se recibe desde la vista y se usa para limitar el selector a
    medicamentos activos que todavía no tienen inventario en esa farmacia. El
    formulario no permite elegir farmacia, trabajador ni asignación.
    """

    clave_idempotencia = _campo_clave_idempotencia()
    medicamento = forms.ModelChoiceField(
        label="Medicamento",
        queryset=Medicamento.objects.none(),
        empty_label="Seleccione un medicamento",
        error_messages={
            "required": "Selecciona un medicamento.",
            "invalid_choice": (
                "Selecciona un medicamento activo que no tenga existencias "
                "registradas en esta farmacia."
            ),
        },
    )
    cantidad = _campo_cantidad(
        etiqueta="Cantidad inicial",
        minimo=0,
        ayuda=(
            "Presentaciones comerciales disponibles. Puede ser cero si el "
            "medicamento está agotado."
        ),
    )
    observacion = _campo_observacion(
        obligatoria=False,
        ayuda="Opcional. Se conservará en el historial del movimiento.",
    )

    def __init__(self, *args, farmacia, **kwargs):
        if farmacia is None or getattr(farmacia, "pk", None) is None:
            raise ValueError(
                "InventarioInicialForm requiere una farmacia guardada."
            )

        super().__init__(*args, **kwargs)
        self.farmacia = farmacia

        medicamentos = Medicamento.objects.filter(activo=True)
        medicamentos = medicamentos.exclude(inventarios__farmacia=farmacia)
        medicamentos = medicamentos.order_by(
            "nombre",
            "concentracion",
            "presentacion",
        )
        self.fields["medicamento"].queryset = medicamentos
        self.sin_medicamentos = not medicamentos.exists()
        if self.sin_medicamentos:
            self.fields["medicamento"].empty_label = (
                "No hay medicamentos disponibles en el catálogo"
            )


class InventarioEntradaForm(forms.Form):
    """Entrada de existencias sobre un inventario existente.

    El inventario se recibe desde la vista. No se admiten entradas de
    medicamentos inactivos, porque el catálogo ya no los ofrece para operar.
    """

    clave_idempotencia = _campo_clave_idempotencia()
    cantidad = _campo_cantidad(
        etiqueta="Cantidad que entra",
        minimo=1,
        ayuda="Presentaciones comerciales que se suman a las existencias.",
    )
    observacion = _campo_observacion(
        obligatoria=False,
        ayuda="Opcional. Se conservará en el historial del movimiento.",
    )

    def __init__(self, *args, inventario, **kwargs):
        if inventario is None or getattr(inventario, "pk", None) is None:
            raise ValueError(
                "InventarioEntradaForm requiere un inventario guardado."
            )

        super().__init__(*args, **kwargs)
        self.inventario = inventario

    def clean(self):
        datos = super().clean()
        if not self.inventario.medicamento.activo:
            raise forms.ValidationError(
                "No se pueden registrar entradas de un medicamento inactivo."
            )
        return datos


class InventarioSalidaForm(forms.Form):
    """Salida de existencias sobre un inventario existente.

    Las salidas de medicamentos inactivos están permitidas para poder agotar
    las existencias que ya estén registradas. La cantidad no puede superar las
    existencias actuales; el servicio vuelve a comprobarlo dentro de la
    transacción.
    """

    clave_idempotencia = _campo_clave_idempotencia()
    cantidad = _campo_cantidad(
        etiqueta="Cantidad que sale",
        minimo=1,
        ayuda=(
            "Presentaciones comerciales que se descuentan. No puede superar "
            "las existencias actuales."
        ),
    )
    observacion = _campo_observacion(
        obligatoria=False,
        ayuda="Opcional. Se conservará en el historial del movimiento.",
    )

    def __init__(self, *args, inventario, **kwargs):
        if inventario is None or getattr(inventario, "pk", None) is None:
            raise ValueError(
                "InventarioSalidaForm requiere un inventario guardado."
            )

        super().__init__(*args, **kwargs)
        self.inventario = inventario

    def clean(self):
        datos = super().clean()
        cantidad = datos.get("cantidad")
        if cantidad is not None and cantidad > self.inventario.cantidad:
            self.add_error(
                "cantidad",
                "La salida supera las existencias disponibles.",
            )
        return datos


class InventarioCorreccionForm(forms.Form):
    """Corrección absoluta de las existencias de un inventario.

    La cantidad final puede ser cero y no se impone un máximo comercial. La
    observación es obligatoria para explicar el cambio. El servicio rechaza
    además los movimientos sin efecto y vuelve a validar el contexto laboral.
    """

    clave_idempotencia = _campo_clave_idempotencia()
    cantidad = _campo_cantidad(
        etiqueta="Nueva cantidad",
        minimo=0,
        ayuda=(
            "Nueva cantidad total de presentaciones comerciales. Puede ser "
            "cero si el medicamento está agotado."
        ),
    )
    observacion = _campo_observacion(
        obligatoria=True,
        ayuda="Obligatoria. Explica por qué cambia la cantidad.",
    )

    def __init__(self, *args, inventario, **kwargs):
        if inventario is None or getattr(inventario, "pk", None) is None:
            raise ValueError(
                "InventarioCorreccionForm requiere un inventario guardado."
            )

        super().__init__(*args, **kwargs)
        self.inventario = inventario

    def clean(self):
        datos = super().clean()
        cantidad = datos.get("cantidad")
        if cantidad is not None and cantidad == self.inventario.cantidad:
            self.add_error(
                "cantidad",
                (
                    "La cantidad debe ser distinta de la actual; no se "
                    "registran movimientos sin efecto."
                ),
            )
        return datos
