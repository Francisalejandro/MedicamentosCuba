"""Comando para ejecutar el bot de Telegram de MedicamentosCuba.

Uso:

    py manage.py runbot

Requisitos:

- Variable de entorno ``TELEGRAM_BOT_TOKEN`` (leída mediante
  ``config/env.py``, desde el entorno o desde el archivo ``.env``). El valor
  nunca se muestra por pantalla ni en errores.

Advertencia operativa:

- No ejecutar dos instancias del bot simultáneamente: Telegram devolvería un
  conflicto 409 ante ``getUpdates`` concurrentes.
- El bot corre como proceso independiente del servidor web: ``runserver`` y
  ``runbot`` son ventanas o servicios separados sobre la misma base de datos.
"""

from config.env import get_env
from django.core.management.base import BaseCommand, CommandError
from telegram.ext import ApplicationBuilder, CommandHandler, MessageHandler, filters

from apps.bot.handlers import ayuda, mensaje, start


class Command(BaseCommand):
    help = (
        "Ejecuta el bot de Telegram de MedicamentosCuba mediante long "
        "polling. Requiere la variable de entorno TELEGRAM_BOT_TOKEN. No "
        "ejecutar dos instancias simultáneas: Telegram devolvería conflicto "
        "409."
    )

    def handle(self, *args, **options):
        token = get_env("TELEGRAM_BOT_TOKEN")
        if not token:
            raise CommandError(
                "Falta la variable de entorno TELEGRAM_BOT_TOKEN. "
                "Configúrala en el entorno o en el archivo .env y vuelve a "
                "intentarlo. (Por seguridad, el valor no se muestra.)"
            )

        application = ApplicationBuilder().token(token).build()
        application.add_handler(CommandHandler("start", start))
        application.add_handler(CommandHandler("ayuda", ayuda))
        application.add_handler(
            MessageHandler(filters.TEXT & ~filters.COMMAND, mensaje)
        )

        self.stdout.write(
            self.style.SUCCESS(
                "Bot de MedicamentosCuba iniciado mediante long polling. "
                "Pulsa Ctrl+C para detenerlo."
            )
        )
        # Bloqueante por diseño (un proceso = un bot). PTB gestiona el cierre
        # elegante ante Ctrl+C (KeyboardInterrupt).
        application.run_polling()
