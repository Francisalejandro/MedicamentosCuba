"""Pruebas de la integración del Buscador V2 con el bot (Fase 4, Tarea 2).

El servicio ``buscar_medicamentos_v2`` se mockea y devuelve estructuras
reales del contrato (``ResultadoBusquedaV2``/``ItemResultado``), así que las
pruebas no tocan la base de datos ni conectan con Telegram. Los handlers se
invocan directamente con ``asyncio.run``.
"""

import asyncio
import inspect
import logging
from unittest import mock

from django.core.exceptions import ValidationError
from django.test import TestCase

from apps.bot import handlers, presentacion
from apps.search.contrato import (
    CoincidenciaConcentracionTexto,
    EstadoFiltroConcentracion,
    EstadoFiltroForma,
    EstadoFormaTexto,
    EtiquetaCoincidencia,
    ItemResultado,
    MedicamentoPublicoV2,
    NivelCoincidencia,
    ResultadoBusquedaV2,
    ViaCoincidencia,
)
from apps.search.interpretacion import (
    OrigenInterpretacionNumerica,
    ResultadoInterpretacion,
)
from apps.search.services import DisponibilidadPublica

_contador_ids = 0


def _medicamento(nombre, concentracion="500 mg", estado="sin_informacion",
                 inventarios=()):
    global _contador_ids
    _contador_ids += 1
    return MedicamentoPublicoV2(
        id=_contador_ids,
        nombre=nombre,
        nombre_normalizado=nombre.lower(),
        concentracion=concentracion,
        concentracion_canonica=concentracion,
        forma_farmaceutica="Tabletas",
        presentacion_comercial="Estuche",
        contenido_envase=None,
        principios=(nombre,),
        inventarios=tuple(inventarios),
        estado_existencias=estado,
    )


def _item(nombre, concentracion="500 mg", estado="sin_informacion",
          inventarios=(), nivel=NivelCoincidencia.EXACTA,
          motivo="Coincidencia exacta por nombre.", etiquetas=(),
          valor_fuzzy=None):
    return ItemResultado(
        medicamento=_medicamento(nombre, concentracion, estado, inventarios),
        via=ViaCoincidencia.NOMBRE,
        tipo_alias=None,
        nivel=nivel,
        origen_interpretacion=OrigenInterpretacionNumerica.NO_AMBIGUA,
        concentracion_texto=CoincidenciaConcentracionTexto.NO_APLICA,
        concentracion_filtro=EstadoFiltroConcentracion.NO_APLICADO,
        forma_texto=EstadoFormaTexto.NO_APLICA,
        forma_filtro=EstadoFiltroForma.NO_APLICADO,
        etiquetas=tuple(etiquetas),
        motivo=motivo,
        completitud=1.0,
        valor_fuzzy=valor_fuzzy,
    )


def _resultado(consulta, items, avisos=()):
    return ResultadoBusquedaV2(
        consulta=consulta,
        interpretacion=ResultadoInterpretacion(
            texto_original=consulta, variantes=(), ambigua=False
        ),
        items=tuple(items),
        total=len(items),
        excluidos_por_filtros=0,
        motivos_exclusion=(),
        avisos=tuple(avisos),
    )


def _update(texto):
    update = mock.MagicMock()
    update.message.text = texto
    update.message.reply_text = mock.AsyncMock()
    return update


class BusquedaHandlerTests(TestCase):
    """Pruebas del manejador de texto contra el contrato real."""

    def setUp(self):
        self.update = _update("amoxicilina")
        self.context = mock.MagicMock()

    def _ejecutar(self, texto="amoxicilina"):
        update = _update(texto)
        asyncio.run(handlers.mensaje(update, self.context))
        update.message.reply_text.assert_awaited_once()
        return update.message.reply_text.await_args.args[0]

    def test_busqueda_correcta_muestra_el_medicamento(self):
        with mock.patch(
            "apps.bot.handlers.buscar_medicamentos_v2",
            return_value=_resultado("amoxicilina", [_item("Amoxicilina")]),
        ):
            texto = self._ejecutar("amoxicilina")
        self.assertIn("💊 Amoxicilina", texto)
        self.assertIn("500 mg", texto)
        self.assertIn("Coincidencia exacta", texto)

    def test_muestra_forma_y_principios(self):
        item = _item("Amoxicilina")
        with mock.patch(
            "apps.bot.handlers.buscar_medicamentos_v2",
            return_value=_resultado("amoxicilina", [item]),
        ):
            texto = self._ejecutar("amoxicilina")
        self.assertIn("Forma: Tabletas", texto)
        self.assertIn("Principios: Amoxicilina", texto)

    def test_consulta_sin_resultados(self):
        with mock.patch(
            "apps.bot.handlers.buscar_medicamentos_v2",
            return_value=_resultado("paracetamol", []),
        ):
            texto = self._ejecutar("paracetamol")
        self.assertIn("No encontramos medicamentos", texto)

    def test_consulta_vacia_no_llama_al_servicio(self):
        with mock.patch("apps.bot.handlers.buscar_medicamentos_v2") as servicio:
            texto = self._ejecutar("")
        self.assertIn("Escribe el nombre", texto)
        servicio.assert_not_called()

    def test_consulta_con_espacios_se_recorta(self):
        with mock.patch(
            "apps.bot.handlers.buscar_medicamentos_v2",
            return_value=_resultado("amoxicilina", [_item("Amoxicilina")]),
        ) as servicio:
            self._ejecutar("   amoxicilina   ")
        servicio.assert_called_once_with("amoxicilina")

    def test_consulta_demasiado_larga(self):
        with mock.patch("apps.bot.handlers.buscar_medicamentos_v2") as servicio:
            texto = self._ejecutar("a" * 121)
        self.assertIn("demasiado larga", texto)
        servicio.assert_not_called()

    def test_los_tres_estados_de_existencias(self):
        inventario = (
            DisponibilidadPublica(
                farmacia="Farmacia Habana",
                municipio="Centro Habana",
                provincia="La Habana",
                cantidad=5,
                fecha_actualizacion=None,
            ),
        )
        items = [
            _item("Amoxicilina", estado="con_existencias",
                  inventarios=inventario),
            _item("Digoxina", estado="agotado"),
            _item("Ibuprofeno", estado="sin_informacion"),
        ]
        with mock.patch(
            "apps.bot.handlers.buscar_medicamentos_v2",
            return_value=_resultado("consulta", items),
        ):
            texto = self._ejecutar("consulta")
        self.assertIn("✅ Existencias reportadas", texto)
        self.assertIn("⚠️ Sin existencias reportadas", texto)
        self.assertIn("ℹ️ Sin registro de inventario", texto)
        self.assertIn("Farmacia Habana (Centro Habana, La Habana)", texto)

    def test_orden_devuelto_por_el_buscador_se_respeta(self):
        primero = _item("Zeta")
        segundo = _item("Alfa")
        with mock.patch(
            "apps.bot.handlers.buscar_medicamentos_v2",
            return_value=_resultado("consulta", [primero, segundo]),
        ):
            texto = self._ejecutar("consulta")
        self.assertLess(texto.index("Zeta"), texto.index("Alfa"))

    def test_maximo_cinco_resultados(self):
        items = [_item(f"Medicamento {i}") for i in range(1, 9)]
        with mock.patch(
            "apps.bot.handlers.buscar_medicamentos_v2",
            return_value=_resultado("consulta", items),
        ):
            texto = self._ejecutar("consulta")
        self.assertEqual(texto.count("💊"), presentacion.LIMITE_RESULTADOS)

    def test_indica_resultados_adicionales(self):
        items = [_item(f"Medicamento {i}") for i in range(1, 9)]
        with mock.patch(
            "apps.bot.handlers.buscar_medicamentos_v2",
            return_value=_resultado("consulta", items),
        ):
            texto = self._ejecutar("consulta")
        self.assertIn("y 3 resultado(s) más", texto)

    def test_respeta_el_limite_de_caracteres_de_telegram(self):
        items = [
            _item(
                f"Medicamento muy largo {i}",
                concentracion="500 mg + 250 mg + 100 mg + 50 mg/10 ml",
            )
            for i in range(5)
        ]
        resultado = _resultado("consulta", items)
        with mock.patch(
            "apps.bot.handlers.buscar_medicamentos_v2",
            return_value=resultado,
        ):
            texto = self._ejecutar("consulta")
        self.assertLessEqual(len(texto), 4096)

    def test_error_de_validacion_se_muestra_sin_trazas(self):
        with mock.patch(
            "apps.bot.handlers.buscar_medicamentos_v2",
            side_effect=ValidationError(
                {"concentracion": ["El filtro de concentración no es válido."]}
            ),
        ):
            texto = self._ejecutar("amoxicilina 500")
        self.assertIn("El filtro de concentración no es válido.", texto)
        self.assertNotIn("Traceback", texto)

    def test_error_inesperado_mensaje_generico_y_log(self):
        with (
            mock.patch(
                "apps.bot.handlers.buscar_medicamentos_v2",
                side_effect=RuntimeError("fallo interno"),
            ),
            self.assertLogs("apps.bot.handlers", level="ERROR") as registros,
        ):
            texto = self._ejecutar("amoxicilina")
        self.assertIn("No fue posible completar la búsqueda", texto)
        self.assertIn("Error inesperado", registros.output[0])
        self.assertNotIn("fallo interno", texto)

    def test_el_servicio_se_invoca_una_vez_con_la_consulta(self):
        with mock.patch(
            "apps.bot.handlers.buscar_medicamentos_v2",
            return_value=_resultado("amoxicilina", [_item("Amoxicilina")]),
        ) as servicio:
            self._ejecutar("amoxicilina")
        servicio.assert_called_once_with("amoxicilina")

    def test_los_handlers_no_consultan_orm_directamente(self):
        fuente = inspect.getsource(handlers)
        self.assertNotIn("models", fuente)
        self.assertNotIn("connection", fuente)

    def test_aproximado_sin_porcentajes(self):
        item = _item(
            "Amoxicilina",
            nivel=NivelCoincidencia.APROXIMADA,
            motivo=(
                "Coincidencia aproximada: la consulta se parece a "
                "«Amoxicilina» (similitud 90 %)."
            ),
            etiquetas=(EtiquetaCoincidencia.RESULTADO_APROXIMADO,),
            valor_fuzzy=90.0,
        )
        with mock.patch(
            "apps.bot.handlers.buscar_medicamentos_v2",
            return_value=_resultado("amoxilina", [item]),
        ):
            texto = self._ejecutar("amoxilina")
        self.assertIn("Coincidencia aproximada", texto)
        self.assertNotIn("similitud", texto)
