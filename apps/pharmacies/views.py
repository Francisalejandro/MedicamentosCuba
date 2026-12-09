"""Vistas administrativas de provincias, municipios y farmacias.

Solo el administrador de plataforma puede consultar y modificar este catálogo.
Toda escritura se delega en los servicios de la aplicación.
"""

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import IntegrityError
from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods

from apps.accounts.views import panel_required

from .forms import FarmaciaForm, MunicipioForm, ProvinciaForm
from .models import AsignacionFarmacia, Farmacia, Municipio, Provincia
from .normalizacion import normalizar_nombre
from .services import (
    actualizar_farmacia,
    actualizar_municipio,
    actualizar_provincia,
    cambiar_estado_farmacia,
    crear_farmacia,
    crear_municipio,
    crear_provincia,
)

User = get_user_model()


def _volcar_errores(formulario, error):
    """Traslada un ``ValidationError`` de servicio al formulario."""
    datos = getattr(error, "message_dict", None)
    if datos:
        for campo, mensajes in datos.items():
            for mensaje in mensajes:
                formulario.add_error(
                    campo if campo in formulario.fields else None, mensaje
                )
        return
    for mensaje in error.messages:
        formulario.add_error(None, mensaje)


@panel_required(User.Role.ADMIN)
@require_http_methods(["GET"])
def provincia_list(request):
    provincias = Provincia.objects.all()
    busqueda = (request.GET.get("q") or "").strip()
    if busqueda:
        provincias = provincias.filter(
            Q(codigo__icontains=busqueda)
            | Q(nombre__icontains=busqueda)
            | Q(nombre_normalizado__icontains=normalizar_nombre(busqueda))
        )
    paginador = Paginator(provincias, 25)
    pagina = paginador.get_page(request.GET.get("page"))
    parametros = request.GET.copy()
    parametros.pop("page", None)
    return render(
        request,
        "pharmacies/provincia_list.html",
        {
            "page_obj": pagina,
            "provincias": pagina.object_list,
            "filtros": {"q": busqueda},
            "filtros_qs": parametros.urlencode(),
        },
    )


@panel_required(User.Role.ADMIN)
@require_http_methods(["GET"])
def provincia_detail(request, pk):
    provincia = get_object_or_404(Provincia, pk=pk)
    return render(
        request,
        "pharmacies/provincia_detail.html",
        {
            "provincia": provincia,
            "municipios": provincia.municipios.all(),
        },
    )


@panel_required(User.Role.ADMIN)
@require_http_methods(["GET", "POST"])
def provincia_create(request):
    formulario = ProvinciaForm(request.POST or None)
    if request.method == "POST" and formulario.is_valid():
        try:
            provincia = crear_provincia(
                codigo=formulario.cleaned_data["codigo"],
                nombre=formulario.cleaned_data["nombre"],
                habilitado=formulario.cleaned_data.get("habilitado", True),
                ejecutor=request.user,
            )
        except ValidationError as error:
            _volcar_errores(formulario, error)
        except IntegrityError:
            formulario.add_error(
                None,
                "Ya existe una provincia con ese código o ese nombre.",
            )
        else:
            messages.success(request, "La provincia se ha registrado.")
            return redirect("provincia_detail", pk=provincia.pk)
    return render(
        request,
        "catalogo/form.html",
        {
            "form": formulario,
            "titulo": "Nueva provincia",
            "subtitulo": "Registre una provincia para organizar los municipios.",
            "boton": "Registrar provincia",
            "cancel_url": reverse("provincia_list"),
        },
    )


@panel_required(User.Role.ADMIN)
@require_http_methods(["GET", "POST"])
def provincia_update(request, pk):
    provincia = get_object_or_404(Provincia, pk=pk)
    formulario = ProvinciaForm(request.POST or None, instance=provincia)
    if request.method == "POST" and formulario.is_valid():
        try:
            actualizada = actualizar_provincia(
                provincia,
                codigo=formulario.cleaned_data["codigo"],
                nombre=formulario.cleaned_data["nombre"],
                habilitado=formulario.cleaned_data.get("habilitado", True),
                ejecutor=request.user,
            )
        except ValidationError as error:
            _volcar_errores(formulario, error)
        except IntegrityError:
            formulario.add_error(
                None,
                "Ya existe una provincia con ese código o ese nombre.",
            )
        else:
            messages.success(request, "La provincia se ha actualizado.")
            return redirect("provincia_detail", pk=actualizada.pk)
    return render(
        request,
        "catalogo/form.html",
        {
            "form": formulario,
            "titulo": "Editar provincia",
            "subtitulo": f"Modificando «{provincia.nombre}».",
            "boton": "Guardar cambios",
            "cancel_url": reverse("provincia_detail", args=[provincia.pk]),
        },
    )


@panel_required(User.Role.ADMIN)
@require_http_methods(["GET"])
def municipio_list(request):
    municipios = Municipio.objects.select_related("provincia").all()
    busqueda = (request.GET.get("q") or "").strip()
    if busqueda:
        municipios = municipios.filter(
            Q(codigo__icontains=busqueda)
            | Q(nombre__icontains=busqueda)
            | Q(nombre_normalizado__icontains=normalizar_nombre(busqueda))
            | Q(provincia__nombre__icontains=busqueda)
            | Q(
                provincia__nombre_normalizado__icontains=normalizar_nombre(
                    busqueda
                )
            )
        )
    provincia = (request.GET.get("provincia") or "").strip()
    if provincia.isdigit():
        municipios = municipios.filter(provincia_id=int(provincia))
    paginador = Paginator(municipios, 25)
    pagina = paginador.get_page(request.GET.get("page"))
    parametros = request.GET.copy()
    parametros.pop("page", None)
    return render(
        request,
        "pharmacies/municipio_list.html",
        {
            "page_obj": pagina,
            "municipios": pagina.object_list,
            "provincias": Provincia.objects.all().order_by("nombre"),
            "filtros": {"q": busqueda, "provincia": provincia},
            "filtros_qs": parametros.urlencode(),
        },
    )


@panel_required(User.Role.ADMIN)
@require_http_methods(["GET"])
def municipio_detail(request, pk):
    municipio = get_object_or_404(
        Municipio.objects.select_related("provincia"), pk=pk
    )
    return render(
        request,
        "pharmacies/municipio_detail.html",
        {
            "municipio": municipio,
            "farmacias": municipio.farmacias.all().order_by("nombre"),
        },
    )


@panel_required(User.Role.ADMIN)
@require_http_methods(["GET", "POST"])
def municipio_create(request):
    formulario = MunicipioForm(request.POST or None)
    if request.method == "POST" and formulario.is_valid():
        try:
            municipio = crear_municipio(
                codigo=formulario.cleaned_data["codigo"],
                nombre=formulario.cleaned_data["nombre"],
                provincia=formulario.cleaned_data["provincia"],
                ejecutor=request.user,
            )
        except ValidationError as error:
            _volcar_errores(formulario, error)
        except IntegrityError:
            formulario.add_error(
                None,
                "Ya existe un municipio con ese código o ese nombre en la "
                "provincia seleccionada.",
            )
        else:
            messages.success(request, "El municipio se ha registrado.")
            return redirect("municipio_detail", pk=municipio.pk)
    return render(
        request,
        "catalogo/form.html",
        {
            "form": formulario,
            "titulo": "Nuevo municipio",
            "subtitulo": "El municipio queda asociado a la provincia elegida.",
            "boton": "Registrar municipio",
            "cancel_url": reverse("municipio_list"),
        },
    )


@panel_required(User.Role.ADMIN)
@require_http_methods(["GET", "POST"])
def municipio_update(request, pk):
    municipio = get_object_or_404(Municipio, pk=pk)
    formulario = MunicipioForm(request.POST or None, instance=municipio)
    if request.method == "POST" and formulario.is_valid():
        try:
            actualizado = actualizar_municipio(
                municipio,
                codigo=formulario.cleaned_data["codigo"],
                nombre=formulario.cleaned_data["nombre"],
                provincia=formulario.cleaned_data["provincia"],
                ejecutor=request.user,
            )
        except ValidationError as error:
            _volcar_errores(formulario, error)
        except IntegrityError:
            formulario.add_error(
                None,
                "Ya existe un municipio con ese código o ese nombre en la "
                "provincia seleccionada.",
            )
        else:
            messages.success(request, "El municipio se ha actualizado.")
            return redirect("municipio_detail", pk=actualizado.pk)
    return render(
        request,
        "catalogo/form.html",
        {
            "form": formulario,
            "titulo": "Editar municipio",
            "subtitulo": f"Modificando «{municipio.nombre}».",
            "boton": "Guardar cambios",
            "cancel_url": reverse("municipio_detail", args=[municipio.pk]),
        },
    )


@panel_required(User.Role.ADMIN)
@require_http_methods(["GET"])
def farmacia_list(request):
    farmacias = Farmacia.objects.select_related(
        "municipio__provincia"
    ).all()
    busqueda = (request.GET.get("q") or "").strip()
    if busqueda:
        farmacias = farmacias.filter(
            Q(nombre__icontains=busqueda)
            | Q(codigo__icontains=busqueda)
            | Q(direccion__icontains=busqueda)
            | Q(municipio__codigo__icontains=busqueda)
            | Q(municipio__provincia__codigo__icontains=busqueda)
        )
    provincia = (request.GET.get("provincia") or "").strip()
    if provincia.isdigit():
        farmacias = farmacias.filter(municipio__provincia_id=int(provincia))
    municipio = (request.GET.get("municipio") or "").strip()
    if municipio.isdigit():
        farmacias = farmacias.filter(municipio_id=int(municipio))
    estado = (request.GET.get("estado") or "").strip()
    if estado in Farmacia.Estado.values:
        farmacias = farmacias.filter(estado=estado)

    paginador = Paginator(farmacias, 25)
    pagina = paginador.get_page(request.GET.get("page"))
    parametros = request.GET.copy()
    parametros.pop("page", None)
    return render(
        request,
        "pharmacies/farmacia_list.html",
        {
            "page_obj": pagina,
            "farmacias": pagina.object_list,
            "provincias": Provincia.objects.all().order_by("nombre"),
            "municipios": Municipio.objects.all().select_related("provincia"),
            "filtros": {
                "q": busqueda,
                "provincia": provincia,
                "municipio": municipio,
                "estado": estado,
            },
            "filtros_qs": parametros.urlencode(),
        },
    )


@panel_required(User.Role.ADMIN)
@require_http_methods(["GET"])
def farmacia_detail(request, pk):
    farmacia = get_object_or_404(
        Farmacia.objects.select_related("municipio__provincia"), pk=pk
    )
    return render(
        request,
        "pharmacies/farmacia_detail.html",
        {
            "farmacia": farmacia,
            "asignaciones": (
                AsignacionFarmacia.objects.filter(farmacia=farmacia)
                .select_related("trabajador")
                .order_by("-fecha_inicio")[:25]
            ),
        },
    )


@panel_required(User.Role.ADMIN)
@require_http_methods(["GET"])
def municipios_por_provincia(request):
    """Devuelve los municipios de una provincia para el selector dependiente.

    Es una consulta de solo lectura. El identificador es la clave primaria de
    la provincia, igual que el valor que envía el campo ``provincia`` del
    formulario. La respuesta es JSON para que el cliente pueda reconstruir el
    selector sin recargar la página.
    """
    valor = (request.GET.get("provincia") or "").strip()
    if not valor.isdigit():
        return JsonResponse(
            {"error": "Debe indicar una provincia válida."}, status=400
        )

    provincia = Provincia.objects.filter(pk=int(valor)).first()
    if provincia is None:
        return JsonResponse(
            {"error": "No existe la provincia indicada."}, status=404
        )

    municipios = list(
        provincia.municipios.order_by("nombre").values("id", "codigo", "nombre")
    )
    return JsonResponse(
        {"provincia_id": provincia.pk, "municipios": municipios}
    )


@panel_required(User.Role.ADMIN)
@require_http_methods(["GET", "POST"])
def farmacia_create(request):
    formulario = FarmaciaForm(request.POST or None)
    if request.method == "POST" and formulario.is_valid():
        try:
            datos = dict(formulario.cleaned_data)
            datos.pop("provincia", None)
            farmacia = crear_farmacia(ejecutor=request.user, **datos)
        except ValidationError as error:
            _volcar_errores(formulario, error)
        except IntegrityError:
            formulario.add_error(None, "Ya existe una farmacia con ese código.")
        else:
            messages.success(request, "La farmacia se ha registrado.")
            return redirect("farmacia_detail", pk=farmacia.pk)
    return render(
        request,
        "catalogo/form.html",
        {
            "form": formulario,
            "titulo": "Nueva farmacia",
            "subtitulo": (
                "La provincia se deriva automáticamente del municipio elegido."
            ),
            "boton": "Registrar farmacia",
            "cancel_url": reverse("farmacia_list"),
        },
    )


@panel_required(User.Role.ADMIN)
@require_http_methods(["GET", "POST"])
def farmacia_update(request, pk):
    farmacia = get_object_or_404(Farmacia, pk=pk)
    formulario = FarmaciaForm(request.POST or None, instance=farmacia)
    if request.method == "POST" and formulario.is_valid():
        try:
            datos = dict(formulario.cleaned_data)
            datos.pop("provincia", None)
            actualizada = actualizar_farmacia(
                farmacia, datos=datos, ejecutor=request.user
            )
        except ValidationError as error:
            _volcar_errores(formulario, error)
        except IntegrityError:
            formulario.add_error(None, "Ya existe una farmacia con ese código.")
        else:
            messages.success(request, "La farmacia se ha actualizado.")
            return redirect("farmacia_detail", pk=actualizada.pk)
    return render(
        request,
        "catalogo/form.html",
        {
            "form": formulario,
            "titulo": "Editar farmacia",
            "subtitulo": f"Modificando «{farmacia.nombre}».",
            "boton": "Guardar cambios",
            "cancel_url": reverse("farmacia_detail", args=[farmacia.pk]),
        },
    )


@panel_required(User.Role.ADMIN)
@require_http_methods(["GET", "POST"])
def farmacia_toggle_estado(request, pk):
    farmacia = get_object_or_404(Farmacia, pk=pk)
    activar = not farmacia.activa
    accion = "activar" if activar else "suspender"

    if request.method == "POST":
        try:
            cambiar_estado_farmacia(
                farmacia, activa=activar, ejecutor=request.user
            )
        except ValidationError as error:
            for mensaje in error.messages:
                messages.error(request, mensaje)
        else:
            messages.success(
                request,
                (
                    "La farmacia se ha activado correctamente."
                    if activar
                    else "La farmacia se ha suspendido correctamente."
                ),
            )
        return redirect("farmacia_detail", pk=farmacia.pk)

    return render(
        request,
        "catalogo/confirm_estado.html",
        {
            "objeto": farmacia,
            "titulo": "Cambiar estado de la farmacia",
            "mensaje": (
                f"¿Desea {accion} la farmacia «{farmacia.nombre}»? Su historial "
                "y sus asignaciones se conservan."
            ),
            "cancel_url": reverse("farmacia_detail", args=[farmacia.pk]),
        },
    )
