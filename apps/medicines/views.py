"""Vistas administrativas del catálogo de medicamentos.

El acceso está restringido en el servidor al administrador de plataforma.
Las consultas y las mutaciones usan los servicios del catálogo; las vistas solo
resuelven parámetros, permisos y respuestas HTTP.
"""

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError
from django.db.models import Q
from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods

from apps.accounts.views import panel_required
from apps.pharmacies.models import Farmacia

from .forms import MedicamentoForm, PrincipioActivoForm
from .models import Medicamento, PrincipioActivo, SolicitudMedicamento
from .normalizacion import normalizar_nombre
from .services import (
    actualizar_medicamento,
    actualizar_principio_activo,
    cambiar_estado_medicamento,
    cambiar_estado_principio_activo,
    crear_medicamento,
    crear_principio_activo,
)

User = get_user_model()


@panel_required(User.Role.ADMIN)
@require_http_methods(["GET"])
def medicamento_list(request):
    """Listado de medicamentos con búsqueda y filtros."""
    medicamentos = Medicamento.objects.all()

    busqueda = (request.GET.get("q") or "").strip()
    if busqueda:
        clave = normalizar_nombre(busqueda)
        medicamentos = medicamentos.filter(
            Q(nombre__icontains=busqueda)
            | Q(nombre_normalizado__icontains=clave)
            | Q(codigo_cup__icontains=busqueda)
            | Q(principio_activo__icontains=busqueda)
            | Q(concentracion__icontains=busqueda)
            | Q(presentacion__icontains=busqueda)
        )

    principio = (request.GET.get("principio") or "").strip()
    if principio:
        medicamentos = medicamentos.filter(principio_activo__icontains=principio)

    estado = request.GET.get("estado") or ""
    if estado == "activos":
        medicamentos = medicamentos.filter(activo=True)
    elif estado == "inactivos":
        medicamentos = medicamentos.filter(activo=False)

    paginador = Paginator(medicamentos, 25)
    pagina = paginador.get_page(request.GET.get("page"))
    parametros = request.GET.copy()
    parametros.pop("page", None)

    return render(
        request,
        "medicines/medicamento_list.html",
        {
            "page_obj": pagina,
            "medicamentos": pagina.object_list,
            "filtros": {
                "q": busqueda,
                "principio": principio,
                "estado": estado,
            },
            "filtros_qs": parametros.urlencode(),
        },
    )


@panel_required(User.Role.ADMIN)
@require_http_methods(["GET"])
def medicamento_detail(request, pk):
    """Ficha de un medicamento con sus relaciones históricas."""
    medicamento = get_object_or_404(Medicamento, pk=pk)

    return render(
        request,
        "medicines/medicamento_detail.html",
        {
            "medicamento": medicamento,
            "solicitudes": (
                medicamento.solicitudes_origen.select_related(
                    "trabajador", "farmacia"
                ).order_by("-fecha_solicitud")
            ),
            "inventarios": (
                medicamento.inventarios.select_related(
                    "farmacia__municipio__provincia"
                ).order_by("farmacia__nombre")
            ),
            "procedencias": (
                medicamento.procedencias.select_related("fuente").order_by(
                    "-es_edicion_actual", "-fecha_incorporacion"
                )
            ),
        },
    )


@panel_required(User.Role.ADMIN)
@require_http_methods(["GET", "POST"])
def medicamento_create(request):
    """Alta de un medicamento en el catálogo."""
    formulario = MedicamentoForm(request.POST or None)

    if request.method == "POST" and formulario.is_valid():
        try:
            medicamento = crear_medicamento(
                ejecutor=request.user, **formulario.datos_para_servicio()
            )
        except ValidationError as error:
            for campo, mensajes in getattr(
                error, "message_dict", {None: error.messages}
            ).items():
                for mensaje in mensajes:
                    formulario.add_error(
                        campo if campo in formulario.fields else None, mensaje
                    )
        except IntegrityError:
            formulario.add_error(
                None,
                "Ya existe un medicamento con esa combinación de datos.",
            )
        else:
            messages.success(
                request, "El medicamento se ha registrado correctamente."
            )
            return redirect("medicamento_detail", pk=medicamento.pk)

    return render(
        request,
        "catalogo/form.html",
        {
            "form": formulario,
            "titulo": "Nuevo medicamento",
            "subtitulo": (
                "Los campos nombre, principio activo, concentración y "
                "presentación identifican al medicamento. No se permiten duplicados."
            ),
            "boton": "Registrar medicamento",
            "cancel_url": reverse("medicamento_list"),
        },
    )


@panel_required(User.Role.ADMIN)
@require_http_methods(["GET", "POST"])
def medicamento_update(request, pk):
    """Edición de un medicamento existente."""
    medicamento = get_object_or_404(Medicamento, pk=pk)
    formulario = MedicamentoForm(
        request.POST or None, instance=medicamento
    )

    if request.method == "POST" and formulario.is_valid():
        try:
            actualizado = actualizar_medicamento(
                medicamento,
                datos=formulario.datos_para_servicio(),
                ejecutor=request.user,
            )
        except ValidationError as error:
            for campo, mensajes in getattr(
                error, "message_dict", {None: error.messages}
            ).items():
                for mensaje in mensajes:
                    formulario.add_error(
                        campo if campo in formulario.fields else None, mensaje
                    )
        except IntegrityError:
            formulario.add_error(
                None,
                "Ya existe un medicamento con esa combinación de datos.",
            )
        else:
            messages.success(
                request, "El medicamento se ha actualizado correctamente."
            )
            return redirect("medicamento_detail", pk=actualizado.pk)

    return render(
        request,
        "catalogo/form.html",
        {
            "form": formulario,
            "titulo": "Editar medicamento",
            "subtitulo": f"Modificando «{medicamento.nombre}».",
            "boton": "Guardar cambios",
            "cancel_url": reverse("medicamento_detail", args=[medicamento.pk]),
        },
    )


@panel_required(User.Role.ADMIN)
@require_http_methods(["GET", "POST"])
def medicamento_toggle_estado(request, pk):
    """Confirma y aplica el cambio de disponibilidad del medicamento."""
    medicamento = get_object_or_404(Medicamento, pk=pk)
    activar = not medicamento.activo
    accion = "activar" if activar else "desactivar"

    if request.method == "POST":
        try:
            cambiar_estado_medicamento(
                medicamento, activo=activar, ejecutor=request.user
            )
        except ValidationError as error:
            for mensaje in error.messages:
                messages.error(request, mensaje)
        else:
            messages.success(
                request,
                f"El medicamento se ha {accion}do correctamente."
                if activar
                else "El medicamento se ha desactivado correctamente.",
            )
        return redirect("medicamento_detail", pk=medicamento.pk)

    return render(
        request,
        "catalogo/confirm_estado.html",
        {
            "objeto": medicamento,
            "titulo": "Cambiar disponibilidad",
            "mensaje": (
                f"¿Desea {accion} el medicamento «{medicamento.nombre}»? "
                "El registro se conserva en el catálogo y en el historial."
            ),
            "cancel_url": reverse("medicamento_detail", args=[medicamento.pk]),
        },
    )


@panel_required(User.Role.ADMIN)
@require_http_methods(["GET"])
def solicitud_list(request):
    """Consulta de solicitudes por estado, farmacia o texto."""
    solicitudes = SolicitudMedicamento.objects.select_related(
        "trabajador", "farmacia", "revisado_por"
    ).all()

    busqueda = (request.GET.get("q") or "").strip()
    if busqueda:
        solicitudes = solicitudes.filter(
            Q(nombre__icontains=busqueda)
            | Q(principio_activo__icontains=busqueda)
            | Q(trabajador__username__icontains=busqueda)
        )

    estado = (request.GET.get("estado") or "").strip()
    if estado in SolicitudMedicamento.Estado.values:
        solicitudes = solicitudes.filter(estado=estado)

    farmacia = (request.GET.get("farmacia") or "").strip()
    if farmacia.isdigit():
        solicitudes = solicitudes.filter(farmacia_id=int(farmacia))

    paginador = Paginator(solicitudes, 25)
    pagina = paginador.get_page(request.GET.get("page"))
    parametros = request.GET.copy()
    parametros.pop("page", None)

    return render(
        request,
        "medicines/solicitud_list.html",
        {
            "page_obj": pagina,
            "solicitudes": pagina.object_list,
            "estados": SolicitudMedicamento.Estado.choices,
            "farmacias": Farmacia.objects.all().order_by("nombre"),
            "filtros": {
                "q": busqueda,
                "estado": estado,
                "farmacia": farmacia,
            },
            "filtros_qs": parametros.urlencode(),
        },
    )


@panel_required(User.Role.ADMIN)
@require_http_methods(["GET"])
def principioactivo_list(request):
    """Listado de principios activos con búsqueda y filtro por estado."""
    principios = PrincipioActivo.objects.all()
    busqueda = (request.GET.get("q") or "").strip()
    if busqueda:
        principios = principios.filter(nombre__icontains=busqueda)
    estado = (request.GET.get("estado") or "").strip()
    if estado == "habilitados":
        principios = principios.filter(habilitado=True)
    elif estado == "deshabilitados":
        principios = principios.filter(habilitado=False)

    paginador = Paginator(principios, 25)
    pagina = paginador.get_page(request.GET.get("page"))
    parametros = request.GET.copy()
    parametros.pop("page", None)

    return render(
        request,
        "medicines/principioactivo_list.html",
        {
            "page_obj": pagina,
            "principios": pagina.object_list,
            "filtros": {"q": busqueda, "estado": estado},
            "filtros_qs": parametros.urlencode(),
        },
    )


@panel_required(User.Role.ADMIN)
@require_http_methods(["GET", "POST"])
def principioactivo_create(request):
    """Alta de un principio activo, habilitado por defecto."""
    formulario = PrincipioActivoForm(request.POST or None)
    if request.method == "POST" and formulario.is_valid():
        try:
            crear_principio_activo(
                nombre=formulario.cleaned_data["nombre"],
                ejecutor=request.user,
            )
        except ValidationError as error:
            for mensaje in error.messages:
                formulario.add_error(None, mensaje)
        else:
            messages.success(
                request, "El principio activo se ha registrado correctamente."
            )
            return redirect("principioactivo_list")
    return render(
        request,
        "catalogo/form.html",
        {
            "form": formulario,
            "titulo": "Nuevo principio activo",
            "subtitulo": (
                "El principio se crea habilitado y podrá usarse al registrar "
                "medicamentos."
            ),
            "boton": "Registrar principio activo",
            "cancel_url": reverse("principioactivo_list"),
        },
    )


@panel_required(User.Role.ADMIN)
@require_http_methods(["GET", "POST"])
def principioactivo_update(request, pk):
    """Edición del nombre de un principio activo."""
    principio = get_object_or_404(PrincipioActivo, pk=pk)
    formulario = PrincipioActivoForm(request.POST or None, instance=principio)
    if request.method == "POST" and formulario.is_valid():
        try:
            actualizar_principio_activo(
                principio,
                nombre=formulario.cleaned_data["nombre"],
                ejecutor=request.user,
            )
        except ValidationError as error:
            for mensaje in error.messages:
                formulario.add_error(None, mensaje)
        else:
            messages.success(request, "El principio activo se ha actualizado.")
            return redirect("principioactivo_list")
    return render(
        request,
        "catalogo/form.html",
        {
            "form": formulario,
            "titulo": "Editar principio activo",
            "subtitulo": f"Modificando «{principio.nombre}».",
            "boton": "Guardar cambios",
            "cancel_url": reverse("principioactivo_list"),
        },
    )


@panel_required(User.Role.ADMIN)
@require_http_methods(["GET", "POST"])
def principioactivo_toggle(request, pk):
    """Confirma y aplica el cambio de habilitación del principio activo."""
    principio = get_object_or_404(PrincipioActivo, pk=pk)
    habilitar = not principio.habilitado
    accion = "habilitar" if habilitar else "deshabilitar"

    if request.method == "POST":
        try:
            cambiar_estado_principio_activo(
                principio, habilitado=habilitar, ejecutor=request.user
            )
        except ValidationError as error:
            for mensaje in error.messages:
                messages.error(request, mensaje)
        else:
            messages.success(
                request,
                (
                    "El principio activo se ha habilitado."
                    if habilitar
                    else "El principio activo se ha deshabilitado."
                ),
            )
        return redirect("principioactivo_list")

    return render(
        request,
        "catalogo/confirm_estado.html",
        {
            "objeto": principio,
            "titulo": "Cambiar estado del principio activo",
            "mensaje": (
                f"¿Desea {accion} «{principio.nombre}»? Los medicamentos que "
                "ya lo utilizan conservan su información."
            ),
            "cancel_url": reverse("principioactivo_list"),
        },
    )

