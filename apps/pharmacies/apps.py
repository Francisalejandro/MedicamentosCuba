from django.apps import AppConfig


class PharmaciesConfig(AppConfig):
    """Configuración de la aplicación pharmacies."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.pharmacies"
    verbose_name = "Farmacias"

    def ready(self):
        """Conecta las señales de coherencia con las cuentas de usuario."""
        from . import signals  # noqa: F401
