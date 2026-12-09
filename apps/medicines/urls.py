"""Rutas de administración del catálogo de medicamentos."""

from django.urls import path

from . import views

urlpatterns = [
    path(
        "administracion/medicamentos/",
        views.medicamento_list,
        name="medicamento_list",
    ),
    path(
        "administracion/medicamentos/nuevo/",
        views.medicamento_create,
        name="medicamento_create",
    ),
    path(
        "administracion/medicamentos/<int:pk>/",
        views.medicamento_detail,
        name="medicamento_detail",
    ),
    path(
        "administracion/medicamentos/<int:pk>/editar/",
        views.medicamento_update,
        name="medicamento_update",
    ),
    path(
        "administracion/medicamentos/<int:pk>/estado/",
        views.medicamento_toggle_estado,
        name="medicamento_toggle_estado",
    ),
    path(
        "administracion/principios-activos/",
        views.principioactivo_list,
        name="principioactivo_list",
    ),
    path(
        "administracion/principios-activos/nuevo/",
        views.principioactivo_create,
        name="principioactivo_create",
    ),
    path(
        "administracion/principios-activos/<int:pk>/editar/",
        views.principioactivo_update,
        name="principioactivo_update",
    ),
    path(
        "administracion/principios-activos/<int:pk>/estado/",
        views.principioactivo_toggle,
        name="principioactivo_toggle",
    ),
    path(
        "administracion/solicitudes/",
        views.solicitud_list,
        name="solicitud_list",
    ),
]
