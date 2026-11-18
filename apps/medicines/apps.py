from django.apps import AppConfig


class MedicinesConfig(AppConfig):
    """Configuración de la aplicación medicines."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.medicines"
    verbose_name = "Medicamentos"
