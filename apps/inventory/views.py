"""Vistas de consulta y escritura del inventario de la farmacia asignada.

La farmacia se obtiene exclusivamente de la asignación vigente resuelta en el
servidor; nunca se acepta desde la URL ni desde los parámetros de la petición.
Los inventarios y los movimientos se filtran por esa farmacia antes de resolver
cualquier identificador.

Las operaciones de escritura no modifican existencias directamente: validan el
formulario y delegan en los servicios transaccionales de
``apps.inventory.services``, que actualizan la cantidad, crean el movimiento y
registran la auditoría.
"""

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import IntegrityError
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.translation import gettext_lazy as _
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from apps.accounts.views import _volcar_error_de_validacion, panel_required
from apps.medicines.models import Medicamento
from apps.pharmacies.services import resolver_asignacion_vigente

from .forms import (
    InventarioCorreccionForm,
    InventarioEntradaForm,
    InventarioInicialForm,
    InventarioSalidaForm,
)
from .models import Inventario, MovimientoInventario
from .services import (
    corregir_existencias,
    generar_clave_idempotencia,
    registrar_entrada,
    registrar_inventario,
    registrar_salida,
)

User = get_user_model()

TAMANO_PAGINA = 25
MOVIMIENTOS_RECIENTES = 10

ESTADOS_EXISTENCIAS = (
    ("disponibles", _("Disponibles")),
    ("agotados", _("Agotados")),
)


def _resultado_autorizado(request):
    """Devuelve la asignación vigente resuelta o deniega el acceso.

    La resolución es la misma que usan el dashboard y las secciones del
    trabajador. Cualquier estado distinto de ``vigente`` recibe 403, incluso si
    existe una asignación futura, cerrada o de una farmacia suspendida.
    """

    resultado = resolver_asignacion_vigente(request.user)
    if not resultado.vigente:
        raise PermissionDenied(
            _("No tienes una asignación vigente en una farmacia activa.")
        )
    return resultado


def _farmacia_autorizada(request):
    """Devuelve solo la farmacia de la asignación vigente."""

    return _resultado_autorizado(request).asignacion.farmacia


def _trabajador_actual(request):
    """Devuelve una instancia concreta del usuario autenticado.

    ``request.user`` es un ``SimpleLazyObject``; los servicios recargan el
    trabajador dentro de la transacción y necesitan una instancia real de
    ``User``. El identificador se toma del usuario de la sesión, nunca de la
    petición.
    """

    return User.objects.get(pk=request.user.pk)


def _inventario_autorizado(farmacia, pk):
    """Busca un inventario dentro de la farmacia autorizada.

    El filtro por farmacia se aplica antes de resolver ``pk``: un inventario de
    otra farmacia devuelve 404 y no revela que el registro existe.
    """

    return get_object_or_404(
        Inventario.objects.select_related(
            "medicamento",
            "farmacia__municipio__provincia",
        ).filter(farmacia=farmacia),
        pk=pk,
    )


def _parametros_sin_pagina(request):
    """Devuelve los filtros actuales codificados, sin el parámetro ``page``."""
    parametros = request.GET.copy()
    parametros.pop("page", None)
    return parametros.urlencode()


@panel_required(User.Role.PHARMACY_WORKER)
@require_http_methods(["GET"])
def inventario_list(request):
    """Listado paginado de las existencias de la farmacia asignada."""

    farmacia = _farmacia_autorizada(request)
    inventarios = (
        Inventario.objects.filter(farmacia=farmacia)
        .select_related(
            "medicamento",
            "farmacia__municipio__provincia",
        )
    )

    busqueda = (request.GET.get("q") or "").strip()
    if busqueda:
        inventarios = inventarios.filter(
            Q(medicamento__nombre__icontains=busqueda)
            | Q(medicamento__principio_activo__icontains=busqueda)
            | Q(medicamento__concentracion__icontains=busqueda)
            | Q(medicamento__presentacion__icontains=busqueda)
        )

    estado = (request.GET.get("estado") or "").strip()
    if estado == "disponibles":
        inventarios = inventarios.filter(cantidad__gt=0)
    elif estado == "agotados":
        inventarios = inventarios.filter(cantidad=0)
    else:
        estado = ""

    inventarios = inventarios.order_by(
        "medicamento__nombre",
        "medicamento__concentracion",
        "medicamento__presentacion",
    )
    paginador = Paginator(inventarios, TAMANO_PAGINA)
    pagina = paginador.get_page(request.GET.get("page"))

    return render(
        request,
        "inventory/inventario_list.html",
        {
            "farmacia": farmacia,
            "page_obj": pagina,
            "inventarios": pagina.object_list,
            "estados": ESTADOS_EXISTENCIAS,
            "filtros": {"q": busqueda, "estado": estado},
            "filtros_qs": _parametros_sin_pagina(request),
        },
    )


@panel_required(User.Role.PHARMACY_WORKER)
@require_http_methods(["GET"])
def inventario_detail(request, pk):
    """Ficha de solo lectura de un inventario de la farmacia asignada.

    El queryset se filtra por la farmacia autorizada antes de resolver ``pk``,
    de modo que un identificador de otra farmacia devuelve 404.
    """

    farmacia = _farmacia_autorizada(request)
    inventario = _inventario_autorizado(farmacia, pk)
    movimientos = (
        inventario.movimientos.select_related("trabajador", "asignacion")
        .order_by("-fecha", "-pk")[:MOVIMIENTOS_RECIENTES]
    )

    return render(
        request,
        "inventory/inventario_detail.html",
        {
            "farmacia": farmacia,
            "inventario": inventario,
            "movimientos": movimientos,
        },
    )


@panel_required(User.Role.PHARMACY_WORKER)
@require_http_methods(["GET"])
def movimiento_list(request):
    """Historial paginado de movimientos de la farmacia asignada.

    Se puede filtrar por tipo de movimiento y por medicamento. El selector de
    medicamentos solo incluye los que tienen inventario en la farmacia
    autorizada. Cualquier identificador ajeno se combina con el filtro de
    farmacia y no devuelve movimientos.
    """

    farmacia = _farmacia_autorizada(request)
    movimientos = MovimientoInventario.objects.filter(
        inventario__farmacia=farmacia
    ).select_related(
        "inventario__medicamento",
        "inventario__farmacia",
        "trabajador",
        "asignacion",
    )

    tipo = (request.GET.get("tipo") or "").strip()
    if tipo in MovimientoInventario.Tipo.values:
        movimientos = movimientos.filter(tipo=tipo)
    else:
        tipo = ""

    medicamento = (request.GET.get("medicamento") or "").strip()
    if medicamento.isdigit():
        movimientos = movimientos.filter(
            inventario__medicamento_id=int(medicamento)
        )
    else:
        medicamento = ""

    movimientos = movimientos.order_by("-fecha", "-pk")
    paginador = Paginator(movimientos, TAMANO_PAGINA)
    pagina = paginador.get_page(request.GET.get("page"))

    medicamentos = (
        Medicamento.objects.filter(inventarios__farmacia=farmacia)
        .distinct()
        .order_by("nombre", "concentracion", "presentacion")
    )

    return render(
        request,
        "inventory/movimiento_list.html",
        {
            "farmacia": farmacia,
            "page_obj": pagina,
            "movimientos": pagina.object_list,
            "tipos": MovimientoInventario.Tipo.choices,
            "medicamentos": medicamentos,
            "filtros": {"tipo": tipo, "medicamento": medicamento},
            "filtros_qs": _parametros_sin_pagina(request),
        },
    )


@panel_required(User.Role.PHARMACY_WORKER)
@never_cache
@require_http_methods(["GET", "POST"])
def inventario_create(request):
    """Registra por primera vez un medicamento en la farmacia asignada.

    La farmacia, el trabajador y la asignación se obtienen del servidor. El
    formulario solo ofrece medicamentos activos sin inventario en esa farmacia;
    aun así, antes de llamar al servicio se vuelve a comprobar la ausencia de
    inventario para cubrir peticiones simultáneas.
    """

    resultado = _resultado_autorizado(request)
    farmacia = resultado.asignacion.farmacia
    trabajador = _trabajador_actual(request)
    formulario = InventarioInicialForm(
        request.POST or None,
        farmacia=farmacia,
        initial={"clave_idempotencia": generar_clave_idempotencia()},
    )

    if request.method == "POST" and formulario.is_valid():
        medicamento = formulario.cleaned_data["medicamento"]
        if Inventario.objects.filter(
            farmacia=farmacia,
            medicamento=medicamento,
        ).exists():
            formulario.add_error(
                "medicamento",
                _(
                    "Este medicamento ya tiene existencias registradas en tu "
                    "farmacia. Usa una entrada o una corrección para modificar "
                    "la cantidad."
                ),
            )
        else:
            try:
                inventario = registrar_inventario(
                    farmacia=farmacia,
                    medicamento=medicamento,
                    cantidad=formulario.cleaned_data["cantidad"],
                    trabajador=trabajador,
                    asignacion=resultado.asignacion,
                    observacion=formulario.cleaned_data["observacion"],
                    clave_idempotencia=formulario.cleaned_data[
                        "clave_idempotencia"
                    ],
                )
            except ValidationError as error:
                _volcar_error_de_validacion(formulario, error)
            except IntegrityError:
                formulario.add_error(
                    None,
                    _(
                        "No se pudo registrar el medicamento porque otra "
                        "operación creó su inventario al mismo tiempo. "
                        "Actualiza la página y vuelve a intentarlo."
                    ),
                )
            else:
                if getattr(inventario, "_idempotencia_reenvio", False):
                    texto = _(
                        "Esta operación ya estaba registrada: «%(medicamento)s» "
                        "no se duplicó."
                    )
                else:
                    texto = _(
                        "Se registraron las existencias iniciales de "
                        "«%(medicamento)s» con %(cantidad)s presentaciones."
                    )
                messages.success(
                    request,
                    texto
                    % {
                        "medicamento": inventario.medicamento.nombre,
                        "cantidad": inventario.cantidad,
                    },
                )
                return redirect("inventario_detail", pk=inventario.pk)

    return render(
        request,
        "inventory/inventario_form.html",
        {
            "form": formulario,
            "farmacia": farmacia,
            "inventario": None,
            "titulo": _("Registrar existencias iniciales"),
            "subtitulo": _(
                "Da de alta un medicamento que todavía no tiene existencias "
                "registradas en tu farmacia."
            ),
            "etiqueta_operacion": _("Registro inicial"),
            "boton": _("Registrar existencias"),
            "sin_medicamentos": formulario.sin_medicamentos,
            "cancel_url": reverse("inventario_list"),
        },
    )


def _contexto_formulario_operacion(
    resultado,
    inventario,
    formulario,
    *,
    titulo,
    subtitulo,
    etiqueta_operacion,
    boton,
):
    """Contexto común de las operaciones sobre un inventario existente."""

    return {
        "form": formulario,
        "farmacia": resultado.asignacion.farmacia,
        "inventario": inventario,
        "titulo": titulo,
        "subtitulo": subtitulo,
        "etiqueta_operacion": etiqueta_operacion,
        "boton": boton,
        "cancel_url": reverse("inventario_detail", args=[inventario.pk]),
    }


@panel_required(User.Role.PHARMACY_WORKER)
@never_cache
@require_http_methods(["GET", "POST"])
def inventario_entrada(request, pk):
    """Registra una entrada de existencias sobre un inventario autorizado."""

    resultado = _resultado_autorizado(request)
    inventario = _inventario_autorizado(
        resultado.asignacion.farmacia, pk
    )
    trabajador = _trabajador_actual(request)
    formulario = InventarioEntradaForm(
        request.POST or None,
        inventario=inventario,
        initial={"clave_idempotencia": generar_clave_idempotencia()},
    )

    if request.method == "POST" and formulario.is_valid():
        try:
            movimiento = registrar_entrada(
                inventario,
                formulario.cleaned_data["cantidad"],
                trabajador,
                resultado.asignacion,
                formulario.cleaned_data["observacion"],
                clave_idempotencia=formulario.cleaned_data[
                    "clave_idempotencia"
                ],
            )
        except ValidationError as error:
            _volcar_error_de_validacion(formulario, error)
            inventario.refresh_from_db()
        else:
            if getattr(movimiento, "_idempotencia_reenvio", False):
                texto = _(
                    "Esta entrada ya estaba registrada: «%(medicamento)s» "
                    "no se duplicó."
                )
            else:
                texto = _(
                    "Entrada registrada: «%(medicamento)s» pasó de "
                    "%(anterior)s a %(nueva)s presentaciones."
                )
            messages.success(
                request,
                texto
                % {
                    "medicamento": inventario.medicamento.nombre,
                    "anterior": movimiento.cantidad_anterior,
                    "nueva": movimiento.cantidad_nueva,
                },
            )
            return redirect("inventario_detail", pk=inventario.pk)

    return render(
        request,
        "inventory/entrada_form.html",
        _contexto_formulario_operacion(
            resultado,
            inventario,
            formulario,
            titulo=_("Registrar entrada de existencias"),
            subtitulo=_(
                "Suma presentaciones a las existencias actuales del "
                "medicamento seleccionado."
            ),
            etiqueta_operacion=_("Entrada"),
            boton=_("Registrar entrada"),
        ),
    )


@panel_required(User.Role.PHARMACY_WORKER)
@never_cache
@require_http_methods(["GET", "POST"])
def inventario_salida(request, pk):
    """Registra una salida de existencias sobre un inventario autorizado."""

    resultado = _resultado_autorizado(request)
    inventario = _inventario_autorizado(
        resultado.asignacion.farmacia, pk
    )
    trabajador = _trabajador_actual(request)
    formulario = InventarioSalidaForm(
        request.POST or None,
        inventario=inventario,
        initial={"clave_idempotencia": generar_clave_idempotencia()},
    )

    if request.method == "POST" and formulario.is_valid():
        try:
            movimiento = registrar_salida(
                inventario,
                formulario.cleaned_data["cantidad"],
                trabajador,
                resultado.asignacion,
                formulario.cleaned_data["observacion"],
                clave_idempotencia=formulario.cleaned_data[
                    "clave_idempotencia"
                ],
            )
        except ValidationError as error:
            _volcar_error_de_validacion(formulario, error)
            inventario.refresh_from_db()
        else:
            if getattr(movimiento, "_idempotencia_reenvio", False):
                texto = _(
                    "Esta salida ya estaba registrada: «%(medicamento)s» "
                    "no se duplicó."
                )
            else:
                texto = _(
                    "Salida registrada: «%(medicamento)s» pasó de "
                    "%(anterior)s a %(nueva)s presentaciones."
                )
            messages.success(
                request,
                texto
                % {
                    "medicamento": inventario.medicamento.nombre,
                    "anterior": movimiento.cantidad_anterior,
                    "nueva": movimiento.cantidad_nueva,
                },
            )
            return redirect("inventario_detail", pk=inventario.pk)

    return render(
        request,
        "inventory/salida_form.html",
        _contexto_formulario_operacion(
            resultado,
            inventario,
            formulario,
            titulo=_("Registrar salida de existencias"),
            subtitulo=_(
                "Descuenta presentaciones de las existencias actuales. No "
                "puedes retirar más de las disponibles."
            ),
            etiqueta_operacion=_("Salida"),
            boton=_("Registrar salida"),
        ),
    )


@panel_required(User.Role.PHARMACY_WORKER)
@never_cache
@require_http_methods(["GET", "POST"])
def inventario_correccion(request, pk):
    """Corrige la cantidad total de un inventario autorizado."""

    resultado = _resultado_autorizado(request)
    inventario = _inventario_autorizado(
        resultado.asignacion.farmacia, pk
    )
    trabajador = _trabajador_actual(request)
    formulario = InventarioCorreccionForm(
        request.POST or None,
        inventario=inventario,
        initial={"clave_idempotencia": generar_clave_idempotencia()},
    )

    if request.method == "POST" and formulario.is_valid():
        try:
            movimiento = corregir_existencias(
                inventario,
                formulario.cleaned_data["cantidad"],
                trabajador,
                resultado.asignacion,
                formulario.cleaned_data["observacion"],
                clave_idempotencia=formulario.cleaned_data[
                    "clave_idempotencia"
                ],
            )
        except ValidationError as error:
            _volcar_error_de_validacion(formulario, error)
            inventario.refresh_from_db()
        else:
            if getattr(movimiento, "_idempotencia_reenvio", False):
                texto = _(
                    "Esta corrección ya estaba registrada: "
                    "«%(medicamento)s» no se duplicó."
                )
            else:
                texto = _(
                    "Corrección registrada: «%(medicamento)s» pasó de "
                    "%(anterior)s a %(nueva)s presentaciones."
                )
            messages.success(
                request,
                texto
                % {
                    "medicamento": inventario.medicamento.nombre,
                    "anterior": movimiento.cantidad_anterior,
                    "nueva": movimiento.cantidad_nueva,
                },
            )
            return redirect("inventario_detail", pk=inventario.pk)

    return render(
        request,
        "inventory/correccion_form.html",
        _contexto_formulario_operacion(
            resultado,
            inventario,
            formulario,
            titulo=_("Corregir existencias"),
            subtitulo=_(
                "Fija la cantidad total de presentaciones y explica el motivo "
                "de la corrección."
            ),
            etiqueta_operacion=_("Corrección"),
            boton=_("Guardar corrección"),
        ),
    )
