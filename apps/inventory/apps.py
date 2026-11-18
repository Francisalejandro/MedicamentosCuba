from django.apps import AppConfig


class InventoryConfig(AppConfig):
    """Configuración de la aplicación inventory."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.inventory"
    verbose_name = "Inventario y disponibilidad"
