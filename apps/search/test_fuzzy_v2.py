"""Pruebas de la búsqueda aproximada del Buscador V2 (Etapa E, RapidFuzz).

Se ejecutan con ``config.settings_tests`` (SQLite en memoria). No crean
datos permanentes ni conectan con PostgreSQL.

Reglas verificadas: fuzzy es vía secundaria (solo cuando la recuperación
estructural no devolvió candidatos), nunca degrada coincidencias exactas,
respeta el umbral 85/100 con ``fuzz.ratio`` de RapidFuzz, protege las
identidades numéricas, no confunde combinados, respeta los filtros de la
etapa D y ``valor_fuzzy`` solo se rellena en ``APROXIMADA``.
"""

import time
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
from apps.pharmacies.models import Farmacia, Municipio, Provincia
from apps.search.contrato import (
    CoincidenciaConcentracionTexto,
    EstadoFiltroConcentracion,
    EstadoFiltroForma,
    EtiquetaCoincidencia,
    NivelCoincidencia,
    ViaCoincidencia,
)
from apps.search.clasificacion import UMBRAL_FUZZY
from apps.search.services import buscar_medicamentos as buscar_v1
from apps.search.services_v2 import buscar_medicamentos_v2


def _crear_med(nombre, concentracion, forma, principios=()):
    medicamento = Medicamento.objects.create(
        nombre=nombre,
        principio_activo=" + ".join(principios) if principios else nombre,
        concentracion=concentracion,
        forma_farmaceutica=forma,
        presentacion=forma,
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


class BaseFuzzyTests(TestCase):
    """Catálogo con nombres, alias (activos, compartidos e inactivos)."""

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
            codigo="FAR-E-HAB",
            nombre="Farmacia Habana",
            municipio=cls.municipio_habana,
            direccion="Calle A",
        )
        cls.farmacia_santiago = Farmacia.objects.create(
            codigo="FAR-E-SCU",
            nombre="Farmacia Santiago",
            municipio=cls.municipio_santiago,
            direccion="Calle B",
        )

        cls.amoxicilina = _crear_med(
            "Amoxicilina", "500 mg", "Cápsulas", ["Amoxicilina"]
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
        cls.alprazolam = _crear_med(
            "Alprazolam", "0,5 mg", "Tabletas", ["Alprazolam"]
        )
        _crear_alias(cls.alprazolam, "Marca Oculta", activo=False)
        cls.cefalexina = _crear_med(
            "Cefalexina", "250 mg/5 ml", "Polvo para suspensión oral", ["Cefalexina"]
        )
        cls.omega = _crear_med("Omega 3", "1000 mg", "Cápsulas", ["Omega 3"])
        cls.b12 = _crear_med("Vitamina B12", "500 mcg", "Tabletas", ["Vitamina B12"])
        cls.atazanavir = _crear_med(
            "Atazanavir + Ritonavir",
            "300 mg + 100 mg",
            "Tabletas",
            ["Atazanavir", "Ritonavir"],
        )
        cls.marca_uno = _crear_med("Medicamento Marca Uno", "1 mg", "Tabletas")
        cls.marca_dos = _crear_med("Medicamento Marca Dos", "2 mg", "Tabletas")
        _crear_alias(
            cls.marca_uno, "Marca Compartida", origen=AliasMedicamento.OrigenAlias.MANUAL
        )
        _crear_alias(
            cls.marca_dos, "Marca Compartida", origen=AliasMedicamento.OrigenAlias.MANUAL
        )

        Inventario.objects.create(
            farmacia=cls.farmacia_habana, medicamento=cls.amoxicilina, cantidad=5
        )
        Inventario.objects.create(
            farmacia=cls.farmacia_santiago,
            medicamento=cls.combinado_as,
            cantidad=0,
        )

    def _ids(self, resultado):
        return [item.medicamento.id for item in resultado.items]

    def _item(self, resultado, nombre):
        for item in resultado.items:
            if item.medicamento.nombre == nombre:
                return item
        return None


class AproxFuzzyTests(BaseFuzzyTests):
    def test_error_sencillo_en_nombre(self):
        """«amoxilina» recupera a Amoxicilina y al combinado que contiene su
        principio, ambos como APROXIMADA (el combinado nunca se promueve)."""
        resultado = buscar_medicamentos_v2("amoxilina")
        self.assertEqual(
            self._ids(resultado),
            [self.amoxicilina.pk, self.combinado_as.pk],
        )
        for item in resultado.items:
            self.assertIs(item.nivel, NivelCoincidencia.APROXIMADA)
            self.assertIs(item.via, ViaCoincidencia.FUZZY)
            self.assertGreaterEqual(item.valor_fuzzy, UMBRAL_FUZZY)
            self.assertIn(
                EtiquetaCoincidencia.RESULTADO_APROXIMADO, item.etiquetas
            )
            self.assertIn("aproximada", item.motivo)
        self.assertEqual(
            self._ids(resultado)[0], self.amoxicilina.pk,
            "La coincidencia por nombre debe preceder a la del combinado.",
        )

    def test_letras_omitidas(self):
        resultado = buscar_medicamentos_v2("cefalexna")
        self.assertEqual(self._ids(resultado), [self.cefalexina.pk])
        item = resultado.items[0]
        self.assertIs(item.nivel, NivelCoincidencia.APROXIMADA)
        self.assertGreaterEqual(item.valor_fuzzy, UMBRAL_FUZZY)

    def test_letras_intercambiadas(self):
        resultado = buscar_medicamentos_v2("alprzaolam")
        self.assertEqual(self._ids(resultado), [self.alprazolam.pk])
        self.assertIs(resultado.items[0].nivel, NivelCoincidencia.APROXIMADA)

    def test_error_de_escritura_en_alias(self):
        resultado = buscar_medicamentos_v2("etsracip")
        self.assertEqual(self._ids(resultado), [self.estracip.pk])
        item = resultado.items[0]
        self.assertIs(item.nivel, NivelCoincidencia.APROXIMADA)
        self.assertIs(item.via, ViaCoincidencia.FUZZY)
        self.assertEqual(item.tipo_alias, "comercial")
        self.assertIn(EtiquetaCoincidencia.ALIAS_COMERCIAL, item.etiquetas)

    def test_error_en_principio_activo(self):
        resultado = buscar_medicamentos_v2("ritonvir")
        self.assertEqual(self._ids(resultado), [self.atazanavir.pk])
        item = resultado.items[0]
        self.assertIs(item.nivel, NivelCoincidencia.APROXIMADA)
        # Un principio con errata jamás se convierte en identidad exacta.
        self.assertNotIsInstance(item.nivel, type(None))

    def test_coincidencia_exacta_no_se_degrada(self):
        exacta = buscar_medicamentos_v2("amoxicilina")
        item = self._item(exacta, "Amoxicilina")
        self.assertIs(item.nivel, NivelCoincidencia.EXACTA)
        self.assertIsNone(item.valor_fuzzy)
        por_alias = buscar_medicamentos_v2("estracip")
        item_alias = self._item(por_alias, "Ciproterona + Etinilestradiol")
        self.assertIs(item_alias.nivel, NivelCoincidencia.EXACTA)
        self.assertIs(item_alias.via, ViaCoincidencia.ALIAS)
        self.assertIsNone(item_alias.valor_fuzzy)

    def test_estructural_evita_ejecutar_fuzzy(self):
        for consulta in ("amox", "amoxicilina", "amoxicilina 500"):
            resultado = buscar_medicamentos_v2(consulta)
            self.assertTrue(resultado.items, consulta)
            self.assertTrue(
                all(
                    item.nivel is not NivelCoincidencia.APROXIMADA
                    for item in resultado.items
                ),
                consulta,
            )
            self.assertTrue(
                all(item.valor_fuzzy is None for item in resultado.items),
                consulta,
            )

    def test_umbral_minimo(self):
        """«amoxilina» (≈90) pasa; «amoxiina» (≈84.2) no baja el umbral."""
        self.assertEqual(buscar_medicamentos_v2("amoxilina").total, 2)
        resultado = buscar_medicamentos_v2("amoxiina")
        self.assertEqual(resultado.total, 0)

    def test_consulta_demasiado_corta(self):
        with CaptureQueriesContext(connection) as consultas:
            resultado = buscar_medicamentos_v2("xy")
        self.assertEqual(resultado.total, 0)
        # La recuperación estructural (1 consulta) basta: fuzzy ni se evalúa.
        self.assertEqual(len(consultas), 1)

    def test_identidades_numericas_protegidas(self):
        exacta = buscar_medicamentos_v2("omega 3")
        self.assertIs(exacta.items[0].nivel, NivelCoincidencia.EXACTA)
        con_numero = buscar_medicamentos_v2("vitamina b2")
        self.assertEqual(self._ids(con_numero), [self.b12.pk])
        item = con_numero.items[0]
        self.assertIs(item.nivel, NivelCoincidencia.APROXIMADA)
        # El número forma parte de la identidad comparada; no se eliminó.
        self.assertIn("vitamina b12", item.medicamento.nombre_normalizado)

    def test_concentraciones_diferentes_no_son_equivalentes(self):
        con_500 = buscar_medicamentos_v2("amoxilina 500")
        item_500 = self._item(con_500, "Amoxicilina")
        self.assertIs(item_500.nivel, NivelCoincidencia.APROXIMADA)
        self.assertIs(
            item_500.concentracion_texto,
            CoincidenciaConcentracionTexto.SIN_UNIDAD_COINCIDE,
        )
        con_250 = buscar_medicamentos_v2("amoxilina 250")
        item_250 = self._item(con_250, "Amoxicilina")
        self.assertIs(item_250.nivel, NivelCoincidencia.APROXIMADA)
        self.assertIs(
            item_250.concentracion_texto,
            CoincidenciaConcentracionTexto.SIN_UNIDAD_SIN_COINCIDENCIA,
        )
        self.assertIn(
            EtiquetaCoincidencia.NUMERO_SIN_COINCIDENCIA, item_250.etiquetas
        )

    def test_combinado_por_principio_con_errata(self):
        resultado = buscar_medicamentos_v2("sulbactm")
        self.assertEqual(self._ids(resultado), [self.combinado_as.pk])
        item = resultado.items[0]
        self.assertIs(item.nivel, NivelCoincidencia.APROXIMADA)
        self.assertIs(item.via, ViaCoincidencia.FUZZY)
        # Un principio con errata jamás se convierte en identidad exacta.
        self.assertIsNot(item.nivel, NivelCoincidencia.EXACTA)

    def test_alias_compartido_con_errata(self):
        resultado = buscar_medicamentos_v2("marca compartia")
        self.assertEqual(resultado.total, 2)
        self.assertEqual(
            set(self._ids(resultado)),
            {self.marca_uno.pk, self.marca_dos.pk},
        )
        for item in resultado.items:
            self.assertIs(item.nivel, NivelCoincidencia.APROXIMADA)
            self.assertIn(EtiquetaCoincidencia.ALIAS_COMPARTIDO, item.etiquetas)

    def test_alias_inactivo_no_se_aproxima(self):
        for consulta in ("marca oculta", "marca okulta"):
            resultado = buscar_medicamentos_v2(consulta)
            self.assertEqual(resultado.total, 0, consulta)

    def test_deduplicacion_fuzzy(self):
        """«ritonvir» casa con el nombre y con el principio: un solo item."""
        resultado = buscar_medicamentos_v2("ritonvir")
        self.assertEqual(resultado.total, 1)
        self.assertEqual(len(self._ids(resultado)), 1)

    def test_orden_determinista_fuzzy(self):
        primera = self._ids(buscar_medicamentos_v2("marca compartia"))
        segunda = self._ids(buscar_medicamentos_v2("marca compartia"))
        self.assertEqual(primera, segunda)
        # Empate de puntuación: desempate alfabético por nombre normalizado.
        self.assertEqual(
            primera,
            [self.marca_dos.pk, self.marca_uno.pk],
        )

    def test_valor_fuzzy_solo_en_aproximada(self):
        estructural = buscar_medicamentos_v2("amoxicilina")
        self.assertTrue(
            all(item.valor_fuzzy is None for item in estructural.items)
        )
        aproximada = buscar_medicamentos_v2("amoxilina")
        self.assertTrue(
            all(
                item.valor_fuzzy is not None
                and item.valor_fuzzy >= UMBRAL_FUZZY
                for item in aproximada.items
            )
        )

    def test_casos_negativos_entre_nombres_parecidos(self):
        """Sin candidatos estructurales ni aproximados: nada se mezcla."""
        for consulta in ("paracetamol", "ibuprofeno", "amoxiina", "amoxl"):
            resultado = buscar_medicamentos_v2(consulta)
            self.assertEqual(resultado.total, 0, consulta)
        resultado = buscar_medicamentos_v2("amoxilina")
        self.assertEqual(
            set(self._ids(resultado)),
            {self.amoxicilina.pk, self.combinado_as.pk},
            "Solo los medicamentos que contienen el principio buscado.",
        )


class FuzzyConFiltrosTests(BaseFuzzyTests):
    def test_filtro_de_concentracion(self):
        resultado = buscar_medicamentos_v2(
            "amoxilina", concentracion="500 mg"
        )
        item = resultado.items[0]
        self.assertIs(item.nivel, NivelCoincidencia.APROXIMADA)
        self.assertIs(
            item.concentracion_filtro, EstadoFiltroConcentracion.COMPLETO
        )
        resultado = buscar_medicamentos_v2(
            "amoxilina", concentracion="250 mg"
        )
        self.assertEqual(resultado.items, ())
        self.assertIn(
            ("concentracion_distinta", 1), resultado.motivos_exclusion
        )

    def test_filtro_de_forma(self):
        resultado = buscar_medicamentos_v2(
            "amoxilina", forma_farmaceutica="Cápsulas"
        )
        self.assertEqual(self._ids(resultado), [self.amoxicilina.pk])
        self.assertIs(resultado.items[0].forma_filtro, EstadoFiltroForma.CUMPLE)
        resultado = buscar_medicamentos_v2(
            "amoxilina", forma_farmaceutica="Tabletas"
        )
        self.assertEqual(resultado.items, ())
        self.assertIn(("forma_distinta", 2), resultado.motivos_exclusion)

    def test_filtro_geografico(self):
        resultado = buscar_medicamentos_v2(
            "amoxilina", provincia_id=self.provincia_habana.pk
        )
        item = resultado.items[0]
        self.assertIs(item.nivel, NivelCoincidencia.APROXIMADA)
        self.assertEqual(
            [inv.provincia for inv in item.medicamento.inventarios],
            ["La Habana"],
        )
        resultado = buscar_medicamentos_v2(
            "marca compartia", provincia_id=self.provincia_habana.pk
        )
        self.assertEqual(resultado.total, 2)
        for item in resultado.items:
            self.assertEqual(item.medicamento.inventarios, ())
            self.assertEqual(
                item.medicamento.estado_existencias, "sin_informacion"
            )

    def test_consulta_sin_identidad_no_consulta(self):
        for consulta in ("", "500"):
            with CaptureQueriesContext(connection) as consultas:
                resultado = buscar_medicamentos_v2(consulta)
            self.assertEqual(resultado.total, 0)
            self.assertEqual(len(consultas), 0)


class RendimientoYV1FuzzyTests(BaseFuzzyTests):
    def test_presupuesto_de_consultas_fuzzy(self):
        """Vía aproximada: recuperación + pool (3) + inventarios + compartidos."""
        with CaptureQueriesContext(connection) as consultas:
            buscar_medicamentos_v2("amoxilina")
        self.assertLessEqual(len(consultas), 8)

    def test_tiempo_de_ejecucion_fuzzy(self):
        """Medición informativa (sin aserción de tiempo)."""
        inicio = time.perf_counter()
        llamadas = 30
        for _ in range(llamadas):
            buscar_medicamentos_v2("amoxilina")
        transcurrido = (time.perf_counter() - inicio) / llamadas * 1000
        print(f"[rendimiento] fuzzy promedio: {transcurrido:.2f} ms/consulta")

    def test_los_resultados_aproximados_respetan_la_privacidad(self):
        resultado = buscar_medicamentos_v2("amoxilina")
        nombres = {
            campo.name
            for campo in campos_de(type(resultado.items[0].medicamento))
        }
        self.assertNotIn("codigo_cup", nombres)

    def test_v1_permanece_intacta(self):
        resultados_v1 = buscar_v1("amoxicilina")
        self.assertTrue(resultados_v1)
        self.assertTrue(all(hasattr(m, "codigo_cup") for m in resultados_v1))
        resultado_v2 = buscar_medicamentos_v2("amoxilina")
        self.assertTrue(
            all(
                not hasattr(item.medicamento, "codigo_cup")
                for item in resultado_v2.items
            )
        )
