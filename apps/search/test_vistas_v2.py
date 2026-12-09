"""Pruebas de la integración web del Buscador V2 (Etapa F).

Se ejecutan con ``config.settings_tests`` (SQLite en memoria). No crean
datos permanentes ni conectan con PostgreSQL.

La integración está controlada por ``BUSCADOR_V2_ACTIVO`` (False por
defecto): con el flag activo la vista ``buscar`` delega en
``buscar_medicamentos_v2``; con el flag en su valor predeterminado, V1
responde exactamente como antes.
"""

from django.conf import settings
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.inventory.models import Inventario
from apps.medicines.models import (
    AliasMedicamento,
    Medicamento,
    MedicamentoPrincipio,
    obtener_o_crear_principio,
)
from apps.pharmacies.models import Farmacia, Municipio, Provincia

CUP = "33891885350000"


def _crear_med(nombre, concentracion, forma, principios=(), codigo_cup=None):
    medicamento = Medicamento.objects.create(
        nombre=nombre,
        principio_activo=" + ".join(principios) if principios else nombre,
        concentracion=concentracion,
        forma_farmaceutica=forma,
        presentacion=forma,
        codigo_cup=codigo_cup,
    )
    for orden, principio in enumerate(principios, start=1):
        MedicamentoPrincipio.objects.create(
            medicamento=medicamento,
            principio_activo=obtener_o_crear_principio(principio),
            orden=orden,
        )
    return medicamento


def _crear_alias(medicamento, nombre, activo=True):
    return AliasMedicamento.objects.create(
        medicamento=medicamento,
        nombre=nombre,
        activo=activo,
    )


@override_settings(BUSCADOR_V2_ACTIVO=True)
class BaseVistasV2Tests(TestCase):
    """Escenario de catálogo, alias, territorio e inventarios."""

    @classmethod
    def setUpTestData(cls):
        cls.provincia_habana = Provincia.objects.create(
            codigo="23", nombre="La Habana"
        )
        cls.municipio_habana = Municipio.objects.create(
            codigo="2301",
            nombre="Centro Habana",
            provincia=cls.provincia_habana,
        )
        cls.provincia_santiago = Provincia.objects.create(
            codigo="12", nombre="Santiago de Cuba"
        )
        cls.municipio_santiago = Municipio.objects.create(
            codigo="1201",
            nombre="Santiago de Cuba",
            provincia=cls.provincia_santiago,
        )
        cls.farmacia_habana = Farmacia.objects.create(
            codigo="FAR-F-HAB",
            nombre="Farmacia Habana",
            municipio=cls.municipio_habana,
            direccion="Calle Falsa 123",
            telefono="+53 555 0001",
        )
        cls.farmacia_santiago = Farmacia.objects.create(
            codigo="FAR-F-SCU",
            nombre="Farmacia Santiago",
            municipio=cls.municipio_santiago,
            direccion="Calle B",
        )

        cls.amoxicilina = _crear_med(
            "Amoxicilina", "500 mg", "Cápsulas", ["Amoxicilina"], codigo_cup=CUP
        )
        cls.combinado_as = _crear_med(
            "Amoxicilina + Sulbactam",
            "500 mg + 250 mg",
            "Polvo liofilizado para solución inyectable",
            ["Amoxicilina", "Sulbactam"],
        )
        cls.estracip = _crear_med(
            "Ciproterona + Etinilestradiol",
            "2 mg + 0,03 mg",
            "Tabletas",
            ["Ciproterona", "Etinilestradiol"],
        )
        _crear_alias(cls.estracip, "Estracip")
        cls.acetazolamida = _crear_med(
            "Acetazolamida", "250 mg", "Tabletas", ["Acetazolamida"]
        )
        cls.marca_uno = _crear_med("Medicamento Marca Uno", "1 mg", "Tabletas")
        cls.marca_dos = _crear_med("Medicamento Marca Dos", "2 mg", "Tabletas")
        _crear_alias(cls.marca_uno, "Marca Compartida")
        _crear_alias(cls.marca_dos, "Marca Compartida")

        Inventario.objects.create(
            farmacia=cls.farmacia_habana, medicamento=cls.amoxicilina, cantidad=5
        )
        Inventario.objects.create(
            farmacia=cls.farmacia_santiago,
            medicamento=cls.combinado_as,
            cantidad=0,
        )

    def _resultados(self, **parametros):
        return self.client.get(reverse("buscar_medicamentos"), parametros)


class VistasV2Tests(BaseVistasV2Tests):
    def test_busqueda_exacta_desde_la_web(self):
        respuesta = self._resultados(q="amoxicilina")
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "Amoxicilina")
        self.assertContains(respuesta, "Coincidencia exacta")

    def test_busqueda_por_alias(self):
        respuesta = self._resultados(q="estracip")
        self.assertContains(respuesta, "Ciproterona + Etinilestradiol")
        self.assertContains(respuesta, "Nombre comercial registrado")

    def test_busqueda_por_principio_activo(self):
        respuesta = self._resultados(q="sulbactam")
        self.assertContains(respuesta, "Amoxicilina + Sulbactam")
        self.assertContains(respuesta, "Coincidencia parcial por nombre")
        self.assertContains(respuesta, "Contiene principios adicionales")

    def test_busqueda_aproximada(self):
        respuesta = self._resultados(q="amoxilina")
        self.assertContains(respuesta, "Coincidencia aproximada")
        self.assertContains(respuesta, "se parece al término buscado")
        # Sin porcentajes ni menciones técnicas del algoritmo.
        self.assertNotContains(respuesta, "similitud")
        self.assertNotContains(respuesta, "RapidFuzz")

    def test_etiquetas_de_alias_compartido(self):
        respuesta = self._resultados(q="marca compartia")
        self.assertContains(respuesta, "compartido por varios medicamentos")
        self.assertContains(respuesta, "Coincidencia aproximada")

    def test_consulta_vacia_muestra_guia(self):
        respuesta = self._resultados()
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "Escribe lo que buscas")
        self.assertNotContains(respuesta, "No encontramos medicamentos")

    def test_resultados_vacios(self):
        respuesta = self._resultados(q="paracetamol")
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "No encontramos medicamentos")

    def test_filtro_de_concentracion(self):
        respuesta = self._resultados(q="amoxicilina", concentracion="500 mg")
        self.assertContains(respuesta, "Amoxicilina")
        self.assertNotContains(respuesta, "Amoxicilina + Sulbactam")
        self.assertContains(respuesta, "quedó fuera")

    def test_filtro_de_concentracion_con_parciales(self):
        respuesta = self._resultados(
            q="amoxicilina", concentracion="500 mg", incluir_parciales="on"
        )
        self.assertContains(respuesta, "Amoxicilina + Sulbactam")
        self.assertContains(respuesta, "se cumple parcialmente")

    def test_filtro_de_forma(self):
        respuesta = self._resultados(
            q="amoxicilina", forma_farmaceutica="Cápsulas"
        )
        self.assertContains(respuesta, "Amoxicilina")
        respuesta = self._resultados(
            q="amoxicilina", forma_farmaceutica="Tabletas"
        )
        self.assertContains(respuesta, "No encontramos medicamentos")

    def test_filtro_de_provincia(self):
        respuesta = self._resultados(
            q="amoxicilina", provincia=self.provincia_habana.pk
        )
        self.assertContains(respuesta, "Amoxicilina")
        self.assertContains(respuesta, "La Habana")
        self.assertContains(respuesta, "Existencias reportadas")
        # El inventario del combinado está en otra provincia: el medicamento
        # sigue apareciendo, con el estado correcto.
        self.assertContains(respuesta, "Sin información de inventario")

    def test_filtro_de_municipio(self):
        respuesta = self._resultados(
            q="amoxicilina", municipio=self.municipio_habana.pk
        )
        self.assertContains(respuesta, "Amoxicilina")
        self.assertContains(respuesta, "Centro Habana")

    def test_municipio_incompatible_muestra_error(self):
        respuesta = self._resultados(
            q="amoxicilina",
            provincia=self.provincia_habana.pk,
            municipio=self.municipio_santiago.pk,
        )
        self.assertEqual(respuesta.status_code, 400)
        self.assertContains(respuesta, "no pertenece", status_code=400)

    def test_disponibilidad_reportada(self):
        respuesta = self._resultados(q="amoxicilina")
        self.assertContains(respuesta, "Existencias reportadas")
        self.assertContains(respuesta, "1 farmacia con registro")
        self.assertContains(respuesta, "1 con existencias reportadas")

    def test_agotado_no_es_sin_informacion(self):
        respuesta = self._resultados(q="sulbactam")
        self.assertContains(respuesta, "Sin existencias reportadas")

    def test_sin_registro_de_inventario(self):
        respuesta = self._resultados(q="acetazolamida")
        self.assertContains(respuesta, "Sin información de inventario")

    def test_filtro_de_estado_de_existencias(self):
        con_existencias = self._resultados(
            q="amoxicilina", existencias="con_existencias"
        )
        self.assertContains(con_existencias, "Amoxicilina")
        agotado = self._resultados(q="sulbactam", existencias="agotado")
        self.assertContains(agotado, "Amoxicilina + Sulbactam")
        sin_informacion = self._resultados(
            q="acetazolamida", existencias="sin_informacion"
        )
        self.assertContains(sin_informacion, "Acetazolamida")
        vacio = self._resultados(q="amoxicilina", existencias="sin_informacion")
        self.assertContains(vacio, "No encontramos medicamentos")

    def test_no_expone_el_codigo_cup(self):
        respuesta = self._resultados(q="amoxicilina")
        self.assertNotContains(respuesta, CUP)
        self.assertNotContains(respuesta, "CUP")

    def test_no_expone_datos_internos(self):
        respuesta = self._resultados(q="amoxicilina")
        self.assertNotContains(respuesta, "+53 555 0001")
        self.assertNotContains(respuesta, "Calle Falsa 123")
        self.assertNotContains(respuesta, "FAR-F-HAB")

    def test_avisos_renderizados(self):
        respuesta = self._resultados(
            q="amoxicilina 500 mg", concentracion="250 mg"
        )
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(
            respuesta, "prevalece sobre la concentración escrita"
        )

    def test_formulario_con_etiquetas_accesibles(self):
        respuesta = self._resultados()
        self.assertContains(respuesta, 'for="resultados-concentracion"')
        self.assertContains(respuesta, 'for="resultados-forma"')
        self.assertContains(respuesta, "viewport")


class ActivacionV2Tests(TestCase):
    """El flag controla la activación: V1 sigue siendo el predeterminado."""

    @classmethod
    def setUpTestData(cls):
        cls.med = _crear_med("Amoxicilina", "500 mg", "Cápsulas", ["Amoxicilina"])

    def test_con_v2_activo_se_usa_el_nuevo_contrato(self):
        with override_settings(BUSCADOR_V2_ACTIVO=True):
            respuesta = self.client.get(
                reverse("buscar_medicamentos"), {"q": "amoxicilina"}
            )
        self.assertContains(respuesta, "Coincidencia exacta")
        self.assertNotContains(respuesta, 'name="tipo"')

    def test_con_v2_desactivado_se_usa_v1(self):
        with override_settings(BUSCADOR_V2_ACTIVO=False):
            respuesta = self.client.get(
                reverse("buscar_medicamentos"), {"q": "amoxicilina"}
            )
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "Amoxicilina")
        self.assertNotContains(respuesta, "Coincidencia exacta")
        self.assertContains(respuesta, 'name="tipo"')

    def test_v2_activado_en_configuracion(self):
        """Tras la activación autorizada, V2 es el buscador predeterminado.

        (Actualizado por la autorización de activación: la versión anterior
        afirmaba que el valor gestionado era False. V1 sigue disponible con
        override_settings(BUSCADOR_V2_ACTIVO=False), cubierto en el test
        hermano.)
        """
        self.assertTrue(settings.BUSCADOR_V2_ACTIVO)
        respuesta = self.client.get(
            reverse("buscar_medicamentos"), {"q": "amoxicilina"}
        )
        self.assertContains(respuesta, "Coincidencia exacta")

    def test_paginacion_v2(self):
        for numero in range(1, 13):
            _crear_med(f"Paginable {numero}", "1 mg", "Tabletas", ["Paginable"])
        with override_settings(BUSCADOR_V2_ACTIVO=True):
            primera = self.client.get(
                reverse("buscar_medicamentos"), {"q": "paginable"}
            )
            segunda = self.client.get(
                reverse("buscar_medicamentos"),
                {"q": "paginable", "page": 2},
            )
        self.assertEqual(primera.status_code, 200)
        self.assertEqual(segunda.status_code, 200)
        # El orden es por nombre normalizado: «paginable 10» < «paginable 2».
        self.assertContains(primera, "Paginable 12")
        self.assertContains(segunda, "Paginable 9")
        self.assertContains(segunda, "Página 2 de 2")

    def test_errores_de_validacion_del_servicio(self):
        with override_settings(BUSCADOR_V2_ACTIVO=True):
            respuesta = self._resultados_sin_base(
                q="amoxicilina", concentracion="500"
            )
        self.assertEqual(respuesta.status_code, 400)
        self.assertContains(respuesta, "unidad", status_code=400)

    def _resultados_sin_base(self, **parametros):
        return self.client.get(reverse("buscar_medicamentos"), parametros)
