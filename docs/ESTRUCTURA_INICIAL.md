# Estructura inicial de MedicamentosCuba

Documento de referencia de la primera etapa del proyecto **MedicamentosCuba**,
una plataforma web para consultar la disponibilidad de medicamentos reportados
en las farmacias de Cuba.

Esta etapa **solo prepara la estructura y la configuración base**. No incluye
modelos de datos definitivos, funcionalidades de negocio, migraciones ni
integración de inteligencia artificial.

---

## 1. Árbol completo de carpetas y archivos creados

```text
MedicamentosCuba/
│
├── config/                         # Configuración principal de Django
│   ├── __init__.py
│   ├── asgi.py                     # Punto de entrada ASGI
│   ├── env.py                      # Lectura de variables de entorno (.env)
│   ├── settings.py                 # Configuración del proyecto
│   ├── urls.py                     # Rutas principales
│   └── wsgi.py                     # Punto de entrada WSGI
│
├── apps/                           # Aplicaciones Django del proyecto
│   ├── __init__.py
│   ├── accounts/                   # Usuarios y autenticación
│   │   ├── __init__.py
│   │   ├── admin.py
│   │   ├── apps.py
│   │   ├── models.py
│   │   ├── tests.py
│   │   ├── views.py
│   │   └── migrations/
│   │       └── __init__.py
│   ├── pharmacies/                 # Farmacias (misma estructura interna)
│   ├── medicines/                  # Catálogo de medicamentos
│   ├── inventory/                  # Disponibilidad y cantidades
│   ├── search/                     # Búsqueda de medicamentos
│   └── assistant/                  # Futuro asistente inteligente
│
├── templates/                      # Plantillas HTML globales
│   └── base.html                   # Plantilla base del sitio
│
├── static/                         # Archivos estáticos del frontend
│   ├── css/
│   │   └── main.css
│   ├── js/
│   │   └── main.js
│   └── img/
│       └── .gitkeep                # Mantiene la carpeta vacía en Git
│
├── docs/                           # Documentación del proyecto
│   └── ESTRUCTURA_INICIAL.md       # Este documento
│
├── tests/                          # Pruebas transversales del proyecto
│   ├── __init__.py
│   └── test_project_config.py      # Comprueba la configuración base
│
├── .env.example                    # Ejemplo de variables de entorno
├── .gitignore                      # Exclusiones de Git
├── main.py                         # Archivo previo del usuario (sin cambios)
├── manage.py                       # Utilidad de línea de comandos de Django
├── README.md                       # Presentación del proyecto
└── requirements.txt                # Dependencias de esta etapa
```

> **Notas sobre el árbol**
>
> - Cada aplicación de `apps/` contiene los mismos seis archivos `.py` y su
>   carpeta `migrations/`; en el árbol solo se detalla `accounts` para no
>   repetir información.
> - `main.py` ya existía en la carpeta antes de esta etapa (está vacío) y **no
>   se modificó ni se eliminó**.
> - La carpeta `.idea/` (configuración de PyCharm) ya existía y no forma parte
>   del proyecto; está incluida en `.gitignore`.
> - Las carpetas `__pycache__/` no se listan porque las genera Python
>   automáticamente y están ignoradas por Git.

---

## 2. Función de cada carpeta y archivo importante

### Carpeta raíz

| Elemento | Función |
| --- | --- |
| `manage.py` | Punto de entrada de los comandos de Django (`check`, `runserver`, `test`, `migrate`...). Usa `config.settings` como configuración. |
| `requirements.txt` | Dependencias necesarias en esta etapa. Solo incluye Django, con la versión comprobada. |
| `.env.example` | Plantilla de variables de entorno. Se copia a `.env` y se ajusta localmente. No contiene contraseñas reales. |
| `.gitignore` | Excluye de Git entornos virtuales, caché de Python, base de datos SQLite, `.env`, archivos estáticos recopilados, IDE y archivos del sistema. |
| `README.md` | Presentación breve del proyecto, tecnologías y puesta en marcha. |
| `main.py` | Archivo previo del usuario. Se conserva sin cambios. |

### `config/` — configuración de Django

| Archivo | Función |
| --- | --- |
| `settings.py` | Configuración completa: aplicaciones instaladas, middleware, plantillas, base de datos, internacionalización, archivos estáticos y lectura de variables de entorno. |
| `env.py` | Utilidades para cargar `.env` y leer variables de entorno (`get_env`, `get_env_bool`, `get_env_list`) usando solo la biblioteca estándar, sin dependencias externas. |
| `urls.py` | Rutas principales. Expone `/admin/` y una página de inicio provisional. Aquí se incluirán las rutas de cada aplicación. |
| `wsgi.py` | Punto de entrada WSGI para servidores de producción (por ejemplo Gunicorn). |
| `asgi.py` | Punto de entrada ASGI para servidores asíncronos. |
| `__init__.py` | Marca `config` como paquete de Python. |

### `apps/` — aplicaciones del proyecto

| Elemento | Función |
| --- | --- |
| `apps/__init__.py` | Convierte `apps` en un paquete; permite importar las aplicaciones como `apps.accounts`, `apps.medicines`, etc. |
| `apps/<app>/apps.py` | Configuración de la aplicación (`AppConfig`): nombre del paquete, nombre visible en el panel de administración y tipo de clave primaria por defecto. |
| `apps/<app>/models.py` | Reservado para los modelos de datos. En esta etapa solo contiene la documentación del propósito de la app. |
| `apps/<app>/views.py` | Reservado para las vistas. |
| `apps/<app>/admin.py` | Reservado para registrar los modelos en el panel de administración. |
| `apps/<app>/tests.py` | Reservado para las pruebas propias de la aplicación. |
| `apps/<app>/migrations/` | Carpeta de migraciones de la aplicación (vacía, con su `__init__.py`). |

### `templates/` y `static/`

| Elemento | Función |
| --- | --- |
| `templates/base.html` | Plantilla HTML5 base con bloques `title` y `content`, que carga los archivos estáticos y el CSS principal. |
| `static/css/main.css` | Estilos mínimos que confirman que los estáticos se sirven correctamente. |
| `static/js/main.js` | Archivo reservado para el JavaScript del frontend. |
| `static/img/` | Carpeta reservada para imágenes e iconos (incluye `.gitkeep`). |

### `docs/` y `tests/`

| Elemento | Función |
| --- | --- |
| `docs/ESTRUCTURA_INICIAL.md` | Este documento: describe la organización y las comprobaciones de la etapa. |
| `tests/test_project_config.py` | Pruebas que verifican las aplicaciones registradas, las carpetas de plantillas y estáticos, la base de datos y la página de inicio. |
| `tests/__init__.py` | Convierte `tests` en un paquete para que Django descubra las pruebas. |

---

## 3. Propósito de cada aplicación Django

| Aplicación | Nombre visible | Propósito | Estado |
| --- | --- | --- | --- |
| `accounts` | Cuentas y autenticación | Gestión de usuarios, registro, inicio y cierre de sesión. | Estructura creada |
| `pharmacies` | Farmacias | Información y administración de las farmacias del país. | Estructura creada |
| `medicines` | Medicamentos | Catálogo de medicamentos disponibles en el sistema. | Estructura creada |
| `inventory` | Inventario y disponibilidad | Disponibilidad y cantidades reportadas por cada farmacia. | Estructura creada |
| `search` | Búsqueda | Búsqueda de medicamentos y consultas de disponibilidad. | Estructura creada |
| `assistant` | Asistente | Futura integración del asistente inteligente. | Estructura creada |

Cada aplicación se registra en `INSTALLED_APPS` mediante su clase `AppConfig`
explícita, por ejemplo:

```python
"apps.accounts.apps.AccountsConfig",
```

Gracias a `apps/__init__.py`, el nombre real de cada app es `apps.<nombre>`,
mientras que su etiqueta interna sigue siendo `accounts`, `pharmacies`, etc.
Esto mantiene las aplicaciones agrupadas en una sola carpeta sin perder la
convención de Django.

Todas las aplicaciones usan `default_auto_field = "django.db.models.BigAutoField"`,
coherente con `DEFAULT_AUTO_FIELD` del proyecto.

---

## 4. Cómo está configurado el proyecto

### 4.1 Configuración general (`config/settings.py`)

| Ajuste | Valor | Motivo |
| --- | --- | --- |
| `BASE_DIR` | Raíz del proyecto | Rutas portables, independientes de la máquina. |
| `SECRET_KEY` | `DJANGO_SECRET_KEY` o valor de desarrollo | Evita claves fijas en producción. |
| `DEBUG` | `DJANGO_DEBUG` (`True` por defecto) | Facilita el desarrollo local. |
| `ALLOWED_HOSTS` | `DJANGO_ALLOWED_HOSTS` (`localhost,127.0.0.1`) | Lista separada por comas. |
| `LANGUAGE_CODE` | `es` | Interfaz en español. |
| `TIME_ZONE` | `America/Havana` | Zona horaria de Cuba. |
| `USE_I18N` / `USE_TZ` | `True` | Traducciones y fechas con zona horaria. |
| `DEFAULT_AUTO_FIELD` | `BigAutoField` | Claves primarias de los futuros modelos. |

### 4.2 Plantillas

```python
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        ...
    },
]
```

- `DIRS` apunta a la carpeta global `templates/`.
- `APP_DIRS=True` permite que cada aplicación añada sus propias plantillas en
  `apps/<app>/templates/` en etapas posteriores.

### 4.3 Archivos estáticos

```python
STATIC_URL = "static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"
```

- `static/` contiene los archivos fuente del frontend.
- `staticfiles/` será el destino de `collectstatic` en producción (no existe
  todavía y está ignorado por Git).
- También se definieron `MEDIA_URL` y `MEDIA_ROOT` para futuras subidas de
  archivos (por ejemplo, imágenes de farmacias).

### 4.4 Base de datos y variables de entorno

La configuración se carga en este orden:

1. Se leen las variables del sistema operativo.
2. Si existe `<raíz>/.env`, `config/env.py` añade las variables que falten
   **sin sobrescribir** las del sistema.
3. `settings.py` aplica valores por defecto para desarrollo.

Variables disponibles (documentadas en `.env.example`):

| Variable | Valor por defecto | Uso |
| --- | --- | --- |
| `DJANGO_SECRET_KEY` | Clave de desarrollo | Clave secreta de Django. |
| `DJANGO_DEBUG` | `True` | Modo depuración. |
| `DJANGO_ALLOWED_HOSTS` | `localhost,127.0.0.1` | Hosts permitidos. |
| `DB_ENGINE` | `django.db.backends.sqlite3` | Motor de base de datos. |
| `DB_NAME` | `db.sqlite3` | Nombre de la base de datos. |
| `DB_USER` | *(vacío)* | Usuario de PostgreSQL. |
| `DB_PASSWORD` | *(vacío)* | Contraseña de PostgreSQL. |
| `DB_HOST` | `localhost` | Servidor de PostgreSQL. |
| `DB_PORT` | `5432` | Puerto de PostgreSQL. |

El bloque de base de datos está preparado para ambos motores:

```python
DB_ENGINE = get_env("DB_ENGINE", "django.db.backends.sqlite3")

if DB_ENGINE.endswith("sqlite3"):
    DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3",
                             "NAME": BASE_DIR / get_env("DB_NAME", "db.sqlite3")}}
else:
    DATABASES = {"default": {
        "ENGINE": DB_ENGINE,
        "NAME": get_env("DB_NAME", "medicamentoscuba"),
        "USER": get_env("DB_USER"),
        "PASSWORD": get_env("DB_PASSWORD"),
        "HOST": get_env("DB_HOST", "localhost"),
        "PORT": get_env("DB_PORT", "5432"),
    }}
```

Actualmente se usa **SQLite** (`db.sqlite3`), que se crea automáticamente al
ejecutar migraciones. PostgreSQL **todavía no está instalado ni configurado**.

### 4.5 Rutas (`config/urls.py`)

```python
urlpatterns = [
    path("admin/", admin.site.urls),
    path("", TemplateView.as_view(template_name="base.html"), name="home"),
]
```

La página de inicio es provisional: sirve para comprobar que las plantillas y
los estáticos funcionan. Las rutas de negocio se añadirán con `include()`.

### 4.6 Dependencias (`requirements.txt`)

Solo se declara Django, con la versión comprobada:

```text
Django==6.0.5
```

`psycopg` aparece comentado como pendiente para la etapa de PostgreSQL, porque
todavía no se necesita. No se añadieron paquetes para leer `.env`: esa tarea la
resuelve `config/env.py` con la biblioteca estándar.

---

## 5. Tecnologías preparadas

| Tecnología | Estado |
| --- | --- |
| Python 3.13 | Instalado y verificado (3.13.0). |
| Django 6.0.5 | Instalado y verificado; proyecto configurado. |
| SQLite | Operativo como base de datos temporal de desarrollo. |
| PostgreSQL | **Preparado en configuración**, no instalado ni conectado. |
| HTML5 / CSS3 | Plantilla base y hoja de estilos inicial. |
| JavaScript | Archivo base reservado, sin lógica todavía. |
| Variables de entorno | Carga desde `.env` sin dependencias externas. |
| WSGI / ASGI | Puntos de entrada generados y configurados. |

---

## 6. Qué falta configurar posteriormente

1. **PostgreSQL**: instalar el servidor, crear la base de datos y el usuario,
   instalar `psycopg`, definir `DB_ENGINE=django.db.backends.postgresql` y el
   resto de variables en `.env`.
2. **Modelo de usuario**: si `accounts` necesitará campos propios, definir un
   modelo de usuario personalizado y `AUTH_USER_MODEL` **antes** de las
   primeras migraciones definitivas. Ahora se usa el `User` de Django.
3. **Modelos de datos**: farmacias, medicamentos, inventario, reportes y
   relaciones entre ellos.
4. **Migraciones**: generarlas y aplicarlas cuando existan los modelos.
5. **Vistas, formularios y rutas**: implementar las funcionalidades de cada
   aplicación y añadir sus `urls.py` (incluyéndolos en `config/urls.py`).
6. **Autenticación**: plantillas de registro, inicio y cierre de sesión, y
   permisos por rol (ciudadano, farmacia, administrador).
7. **Frontend**: diseño definitivo, componentes y JavaScript de interacción.
8. **Asistente inteligente**: integración de IA en `assistant`, fuera del
   alcance de esta etapa.
9. **Pruebas**: ampliar la cobertura por aplicación.
10. **Despliegue**: `DEBUG=False`, `SECRET_KEY` real, `ALLOWED_HOSTS`,
    `collectstatic`, servidor WSGI/ASGI y HTTPS.

---

## 7. Comandos utilizados para crear la estructura

Todos los comandos se ejecutaron desde la raíz
`D:\Escuela\Proyectos\MedicamentosCuba`.

### 7.1 Comprobación del entorno

```powershell
py --version
py -c "import sys, django; print(sys.version); print(django.get_version())"
py -m pip list
```

`python` no está disponible directamente en este equipo (el acceso directo de
Microsoft Store no tiene un intérprete asociado). Por eso se usó el lanzador
`py`, que apunta a Python 3.13.0 en
`C:\Users\Francis\AppData\Local\Programs\Python\Python313\python.exe`.

### 7.2 Creación de carpetas

```powershell
New-Item -ItemType Directory -Path apps, templates, static\css, static\js, static\img, docs, tests -Force
```

### 7.3 Proyecto y aplicaciones Django

```powershell
py -m django startproject config .
py -m django startapp accounts   apps\accounts
py -m django startapp pharmacies apps\pharmacies
py -m django startapp medicines  apps\medicines
py -m django startapp inventory  apps\inventory
py -m django startapp search     apps\search
py -m django startapp assistant  apps\assistant
```

Estos comandos generaron `manage.py`, `config/` y la estructura estándar de
cada aplicación (`apps.py`, `models.py`, `views.py`, `admin.py`, `tests.py` y
`migrations/`). Después se personalizaron `settings.py`, `urls.py` y los
módulos de cada app (nombres `apps.<app>`, nombres visibles y documentación).

### 7.4 Archivos creados manualmente

`config/env.py`, `templates/base.html`, `static/css/main.css`,
`static/js/main.js`, `static/img/.gitkeep`, `tests/__init__.py`,
`tests/test_project_config.py`, `.env.example`, `.gitignore`,
`requirements.txt`, `README.md` y `docs/ESTRUCTURA_INICIAL.md`.

> Antes de escribir se generó un proyecto de referencia en una carpeta temporal
> con `py -m django startproject` para comparar la plantilla oficial de
> Django 6.0.5 y no arrastrar opciones obsoletas.

---

## 8. Resultado de las comprobaciones realizadas

| Comprobación | Comando | Resultado |
| --- | --- | --- |
| Intérprete de Python | `py --version` | Python 3.13.0 (64 bits). |
| Django disponible | `py -c "import django; print(django.get_version())"` | Django 6.0.5 en el intérprete actual. |
| Configuración general | `py manage.py check` | `System check identified no issues (0 silenced).` |
| Configuración + base de datos | `py manage.py check --database default` | Sin incidencias. |
| Aplicaciones registradas | `py manage.py shell -c "..."` | Las 6 apps aparecen con etiqueta y nombre visible correctos (`accounts`, `pharmacies`, `medicines`, `inventory`, `search`, `assistant`). |
| Pruebas automatizadas | `py manage.py test` | 5 pruebas ejecutadas, todas correctas (`OK`). |
| Archivos estáticos | `py manage.py findstatic css/main.css js/main.js` | Ambos archivos localizados en `static/`. |
| Carga de `.env` | Script de comprobación de `config/env.py` | Cadenas, booleanos, listas y valores por defecto interpretados correctamente. |
| Base de datos por defecto | `py manage.py shell -c "..."` | `django.db.backends.sqlite3` → `db.sqlite3`. |

Detalle de las pruebas automáticas (`tests/test_project_config.py`):

1. `test_aplicaciones_registradas`: las seis aplicaciones están en
   `INSTALLED_APPS`.
2. `test_carpeta_de_plantillas_configurada`: `templates/` está en `DIRS`.
3. `test_carpeta_de_estaticos_configurada`: `static/` está en
   `STATICFILES_DIRS` y `STATIC_URL` es `/static/`.
4. `test_base_de_datos_configurada`: existe la conexión `default`.
5. `test_pagina_de_inicio_responde`: `GET /` devuelve 200 y renderiza la
   plantilla base.

### Aclaración sobre las migraciones

No se ejecutó `migrate` ni se creó `db.sqlite3`: esta etapa no define modelos y
no se debe establecer todavía una conexión con PostgreSQL. Las comprobaciones
`check --database default` y las pruebas no aplican migraciones.

### Incidencias encontradas

- `python`/`python3` apuntan al alias de Microsoft Store y fallan; se usó `py`.
  Alternativa recomendada: crear un entorno virtual y activarlo, de modo que
  `python` quede disponible dentro de él.
- La primera versión de la prueba de estáticos esperaba `STATIC_URL == "static/"`,
  pero Django lo normaliza a `/static/`. Se corrigió la prueba (la configuración
  era correcta).
