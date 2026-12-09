"""Pruebas de los formularios de inventario.

Se ejecutan con ``config.settings_tests`` (SQLite en memoria). Comprueban las
validaciones propias de los formularios y que la farmacia, el trabajador, la
asignación y el inventario no puedan manipularse desde los datos enviados.
"""

from django.test import TestCase

from apps.medicines.models import Medicamento
from apps.pharmacies.models import Farmacia, Municipio, Provincia

from .forms import (
    InventarioCorreccionForm,
    InventarioEntradaForm,
    InventarioInicialForm,
    InventarioSalidaForm,
)
from .models import Inventario
from .services import generar_clave_idempotencia

CLAVE_VALIDA = generar_clave_idempotencia()


class BaseFormulariosInventarioTests(TestCase):
    """Datos comunes para las pruebas de formularios."""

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
        )
        self.otra_farmacia = Farmacia.objects.create(
            codigo="F-002",
            nombre="Farmacia del Este",
            municipio=self.municipio,
            direccion="Calle 3 #4",
        )

        self.medicamento = self._crear_medicamento("Paracetamol", "500 mg")
        self.medicamento_libre = self._crear_medicamento(
            "Ibuprofeno", "400 mg"
        )
        self.medicamento_otra_farmacia = self._crear_medicamento(
            "Loratadina", "10 mg"
        )
        self.medicamento_inactivo = self._crear_medicamento(
            "Amoxicilina", "500 mg", activo=False
        )

        self.inventario = Inventario.objects.create(
            farmacia=self.farmacia,
            medicamento=self.medicamento,
            cantidad=10,
        )
        self.inventario_inactivo = Inventario.objects.create(
            farmacia=self.farmacia,
            medicamento=self.medicamento_inactivo,
            cantidad=5,
        )
        self.inventario_otra_farmacia = Inventario.objects.create(
            farmacia=self.otra_farmacia,
            medicamento=self.medicamento_otra_farmacia,
            cantidad=3,
        )

    def _crear_medicamento(self, nombre, concentracion, activo=True):
        return Medicamento.objects.create(
            nombre=nombre,
            principio_activo=nombre,
            concentracion=concentracion,
            presentacion="tabletas",
            activo=activo,
        )

    def _datos_iniciales(self, **extra):
        datos = {
            "clave_idempotencia": CLAVE_VALIDA,
            "medicamento": self.medicamento_libre.pk,
            "cantidad": "12",
            "observacion": "Carga inicial",
        }
        datos.update(extra)
        return datos

    def _formulario_inicial(self, datos=None, **kwargs):
        return InventarioInicialForm(
            datos if datos is not None else self._datos_iniciales(),
            farmacia=kwargs.pop("farmacia", self.farmacia),
            **kwargs,
        )


class InventarioInicialFormTests(BaseFormulariosInventarioTests):
    def test_formulario_valido(self):
        formulario = self._formulario_inicial()

        self.assertTrue(formulario.is_valid(), formulario.errors)
        self.assertEqual(formulario.cleaned_data["cantidad"], 12)
        self.assertEqual(
            formulario.cleaned_data["observacion"], "Carga inicial"
        )

    def test_permite_cantidad_cero(self):
        formulario = self._formulario_inicial(
            self._datos_iniciales(cantidad="0")
        )

        self.assertTrue(formulario.is_valid(), formulario.errors)
        self.assertEqual(formulario.cleaned_data["cantidad"], 0)

    def test_observacion_es_opcional(self):
        formulario = self._formulario_inicial(
            self._datos_iniciales(observacion="")
        )

        self.assertTrue(formulario.is_valid(), formulario.errors)
        self.assertEqual(formulario.cleaned_data["observacion"], "")

    def test_rechaza_cantidad_negativa(self):
        formulario = self._formulario_inicial(
            self._datos_iniciales(cantidad="-1")
        )

        self.assertFalse(formulario.is_valid())
        self.assertIn("cantidad", formulario.errors)
        self.assertIn(
            "no puede ser negativa", formulario.errors["cantidad"][0]
        )

    def test_rechaza_cantidad_vacia(self):
        formulario = self._formulario_inicial(
            self._datos_iniciales(cantidad="")
        )

        self.assertFalse(formulario.is_valid())
        self.assertIn("Indica una cantidad.", formulario.errors["cantidad"])

    def test_rechaza_cantidad_no_entera(self):
        formulario = self._formulario_inicial(
            self._datos_iniciales(cantidad="1.5")
        )

        self.assertFalse(formulario.is_valid())
        self.assertIn(
            "Introduce un número entero.", formulario.errors["cantidad"]
        )

    def test_rechaza_medicamento_inactivo(self):
        formulario = self._formulario_inicial(
            self._datos_iniciales(medicamento=self.medicamento_inactivo.pk)
        )

        self.assertFalse(formulario.is_valid())
        self.assertIn("medicamento", formulario.errors)

    def test_rechaza_medicamento_inexistente(self):
        formulario = self._formulario_inicial(
            self._datos_iniciales(medicamento=999999)
        )

        self.assertFalse(formulario.is_valid())
        self.assertIn("medicamento", formulario.errors)

    def test_excluye_medicamento_con_inventario_en_la_farmacia(self):
        formulario = self._formulario_inicial()
        queryset = formulario.fields["medicamento"].queryset

        self.assertNotIn(self.medicamento, queryset)

        formulario = self._formulario_inicial(
            self._datos_iniciales(medicamento=self.medicamento.pk)
        )
        self.assertFalse(formulario.is_valid())
        self.assertIn("medicamento", formulario.errors)

    def test_incluye_medicamento_con_inventario_en_otra_farmacia(self):
        formulario = self._formulario_inicial()
        queryset = formulario.fields["medicamento"].queryset

        self.assertIn(self.medicamento_otra_farmacia, queryset)

        formulario = self._formulario_inicial(
            self._datos_iniciales(
                medicamento=self.medicamento_otra_farmacia.pk
            )
        )
        self.assertTrue(formulario.is_valid(), formulario.errors)

    def test_solo_ofrece_medicamentos_activos(self):
        formulario = self._formulario_inicial()
        queryset = formulario.fields["medicamento"].queryset

        self.assertTrue(all(medicamento.activo for medicamento in queryset))
        self.assertNotIn(self.medicamento_inactivo, queryset)

    def test_ignora_datos_de_contexto_manipulados(self):
        datos = self._datos_iniciales(
            farmacia=self.otra_farmacia.pk,
            trabajador=999,
            asignacion=999,
            inventario=999,
        )
        formulario = self._formulario_inicial(datos)

        self.assertTrue(formulario.is_valid(), formulario.errors)
        self.assertEqual(formulario.farmacia, self.farmacia)
        for campo in ("farmacia", "trabajador", "asignacion", "inventario"):
            self.assertNotIn(campo, formulario.cleaned_data)
        self.assertNotIn(
            self.medicamento,
            formulario.fields["medicamento"].queryset,
        )


class InventarioEntradaFormTests(BaseFormulariosInventarioTests):
    def test_formulario_valido(self):
        formulario = InventarioEntradaForm(
            {"clave_idempotencia": CLAVE_VALIDA, "cantidad": "5", "observacion": "Compra"},
            inventario=self.inventario,
        )

        self.assertTrue(formulario.is_valid(), formulario.errors)
        self.assertEqual(formulario.cleaned_data["cantidad"], 5)

    def test_observacion_es_opcional(self):
        formulario = InventarioEntradaForm(
            {"clave_idempotencia": CLAVE_VALIDA, "cantidad": "5"}, inventario=self.inventario
        )

        self.assertTrue(formulario.is_valid(), formulario.errors)
        self.assertEqual(formulario.cleaned_data["observacion"], "")

    def test_rechaza_cantidad_cero(self):
        formulario = InventarioEntradaForm(
            {"clave_idempotencia": CLAVE_VALIDA, "cantidad": "0"}, inventario=self.inventario
        )

        self.assertFalse(formulario.is_valid())
        self.assertIn("cantidad", formulario.errors)
        self.assertIn(
            "mayor que cero", formulario.errors["cantidad"][0]
        )

    def test_rechaza_cantidad_negativa(self):
        formulario = InventarioEntradaForm(
            {"clave_idempotencia": CLAVE_VALIDA, "cantidad": "-2"}, inventario=self.inventario
        )

        self.assertFalse(formulario.is_valid())
        self.assertIn("cantidad", formulario.errors)

    def test_rechaza_cantidad_no_entera(self):
        formulario = InventarioEntradaForm(
            {"clave_idempotencia": CLAVE_VALIDA, "cantidad": "dos"}, inventario=self.inventario
        )

        self.assertFalse(formulario.is_valid())
        self.assertIn("cantidad", formulario.errors)

    def test_rechaza_medicamento_inactivo(self):
        formulario = InventarioEntradaForm(
            {"clave_idempotencia": CLAVE_VALIDA, "cantidad": "1"}, inventario=self.inventario_inactivo
        )

        self.assertFalse(formulario.is_valid())
        self.assertIn(
            "No se pueden registrar entradas de un medicamento inactivo.",
            formulario.non_field_errors(),
        )

    def test_no_impone_un_maximo_comercial(self):
        formulario = InventarioEntradaForm(
            {"clave_idempotencia": CLAVE_VALIDA, "cantidad": "1000000000"}, inventario=self.inventario
        )

        self.assertTrue(formulario.is_valid(), formulario.errors)
        self.assertEqual(formulario.cleaned_data["cantidad"], 1000000000)

    def test_ignora_datos_de_contexto_manipulados(self):
        formulario = InventarioEntradaForm(
            {
                "clave_idempotencia": CLAVE_VALIDA,
                "cantidad": "1",
                "farmacia": self.otra_farmacia.pk,
                "trabajador": 999,
                "asignacion": 999,
                "inventario": 999,
            },
            inventario=self.inventario,
        )

        self.assertTrue(formulario.is_valid(), formulario.errors)
        self.assertEqual(set(formulario.cleaned_data), {"clave_idempotencia", "cantidad", "observacion"})
        self.assertEqual(formulario.inventario, self.inventario)


class InventarioSalidaFormTests(BaseFormulariosInventarioTests):
    def test_formulario_valido(self):
        formulario = InventarioSalidaForm(
            {"clave_idempotencia": CLAVE_VALIDA, "cantidad": "3", "observacion": "Dispensación"},
            inventario=self.inventario,
        )

        self.assertTrue(formulario.is_valid(), formulario.errors)
        self.assertEqual(formulario.cleaned_data["cantidad"], 3)

    def test_permite_agotar_las_existencias(self):
        formulario = InventarioSalidaForm(
            {"clave_idempotencia": CLAVE_VALIDA, "cantidad": "10"}, inventario=self.inventario
        )

        self.assertTrue(formulario.is_valid(), formulario.errors)
        self.assertEqual(formulario.cleaned_data["cantidad"], 10)

    def test_rechaza_cantidad_superior_a_las_existencias(self):
        formulario = InventarioSalidaForm(
            {"clave_idempotencia": CLAVE_VALIDA, "cantidad": "11"}, inventario=self.inventario
        )

        self.assertFalse(formulario.is_valid())
        self.assertIn(
            "La salida supera las existencias disponibles.",
            formulario.errors["cantidad"],
        )

    def test_rechaza_cantidad_cero(self):
        formulario = InventarioSalidaForm(
            {"clave_idempotencia": CLAVE_VALIDA, "cantidad": "0"}, inventario=self.inventario
        )

        self.assertFalse(formulario.is_valid())
        self.assertIn("cantidad", formulario.errors)

    def test_rechaza_cantidad_negativa(self):
        formulario = InventarioSalidaForm(
            {"clave_idempotencia": CLAVE_VALIDA, "cantidad": "-1"}, inventario=self.inventario
        )

        self.assertFalse(formulario.is_valid())
        self.assertIn("cantidad", formulario.errors)

    def test_permite_salida_de_medicamento_inactivo(self):
        formulario = InventarioSalidaForm(
            {"clave_idempotencia": CLAVE_VALIDA, "cantidad": "2"}, inventario=self.inventario_inactivo
        )

        self.assertTrue(formulario.is_valid(), formulario.errors)

    def test_ignora_datos_de_contexto_manipulados(self):
        formulario = InventarioSalidaForm(
            {
                "clave_idempotencia": CLAVE_VALIDA,
                "cantidad": "1",
                "farmacia": self.otra_farmacia.pk,
                "trabajador": 999,
                "asignacion": 999,
                "inventario": 999,
            },
            inventario=self.inventario,
        )

        self.assertTrue(formulario.is_valid(), formulario.errors)
        self.assertEqual(set(formulario.cleaned_data), {"clave_idempotencia", "cantidad", "observacion"})


class InventarioCorreccionFormTests(BaseFormulariosInventarioTests):
    def test_formulario_valido_con_cantidad_cero(self):
        formulario = InventarioCorreccionForm(
            {"clave_idempotencia": CLAVE_VALIDA, "cantidad": "0", "observacion": "Conteo físico"},
            inventario=self.inventario,
        )

        self.assertTrue(formulario.is_valid(), formulario.errors)
        self.assertEqual(formulario.cleaned_data["cantidad"], 0)

    def test_formulario_valido_con_aumento(self):
        formulario = InventarioCorreccionForm(
            {"clave_idempotencia": CLAVE_VALIDA, "cantidad": "20", "observacion": "Conteo físico"},
            inventario=self.inventario,
        )

        self.assertTrue(formulario.is_valid(), formulario.errors)
        self.assertEqual(formulario.cleaned_data["cantidad"], 20)

    def test_rechaza_correccion_sin_observacion(self):
        formulario = InventarioCorreccionForm(
            {"clave_idempotencia": CLAVE_VALIDA, "cantidad": "5"}, inventario=self.inventario
        )

        self.assertFalse(formulario.is_valid())
        self.assertIn(
            "Indica el motivo de la corrección.",
            formulario.errors["observacion"],
        )

    def test_rechaza_observacion_vacia(self):
        formulario = InventarioCorreccionForm(
            {"clave_idempotencia": CLAVE_VALIDA, "cantidad": "5", "observacion": "   "},
            inventario=self.inventario,
        )

        self.assertFalse(formulario.is_valid())
        self.assertIn("observacion", formulario.errors)

    def test_rechaza_cantidad_negativa(self):
        formulario = InventarioCorreccionForm(
            {"clave_idempotencia": CLAVE_VALIDA, "cantidad": "-1", "observacion": "Conteo físico"},
            inventario=self.inventario,
        )

        self.assertFalse(formulario.is_valid())
        self.assertIn("cantidad", formulario.errors)

    def test_rechaza_cantidad_igual_a_la_actual(self):
        formulario = InventarioCorreccionForm(
            {"clave_idempotencia": CLAVE_VALIDA, "cantidad": "10", "observacion": "Conteo físico"},
            inventario=self.inventario,
        )

        self.assertFalse(formulario.is_valid())
        self.assertIn(
            "debe ser distinta de la actual",
            formulario.errors["cantidad"][0],
        )

    def test_recorta_la_observacion(self):
        formulario = InventarioCorreccionForm(
            {"clave_idempotencia": CLAVE_VALIDA, "cantidad": "7", "observacion": "  Ajuste  "},
            inventario=self.inventario,
        )

        self.assertTrue(formulario.is_valid(), formulario.errors)
        self.assertEqual(formulario.cleaned_data["observacion"], "Ajuste")

    def test_ignora_datos_de_contexto_manipulados(self):
        formulario = InventarioCorreccionForm(
            {
                "clave_idempotencia": CLAVE_VALIDA,
                "cantidad": "7",
                "observacion": "Ajuste",
                "farmacia": self.otra_farmacia.pk,
                "trabajador": 999,
                "asignacion": 999,
                "inventario": 999,
            },
            inventario=self.inventario,
        )

        self.assertTrue(formulario.is_valid(), formulario.errors)
        self.assertEqual(set(formulario.cleaned_data), {"clave_idempotencia", "cantidad", "observacion"})


class FormulariosSinCamposDeContextoTests(BaseFormulariosInventarioTests):
    def test_ningun_formulario_expone_campos_de_contexto(self):
        formularios = (
            self._formulario_inicial(),
            InventarioEntradaForm(inventario=self.inventario),
            InventarioSalidaForm(inventario=self.inventario),
            InventarioCorreccionForm(inventario=self.inventario),
        )

        for formulario in formularios:
            with self.subTest(formulario=type(formulario).__name__):
                for campo in (
                    "farmacia",
                    "trabajador",
                    "asignacion",
                    "inventario",
                ):
                    self.assertNotIn(campo, formulario.fields)

    def test_campos_de_cada_formulario(self):
        self.assertEqual(
            set(self._formulario_inicial().fields),
            {
                "clave_idempotencia",
                "medicamento",
                "cantidad",
                "observacion",
            },
        )
        for formulario in (
            InventarioEntradaForm(inventario=self.inventario),
            InventarioSalidaForm(inventario=self.inventario),
            InventarioCorreccionForm(inventario=self.inventario),
        ):
            with self.subTest(formulario=type(formulario).__name__):
                self.assertEqual(
                    set(formulario.fields), {"clave_idempotencia", "cantidad", "observacion"}
                )

    def test_los_formularios_de_operacion_exigen_inventario_guardado(self):
        for clase in (
            InventarioEntradaForm,
            InventarioSalidaForm,
            InventarioCorreccionForm,
        ):
            with self.subTest(formulario=clase.__name__):
                with self.assertRaises(ValueError):
                    clase(inventario=None)
                with self.assertRaises(ValueError):
                    clase(inventario=Inventario())

    def test_el_formulario_inicial_exige_farmacia_guardada(self):
        with self.assertRaises(ValueError):
            InventarioInicialForm(farmacia=None)
        with self.assertRaises(ValueError):
            InventarioInicialForm(farmacia=Farmacia())
