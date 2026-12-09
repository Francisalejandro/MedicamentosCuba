"""Rutas públicas de búsqueda de medicamentos."""

from django.urls import path

from . import views

urlpatterns = [
    path("", views.home, name="home"),
    path("medicamentos/", views.buscar, name="buscar_medicamentos"),
    path(
        "medicamentos/<int:pk>/",
        views.detalle,
        name="detalle_medicamento",
    ),
    path(
        "medicamentos/municipios/por-provincia/",
        views.municipios_por_provincia,
        name="municipios_publicos_por_provincia",
    ),
]
