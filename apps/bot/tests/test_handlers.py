"""Pruebas de los manejadores /start y /ayuda sin conexión a Telegram."""

import asyncio
from unittest.mock import AsyncMock, MagicMock

from django.test import TestCase

from apps.bot import handlers


class StartTests(TestCase):
    def test_responde_con_la_bienvenida(self):
        update = MagicMock()
        update.message.reply_text = AsyncMock()
        context = MagicMock()

        asyncio.run(handlers.start(update, context))

        update.message.reply_text.assert_awaited_once()
        texto = update.message.reply_text.await_args.args[0]
        self.assertIn("Bienvenido a MedicamentosCuba", texto)
        self.assertIn("disponibilidad", texto)

    def test_start_no_menciona_busquedas_disponibles(self):
        """La Tarea 1 no incluye búsquedas: no debe simular que funcionan."""
        update = MagicMock()
        update.message.reply_text = AsyncMock()
        context = MagicMock()

        asyncio.run(handlers.start(update, context))

        texto = update.message.reply_text.await_args.args[0]
        self.assertNotIn("ya puedes buscar", texto.lower())


class AyudaTests(TestCase):
    def test_ayuda_explica_como_buscar(self):
        """Tarea 2: las búsquedas ya funcionan escribiendo el nombre."""
        update = MagicMock()
        update.message.reply_text = AsyncMock()
        context = MagicMock()

        asyncio.run(handlers.ayuda(update, context))

        texto = update.message.reply_text.await_args.args[0]
        self.assertIn("escribiendo su nombre", texto)
        self.assertIn("estracip", texto)

    def test_ayuda_incluye_la_advertencia_de_existencias(self):
        update = MagicMock()
        update.message.reply_text = AsyncMock()
        context = MagicMock()

        asyncio.run(handlers.ayuda(update, context))

        texto = update.message.reply_text.await_args.args[0]
        self.assertIn("no garantiza la disponibilidad física", texto)
