"""Vistas de registro, autenticación y paneles de MedicamentosCuba.

La autenticación usa los mecanismos de Django (``authenticate``, ``login`` y
``logout``) y el backend del proyecto. Cada panel comprueba el rol en el
servidor; ocultar enlaces en la interfaz no sustituye esa comprobación.
"""

from functools import wraps

from django.contrib import messages
from django.contrib.auth import login, logout, update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext_lazy as _
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST, require_http_methods

from apps.pharmacies.models import AsignacionFarmacia
from apps.pharmacies.services import (
    asignar_trabajador,
    cerrar_asignacion,
    resolver_asignacion_vigente,
    transferir_trabajador,
)

from .forms import (
    AdminCreationForm,
    AssignmentForm,
    CitizenRegistrationForm,
    LoginForm,
    MandatoryPasswordChangeForm,
    WorkerCreationForm,
)
from .models import User
from .services import (
    cambiar_estado_cuenta,
    crear_administrador,
    crear_trabajador,
    finalizar_cambio_contrasena,
    regenerar_contrasena_temporal,
)

# Secciones iniciales de cada panel. Son marcadores de posición: la
# funcionalidad interna se desarrollará en etapas posteriores.
SECCIONES_CIUDADANO = {
    "medicamentos": (
        _("Consulta de medicamentos"),
        _("Aquí podrás buscar medicamentos y consultar su disponibilidad."),
    ),
    "farmacias": (
        _("Farmacias"),
        _("Aquí podrás localizar las farmacias y consultar sus datos."),
    ),
    "perfil": (
        _("Mi perfil"),
        _("Aquí podrás revisar y actualizar los datos de tu cuenta."),
    ),
}

SECCIONES_FARMACIA = {
    "existencias": (
        _("Gestión de existencias"),
        _(
            "Aquí podrás registrar entradas, salidas y correcciones de las "
            "existencias de tu farmacia."
        ),
    ),
    "movimientos": (
        _("Historial de movimientos"),
        _("Aquí podrás consultar el historial de movimientos de tu farmacia."),
    ),
}

SECCIONES_ADMINISTRACION = {
    "usuarios": (
        _("Gestión de usuarios"),
        _(
            "Crea cuentas, consulta su estado y administra las asignaciones "
            "de los trabajadores de farmacia."
        ),
    ),
    "farmacias": (
        _("Gestión de farmacias"),
        _("Aquí podrás mantener el catálogo de farmacias y su territorio."),
    ),
    "medicamentos": (
        _("Catálogo de medicamentos"),
        _("Aquí podrás revisar y mantener el catálogo de medicamentos."),
    ),
    "principios-activos": (
        _("Principios activos"),
        _(
            "Gestiona el catálogo de principios activos y su disponibilidad "
            "para registrar medicamentos."
        ),
    ),
    "solicitudes": (
        _("Solicitudes de medicamentos"),
        _(
            "Consulta las solicitudes pendientes, aprobadas y rechazadas. "
            "La aprobación y el rechazo se gestionan desde el administrador."
        ),
    ),
    "inventario": (
        _("Supervisión del inventario"),
        _(
            "Aquí podrás consultar las existencias y los movimientos. Las "
            "existencias solo se modifican desde la gestión de cada farmacia."
        ),
    ),
    "auditoria": (
        _("Historial de auditoría"),
        _(
            "Consulta quién realizó cada operación, sobre qué registro y "
            "cuándo ocurrió. El historial es de solo lectura."
        ),
    ),
}


def panel_required(rol):
    """Exige sesión iniciada, cuenta activa y el rol indicado.

    Los usuarios anónimos se redirigen al inicio de sesión con ``next``. Una
    cuenta autenticada con otro rol recibe un 403: no basta con ocultar el
    enlace en la interfaz.
    """

    def decorador(vista):
        @wraps(vista)
        @login_required
        def envuelta(request, *args, **kwargs):
            usuario = request.user
            if usuario.role != rol or not usuario.is_active:
                raise PermissionDenied(
                    _("No tienes permiso para acceder a esta sección.")
                )
            # El rol admin debe conservar además el acceso técnico al panel.
            if rol == User.Role.ADMIN and not usuario.is_staff:
                raise PermissionDenied(
                    _("No tienes permiso para acceder a esta sección.")
                )
            return vista(request, *args, **kwargs)

        return envuelta

    return decorador


def panel_de(usuario):
    """Devuelve el nombre de la ruta del panel que corresponde a un usuario."""
    if usuario.is_platform_admin:
        return "admin_dashboard"
    if usuario.is_pharmacy_worker:
        return "pharmacy_dashboard"
    return "citizen_dashboard"


def destino_inicial(usuario):
    """Ruta a la que debe ir una cuenta después de autenticarse.

    Las cuentas creadas con contraseña temporal no pueden entrar en su panel
    hasta completar el cambio obligatorio.
    """
    if usuario.must_change_password:
        return "cambiar_contrasena"
    return panel_de(usuario)


def puede_regenerar_contrasena(usuario, ejecutor):
    """Indica si una cuenta puede recibir una nueva contraseña temporal."""
    return (
        not usuario.is_superuser
        and usuario.pk != ejecutor.pk
        and usuario.role in (User.Role.PHARMACY_WORKER, User.Role.ADMIN)
    )


def _redireccion_segura(request, destino):
    """Indica si ``destino`` es una URL local segura para redirigir."""
    if not destino:
        return False
    return url_has_allowed_host_and_scheme(
        destino,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    )


@require_http_methods(["GET", "POST"])
def login_view(request):
    """Inicio de sesión propio de MedicamentosCuba."""
    if request.user.is_authenticated:
        return redirect(destino_inicial(request.user))

    formulario = LoginForm(request, data=request.POST or None)
    destino = request.POST.get("next") or request.GET.get("next")

    if request.method == "POST" and formulario.is_valid():
        usuario = formulario.get_user()
        login(request, usuario)
        messages.success(
            request,
            _("Has iniciado sesión correctamente. Bienvenido de nuevo."),
        )
        if usuario.must_change_password:
            return redirect("cambiar_contrasena")
        if _redireccion_segura(request, destino):
            return redirect(destino)
        return redirect(panel_de(usuario))

    return render(
        request,
        "accounts/login.html",
        {"form": formulario, "next": destino or ""},
    )


@require_POST
def logout_view(request):
    """Cierra la sesión mediante POST protegido con CSRF."""
    logout(request)
    messages.success(request, _("Has cerrado sesión correctamente."))
    return redirect("home")


@require_http_methods(["GET", "POST"])
def register_view(request):
    """Registro público de ciudadanos.

    El formulario no acepta el rol ni indicadores administrativos. La cuenta se
    crea con ``User.objects.create_citizen()``, que fuerza el rol de ciudadano
    en el servidor.
    """
    if request.user.is_authenticated:
        return redirect(destino_inicial(request.user))

    formulario = CitizenRegistrationForm(request.POST or None)

    if request.method == "POST" and formulario.is_valid():
        datos = formulario.cleaned_data
        try:
            with transaction.atomic():
                usuario = User.objects.create_citizen(
                    username=datos["username"],
                    email=datos["email"],
                    password=datos["password1"],
                    first_name=datos["first_name"].strip(),
                    last_name=datos["last_name"].strip(),
                )
        except IntegrityError:
            # Carrera entre la validación del formulario y la inserción: otra
            # petición pudo registrar el mismo usuario o correo.
            formulario.add_error(
                None,
                _(
                    "No se pudo crear la cuenta. Es posible que el nombre de "
                    "usuario o el correo electrónico ya estén registrados."
                ),
            )
        else:
            login(request, usuario)
            messages.success(
                request,
                _(
                    "Tu cuenta se ha creado correctamente. "
                    "¡Bienvenido a MedicamentosCuba!"
                ),
            )
            return redirect(destino_inicial(usuario))

    return render(request, "accounts/register.html", {"form": formulario})


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def cambiar_contrasena(request):
    """Establece una contraseña personal y retira la marca de temporal.

    La vista usa el formulario seguro de Django: valida la contraseña actual,
    aplica los validadores configurados y guarda con ``set_password()``. Tras
    cambiar la contraseña se conserva la sesión con
    ``update_session_auth_hash()`` y se elimina la marca persistente.
    """
    formulario = MandatoryPasswordChangeForm(
        user=request.user, data=request.POST or None
    )

    if request.method == "POST" and formulario.is_valid():
        with transaction.atomic():
            usuario = formulario.save(commit=False)
            finalizar_cambio_contrasena(usuario)
        update_session_auth_hash(request, usuario)
        messages.success(
            request,
            _("Tu contraseña se ha actualizado correctamente."),
        )
        return redirect(panel_de(usuario))

    return render(
        request,
        "accounts/change_password.html",
        {
            "form": formulario,
            "obligatorio": request.user.must_change_password,
        },
    )


@panel_required(User.Role.CITIZEN)
def citizen_dashboard(request):
    """Panel inicial del ciudadano."""
    return render(
        request,
        "accounts/citizen_dashboard.html",
        {
            "secciones": SECCIONES_CIUDADANO,
            "panel": "citizen_section",
        },
    )


@panel_required(User.Role.PHARMACY_WORKER)
def pharmacy_dashboard(request):
    """Panel inicial del trabajador de farmacia.

    La asignación se resuelve con la misma función que usan las secciones
    operativas. El dashboard siempre responde 200 para un trabajador con rol
    correcto, pero solo muestra la farmacia y habilita las tarjetas cuando la
    asignación es vigente. En los demás estados explica la situación.
    """
    resultado = resolver_asignacion_vigente(request.user)
    return render(
        request,
        "accounts/pharmacy_dashboard.html",
        {
            "asignacion": resultado.asignacion if resultado.vigente else None,
            "asignacion_detectada": resultado.asignacion,
            "estado_asignacion": resultado.estado.value,
            "secciones": SECCIONES_FARMACIA,
            "panel": "pharmacy_section",
        },
    )


@panel_required(User.Role.ADMIN)
def admin_dashboard(request):
    """Panel inicial del administrador de plataforma."""
    return render(
        request,
        "accounts/admin_dashboard.html",
        {
            "secciones": SECCIONES_ADMINISTRACION,
            "panel": "admin_section",
        },
    )


def _volcar_error_de_validacion(formulario, error):
    """Traslada un ``ValidationError`` de servicio a los errores del formulario.

    Los servicios pueden devolver errores por campo o generales. Los primeros
    se muestran junto al campo correspondiente; el resto, en el bloque general.
    """
    if hasattr(error, "message_dict"):
        for campo, mensajes in error.message_dict.items():
            destino = campo if campo in formulario.fields else None
            for mensaje in mensajes:
                formulario.add_error(destino, mensaje)
        return

    for mensaje in error.messages:
        formulario.add_error(None, mensaje)


@panel_required(User.Role.ADMIN)
@require_http_methods(["GET"])
def admin_user_list(request):
    """Listado de cuentas con búsqueda y filtros por rol y estado."""
    usuarios = User.objects.all()

    busqueda = (request.GET.get("q") or "").strip()
    if busqueda:
        usuarios = usuarios.filter(
            Q(username__icontains=busqueda)
            | Q(first_name__icontains=busqueda)
            | Q(last_name__icontains=busqueda)
            | Q(email__icontains=busqueda)
        )

    rol = request.GET.get("rol") or ""
    if rol in User.Role.values:
        usuarios = usuarios.filter(role=rol)

    estado = request.GET.get("estado") or ""
    if estado == "activos":
        usuarios = usuarios.filter(is_active=True)
    elif estado == "inactivos":
        usuarios = usuarios.filter(is_active=False)

    usuarios = usuarios.order_by("username")
    paginador = Paginator(usuarios, 25)
    pagina = paginador.get_page(request.GET.get("page"))
    parametros = request.GET.copy()
    parametros.pop("page", None)

    return render(
        request,
        "accounts/admin_user_list.html",
        {
            "page_obj": pagina,
            "usuarios": pagina.object_list,
            "roles": User.Role.choices,
            "estados": (
                ("activos", _("Activas")),
                ("inactivos", _("Inactivas")),
            ),
            "filtros": {"q": busqueda, "rol": rol, "estado": estado},
            "filtros_qs": parametros.urlencode(),
        },
    )


@panel_required(User.Role.ADMIN)
@never_cache
@require_http_methods(["GET", "POST"])
def admin_worker_create(request):
    """Crea un trabajador con su asignación inicial y una contraseña temporal."""
    formulario = WorkerCreationForm(request.POST or None)

    if request.method == "POST" and formulario.is_valid():
        try:
            usuario, contrasena = crear_trabajador(
                ejecutor=request.user,
                **formulario.cleaned_data,
            )
        except ValidationError as error:
            _volcar_error_de_validacion(formulario, error)
        except IntegrityError:
            formulario.add_error(
                None,
                _(
                    "No se pudo crear la cuenta. Es posible que el nombre de "
                    "usuario o el correo ya estén registrados."
                ),
            )
        else:
            messages.success(
                request,
                _(
                    "Cuenta de trabajador creada y asignada a la farmacia "
                    "seleccionada."
                ),
            )
            return render(
                request,
                "accounts/credentials_once.html",
                {
                    "titulo": _("Trabajador creado"),
                    "usuario": usuario,
                    "password_temporal": contrasena,
                },
            )

    return render(
        request,
        "accounts/admin_user_form.html",
        {
            "form": formulario,
            "titulo": _("Nuevo trabajador de farmacia"),
            "subtitulo": _(
                "La cuenta se creará con rol de trabajador, sin permisos de "
                "administración, y quedará asignada a la farmacia elegida."
            ),
            "boton": _("Crear trabajador"),
            "volver_url": "admin_user_list",
        },
    )


@panel_required(User.Role.ADMIN)
@never_cache
@require_http_methods(["GET", "POST"])
def admin_admin_create(request):
    """Crea otra cuenta de administración de plataforma."""
    formulario = AdminCreationForm(request.POST or None)

    if request.method == "POST" and formulario.is_valid():
        try:
            usuario, contrasena = crear_administrador(
                ejecutor=request.user,
                **formulario.cleaned_data,
            )
        except ValidationError as error:
            _volcar_error_de_validacion(formulario, error)
        except IntegrityError:
            formulario.add_error(
                None,
                _(
                    "No se pudo crear la cuenta. Es posible que el nombre de "
                    "usuario o el correo ya estén registrados."
                ),
            )
        else:
            messages.success(
                request,
                _(
                    "Cuenta de administración creada. No tiene permisos de "
                    "superusuario."
                ),
            )
            return render(
                request,
                "accounts/credentials_once.html",
                {
                    "titulo": _("Administrador creado"),
                    "usuario": usuario,
                    "password_temporal": contrasena,
                },
            )

    return render(
        request,
        "accounts/admin_user_form.html",
        {
            "form": formulario,
            "titulo": _("Nuevo administrador"),
            "subtitulo": _(
                "La cuenta tendrá el rol de administrador de plataforma, sin "
                "privilegios de superusuario y con el inventario en solo "
                "lectura."
            ),
            "boton": _("Crear administrador"),
            "volver_url": "admin_user_list",
        },
    )


@panel_required(User.Role.ADMIN)
@require_http_methods(["GET"])
def admin_user_detail(request, pk):
    """Ficha de una cuenta con su estado y su historial de asignaciones."""
    usuario = get_object_or_404(User, pk=pk)

    asignacion_activa = None
    asignaciones = AsignacionFarmacia.objects.none()
    if usuario.is_pharmacy_worker:
        asignacion_activa = AsignacionFarmacia.objects.activa_de(usuario)
        asignaciones = (
            AsignacionFarmacia.objects.de_trabajador(usuario)
            .select_related("farmacia__municipio__provincia")
            .order_by("-fecha_inicio", "-pk")
        )

    return render(
        request,
        "accounts/admin_user_detail.html",
        {
            "usuario": usuario,
            "asignacion_activa": asignacion_activa,
            "asignaciones": asignaciones,
            "es_uno_mismo": usuario.pk == request.user.pk,
            "puede_regenerar": puede_regenerar_contrasena(
                usuario, request.user
            ),
        },
    )


@panel_required(User.Role.ADMIN)
@require_http_methods(["GET", "POST"])
def admin_user_toggle_active(request, pk):
    """Confirma y aplica la activación o desactivación de una cuenta."""
    usuario = get_object_or_404(User, pk=pk)
    activar = not usuario.is_active
    accion = _("activar") if activar else _("desactivar")

    if request.method == "POST":
        try:
            cambiar_estado_cuenta(usuario, activar=activar, ejecutor=request.user)
        except ValidationError as error:
            for mensaje in error.messages:
                messages.error(request, mensaje)
        except PermissionDenied:
            messages.error(
                request,
                _("No tienes permiso para desactivar esta cuenta."),
            )
        else:
            if activar:
                mensaje = _("La cuenta se ha activado correctamente.")
            else:
                mensaje = _("La cuenta se ha desactivado correctamente.")
            messages.success(request, mensaje)
        return redirect("admin_user_detail", pk=usuario.pk)

    return render(
        request,
        "accounts/confirm_user_state.html",
        {
            "usuario": usuario,
            "activar": activar,
            "accion": accion,
            "es_uno_mismo": usuario.pk == request.user.pk,
        },
    )


@panel_required(User.Role.ADMIN)
@never_cache
@require_http_methods(["GET", "POST"])
def admin_password_reset(request, pk):
    """Regenera la contraseña temporal de un trabajador o administrador.

    La confirmación se muestra por GET; la mutación solo ocurre por POST con
    CSRF. La nueva contraseña se entrega en la respuesta de ese POST y no se
    guarda en sesión, mensajes ni registro.
    """
    usuario = get_object_or_404(User, pk=pk)
    if not puede_regenerar_contrasena(usuario, request.user):
        raise PermissionDenied(
            _("No puedes regenerar la contraseña de esta cuenta.")
        )

    if request.method == "POST":
        try:
            actualizado, contrasena = regenerar_contrasena_temporal(
                usuario, ejecutor=request.user
            )
        except PermissionDenied:
            raise
        except ValidationError as error:
            for mensaje in error.messages:
                messages.error(request, mensaje)
            return redirect("admin_user_detail", pk=usuario.pk)
        else:
            return render(
                request,
                "accounts/credentials_once.html",
                {
                    "titulo": _("Contraseña regenerada"),
                    "usuario": actualizado,
                    "password_temporal": contrasena,
                    "regeneracion": True,
                },
            )

    return render(
        request,
        "accounts/confirm_password_reset.html",
        {"usuario": usuario},
    )


@panel_required(User.Role.ADMIN)
@require_http_methods(["GET", "POST"])
def admin_worker_assignment(request, pk):
    """Asigna o transfiere un trabajador y muestra su historial."""
    trabajador = get_object_or_404(User, pk=pk)
    if not trabajador.is_pharmacy_worker:
        raise Http404(_("El usuario no es un trabajador de farmacia."))

    asignacion_activa = AsignacionFarmacia.objects.activa_de(trabajador)
    formulario = AssignmentForm(request.POST or None)

    if request.method == "POST" and formulario.is_valid():
        try:
            if asignacion_activa is not None:
                transferir_trabajador(
                    trabajador,
                    formulario.cleaned_data["farmacia"],
                    request.user,
                )
                mensaje = _(
                    "El trabajador se ha transferido y la asignación anterior "
                    "se conserva en el historial."
                )
            else:
                asignar_trabajador(
                    trabajador,
                    formulario.cleaned_data["farmacia"],
                    request.user,
                )
                mensaje = _(
                    "El trabajador se ha asignado a la farmacia seleccionada."
                )
        except ValidationError as error:
            _volcar_error_de_validacion(formulario, error)
        else:
            messages.success(request, mensaje)
            return redirect("admin_user_detail", pk=trabajador.pk)

    historial = (
        AsignacionFarmacia.objects.de_trabajador(trabajador)
        .select_related("farmacia__municipio__provincia")
        .order_by("-fecha_inicio", "-pk")
    )

    return render(
        request,
        "accounts/admin_worker_assignment.html",
        {
            "trabajador": trabajador,
            "asignacion_activa": asignacion_activa,
            "form": formulario,
            "historial": historial,
        },
    )


@panel_required(User.Role.ADMIN)
@require_http_methods(["GET", "POST"])
def admin_assignment_close(request, pk, asignacion_pk):
    """Confirma y cierra una asignación activa sin borrar el historial."""
    trabajador = get_object_or_404(User, pk=pk)
    asignacion = get_object_or_404(
        AsignacionFarmacia.objects.select_related(
            "farmacia__municipio__provincia"
        ),
        pk=asignacion_pk,
        trabajador=trabajador,
    )

    if not asignacion.activa:
        messages.warning(
            request,
            _("La asignación ya está cerrada y forma parte del historial."),
        )
        return redirect("admin_user_detail", pk=trabajador.pk)

    if request.method == "POST":
        try:
            cerrar_asignacion(asignacion, request.user)
        except ValidationError as error:
            for mensaje in error.messages:
                messages.error(request, mensaje)
        else:
            messages.success(
                request,
                _(
                    "La asignación se ha cerrado correctamente. El registro "
                    "se conserva en el historial."
                ),
            )
        return redirect("admin_user_detail", pk=trabajador.pk)

    return render(
        request,
        "accounts/confirm_assignment_close.html",
        {"trabajador": trabajador, "asignacion": asignacion},
    )


def _seccion(request, secciones, seccion, nombre_panel):
    """Renderiza una sección inicial protegida por el rol del panel."""
    datos = secciones.get(seccion)
    if datos is None:
        raise Http404(_("La sección solicitada no existe."))

    titulo, descripcion = datos
    return render(
        request,
        "accounts/section.html",
        {
            "titulo": titulo,
            "descripcion": descripcion,
            "nombre_panel": nombre_panel,
        },
    )


@panel_required(User.Role.CITIZEN)
def citizen_section(request, seccion):
    """Sección inicial del área del ciudadano."""
    return _seccion(
        request, SECCIONES_CIUDADANO, seccion, "citizen_dashboard"
    )


@panel_required(User.Role.PHARMACY_WORKER)
def pharmacy_section(request, seccion):
    """Sección inicial del área del trabajador de farmacia.

    Además del rol, exige una asignación vigente. Ocultar las tarjetas en el
    dashboard no protege la URL: el acceso directo a una sección operativa sin
    asignación, con asignación futura o cerrada, o con la farmacia suspendida
    debe recibir 403.
    """
    resultado = resolver_asignacion_vigente(request.user)
    if not resultado.vigente:
        raise PermissionDenied(
            _("No tienes una asignación vigente en una farmacia activa.")
        )
    return _seccion(
        request, SECCIONES_FARMACIA, seccion, "pharmacy_dashboard"
    )


@panel_required(User.Role.ADMIN)
def admin_section(request, seccion):
    """Sección inicial del área de administración."""
    return _seccion(
        request, SECCIONES_ADMINISTRACION, seccion, "admin_dashboard"
    )
