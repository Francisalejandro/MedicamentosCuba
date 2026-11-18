"""
Configuración de Django para el proyecto MedicamentosCuba.

Los valores sensibles y los específicos de cada entorno se leen desde
variables de entorno (ver ``.env.example``). En desarrollo, si no existe un
archivo ``.env``, se utilizan los valores por defecto de este archivo.

Documentación:
https://docs.djangoproject.com/en/6.0/topics/settings/
"""

from pathlib import Path

from config.env import get_env, get_env_bool, get_env_list, load_dotenv

# Ruta base del proyecto: <raíz>/config/settings.py -> <raíz>
BASE_DIR = Path(__file__).resolve().parent.parent

# Carga opcional de variables desde <raíz>/.env (sin sobrescribir el entorno).
load_dotenv(BASE_DIR / ".env")


# ---------------------------------------------------------------------------
# Seguridad
# ---------------------------------------------------------------------------

# ADVERTENCIA: en producción definir DJANGO_SECRET_KEY en el entorno.
SECRET_KEY = get_env(
    "DJANGO_SECRET_KEY",
    "django-insecure-desarrollo-solo-para-entornos-locales",
)

DEBUG = get_env_bool("DJANGO_DEBUG", True)

ALLOWED_HOSTS = get_env_list("DJANGO_ALLOWED_HOSTS", ["localhost", "127.0.0.1"])


# ---------------------------------------------------------------------------
# Aplicaciones
# ---------------------------------------------------------------------------

INSTALLED_APPS = [
    # Aplicaciones propias de Django.
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    # Aplicaciones del proyecto MedicamentosCuba.
    "apps.accounts.apps.AccountsConfig",
    "apps.pharmacies.apps.PharmaciesConfig",
    "apps.medicines.apps.MedicinesConfig",
    "apps.inventory.apps.InventoryConfig",
    "apps.search.apps.SearchConfig",
    "apps.assistant.apps.AssistantConfig",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"


# ---------------------------------------------------------------------------
# Plantillas
# ---------------------------------------------------------------------------

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        # Carpeta global de plantillas del proyecto.
        "DIRS": [BASE_DIR / "templates"],
        # Permite plantillas dentro de cada aplicación (apps/<app>/templates/).
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"


# ---------------------------------------------------------------------------
# Base de datos
# ---------------------------------------------------------------------------
# SQLite se usa como base de datos temporal de desarrollo. Para PostgreSQL
# basta con definir en el entorno (o en .env):
#
#   DB_ENGINE=django.db.backends.postgresql
#   DB_NAME, DB_USER, DB_PASSWORD, DB_HOST, DB_PORT
#
# Requiere el controlador psycopg (ver requirements.txt). PostgreSQL todavía
# no está instalado ni configurado en esta etapa.

DB_ENGINE = get_env("DB_ENGINE", "django.db.backends.sqlite3")

if DB_ENGINE.endswith("sqlite3"):
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / get_env("DB_NAME", "db.sqlite3"),
        }
    }
else:
    DATABASES = {
        "default": {
            "ENGINE": DB_ENGINE,
            "NAME": get_env("DB_NAME", "medicamentoscuba"),
            "USER": get_env("DB_USER"),
            "PASSWORD": get_env("DB_PASSWORD"),
            "HOST": get_env("DB_HOST", "localhost"),
            "PORT": get_env("DB_PORT", "5432"),
        }
    }


# ---------------------------------------------------------------------------
# Validación de contraseñas
# ---------------------------------------------------------------------------

AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.CommonPasswordValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.NumericPasswordValidator",
    },
]


# ---------------------------------------------------------------------------
# Internacionalización
# ---------------------------------------------------------------------------

LANGUAGE_CODE = "es"

TIME_ZONE = "America/Havana"

USE_I18N = True

USE_TZ = True


# ---------------------------------------------------------------------------
# Archivos estáticos y multimedia
# ---------------------------------------------------------------------------

STATIC_URL = "static/"

# Carpetas adicionales desde las que se recopilan los archivos estáticos.
STATICFILES_DIRS = [BASE_DIR / "static"]

# Destino de "collectstatic" (generado, no debe versionarse).
STATIC_ROOT = BASE_DIR / "staticfiles"

MEDIA_URL = "media/"
MEDIA_ROOT = BASE_DIR / "media"


# ---------------------------------------------------------------------------
# Varios
# ---------------------------------------------------------------------------

# Clave primaria por defecto de los futuros modelos.
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
