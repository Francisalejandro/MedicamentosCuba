"""Pruebas unitarias del parser de consultas del Buscador V2 (Etapa A).

El parser es un módulo puro sin acceso a la base de datos, así que se usa
``SimpleTestCase``: ninguna prueba crea tablas ni toca SQLite en memoria ni
PostgreSQL.

Casos obligatorios cubiertos: identidades numéricas protegidas (Omega 3,
Vitamina B12, Vitamina D3, Coenzima Q10, Vitamina B6, Vitamina B3), doble
interpretación de números grandes sin unidad, concentraciones con unidad,
conversiones seguras, rangos, unidades desconocidas, formatos ambiguos y
consultas vacías.
"""

from dataclasses import FrozenInstanceError
from decimal import Decimal

from django.test import SimpleTestCase

from apps.search.interpretacion import (
    AVISO_AMBIGUEDAD_NUMERICA,
    AVISO_COMPONENTES_SIN_ATRIBUCION,
    AVISO_CONSULTA_SIN_IDENTIDAD,
    AVISO_CONSULTA_VACIA,
    AVISO_NUMERO_COMO_IDENTIDAD,
    EstadoConcentracion,
    OrigenInterpretacionNumerica,
    interpretar,
)


class ParserTestBase(SimpleTestCase):
    """Utilidades comunes para afirmar sobre las lecturas del parser."""

    def interpretacion_unica(self, consulta):
        resultado = interpretar(consulta)
        self.assertEqual(
            len(resultado.variantes), 1, "Se esperaba una única interpretación"
        )
        self.assertFalse(resultado.ambigua)
        return resultado.variantes[0]

    def interpretacion_dual(self, consulta):
        resultado = interpretar(consulta)
        self.assertEqual(len(resultado.variantes), 2, "Se esperaban dos lecturas")
        self.assertTrue(resultado.ambigua)
        self.assertIn(AVISO_AMBIGUEDAD_NUMERICA, resultado.avisos)
        literal, concentracion = resultado.variantes
        self.assertIs(
            literal.origen_interpretacion,
            OrigenInterpretacionNumerica.IDENTIDAD_LITERAL,
        )
        self.assertIs(
            concentracion.origen_interpretacion,
            OrigenInterpretacionNumerica.CONCENTRACION_SIN_UNIDAD,
        )
        return literal, concentracion


class IdentidadesNumericasProtegidasTests(ParserTestBase):
    """Los números de expresiones protegidas pertenecen a la identidad."""

    def test_omega_3_se_protege_como_identidad(self):
        variante = self.interpretacion_unica("Omega 3")
        self.assertEqual(variante.terminos_identidad, ("omega", "3"))
        self.assertIs(
            variante.concentracion.estado, EstadoConcentracion.NO_INDICADA
        )

    def test_omega_3_con_guion_se_protege(self):
        variante = self.interpretacion_unica("omega-3")
        self.assertEqual(variante.terminos_identidad, ("omega", "3"))

    def test_numero_presente_pero_concentracion_no_indicada(self):
        """NO_INDICADA no significa ausencia de números: significa que la
        parte numérica pertenece a la identidad y no a la concentración."""
        variante = self.interpretacion_unica("Omega 3")
        self.assertEqual(variante.terminos_identidad, ("omega", "3"))
        self.assertIs(
            variante.concentracion.estado, EstadoConcentracion.NO_INDICADA
        )
        self.assertEqual(variante.concentracion.componentes, ())

    def test_vitamina_b12_se_protege(self):
        variante = self.interpretacion_unica("Vitamina B12")
        self.assertEqual(variante.terminos_identidad, ("vitamina", "b12"))
        self.assertIs(
            variante.concentracion.estado, EstadoConcentracion.NO_INDICADA
        )

    def test_vitamina_b12_espaciada_se_protege(self):
        variante = self.interpretacion_unica("vitamina b 12")
        self.assertEqual(variante.terminos_identidad, ("vitamina", "b", "12"))

    def test_vitamina_d3_se_protege(self):
        variante = self.interpretacion_unica("Vitamina D3")
        self.assertEqual(variante.terminos_identidad, ("vitamina", "d3"))

    def test_coenzima_q10_se_protege(self):
        variante = self.interpretacion_unica("Coenzima Q10")
        self.assertEqual(variante.terminos_identidad, ("coenzima", "q10"))

    def test_coenzima_q10_espaciada_se_protege(self):
        variante = self.interpretacion_unica("coenzima q 10")
        self.assertEqual(variante.terminos_identidad, ("coenzima", "q", "10"))

    def test_vitamina_b6_se_protege(self):
        variante = self.interpretacion_unica("Vitamina B6")
        self.assertEqual(variante.terminos_identidad, ("vitamina", "b6"))

    def test_vitamina_b3_se_protege(self):
        variante = self.interpretacion_unica("Vitamina B3")
        self.assertEqual(variante.terminos_identidad, ("vitamina", "b3"))

    def test_omega_3_con_concentracion_con_unidad(self):
        """El bloque protegido se conserva y «500 mg» se interpreta aparte."""
        variante = self.interpretacion_unica("Omega 3 500 mg")
        self.assertEqual(variante.terminos_identidad, ("omega", "3"))
        self.assertIs(
            variante.concentracion.estado, EstadoConcentracion.INTERPRETADA
        )
        componente = variante.concentracion.componentes[0]
        self.assertEqual(componente.valor, Decimal("500"))
        self.assertEqual(componente.unidad, "mg")


class DobleInterpretacionNumerosSinUnidadTests(ParserTestBase):
    """Los números grandes sin unidad admiten identidad y concentración."""

    def test_amoxicilina_500_genera_dos_variantes(self):
        literal, concentracion = self.interpretacion_dual("Amoxicilina 500")
        self.assertEqual(literal.terminos_identidad, ("amoxicilina", "500"))
        self.assertIs(
            literal.concentracion.estado, EstadoConcentracion.NO_INDICADA
        )
        self.assertEqual(concentracion.terminos_identidad, ("amoxicilina",))
        self.assertIs(
            concentracion.concentracion.estado,
            EstadoConcentracion.NUMERICA_SIN_UNIDAD,
        )

    def test_los_origenes_se_conservan(self):
        literal, concentracion = self.interpretacion_dual("Amoxicilina 500")
        self.assertIs(
            literal.origen_interpretacion,
            OrigenInterpretacionNumerica.IDENTIDAD_LITERAL,
        )
        self.assertIs(
            concentracion.origen_interpretacion,
            OrigenInterpretacionNumerica.CONCENTRACION_SIN_UNIDAD,
        )

    def test_la_identidad_literal_conserva_el_numero(self):
        literal, _ = self.interpretacion_dual("Amoxicilina 500")
        self.assertIn("500", literal.terminos_identidad)

    def test_la_concentracion_sin_unidad_no_elimina_el_numero(self):
        _, concentracion = self.interpretacion_dual("Amoxicilina 500")
        componente = concentracion.concentracion.componentes[0]
        self.assertEqual(componente.valor, Decimal("500"))
        self.assertIsNone(componente.unidad)
        self.assertEqual(componente.valor_canonico, Decimal("500"))

    def test_alprazolam_0_5_dos_variantes(self):
        literal, concentracion = self.interpretacion_dual("Alprazolam 0,5")
        self.assertEqual(literal.terminos_identidad, ("alprazolam", "0.5"))
        componente = concentracion.concentracion.componentes[0]
        self.assertEqual(componente.valor, Decimal("0.5"))
        self.assertIsNone(componente.unidad)

    def test_coma_y_punto_son_equivalentes(self):
        literal_coma, concentracion_coma = self.interpretacion_dual("Alprazolam 0,5")
        literal_punto, concentracion_punto = self.interpretacion_dual("Alprazolam 0.5")
        self.assertEqual(literal_coma.terminos_identidad, literal_punto.terminos_identidad)
        self.assertEqual(
            concentracion_coma.concentracion.componentes[0].valor,
            concentracion_punto.concentracion.componentes[0].valor,
        )

    def test_consulta_solo_500(self):
        literal, concentracion = self.interpretacion_dual("500")
        self.assertEqual(literal.terminos_identidad, ())
        self.assertEqual(concentracion.terminos_identidad, ())
        self.assertIn(AVISO_CONSULTA_SIN_IDENTIDAD, literal.avisos)
        self.assertIn(AVISO_CONSULTA_SIN_IDENTIDAD, concentracion.avisos)

    def test_ambigua_y_aviso(self):
        resultado = interpretar("Amoxicilina 500")
        self.assertTrue(resultado.ambigua)
        self.assertIn(AVISO_AMBIGUEDAD_NUMERICA, resultado.avisos)


class ConcentracionesConUnidadTests(ParserTestBase):
    """Con unidad reconocida: interpretación única y canonización segura."""

    def test_500_mg_interpretada(self):
        variante = self.interpretacion_unica("amoxicilina 500 mg")
        self.assertEqual(variante.terminos_identidad, ("amoxicilina",))
        self.assertIs(
            variante.concentracion.estado, EstadoConcentracion.INTERPRETADA
        )
        componente = variante.concentracion.componentes[0]
        self.assertEqual(componente.valor, Decimal("500"))
        self.assertEqual(componente.unidad, "mg")
        self.assertEqual(componente.valor_canonico, Decimal("500"))

    def test_500mg_unidad_adjunta(self):
        variante = self.interpretacion_unica("amoxicilina 500mg")
        self.assertEqual(variante.terminos_identidad, ("amoxicilina",))
        componente = variante.concentracion.componentes[0]
        self.assertEqual(componente.valor, Decimal("500"))
        self.assertEqual(componente.unidad, "mg")

    def test_mayusculas_y_tildes(self):
        variante = self.interpretacion_unica("AMOXICILINA 500 MG")
        self.assertEqual(variante.terminos_identidad, ("amoxicilina",))
        self.assertIs(
            variante.concentracion.estado, EstadoConcentracion.INTERPRETADA
        )

    def test_5_por_ciento_sin_conversion(self):
        variante = self.interpretacion_unica("aciclovir 5%")
        componente = variante.concentracion.componentes[0]
        self.assertEqual(componente.unidad, "%")
        self.assertEqual(componente.valor, Decimal("5"))
        self.assertEqual(componente.valor_canonico, Decimal("5"))

    def test_5_espacio_por_ciento(self):
        variante = self.interpretacion_unica("aciclovir 5 %")
        componente = variante.concentracion.componentes[0]
        self.assertEqual(componente.unidad, "%")
        self.assertEqual(componente.valor, Decimal("5"))

    def test_100_ui_sin_conversion(self):
        variante = self.interpretacion_unica("100 UI")
        componente = variante.concentracion.componentes[0]
        self.assertEqual(componente.unidad, "ui")
        self.assertEqual(componente.valor, Decimal("100"))
        self.assertEqual(componente.valor_canonico, Decimal("100"))

    def test_100ui_unidad_adjunta(self):
        variante = self.interpretacion_unica("100ui")
        componente = variante.concentracion.componentes[0]
        self.assertEqual(componente.unidad, "ui")
        self.assertEqual(componente.valor, Decimal("100"))

    def test_250_mg_10_ml_razon(self):
        variante = self.interpretacion_unica("aminofilina 250 mg/10 ml")
        self.assertEqual(variante.terminos_identidad, ("aminofilina",))
        componentes = variante.concentracion.componentes
        self.assertEqual(len(componentes), 2)
        self.assertEqual(componentes[0].valor, Decimal("250"))
        self.assertEqual(componentes[0].unidad, "mg")
        self.assertEqual(componentes[0].valor_canonico, Decimal("250"))
        self.assertEqual(componentes[1].valor, Decimal("10"))
        self.assertEqual(componentes[1].unidad, "ml")
        self.assertEqual(componentes[1].valor_canonico, Decimal("10"))

    def test_500_mg_250_mg_componentes(self):
        variante = self.interpretacion_unica("500 mg + 250 mg")
        componentes = variante.concentracion.componentes
        self.assertEqual(len(componentes), 2)
        self.assertEqual(componentes[0].valor, Decimal("500"))
        self.assertEqual(componentes[1].valor, Decimal("250"))

    def test_componentes_combinados_llevan_aviso(self):
        """No se atribuyen componentes a principios activos: solo se listan."""
        variante = self.interpretacion_unica("500 mg + 250 mg")
        self.assertIn(AVISO_COMPONENTES_SIN_ATRIBUCION, variante.avisos)

    def test_1_g_se_canoniza_a_mg(self):
        variante = self.interpretacion_unica("1 g")
        componente = variante.concentracion.componentes[0]
        self.assertEqual(componente.unidad, "g")
        self.assertEqual(componente.valor, Decimal("1"))
        self.assertEqual(componente.valor_canonico, Decimal("1000"))

    def test_1000_mcg_se_canoniza_a_mg(self):
        variante = self.interpretacion_unica("1000 mcg")
        componente = variante.concentracion.componentes[0]
        self.assertEqual(componente.unidad, "mcg")
        self.assertEqual(componente.valor_canonico, Decimal("1"))

    def test_1_l_se_canoniza_a_ml(self):
        variante = self.interpretacion_unica("1 l")
        componente = variante.concentracion.componentes[0]
        self.assertEqual(componente.unidad, "l")
        self.assertEqual(componente.valor_canonico, Decimal("1000"))

    def test_ug_alias_se_canoniza(self):
        variante = self.interpretacion_unica("1000 ug")
        componente = variante.concentracion.componentes[0]
        self.assertEqual(componente.unidad, "mcg")
        self.assertEqual(componente.valor_canonico, Decimal("1"))

    def test_simbolo_micro_se_canoniza(self):
        variante = self.interpretacion_unica("1000 µg")
        componente = variante.concentracion.componentes[0]
        self.assertEqual(componente.unidad, "mcg")
        self.assertEqual(componente.valor_canonico, Decimal("1"))


class ConcentracionesNoInterpretablesTests(ParserTestBase):
    """Lo no interpretable se declara; nunca se convierte en silencio."""

    def test_rango_con_guion(self):
        variante = self.interpretacion_unica("500-600 mg")
        self.assertIs(
            variante.concentracion.estado, EstadoConcentracion.NO_INTERPRETABLE
        )
        self.assertIn("rango", variante.concentracion.motivo)

    def test_rango_con_palabra(self):
        variante = self.interpretacion_unica("500 mg a 600 mg")
        self.assertIs(
            variante.concentracion.estado, EstadoConcentracion.NO_INTERPRETABLE
        )
        self.assertIn("rango", variante.concentracion.motivo)

    def test_varios_numeros_espaciados(self):
        variante = self.interpretacion_unica("500 250")
        self.assertIs(
            variante.concentracion.estado, EstadoConcentracion.NO_INTERPRETABLE
        )
        self.assertIn("separador", variante.concentracion.motivo)

    def test_unidad_desconocida(self):
        variante = self.interpretacion_unica("500 xyz")
        self.assertIs(
            variante.concentracion.estado, EstadoConcentracion.NO_INTERPRETABLE
        )
        self.assertIn("xyz", variante.concentracion.motivo)

    def test_unidad_desconocida_adjunta(self):
        variante = self.interpretacion_unica("500qq")
        self.assertIs(
            variante.concentracion.estado, EstadoConcentracion.NO_INTERPRETABLE
        )
        self.assertIn("qq", variante.concentracion.motivo)

    def test_formato_de_miles_ambiguo(self):
        variante = self.interpretacion_unica("1.000 mg")
        self.assertIs(
            variante.concentracion.estado, EstadoConcentracion.NO_INTERPRETABLE
        )
        self.assertIn("miles", variante.concentracion.motivo)

    def test_rango_conserva_identidad_del_nombre(self):
        variante = self.interpretacion_unica("amoxicilina 500-600 mg")
        self.assertEqual(variante.terminos_identidad, ("amoxicilina",))
        self.assertIs(
            variante.concentracion.estado, EstadoConcentracion.NO_INTERPRETABLE
        )


class EstadosBasicosTests(ParserTestBase):
    """Comportamiento básico: vacío, nombres solos, normalización, avisos."""

    def test_texto_vacio(self):
        variante = self.interpretacion_unica("")
        self.assertEqual(variante.terminos_identidad, ())
        self.assertIs(
            variante.concentracion.estado, EstadoConcentracion.NO_INDICADA
        )
        self.assertIn(AVISO_CONSULTA_VACIA, variante.avisos)

    def test_consulta_none(self):
        variante = self.interpretacion_unica(None)
        self.assertEqual(variante.terminos_identidad, ())
        self.assertIn(AVISO_CONSULTA_VACIA, variante.avisos)

    def test_consulta_solo_espacios(self):
        variante = self.interpretacion_unica("   ")
        self.assertEqual(variante.terminos_identidad, ())
        self.assertIn(AVISO_CONSULTA_VACIA, variante.avisos)

    def test_solo_nombre(self):
        variante = self.interpretacion_unica("acetazolamida")
        self.assertEqual(variante.terminos_identidad, ("acetazolamida",))
        self.assertIs(
            variante.concentracion.estado, EstadoConcentracion.NO_INDICADA
        )

    def test_tildes_se_normalizan(self):
        variante = self.interpretacion_unica("Ácido fólico")
        self.assertEqual(variante.terminos_identidad, ("acido", "folico"))

    def test_ene_se_preserva(self):
        variante = self.interpretacion_unica("Año")
        self.assertEqual(variante.terminos_identidad, ("año",))

    def test_duplicados_se_deduplican(self):
        variante = self.interpretacion_unica("amoxicilina amoxicilina")
        self.assertEqual(variante.terminos_identidad, ("amoxicilina",))

    def test_separadores_no_alfanumericos(self):
        variante = self.interpretacion_unica("amoxicilina+sulbactam 500 mg")
        self.assertEqual(
            variante.terminos_identidad, ("amoxicilina", "sulbactam")
        )
        self.assertIs(
            variante.concentracion.estado, EstadoConcentracion.INTERPRETADA
        )

    def test_solo_porcentaje_sin_identidad(self):
        variante = self.interpretacion_unica("5%")
        self.assertEqual(variante.terminos_identidad, ())
        self.assertIs(
            variante.concentracion.estado, EstadoConcentracion.INTERPRETADA
        )
        self.assertIn(AVISO_CONSULTA_SIN_IDENTIDAD, variante.avisos)

    def test_numero_pequeno_sin_unidad_es_identidad(self):
        """Los enteros 1–9 sin unidad no se quitan ni se interpretan."""
        variante = self.interpretacion_unica("amoxicilina 2")
        self.assertEqual(variante.terminos_identidad, ("amoxicilina", "2"))
        self.assertIs(
            variante.origen_interpretacion,
            OrigenInterpretacionNumerica.IDENTIDAD_LITERAL,
        )
        self.assertIs(
            variante.concentracion.estado, EstadoConcentracion.NO_INDICADA
        )
        self.assertIn(AVISO_NUMERO_COMO_IDENTIDAD, variante.avisos)

    def test_palabra_extra_sin_numero_es_identidad(self):
        """Sin vocabulario de formas, «forte» es un término de identidad más."""
        variante = self.interpretacion_unica("acetazolamida forte")
        self.assertEqual(
            variante.terminos_identidad, ("acetazolamida", "forte")
        )
        self.assertIs(
            variante.concentracion.estado, EstadoConcentracion.NO_INDICADA
        )

    def test_dataclasses_congeladas(self):
        resultado = interpretar("amoxicilina")
        with self.assertRaises(FrozenInstanceError):
            resultado.texto_original = "x"  # type: ignore[misc]
        with self.assertRaises(FrozenInstanceError):
            resultado.variante_principal.terminos_identidad = ()  # type: ignore[misc]
