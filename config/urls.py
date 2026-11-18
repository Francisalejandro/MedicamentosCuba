"""Rutas principales del proyecto MedicamentosCuba.

En esta etapa solo se expone el panel de administración de Django y una
página de inicio provisional. Las rutas de cada aplicación se añadirán aquí
en las siguientes etapas, por ejemplo::

    path("medicamentos/", include("apps.medicines.urls")),
"""

from django.contrib import admin
from django.urls import path
from django.views.generic import TemplateView

urlpatterns = [
    path("admin/", admin.site.urls),
    # Página provisional que comprueba que las plantillas funcionan.
    path("", TemplateView.as_view(template_name="base.html"), name="home"),
]
