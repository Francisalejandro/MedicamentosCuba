"""Rutas de cuentas, autenticación y paneles por rol."""

from django.urls import path

from apps.audit import views as audit_views

from . import views

urlpatterns = [
    # Autenticación.
    path("login/", views.login_view, name="login"),
    path("logout/", views.logout_view, name="logout"),
    path("registro/", views.register_view, name="register"),
    path(
        "cambiar-contrasena/",
        views.cambiar_contrasena,
        name="cambiar_contrasena",
    ),
    # Paneles y secciones iniciales por rol.
    path("ciudadano/", views.citizen_dashboard, name="citizen_dashboard"),
    path(
        "ciudadano/<slug:seccion>/",
        views.citizen_section,
        name="citizen_section",
    ),
    path("farmacia/", views.pharmacy_dashboard, name="pharmacy_dashboard"),
    path(
        "farmacia/<slug:seccion>/",
        views.pharmacy_section,
        name="pharmacy_section",
    ),
    path("administracion/", views.admin_dashboard, name="admin_dashboard"),
    # Gestión de usuarios. Las rutas concretas van antes del comodín de
    # secciones para que /administracion/usuarios/ no caiga en el marcador.
    path(
        "administracion/usuarios/",
        views.admin_user_list,
        name="admin_user_list",
    ),
    path(
        "administracion/usuarios/nuevo-trabajador/",
        views.admin_worker_create,
        name="admin_worker_create",
    ),
    path(
        "administracion/usuarios/nuevo-administrador/",
        views.admin_admin_create,
        name="admin_admin_create",
    ),
    path(
        "administracion/usuarios/<int:pk>/",
        views.admin_user_detail,
        name="admin_user_detail",
    ),
    path(
        "administracion/usuarios/<int:pk>/estado/",
        views.admin_user_toggle_active,
        name="admin_user_toggle_active",
    ),
    path(
        "administracion/usuarios/<int:pk>/regenerar-contrasena/",
        views.admin_password_reset,
        name="admin_password_reset",
    ),
    path(
        "administracion/usuarios/<int:pk>/asignacion/",
        views.admin_worker_assignment,
        name="admin_worker_assignment",
    ),
    path(
        "administracion/usuarios/<int:pk>/asignacion/<int:asignacion_pk>/cerrar/",
        views.admin_assignment_close,
        name="admin_assignment_close",
    ),
    path(
        "administracion/auditoria/",
        audit_views.auditoria_list,
        name="audit_list",
    ),
    path(
        "administracion/auditoria/<int:pk>/",
        audit_views.auditoria_detalle,
        name="audit_detail",
    ),
    path(
        "administracion/<slug:seccion>/",
        views.admin_section,
        name="admin_section",
    ),
]
