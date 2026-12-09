"""Configuración de la aplicación del bot de Telegram."""

from django.apps import AppConfig


class BotConfig(AppConfig):
    """Aplicación del bot: solo transporte, sin lógica de búsqueda."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.bot"
    verbose_name = "Bot de Telegram"
