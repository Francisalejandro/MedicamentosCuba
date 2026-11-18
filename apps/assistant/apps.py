from django.apps import AppConfig


class AssistantConfig(AppConfig):
    """Configuración de la aplicación assistant."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.assistant"
    verbose_name = "Asistente"
