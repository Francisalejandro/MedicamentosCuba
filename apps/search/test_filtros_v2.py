"""Pruebas de los filtros explícitos del Buscador V2 (Etapa D).

Se ejecutan con ``config.settings_tests`` (SQLite en memoria). No crean
datos permanentes ni conectan con PostgreSQL.

Cubre: filtro de concentración (exacta, conversiones seguras g↔mg, mcg↔mg y
l↔ml, porcentajes y UI sin conversión, combinadas sin atribución, distinta,
no verificable, parcial permitida y no permitida, filtro inválido), filtro de
forma farmacéutica (exacta, distinta sin equivalencias, no verificable, sin
filtro no excluye, empaque no sustituye forma), filtros geográficos
(provincia, municipio, pertenencia, incompatibilidad) y combinación AND con
motivos de exclusión.
"""

from dataclasses import fields as campos_de

from django.core.exceptions import ValidationError
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext

from apps.inventory.models import Inventario
from apps.medicines.models import (
    Medicamento,
    MedicamentoPrincipio,
    obtener_o_crear_principio,
)
from apps.pharmacies.models import Farmacia, Municipio, Provincia
from apps.search.contrato import (
    CoincidenciaConcentracionTexto,
    EstadoFiltroConcentracion,
    EstadoFiltroForma,
    EstadoFormaTexto,
    NivelCoincidencia,
)
from apps.search.services import buscar_medicamentos as buscar_v1
from apps.search.services_v2 import (
    AVISO_FILTRO_CONCENTRACION_PREVALECE,
    buscar_medicamentos_v2,
)


def _crear_med(
    nombre,
    concentracion,
    forma,
    principios=(),
    presentacion=None,
    presentacion_comercial=None,
):
    medicamento = Medicamento.objects.create(
        nombre=nombre,
        principio_activo=" + ".join(principios) if principios else nombre,
        concentracion=concentracion,
        forma_farmaceutica=forma,
        presentacion=presentacion or forma or "Frasco",
        presentacion_comercial=presentacion_comercial,
    )
    for orden, principio in enumerate(principios, start=1):
        MedicamentoPrincipio.objects.create(
            medicamento=medicamento,
            principio_activo=obtener_o_crear_principio(principio),
            orden=orden,
        )
    return medicamento


class BaseFiltrosTests(TestCase):
    """Catálogo, territorio e inventarios para probar los filtros."""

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
            codigo="FAR-D-HAB",
            nombre="Farmacia Habana",
            municipio=cls.municipio_habana,
            direccion="Calle A",
        )
        cls.farmacia_santiago = Farmacia.objects.create(
            codigo="FAR-D-SCU",
            nombre="Farmacia Santiago",
            municipio=cls.municipio_santiago,
            direccion="Calle B",
        )

        cls.amoxicilina = _crear_med(
            "Amoxicilina",
            "500 mg",
            "Cápsulas",
            ["Amoxicilina"],
            presentacion_comercial="Estuche",
        )
        cls.combinado_as = _crear_med(
            "Amoxicilina + Sulbactam",
            "500 mg + 250 mg",
            "Polvo liofilizado para solución inyectable",
            ["Amoxicilina", "Sulbactam"],
        )
        cls.aminofilina = _crear_med(
            "Aminofilina", "250 mg/10 ml", "Solución inyectable", ["Aminofilina"]
        )
        cls.cefalexina = _crear_med(
            "Cefalexina",
            "250 mg/5 ml",
            "Polvo para suspensión oral",
            ["Cefalexina"],
        )
        cls.aciclovir = _crear_med("Aciclovir", "5%", "Crema", ["Aciclovir"])
        cls.vitamina_a = _crear_med(
            "Vitamina A", "100 UI", "Solución oral", ["Vitamina A"]
        )
        cls.glucosa = _crear_med("Glucosa", "1 g", "Solución inyectable", ["Glucosa"])
        cls.digoxina = _crear_med("Digoxina", "500 mcg", "Tabletas", ["Digoxina"])
        cls.suero = _crear_med(
            "Suero Fisiológico", "500 ml", "Solución", ["Cloruro de Sodio"]
        )
        cls.tonico = _crear_med(
            "Tónico Forte", "Forte", None, ["Tónico"], presentacion="Frasco"
        )

        Inventario.objects.create(
            farmacia=cls.farmacia_habana, medicamento=cls.amoxicilina, cantidad=5
        )
        Inventario.objects.create(
            farmacia=cls.farmacia_santiago,
            medicamento=cls.combinado_as,
            cantidad=0,
        )
        Inventario.objects.create(
            farmacia=cls.farmacia_habana, medicamento=cls.aminofilina, cantidad=3
        )

    def _ids(self, resultado):
        return [item.medicamento.id for item in resultado.items]

    def _item(self, resultado, nombre):
        for item in resultado.items:
            if item.medicamento.nombre == nombre:
                return item
        return None


class FiltroConcentracionTests(BaseFiltrosTests):
    def test_concentracion_exacta(self):
        resultado = buscar_medicamentos_v2("amoxicilina", concentracion="500 mg")
        self.assertEqual(self._ids(resultado), [self.amoxicilina.pk])
        item = resultado.items[0]
        self.assertIs(
            item.concentracion_filtro, EstadoFiltroConcentracion.COMPLETO
        )
        # El combinado también se recuperó por nombre y queda excluido
        # (parcial no permitida en modo estricto).
        self.assertEqual(
            resultado.motivos_exclusion,
            (("concentracion_parcial_no_permitida", 1),),
        )

    def test_conversion_gramo_a_miligramo(self):
        resultado = buscar_medicamentos_v2("glucosa", concentracion="1000 mg")
        self.assertEqual(self._ids(resultado), [self.glucosa.pk])
        self.assertIs(
            resultado.items[0].concentracion_filtro,
            EstadoFiltroConcentracion.COMPLETO,
        )

    def test_conversion_miligramo_a_microgramo(self):
        resultado = buscar_medicamentos_v2("digoxina", concentracion="0,5 mg")
        self.assertEqual(self._ids(resultado), [self.digoxina.pk])
        self.assertIs(
            resultado.items[0].concentracion_filtro,
            EstadoFiltroConcentracion.COMPLETO,
        )

    def test_conversion_litro_a_mililitro(self):
        resultado = buscar_medicamentos_v2("suero", concentracion="0,5 l")
        self.assertEqual(self._ids(resultado), [self.suero.pk])
        self.assertIs(
            resultado.items[0].concentracion_filtro,
            EstadoFiltroConcentracion.COMPLETO,
        )

    def test_porcentaje_sin_conversion(self):
        resultado = buscar_medicamentos_v2("aciclovir", concentracion="5%")
        self.assertEqual(self._ids(resultado), [self.aciclovir.pk])
        resultado = buscar_medicamentos_v2("aciclovir", concentracion="5 mg")
        self.assertEqual(resultado.items, ())
        self.assertIn(
            ("concentracion_distinta", 1), resultado.motivos_exclusion
        )

    def test_ui_sin_conversion(self):
        resultado = buscar_medicamentos_v2("vitamina a", concentracion="100 UI")
        self.assertEqual(self._ids(resultado), [self.vitamina_a.pk])
        resultado = buscar_medicamentos_v2("vitamina a", concentracion="100 mg")
        self.assertEqual(resultado.items, ())
        self.assertIn(
            ("concentracion_distinta", 1), resultado.motivos_exclusion
        )

    def test_combinada_sin_atribucion_inventada(self):
        resultado = buscar_medicamentos_v2(
            "amoxicilina", concentracion="500 mg", incluir_parciales=True
        )
        combinado = self._item(resultado, "Amoxicilina + Sulbactam")
        self.assertIs(
            combinado.concentracion_filtro, EstadoFiltroConcentracion.PARCIAL
        )
        self.assertIn("parcialmente", combinado.motivo)
        self.assertIn("500 mg + 250 mg", combinado.motivo)
        # Sin atribución a principios activos: el dato no existe y no se inventa.
        self.assertEqual(
            MedicamentoPrincipio.objects.filter(
                medicamento=self.combinado_as,
                concentracion_componente__isnull=False,
            ).count(),
            0,
        )
        # 500 mg no equivale a 250 mg: el conjunto sigue siendo parcial.
        self.assertEqual(
            self._ids(resultado),
            [self.amoxicilina.pk, self.combinado_as.pk],
        )

    def test_concentracion_distinta_excluye(self):
        resultado = buscar_medicamentos_v2("amoxicilina", concentracion="250 mg")
        self.assertEqual(resultado.items, ())
        self.assertEqual(resultado.total, 0)
        self.assertEqual(
            resultado.motivos_exclusion,
            (
                ("concentracion_distinta", 1),
                ("concentracion_parcial_no_permitida", 1),
            ),
        )
        self.assertEqual(resultado.excluidos_por_filtros, 2)

    def test_no_verificable_excluido_en_modo_estricto(self):
        resultado = buscar_medicamentos_v2("tonico", concentracion="500 mg")
        self.assertEqual(resultado.items, ())
        self.assertEqual(
            resultado.motivos_exclusion,
            (("concentracion_no_verificable", 1),),
        )

    def test_no_verificable_incluido_con_parciales(self):
        resultado = buscar_medicamentos_v2(
            "tonico", concentracion="500 mg", incluir_parciales=True
        )
        self.assertEqual(self._ids(resultado), [self.tonico.pk])
        item = resultado.items[0]
        self.assertIs(
            item.concentracion_filtro,
            EstadoFiltroConcentracion.NO_VERIFICABLE,
        )
        self.assertIn("no se pudo verificar", item.motivo)

    def test_parcial_no_permitida(self):
        """«sulbactam» solo recupera al combinado; su conjunto es parcial."""
        resultado = buscar_medicamentos_v2("sulbactam", concentracion="250 mg")
        self.assertEqual(resultado.items, ())
        self.assertEqual(
            resultado.motivos_exclusion,
            (("concentracion_parcial_no_permitida", 1),),
        )

    def test_filtro_sin_unidad_rechazado(self):
        with self.assertRaises(ValidationError) as contexto:
            buscar_medicamentos_v2("amoxicilina", concentracion="500")
        self.assertIn("unidad", str(contexto.exception))

    def test_filtro_sin_concentracion_rechazado(self):
        with self.assertRaises(ValidationError) as contexto:
            buscar_medicamentos_v2("amoxicilina", concentracion="amoxicilina")
        self.assertIn("no es válido", str(contexto.exception))

    def test_filtro_vacio_no_aplica(self):
        resultado = buscar_medicamentos_v2("amoxicilina", concentracion="   ")
        self.assertEqual(resultado.total, 2)
        for item in resultado.items:
            self.assertIs(
                item.concentracion_filtro,
                EstadoFiltroConcentracion.NO_APLICADO,
            )

    def test_aviso_cuando_coexisten_texto_y_filtro(self):
        resultado = buscar_medicamentos_v2(
            "amoxicilina 500 mg", concentracion="250 mg"
        )
        self.assertIn(AVISO_FILTRO_CONCENTRACION_PREVALECE, resultado.avisos)
        self.assertEqual(resultado.items, ())


class FiltroFormaTests(BaseFiltrosTests):
    def test_forma_exacta(self):
        resultado = buscar_medicamentos_v2(
            "amoxicilina", forma_farmaceutica="Cápsulas"
        )
        self.assertEqual(self._ids(resultado), [self.amoxicilina.pk])
        self.assertIs(
            resultado.items[0].forma_filtro, EstadoFiltroForma.CUMPLE
        )

    def test_forma_distinta_sin_equivalencias(self):
        """«Solución inyectable» no equivale al polvo liofilizado inyectable."""
        resultado = buscar_medicamentos_v2(
            "amoxicilina", forma_farmaceutica="Solución inyectable"
        )
        self.assertEqual(resultado.items, ())
        self.assertEqual(
            resultado.motivos_exclusion, (("forma_distinta", 2),)
        )

    def test_forma_no_verificable(self):
        resultado = buscar_medicamentos_v2(
            "tonico", forma_farmaceutica="Solución"
        )
        self.assertEqual(resultado.items, ())
        self.assertEqual(
            resultado.motivos_exclusion, (("forma_no_verificable", 1),)
        )

    def test_forma_texto_sin_filtro_no_excluye(self):
        """Sin filtro de forma, nada se excluye por forma; la textual es informativa."""
        resultado = buscar_medicamentos_v2("amoxicilina")
        self.assertEqual(resultado.total, 2)
        for item in resultado.items:
            self.assertIs(
                item.forma_filtro, EstadoFiltroForma.NO_APLICADO
            )
            self.assertIs(item.forma_texto, EstadoFormaTexto.NO_APLICA)

    def test_la_presentacion_comercial_no_sustituye_la_forma(self):
        resultado = buscar_medicamentos_v2(
            "amoxicilina", forma_farmaceutica="Estuche"
        )
        self.assertEqual(resultado.items, ())
        self.assertEqual(
            resultado.motivos_exclusion, (("forma_distinta", 2),)
        )


class FiltrosGeograficosTests(BaseFiltrosTests):
    def test_la_provincia_acota_las_disponibilidades_no_el_catalogo(self):
        resultado = buscar_medicamentos_v2(
            "amoxicilina", provincia_id=self.provincia_habana.pk
        )
        self.assertEqual(resultado.total, 2)
        amoxicilina = self._item(resultado, "Amoxicilina")
        self.assertEqual(
            [inv.cantidad for inv in amoxicilina.medicamento.inventarios],
            [5],
        )
        combinado = self._item(resultado, "Amoxicilina + Sulbactam")
        self.assertEqual(combinado.medicamento.inventarios, ())
        self.assertEqual(
            combinado.medicamento.estado_existencias, "sin_informacion"
        )

    def test_el_municipio_acota_las_disponibilidades(self):
        resultado = buscar_medicamentos_v2(
            "amoxicilina", municipio_id=self.municipio_habana.pk
        )
        amoxicilina = self._item(resultado, "Amoxicilina")
        self.assertEqual(
            [inv.municipio for inv in amoxicilina.medicamento.inventarios],
            ["Centro Habana"],
        )

    def test_municipio_perteneciente_a_la_provincia(self):
        resultado = buscar_medicamentos_v2(
            "amoxicilina",
            provincia_id=self.provincia_habana.pk,
            municipio_id=self.municipio_habana.pk,
        )
        self.assertEqual(resultado.total, 2)

    def test_municipio_incompatible_con_la_provincia(self):
        with self.assertRaises(ValidationError) as contexto:
            buscar_medicamentos_v2(
                "amoxicilina",
                provincia_id=self.provincia_habana.pk,
                municipio_id=self.municipio_santiago.pk,
            )
        self.assertIn("no pertenece", str(contexto.exception))

    def test_provincia_inexistente_rechazada(self):
        with self.assertRaises(ValidationError):
            buscar_medicamentos_v2(
                "amoxicilina", provincia_id=99999
            )

    def test_ausencia_de_inventario_no_es_cantidad_cero(self):
        resultado = buscar_medicamentos_v2(
            "sulbactam", provincia_id=self.provincia_habana.pk
        )
        item = self._item(resultado, "Amoxicilina + Sulbactam")
        self.assertEqual(item.medicamento.inventarios, ())
        self.assertEqual(
            item.medicamento.estado_existencias, "sin_informacion"
        )


class CombinacionYOrdenTests(BaseFiltrosTests):
    def test_and_de_todos_los_filtros(self):
        resultado = buscar_medicamentos_v2(
            "amoxicilina",
            concentracion="500 mg",
            forma_farmaceutica="Cápsulas",
            provincia_id=self.provincia_habana.pk,
        )
        self.assertEqual(self._ids(resultado), [self.amoxicilina.pk])
        item = resultado.items[0]
        self.assertIs(
            item.concentracion_filtro, EstadoFiltroConcentracion.COMPLETO
        )
        self.assertIs(item.forma_filtro, EstadoFiltroForma.CUMPLE)
        self.assertEqual(
            [inv.provincia for inv in item.medicamento.inventarios],
            ["La Habana"],
        )

    def test_exclusion_antes_del_ordenamiento(self):
        resultado = buscar_medicamentos_v2("amoxicilina", concentracion="250 mg")
        self.assertEqual(resultado.items, ())
        self.assertEqual(resultado.excluidos_por_filtros, 2)
        self.assertEqual(resultado.motivos_exclusion, (
            ("concentracion_distinta", 1),
            ("concentracion_parcial_no_permitida", 1),
        ))

    def test_la_identidad_exacta_mantiene_su_prioridad(self):
        resultado = buscar_medicamentos_v2(
            "amoxicilina", concentracion="500 mg", incluir_parciales=True
        )
        self.assertEqual(
            self._ids(resultado),
            [self.amoxicilina.pk, self.combinado_as.pk],
        )
        self.assertIs(
            resultado.items[0].nivel, NivelCoincidencia.EXACTA
        )
        self.assertIs(
            resultado.items[1].nivel, NivelCoincidencia.NOMBRE_PARCIAL
        )

    def test_los_filtros_no_alteran_los_niveles(self):
        sin_filtros = {
            item.medicamento.id: item.nivel
            for item in buscar_medicamentos_v2("amoxicilina").items
        }
        con_filtros = {
            item.medicamento.id: item.nivel
            for item in buscar_medicamentos_v2(
                "amoxicilina", concentracion="500 mg", incluir_parciales=True
            ).items
        }
        self.assertEqual(sin_filtros, con_filtros)


class RendimientoPrivacidadYV1Tests(BaseFiltrosTests):
    def test_los_filtros_no_anaden_consultas(self):
        """Los filtros se evalúan en memoria; solo la validación territorial
        añade una consulta (dentro del presupuesto de 5)."""
        with CaptureQueriesContext(connection) as sin_filtros:
            buscar_medicamentos_v2("amoxicilina")
        with CaptureQueriesContext(connection) as con_filtros:
            buscar_medicamentos_v2(
                "amoxicilina",
                concentracion="500 mg",
                forma_farmaceutica="Cápsulas",
                provincia_id=self.provincia_habana.pk,
            )
        self.assertLessEqual(len(con_filtros), 5)
        self.assertEqual(len(con_filtros), len(sin_filtros) + 1)

    def test_el_contrato_v2_no_incluye_codigo_cup(self):
        resultado = buscar_medicamentos_v2(
            "amoxicilina", concentracion="500 mg"
        )
        nombres = {
            campo.name
            for campo in campos_de(type(resultado.items[0].medicamento))
        }
        self.assertNotIn("codigo_cup", nombres)

    def test_v1_sigue_funcionando_intacta(self):
        """V1 conserva su contrato (incluido codigo_cup); V2 no lo expone."""
        resultados_v1 = buscar_v1("amoxicilina")
        self.assertTrue(resultados_v1)
        self.assertTrue(
            all(hasattr(m, "codigo_cup") for m in resultados_v1)
        )
        resultado_v2 = buscar_medicamentos_v2("amoxicilina")
        self.assertTrue(
            all(
                not hasattr(item.medicamento, "codigo_cup")
                for item in resultado_v2.items
            )
        )
