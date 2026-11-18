# MedicamentosCuba

Plataforma web para consultar la **disponibilidad de medicamentos reportados en
las farmacias de Cuba**, de forma rápida y centralizada.

> **Estado:** estructura inicial. El proyecto tiene la base organizada y
> configurada, pero todavía no incluye funcionalidades de negocio ni modelos de
> datos definitivos.

## Tecnologías

| Capa | Tecnología |
| --- | --- |
| Lenguaje | Python 3.13 |
| Backend | Django 6.0 |
| Base de datos | PostgreSQL (definitiva, pendiente) · SQLite (temporal, desarrollo) |
| Frontend | HTML5, CSS3 y JavaScript |

## Estructura del proyecto

```text
config/      Configuración principal de Django
apps/        Aplicaciones: accounts, pharmacies, medicines,
             inventory, search y assistant
templates/   Plantillas HTML globales
static/      CSS, JavaScript e imágenes
docs/        Documentación
tests/       Pruebas de la configuración del proyecto
```

La descripción completa (árbol de archivos, propósito de cada módulo,
configuración y comprobaciones) está en
[`docs/ESTRUCTURA_INICIAL.md`](docs/ESTRUCTURA_INICIAL.md).

## Puesta en marcha

Requisitos: Python 3.13 y Django 6.0 (ya instalado en el entorno de desarrollo).

```powershell
# 1. Crear y activar un entorno virtual (recomendado)
py -m venv .venv
.\.venv\Scripts\Activate.ps1

# 2. Instalar dependencias
py -m pip install -r requirements.txt

# 3. Configurar variables de entorno
Copy-Item .env.example .env

# 4. Comprobar la configuración
py manage.py check

# 5. Crear la base de datos SQLite temporal
py manage.py migrate

# 6. Arrancar el servidor de desarrollo
py manage.py runserver
```

La página de inicio estará en <http://127.0.0.1:8000/> y el panel de
administración en <http://127.0.0.1:8000/admin/>.

> En este equipo el comando `python` apunta al alias de Microsoft Store, por eso
> los ejemplos usan `py`. Dentro de un entorno virtual activado, `python`
> funciona con normalidad.

## Variables de entorno

La configuración se lee desde variables de entorno, con valores por defecto para
desarrollo. El archivo `.env.example` documenta todas las variables y muestra la
configuración de PostgreSQL preparada para la siguiente etapa. El archivo `.env`
es local y no se versiona.

## Aplicaciones

| Aplicación | Responsabilidad |
| --- | --- |
| `accounts` | Usuarios y autenticación |
| `pharmacies` | Farmacias |
| `medicines` | Catálogo de medicamentos |
| `inventory` | Disponibilidad y cantidades reportadas |
| `search` | Búsqueda de medicamentos |
| `assistant` | Futura integración del asistente inteligente |

## Pruebas

```powershell
py manage.py test
```

Comprueban que las aplicaciones están registradas, que las carpetas de
plantillas y estáticos están configuradas y que la página de inicio responde.
