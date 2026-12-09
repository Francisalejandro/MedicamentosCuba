"""Pruebas de recuperación y clasificación del Buscador V2 (Etapa C).

Se ejecutan con ``config.settings_tests`` (SQLite en memoria). No crean datos
permanentes ni conectan con PostgreSQL. El escenario replica el catálogo
piloto (Amoxicilina, A+S, Estracip, Aminofilina, Cefalexina, Omega 3,
Vitamina B12, etc.) más casos sintéticos para alias compartidos, alias
inactivo, ``POR_PRINCIPIO`` y la interpretación literal de números.
"""

from dataclasses import fields as campos_de

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext

from apps.inventory.models import Inventario
from apps.medicines.models import (
    AliasMedicamento,
    Medicamento,
    MedicamentoPrincipio,
    obtener_o_crear_principio,
)
from apps.pharmacies.models import Municipio, Provincia
from apps.search.contrato import (
    CoincidenciaConcentracionTexto,
    EtiquetaCoincidencia,
    NivelCoincidencia,
    ViaCoincidencia,
)
from apps.search.interpretacion import (
    AVISO_AMBIGUEDAD_NUMERICA,
    AVISO_CONSULTA_SIN_IDENTIDAD,
    AVISO_CONSULTA_VACIA,
    OrigenInterpretacionNumerica,
)
from apps.search.services_v2 import buscar_medicamentos_v2


def _crear_med(nombre, concentracion, forma, principios=(), presentacion_comercial=None):
    medicamento = Medicamento.objects.create(
        nombre=nombre,
        principio_activo=" + ".join(principios) if principios else nombre,
        concentracion=concentracion,
        forma_farmaceutica=forma,
        presentacion=forma,
        presentacion_comercial=presentacion_comercial,
    )
    for orden, principio in enumerate(principios, start=1):
        MedicamentoPrincipio.objects.create(
            medicamento=medicamento,
            principio_activo=obtener_o_crear_principio(principio),
            orden=orden,
        )
    return medicamento


def _crear_alias(
    medicamento,
    nombre,
    tipo=AliasMedicamento.TipoAlias.COMERCIAL,
    origen=AliasMedicamento.OrigenAlias.CATALOGO,
    activo=True,
):
    return AliasMedicamento.objects.create(
        medicamento=medicamento,
        nombre=nombre,
        tipo=tipo,
        origen=origen,
        activo=activo,
    )


def _item_de(resultado, nombre):
    for item in resultado.items:
        if item.medicamento.nombre == nombre:
            return item
    return None


class BaseBusquedaV2Tests(TestCase):
    """Escenario de catálogo, alias, territorio e inventarios."""

    @classmethod
    def setUpTestData(cls):
        provincia = Provincia.objects.create(codigo="23", nombre="La Habana")
        municipio = Municipio.objects.create(
            codigo="2301", nombre="Centro Habana", provincia=provincia
        )
        cls.farmacia = type(provincia).objects  # noqa: F841 (documentación)
        from apps.pharmacies.models import Farmacia

        cls.farmacia = Farmacia.objects.create(
            codigo="FAR-V2-001",
            nombre="Farmacia V2",
            municipio=municipio,
            direccion="Calle 1",
        )

        cls.amoxicilina = _crear_med("Amoxicilina", "500 mg", "Cápsulas", ["Amoxicilina"])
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
        cls.alprazolam = _crear_med("Alprazolam", "0,5 mg", "Tabletas", ["Alprazolam"])
        _crear_alias(cls.alprazolam, "Marca Oculta", activo=False)
        cls.acetazolamida = _crear_med("Acetazolamida", "250 mg", "Tabletas", ["Acetazolamida"])
        cls.aminofilina = _crear_med(
            "Aminofilina", "250 mg/10 ml", "Solución inyectable", ["Aminofilina"]
        )
        cls.atazanavir = _crear_med(
            "Atazanavir + Ritonavir",
            "300 mg + 100 mg",
            "Tabletas",
            ["Atazanavir", "Ritonavir"],
        )
        cls.cefalexina = _crear_med(
            "Cefalexina", "250 mg/5 ml", "Polvo para suspensión oral", ["Cefalexina"]
        )
        cls.omega = _crear_med("Omega 3", "1000 mg", "Cápsulas", ["Omega 3"])
        cls.b12 = _crear_med("Vitamina B12", "500 mcg", "Tabletas", ["Vitamina B12"])
        cls.combinado_especial = _crear_med(
            "Combinado Especial",
            "10 mg",
            "Tabletas",
            ["Ciproterona", "Etinilestradiol"],
        )
        cls.marca_uno = _crear_med("Medicamento Marca Uno", "1 mg", "Tabletas")
        cls.marca_dos = _crear_med("Medicamento Marca Dos", "2 mg", "Tabletas")
        _crear_alias(cls.marca_uno, "Marca Compartida", origen=AliasMedicamento.OrigenAlias.MANUAL)
        _crear_alias(cls.marca_dos, "Marca Compartida", origen=AliasMedicamento.OrigenAlias.MANUAL)

        Inventario.objects.create(
            farmacia=cls.farmacia, medicamento=cls.amoxicilina, cantidad=10
        )
        Inventario.objects.create(
            farmacia=cls.farmacia, medicamento=cls.combinado_as, cantidad=0
        )

    def _ids(self, resultado):
        return [item.medicamento.id for item in resultado.items]


class NombreExactoTests(BaseBusquedaV2Tests):
    def test_nombre_exacto_es_exacta(self):
        resultado = buscar_medicamentos_v2("acetazolamida")
        self.assertEqual(resultado.total, 1)
        item = resultado.items[0]
        self.assertIs(item.nivel, NivelCoincidencia.EXACTA)
        self.assertIs(item.via, ViaCoincidencia.NOMBRE)
        self.assertIsNone(item.tipo_alias)
        self.assertEqual(item.completitud, 1.0)

    def test_amoxicilina_recupera_el_combinado_como_parcial(self):
        resultado = buscar_medicamentos_v2("amoxicilina")
        self.assertEqual(_item_de(resultado, "Amoxicilina").nivel, NivelCoincidencia.EXACTA)
        combinado = _item_de(resultado, "Amoxicilina + Sulbactam")
        self.assertIs(combinado.nivel, NivelCoincidencia.NOMBRE_PARCIAL)
        self.assertIn(EtiquetaCoincidencia.CONTIENE_ADICIONALES, combinado.etiquetas)
        self.assertIn("sulbactam", combinado.motivo)
        self.assertEqual(
            self._ids(resultado),
            [self.amoxicilina.pk, self.combinado_as.pk],
        )

    def test_mayusculas_no_alteran_la_busqueda(self):
        resultado = buscar_medicamentos_v2("AMOXICILINA")
        self.assertEqual(_item_de(resultado, "Amoxicilina").nivel, NivelCoincidencia.EXACTA)


class AliasTests(BaseBusquedaV2Tests):
    def test_alias_comercial_estracip(self):
        resultado = buscar_medicamentos_v2("estracip")
        self.assertEqual(resultado.total, 1)
        item = resultado.items[0]
        self.assertIs(item.via, ViaCoincidencia.ALIAS)
        self.assertEqual(item.tipo_alias, "comercial")
        self.assertIs(item.nivel, NivelCoincidencia.EXACTA)
        self.assertIn(EtiquetaCoincidencia.ALIAS_COMERCIAL, item.etiquetas)
        self.assertNotIn(EtiquetaCoincidencia.ALIAS_COMPARTIDO, item.etiquetas)
        self.assertIn("Estracip", item.motivo)

    def test_alias_compartido_devuelve_todos_los_medicamentos(self):
        resultado = buscar_medicamentos_v2("marca compartida")
        self.assertEqual(resultado.total, 2)
        self.assertEqual(
            set(self._ids(resultado)),
            {self.marca_uno.pk, self.marca_dos.pk},
        )
        for item in resultado.items:
            self.assertIs(item.nivel, NivelCoincidencia.EXACTA)
            self.assertIs(item.via, ViaCoincidencia.ALIAS)
            self.assertIn(EtiquetaCoincidencia.ALIAS_COMPARTIDO, item.etiquetas)

    def test_alias_inactivo_no_recupera(self):
        resultado = buscar_medicamentos_v2("marca oculta")
        self.assertEqual(resultado.total, 0)


class PrincipioTests(BaseBusquedaV2Tests):
    def test_un_componente_de_combinado_nunca_es_exacta(self):
        resultado = buscar_medicamentos_v2("sulbactam")
        item = _item_de(resultado, "Amoxicilina + Sulbactam")
        self.assertIs(item.nivel, NivelCoincidencia.NOMBRE_PARCIAL)
        self.assertIs(item.via, ViaCoincidencia.NOMBRE)
        self.assertIn(EtiquetaCoincidencia.CONTIENE_ADICIONALES, item.etiquetas)
        self.assertIn("amoxicilina", item.motivo)

    def test_principio_ajeno_al_nombre_es_por_principio(self):
        resultado = buscar_medicamentos_v2("ciproterona")
        especial = _item_de(resultado, "Combinado Especial")
        self.assertIs(especial.nivel, NivelCoincidencia.POR_PRINCIPIO)
        self.assertIs(especial.via, ViaCoincidencia.PRINCIPIO)
        self.assertIn(EtiquetaCoincidencia.CONTIENE_ADICIONALES, especial.etiquetas)
        self.assertIn("etinilestradiol", especial.motivo)

    def test_todos_los_principios_del_combinado_es_exacta(self):
        resultado = buscar_medicamentos_v2("amoxicilina sulbactam")
        item = _item_de(resultado, "Amoxicilina + Sulbactam")
        self.assertIs(item.nivel, NivelCoincidencia.EXACTA)
        self.assertEqual(item.completitud, 1.0)

    def test_orden_de_los_principios_no_altera_la_identidad(self):
        por_nombre = buscar_medicamentos_v2("sulbactam amoxicilina")
        self.assertIs(
            _item_de(por_nombre, "Amoxicilina + Sulbactam").nivel,
            NivelCoincidencia.EXACTA,
        )
        por_principio = buscar_medicamentos_v2("etinilestradiol ciproterona")
        especial = _item_de(por_principio, "Combinado Especial")
        self.assertIs(especial.nivel, NivelCoincidencia.EXACTA)
        self.assertIs(especial.via, ViaCoincidencia.PRINCIPIO)

    def test_ritonavir_recupera_al_combinado(self):
        resultado = buscar_medicamentos_v2("ritonavir")
        item = _item_de(resultado, "Atazanavir + Ritonavir")
        self.assertIs(item.nivel, NivelCoincidencia.NOMBRE_PARCIAL)
        self.assertIn(EtiquetaCoincidencia.CONTIENE_ADICIONALES, item.etiquetas)
        self.assertIn("atazanavir", item.motivo)


class ConcentracionTests(BaseBusquedaV2Tests):
    def test_concentracion_con_unidad_exacta(self):
        resultado = buscar_medicamentos_v2("amoxicilina 500 mg")
        item = _item_de(resultado, "Amoxicilina")
        self.assertIs(item.nivel, NivelCoincidencia.EXACTA)
        self.assertIs(
            item.concentracion_texto, CoincidenciaConcentracionTexto.COINCIDE_TOTAL
        )

    def test_numero_sin_unidad_coincide(self):
        resultado = buscar_medicamentos_v2("amoxicilina 500")
        item = _item_de(resultado, "Amoxicilina")
        self.assertIs(item.nivel, NivelCoincidencia.EXACTA)
        self.assertIs(
            item.concentracion_texto, CoincidenciaConcentracionTexto.SIN_UNIDAD_COINCIDE
        )
        self.assertIn(EtiquetaCoincidencia.NUMERO_SIN_UNIDAD, item.etiquetas)

    def test_decimal_con_coma_o_punto(self):
        for consulta in ("alprazolam 0.5", "alprazolam 0,5"):
            resultado = buscar_medicamentos_v2(consulta)
            item = _item_de(resultado, "Alprazolam")
            self.assertIs(item.nivel, NivelCoincidencia.EXACTA)
            self.assertIs(
                item.concentracion_texto,
                CoincidenciaConcentracionTexto.SIN_UNIDAD_COINCIDE,
            )

    def test_concentracion_distinta_no_cambia_el_nivel(self):
        resultado = buscar_medicamentos_v2("acetazolamida 500 mg")
        item = resultado.items[0]
        self.assertIs(item.nivel, NivelCoincidencia.EXACTA)
        self.assertIs(
            item.concentracion_texto, CoincidenciaConcentracionTexto.NO_COINCIDE
        )
        self.assertIn(EtiquetaCoincidencia.CONCENTRACION_DISTINTA, item.etiquetas)

    def test_concentracion_mas_especifica_en_catalogo(self):
        resultado = buscar_medicamentos_v2("aminofilina 250 mg")
        item = resultado.items[0]
        self.assertIs(item.nivel, NivelCoincidencia.EXACTA)
        self.assertIs(
            item.concentracion_texto, CoincidenciaConcentracionTexto.COINCIDE_PARCIAL
        )
        self.assertIn(
            EtiquetaCoincidencia.CONCENTRACION_MAS_ESPECIFICA_EN_CATALOGO,
            item.etiquetas,
        )
        self.assertIn("250 mg/10 ml", item.motivo)

    def test_razon_completa_es_exacta(self):
        resultado = buscar_medicamentos_v2("cefalexina 250 mg/5 ml")
        item = resultado.items[0]
        self.assertIs(item.nivel, NivelCoincidencia.EXACTA)
        self.assertIs(
            item.concentracion_texto, CoincidenciaConcentracionTexto.COINCIDE_TOTAL
        )

    def test_combinado_parcial_con_componentes_sin_mapeo(self):
        resultado = buscar_medicamentos_v2("amoxicilina 500 mg")
        item = _item_de(resultado, "Amoxicilina + Sulbactam")
        self.assertIs(item.nivel, NivelCoincidencia.NOMBRE_PARCIAL)
        self.assertIs(
            item.concentracion_texto, CoincidenciaConcentracionTexto.COINCIDE_PARCIAL
        )
        self.assertIn(
            EtiquetaCoincidencia.CONCENTRACION_COMPONENTES_SIN_MAPEO,
            item.etiquetas,
        )

    def test_omega_3_con_concentracion_distinta(self):
        resultado = buscar_medicamentos_v2("omega 3 500 mg")
        item = resultado.items[0]
        self.assertIs(item.nivel, NivelCoincidencia.EXACTA)
        self.assertIs(
            item.concentracion_texto, CoincidenciaConcentracionTexto.NO_COINCIDE
        )
        self.assertIn(EtiquetaCoincidencia.CONCENTRACION_DISTINTA, item.etiquetas)


class IdentidadesProtegidasTests(BaseBusquedaV2Tests):
    def test_omega_3_es_exacto_por_nombre(self):
        resultado = buscar_medicamentos_v2("omega 3")
        item = resultado.items[0]
        self.assertIs(item.nivel, NivelCoincidencia.EXACTA)
        self.assertEqual(item.medicamento.nombre, "Omega 3")

    def test_vitamina_b12_es_exacto_por_nombre(self):
        resultado = buscar_medicamentos_v2("vitamina b12")
        item = resultado.items[0]
        self.assertIs(item.nivel, NivelCoincidencia.EXACTA)
        self.assertEqual(item.medicamento.nombre, "Vitamina B12")


class DobleInterpretacionTests(BaseBusquedaV2Tests):
    def test_deduplica_candidatos_de_ambas_variantes(self):
        resultado = buscar_medicamentos_v2("amoxicilina 500")
        self.assertEqual(resultado.total, 2)
        self.assertEqual(len(self._ids(resultado)), 2)
        self.assertIn(AVISO_AMBIGUEDAD_NUMERICA, resultado.avisos)

    def test_la_variante_de_concentracion_clasifica(self):
        resultado = buscar_medicamentos_v2("amoxicilina 500")
        item = _item_de(resultado, "Amoxicilina")
        self.assertIs(
            item.origen_interpretacion,
            OrigenInterpretacionNumerica.CONCENTRACION_SIN_UNIDAD,
        )
        self.assertIs(item.nivel, NivelCoincidencia.EXACTA)


class DobleInterpretacionLiteralTests(BaseBusquedaV2Tests):
    def test_la_identidad_literal_prioriza_y_se_etiqueta(self):
        _crear_med("Amoxicilina 500", "500 mg", "Cápsulas", ["Amoxicilina"])
        resultado = buscar_medicamentos_v2("amoxicilina 500")
        literal = _item_de(resultado, "Amoxicilina 500")
        sencillo = _item_de(resultado, "Amoxicilina")
        self.assertIs(literal.nivel, NivelCoincidencia.EXACTA)
        self.assertIs(
            literal.origen_interpretacion,
            OrigenInterpretacionNumerica.IDENTIDAD_LITERAL,
        )
        self.assertIn(EtiquetaCoincidencia.AMBIGUEDAD_NUMERICA, literal.etiquetas)
        self.assertIs(sencillo.nivel, NivelCoincidencia.EXACTA)
        self.assertEqual(
            self._ids(resultado)[0],
            literal.medicamento.id,
            "El resultado literal debe aparecer primero.",
        )
        self.assertEqual(resultado.total, 3)


class CompletitudTests(BaseBusquedaV2Tests):
    def test_exacta_uno_y_parcial_menor(self):
        resultado = buscar_medicamentos_v2("amoxicilina")
        self.assertEqual(_item_de(resultado, "Amoxicilina").completitud, 1.0)
        self.assertEqual(_item_de(resultado, "Amoxicilina + Sulbactam").completitud, 0.5)

    def test_la_concentracion_no_la_modifica(self):
        resultado = buscar_medicamentos_v2("amoxicilina 500 mg")
        self.assertEqual(_item_de(resultado, "Amoxicilina").completitud, 1.0)
        self.assertEqual(_item_de(resultado, "Amoxicilina + Sulbactam").completitud, 0.5)

    def test_por_principio(self):
        resultado = buscar_medicamentos_v2("ciproterona")
        self.assertEqual(_item_de(resultado, "Combinado Especial").completitud, 0.5)


class OrdenTests(BaseBusquedaV2Tests):
    def test_la_identidad_antes_que_la_concentracion(self):
        resultado = buscar_medicamentos_v2("amoxicilina 250 mg")
        self.assertEqual(self._ids(resultado), [self.amoxicilina.pk, self.combinado_as.pk])
        primero = resultado.items[0]
        self.assertIs(primero.nivel, NivelCoincidencia.EXACTA)
        self.assertIs(
            primero.concentracion_texto, CoincidenciaConcentracionTexto.NO_COINCIDE
        )

    def test_orden_estable_entre_busquedas_iguales(self):
        primera = self._ids(buscar_medicamentos_v2("amoxicilina"))
        segunda = self._ids(buscar_medicamentos_v2("amoxicilina"))
        self.assertEqual(primera, segunda)


class RendimientoTests(BaseBusquedaV2Tests):
    def test_limite_de_consultas_por_alias(self):
        with CaptureQueriesContext(connection) as consultas:
            buscar_medicamentos_v2("estracip")
        self.assertLessEqual(len(consultas), 5)

    def test_limite_de_consultas_por_nombre(self):
        with CaptureQueriesContext(connection) as consultas:
            buscar_medicamentos_v2("amoxicilina")
        self.assertLessEqual(len(consultas), 5)

    def test_consulta_vacia_no_consulta(self):
        with CaptureQueriesContext(connection) as consultas:
            resultado = buscar_medicamentos_v2("")
        self.assertEqual(len(consultas), 0)
        self.assertEqual(resultado.total, 0)
        self.assertIn(AVISO_CONSULTA_VACIA, resultado.avisos)

    def test_sin_identidad_no_consulta(self):
        with CaptureQueriesContext(connection) as consultas:
            resultado = buscar_medicamentos_v2("500")
        self.assertEqual(len(consultas), 0)
        self.assertEqual(resultado.total, 0)
        self.assertIn(AVISO_CONSULTA_SIN_IDENTIDAD, resultado.avisos)
        self.assertIn(AVISO_AMBIGUEDAD_NUMERICA, resultado.avisos)


class PrivacidadTests(BaseBusquedaV2Tests):
    def test_el_contrato_no_incluye_codigo_cup(self):
        resultado = buscar_medicamentos_v2("amoxicilina")
        nombres = {campo.name for campo in campos_de(type(resultado.items[0].medicamento))}
        self.assertNotIn("codigo_cup", nombres)

    def test_los_inventarios_solo_contienen_campos_publicos(self):
        resultado = buscar_medicamentos_v2("amoxicilina")
        item = _item_de(resultado, "Amoxicilina")
        nombres = {campo.name for campo in campos_de(type(item.medicamento.inventarios[0]))}
        self.assertEqual(
            nombres,
            {"farmacia", "municipio", "provincia", "cantidad", "fecha_actualizacion"},
        )
        # «estado» es una propiedad derivada, no un campo almacenado.
        self.assertEqual(item.medicamento.inventarios[0].estado, "reportada")

    def test_los_tres_estados_de_existencias_no_se_mezclan(self):
        con_existencias = _item_de(buscar_medicamentos_v2("amoxicilina"), "Amoxicilina")
        agotado = _item_de(buscar_medicamentos_v2("sulbactam"), "Amoxicilina + Sulbactam")
        sin_informacion = _item_de(
            buscar_medicamentos_v2("acetazolamida"), "Acetazolamida"
        )
        self.assertEqual(con_existencias.medicamento.estado_existencias, "con_existencias")
        self.assertEqual(agotado.medicamento.estado_existencias, "agotado")
        self.assertEqual(sin_informacion.medicamento.estado_existencias, "sin_informacion")


class VaciosYFuzzyTests(BaseBusquedaV2Tests):
    def test_sin_coincidencias(self):
        resultado = buscar_medicamentos_v2("paracetamol")
        self.assertEqual(resultado.total, 0)
        self.assertEqual(resultado.items, ())

    def test_fuzzy_solo_cuando_no_hay_coincidencia_estructural(self):
        """Etapa E: «amoxilina» no coincide por estructura y se recupera por
        la vía aproximada; con candidatos estructurales fuzzy no se ejecuta.

        (Actualizado por la autorización de la Etapa E: la versión anterior
        afirmaba que «amoxilina» daba 0 resultados porque la búsqueda
        aproximada no estaba implementada.)
        """
        aproximada = buscar_medicamentos_v2("amoxilina")
        self.assertGreaterEqual(aproximada.total, 1)
        self.assertTrue(
            all(
                item.nivel is NivelCoincidencia.APROXIMADA
                and item.valor_fuzzy is not None
                for item in aproximada.items
            )
        )
        self.assertIn(
            "Amoxicilina",
            [item.medicamento.nombre for item in aproximada.items],
        )
        estructural = buscar_medicamentos_v2("amox")
        self.assertTrue(
            all(
                resultado_item.nivel is not NivelCoincidencia.APROXIMADA
                for resultado_item in estructural.items
            )
        )

    def test_ningun_resultado_lleva_valor_fuzzy(self):
        resultado = buscar_medicamentos_v2("amox")
        self.assertEqual(resultado.total, 2)
        for item in resultado.items:
            self.assertIsNone(item.valor_fuzzy)
            self.assertIs(item.nivel, NivelCoincidencia.PARCIAL)
            self.assertIs(item.via, ViaCoincidencia.TOKEN_PARCIAL)
        self.assertEqual(
            self._ids(resultado),
            [self.amoxicilina.pk, self.combinado_as.pk],
        )
