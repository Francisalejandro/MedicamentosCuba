"""Rutas de consulta y escritura del inventario del trabajador de farmacia.

Las rutas concretas deben incluirse antes del comodín
``farmacia/<slug:seccion>/`` de ``apps.accounts.urls`` para que el listado, el
historial y las operaciones no caigan en la sección provisional del panel.

``nuevo/`` se declara antes de ``<int:pk>/`` para que la ruta de registro
inicial nunca pueda interpretarse como un identificador numérico.
"""

from django.urls import path

from . import views

urlpatterns = [
    path(
        "farmacia/existencias/",
        views.inventario_list,
        name="inventario_list",
    ),
    path(
        "farmacia/existencias/nuevo/",
        views.inventario_create,
        name="inventario_create",
    ),
    path(
        "farmacia/existencias/<int:pk>/",
        views.inventario_detail,
        name="inventario_detail",
    ),
    path(
        "farmacia/existencias/<int:pk>/entrada/",
        views.inventario_entrada,
        name="inventario_entrada",
    ),
    path(
        "farmacia/existencias/<int:pk>/salida/",
        views.inventario_salida,
        name="inventario_salida",
    ),
    path(
        "farmacia/existencias/<int:pk>/correccion/",
        views.inventario_correccion,
        name="inventario_correccion",
    ),
    path(
        "farmacia/movimientos/",
        views.movimiento_list,
        name="movimiento_list",
    ),
]
