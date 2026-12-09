"""Configuración para las pruebas de integración con base de datos.

No se usa en ejecución normal. Sirve para ejecutar
``apps/pharmacies/integration_tests`` mientras el proyecto todavía no tiene
migraciones propias:

    py manage.py test apps.pharmacies.integration_tests --settings=config.settings_tests

Las aplicaciones propias se marcan como no migradas para que Django cree sus
tablas con ``syncdb`` en la base de datos temporal de pruebas. No se generan
migraciones ni se crea o modifica ``db.sqlite3``.
"""

from config.settings import *  # noqa: F401,F403

MIGRATION_MODULES = {
    "accounts": None,
    "pharmacies": None,
    "medicines": None,
    "inventory": None,
    "audit": None,
    "search": None,
    "assistant": None,
}

# Las pruebas usan una base SQLite en memoria para no depender del PostgreSQL
# local ni crear bases de datos de prueba en el servidor.
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": ":memory:",
    }
}

# Las pruebas no necesitan el hash lento de producción.
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
