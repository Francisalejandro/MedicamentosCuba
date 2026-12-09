"""Rutas principales del proyecto MedicamentosCuba.

Incluye el panel de administración de Django, la página pública de inicio y
las rutas de cuentas, autenticación y paneles por rol.
"""

from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path("admin/", admin.site.urls),
    # Búsqueda pública: portada, resultados y ficha de cada medicamento.
    path("", include("apps.search.urls")),
    # Las rutas concretas van antes del comodín de secciones de accounts.
    path("", include("apps.medicines.urls")),
    path("", include("apps.pharmacies.urls")),
    path("", include("apps.inventory.urls")),
    path("", include("apps.accounts.urls")),
]
