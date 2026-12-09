"""Rutas de administración del territorio y las farmacias."""

from django.urls import path

from . import views

urlpatterns = [
    path(
        "administracion/provincias/",
        views.provincia_list,
        name="provincia_list",
    ),
    path(
        "administracion/provincias/nueva/",
        views.provincia_create,
        name="provincia_create",
    ),
    path(
        "administracion/provincias/<int:pk>/",
        views.provincia_detail,
        name="provincia_detail",
    ),
    path(
        "administracion/provincias/<int:pk>/editar/",
        views.provincia_update,
        name="provincia_update",
    ),
    path(
        "administracion/municipios/",
        views.municipio_list,
        name="municipio_list",
    ),
    path(
        "administracion/municipios/nuevo/",
        views.municipio_create,
        name="municipio_create",
    ),
    path(
        "administracion/municipios/<int:pk>/",
        views.municipio_detail,
        name="municipio_detail",
    ),
    path(
        "administracion/municipios/<int:pk>/editar/",
        views.municipio_update,
        name="municipio_update",
    ),
    path(
        "administracion/farmacias/",
        views.farmacia_list,
        name="farmacia_list",
    ),
    path(
        "administracion/municipios/por-provincia/",
        views.municipios_por_provincia,
        name="municipios_por_provincia",
    ),
    path(
        "administracion/farmacias/nueva/",
        views.farmacia_create,
        name="farmacia_create",
    ),
    path(
        "administracion/farmacias/<int:pk>/",
        views.farmacia_detail,
        name="farmacia_detail",
    ),
    path(
        "administracion/farmacias/<int:pk>/editar/",
        views.farmacia_update,
        name="farmacia_update",
    ),
    path(
        "administracion/farmacias/<int:pk>/estado/",
        views.farmacia_toggle_estado,
        name="farmacia_toggle_estado",
    ),
]
