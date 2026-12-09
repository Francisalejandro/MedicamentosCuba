"""Pruebas del formulario guiado de presentación y concentración.

Comprueba que los valores finales se construyen en los campos de texto
originales y que los medicamentos existentes se editan sin perder información.
"""

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from apps.medicines.forms import MODO_COMPLETA, MODO_SIMPLE, OTRA, MedicamentoForm
from apps.medicines.models import Medicamento

User = get_user_model()
PASSWORD = "Clave-Formulario-2026!"


class FormularioMedicamentoTests(TestCase):
    def datos(self, **cambios):
        datos = {
            "nombre": "Paracetamol",
            "principio_activo": "Paracetamol",
            "concentracion_modo": MODO_SIMPLE,
            "concentracion_valor": "500",
            "unidad_opcion": "mg",
            "concentracion_completa": "",
            "presentacion_opcion": "Tableta",
            "presentacion_otra": "",
            "descripcion": "Analgésico.",
            "activo": "on",
        }
        datos.update(cambios)
        return datos

    def test_presentacion_y_unidad_predefinidas(self):
        formulario = MedicamentoForm(data=self.datos())

        self.assertTrue(formulario.is_valid(), formulario.errors)
        self.assertEqual(formulario.cleaned_data["presentacion"], "Tableta")
        self.assertEqual(formulario.cleaned_data["concentracion"], "500 mg")

    def test_presentacion_personalizada(self):
        formulario = MedicamentoForm(
            data=self.datos(
                presentacion_opcion=OTRA,
                presentacion_otra="Comprimido bucodispersable",
            )
        )

        self.assertTrue(formulario.is_valid(), formulario.errors)
        self.assertEqual(
            formulario.cleaned_data["presentacion"],
            "Comprimido bucodispersable",
        )
        self.assertEqual(formulario.cleaned_data["concentracion"], "500 mg")

    def test_presentacion_personalizada_vacia_rechazada(self):
        formulario = MedicamentoForm(
            data=self.datos(presentacion_opcion=OTRA, presentacion_otra="   ")
        )

        self.assertFalse(formulario.is_valid())
        self.assertIn("presentacion_otra", formulario.errors)

    def test_unidad_personalizada(self):
        formulario = MedicamentoForm(
            data=self.datos(
                concentracion_valor="100",
                unidad_opcion=OTRA,
                unidad_otra="mcg/100 mL",
            )
        )

        self.assertTrue(formulario.is_valid(), formulario.errors)
        self.assertEqual(
            formulario.cleaned_data["concentracion"], "100 mcg/100 mL"
        )

    def test_unidad_personalizada_vacia_rechazada(self):
        formulario = MedicamentoForm(
            data=self.datos(unidad_opcion=OTRA, unidad_otra="")
        )

        self.assertFalse(formulario.is_valid())
        self.assertIn("unidad_otra", formulario.errors)

    def test_concentracion_compuesta(self):
        formulario = MedicamentoForm(
            data=self.datos(
                concentracion_modo=MODO_COMPLETA,
                concentracion_completa="500 mg + 125 mg",
            )
        )

        self.assertTrue(formulario.is_valid(), formulario.errors)
        self.assertEqual(
            formulario.cleaned_data["concentracion"], "500 mg + 125 mg"
        )

    def test_concentracion_porcentaje_y_unidad_internacional(self):
        porcentaje = MedicamentoForm(
            data=self.datos(
                concentracion_valor="0,9", unidad_opcion="%"
            )
        )
        ui = MedicamentoForm(
            data=self.datos(
                concentracion_valor="100", unidad_opcion="UI/mL"
            )
        )

        self.assertTrue(porcentaje.is_valid(), porcentaje.errors)
        self.assertEqual(
            porcentaje.cleaned_data["concentracion"], "0,9 %"
        )
        self.assertTrue(ui.is_valid(), ui.errors)
        self.assertEqual(ui.cleaned_data["concentracion"], "100 UI/mL")

    def test_concentracion_completa_vacia_rechazada(self):
        formulario = MedicamentoForm(
            data=self.datos(
                concentracion_modo=MODO_COMPLETA,
                concentracion_completa="",
            )
        )

        self.assertFalse(formulario.is_valid())
        self.assertIn("concentracion_completa", formulario.errors)

    def test_valor_de_concentracion_vacio_rechazado(self):
        formulario = MedicamentoForm(
            data=self.datos(concentracion_valor="")
        )

        self.assertFalse(formulario.is_valid())
        self.assertIn("concentracion_valor", formulario.errors)

    def test_unidad_no_seleccionada_rechazada(self):
        formulario = MedicamentoForm(
            data=self.datos(unidad_opcion="")
        )

        self.assertFalse(formulario.is_valid())
        self.assertIn("unidad_opcion", formulario.errors)

    def test_datos_para_servicio_solo_incluyen_campos_del_modelo(self):
        formulario = MedicamentoForm(data=self.datos())

        self.assertTrue(formulario.is_valid(), formulario.errors)
        datos = formulario.datos_para_servicio()
        self.assertEqual(
            set(datos),
            {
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
            },
        )

    def test_edicion_de_presentacion_no_listada_conserva_el_valor(self):
        medicamento = Medicamento.objects.create(
            nombre="Solución antigua",
            principio_activo="Cloruro de sodio",
            concentracion="0,9 %",
            presentacion="tabletas",
        )
        formulario = MedicamentoForm(instance=medicamento)

        self.assertEqual(formulario.fields["presentacion_opcion"].initial, OTRA)
        self.assertEqual(
            formulario.fields["presentacion_otra"].initial, "tabletas"
        )
        self.assertEqual(
            formulario.fields["concentracion_modo"].initial, MODO_SIMPLE
        )
        self.assertEqual(
            formulario.fields["concentracion_valor"].initial, "0,9"
        )
        self.assertEqual(formulario.fields["unidad_opcion"].initial, "%")

        datos = self.datos(
            nombre="Solución antigua",
            principio_activo="Cloruro de sodio",
            concentracion_valor="0,9",
            unidad_opcion="%",
            presentacion_opcion=OTRA,
            presentacion_otra="tabletas",
        )
        editado = MedicamentoForm(data=datos, instance=medicamento)

        self.assertTrue(editado.is_valid(), editado.errors)
        self.assertEqual(editado.cleaned_data["presentacion"], "tabletas")
        self.assertEqual(editado.cleaned_data["concentracion"], "0,9 %")

    def test_edicion_de_concentracion_compuesta_conserva_el_valor(self):
        medicamento = Medicamento.objects.create(
            nombre="Amoxicilina",
            principio_activo="Amoxicilina",
            concentracion="500 mg + 125 mg",
            presentacion="Polvo para suspensión oral",
        )
        formulario = MedicamentoForm(instance=medicamento)

        self.assertEqual(
            formulario.fields["concentracion_modo"].initial, MODO_COMPLETA
        )
        self.assertEqual(
            formulario.fields["concentracion_completa"].initial,
            "500 mg + 125 mg",
        )
        self.assertEqual(
            formulario.fields["presentacion_opcion"].initial,
            "Polvo para suspensión oral",
        )

        datos = self.datos(
            nombre="Amoxicilina",
            principio_activo="Amoxicilina",
            concentracion_modo=MODO_COMPLETA,
            concentracion_completa="500 mg + 125 mg",
            presentacion_opcion="Polvo para suspensión oral",
        )
        editado = MedicamentoForm(data=datos, instance=medicamento)

        self.assertTrue(editado.is_valid(), editado.errors)
        self.assertEqual(
            editado.cleaned_data["concentracion"], "500 mg + 125 mg"
        )
        self.assertEqual(
            editado.cleaned_data["presentacion"],
            "Polvo para suspensión oral",
        )


class VistaFormularioMedicamentoTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            "admin_formulario",
            "admin_formulario@example.com",
            PASSWORD,
            role=User.Role.ADMIN,
        )
        self.client.force_login(self.admin)

    def test_formulario_incluye_campos_dinamicos_y_diseno_adaptable(self):
        respuesta = self.client.get(reverse("medicamento_create"))

        self.assertEqual(respuesta.status_code, 200)
        contenido = respuesta.content.decode()
        self.assertIn('data-dynamic="presentacion-otra"', contenido)
        self.assertIn('data-dynamic="concentracion-completa"', contenido)
        self.assertIn('data-dynamic-unit="unidad-otra"', contenido)
        self.assertIn("actualizarCampos", contenido)
        self.assertIn('name="viewport"', contenido)

    def test_duplicado_detectado_con_valores_construidos(self):
        datos = {
            "nombre": "Paracetamol",
            "principio_activo": "Paracetamol",
            "concentracion_modo": MODO_SIMPLE,
            "concentracion_valor": "500",
            "unidad_opcion": "mg",
            "presentacion_opcion": "Tableta",
            "descripcion": "",
            "activo": "on",
        }
        Medicamento.objects.create(
            nombre="Paracetamol",
            principio_activo="Paracetamol",
            concentracion="500 mg",
            presentacion="Tableta",
        )

        respuesta = self.client.post(reverse("medicamento_create"), datos)

        self.assertEqual(respuesta.status_code, 200)
        self.assertTrue(respuesta.context["form"].errors)
        self.assertEqual(Medicamento.objects.count(), 1)
