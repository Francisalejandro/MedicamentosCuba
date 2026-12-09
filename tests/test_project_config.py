"""Comprobaciones de la configuración inicial del proyecto.

Verifican que las aplicaciones, las plantillas, los archivos estáticos y la
portada pública están configurados. La portada consulta el territorio para
construir sus filtros, por eso la prueba de respuesta usa ``TestCase``.
"""

from pathlib import Path

from django.apps import apps
from django.conf import settings
from django.test import TestCase

APLICACIONES_DEL_PROYECTO = {
    "accounts",
    "pharmacies",
    "medicines",
    "inventory",
    "search",
    "assistant",
}


class ConfiguracionDelProyectoTests(TestCase):
    def test_aplicaciones_registradas(self):
        """Las seis aplicaciones del proyecto deben estar en INSTALLED_APPS."""
        etiquetas = {config.label for config in apps.get_app_configs()}
        faltantes = APLICACIONES_DEL_PROYECTO - etiquetas

        self.assertEqual(faltantes, set(), f"Aplicaciones no registradas: {faltantes}")

    def test_carpeta_de_plantillas_configurada(self):
        directorios = [Path(ruta) for ruta in settings.TEMPLATES[0]["DIRS"]]

        self.assertIn(settings.BASE_DIR / "templates", directorios)

    def test_carpeta_de_estaticos_configurada(self):
        directorios = [Path(ruta) for ruta in settings.STATICFILES_DIRS]

        self.assertIn(settings.BASE_DIR / "static", directorios)
        # Django normaliza la URL añadiendo la barra inicial.
        self.assertEqual(settings.STATIC_URL, "/static/")

    def test_base_de_datos_configurada(self):
        self.assertIn("default", settings.DATABASES)
        self.assertTrue(settings.DATABASES["default"]["ENGINE"])

    def test_pagina_de_inicio_responde(self):
        respuesta = self.client.get("/")

        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "MedicamentosCuba")
