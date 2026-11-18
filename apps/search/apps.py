from django.apps import AppConfig


class SearchConfig(AppConfig):
    """Configuración de la aplicación search."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.search"
    verbose_name = "Búsqueda"
