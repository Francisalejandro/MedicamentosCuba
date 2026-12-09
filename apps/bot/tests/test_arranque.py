"""Pruebas del comando runbot: token, arranque y registro de comandos.

No se realizan conexiones reales a Telegram: ``ApplicationBuilder`` y
``run_polling`` se sustituyen por dobles de prueba.
"""

from io import StringIO
from unittest import mock

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from apps.bot.management.commands.runbot import Command as RunbotCommand


class FaltaTokenTests(TestCase):
    def test_error_cuando_no_hay_token(self):
        """Sin TELEGRAM_BOT_TOKEN el comando aborta con mensaje claro.

        ``call_command`` propaga el ``CommandError`` (el texto en stderr es
        responsabilidad de ``execute_from_command_line``), así que el mensaje
        se verifica sobre la excepción.
        """
        salida = StringIO()
        with mock.patch(
            "apps.bot.management.commands.runbot.get_env",
            return_value="",
        ):
            with self.assertRaises(CommandError) as contexto:
                call_command("runbot", stdout=salida)
        self.assertIn("TELEGRAM_BOT_TOKEN", str(contexto.exception))
        self.assertIn("seguridad", str(contexto.exception))

    def test_el_mensaje_de_error_no_muestra_valores(self):
        salida = StringIO()
        with mock.patch(
            "apps.bot.management.commands.runbot.get_env",
            return_value="",
        ):
            with self.assertRaises(CommandError):
                call_command("runbot", stdout=salida)
        self.assertNotIn("token=", salida.getvalue().lower())


class ArranqueConTokenTests(TestCase):
    """Con token válido: construye la app y registra /start y /ayuda."""

    def test_arranque_registra_los_dos_comandos(self):
        aplicacion = mock.MagicMock()
        builder = mock.MagicMock()
        builder.token.return_value.build.return_value = aplicacion

        salida = StringIO()
        with (
            mock.patch(
                "apps.bot.management.commands.runbot.get_env",
                return_value="token-de-prueba-para-mock",
            ),
            mock.patch(
                "apps.bot.management.commands.runbot.ApplicationBuilder",
                return_value=builder,
            ),
        ):
            call_command("runbot", stdout=salida)

        builder.token.assert_called_once_with("token-de-prueba-para-mock")
        builder.token.return_value.build.assert_called_once_with()
        self.assertEqual(aplicacion.add_handler.call_count, 3)

        handlers = [
            llamada.args[0]
            for llamada in aplicacion.add_handler.call_args_list
        ]
        self.assertEqual(
            [set(handler.commands) for handler in handlers[:2]],
            [{"start"}, {"ayuda"}],
        )
        from telegram.ext import MessageHandler

        self.assertIsInstance(handlers[2], MessageHandler)
        # Los objetos de filtros de PTB no definen igualdad; se comprueba
        # por representación y por el callback registrado.
        self.assertIn("filters.TEXT", str(handlers[2].filters))
        self.assertEqual(
            [handler.callback.__name__ for handler in handlers],
            ["start", "ayuda", "mensaje"],
        )
        aplicacion.run_polling.assert_called_once_with()

    def test_el_token_no_se_imprime_en_la_salida(self):
        aplicacion = mock.MagicMock()
        builder = mock.MagicMock()
        builder.token.return_value.build.return_value = aplicacion

        salida = StringIO()
        with (
            mock.patch(
                "apps.bot.management.commands.runbot.get_env",
                return_value="secreto-que-no-debe-aparecer",
            ),
            mock.patch(
                "apps.bot.management.commands.runbot.ApplicationBuilder",
                return_value=builder,
            ),
        ):
            call_command("runbot", stdout=salida)

        self.assertNotIn("secreto-que-no-debe-aparecer", salida.getvalue())

    def test_la_ayuda_del_comando_documenta_el_conflicto_409(self):
        self.assertIn("409", RunbotCommand.help)
