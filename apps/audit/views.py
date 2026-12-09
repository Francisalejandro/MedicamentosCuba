"""Vistas de consulta del historial de auditoría.

El acceso está restringido en el servidor al rol de administrador de
plataforma. La interfaz es de solo lectura: no hay formularios de alta,
edición ni borrado, y el modelo tampoco se registra en el administrador
técnico de Django.
"""

from datetime import datetime, time, timedelta

from django.contrib.auth import get_user_model
from django.core.paginator import Paginator
from django.http import Http404
from django.shortcuts import render
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime
from django.views.decorators.http import require_http_methods

from apps.accounts.views import panel_required

from .models import RegistroAuditoria
from .services import usuarios_con_auditorias

User = get_user_model()


def _fecha_desde(valor):
    """Convierte el filtro inicial en una fecha y hora consciente de zona."""
    valor = (valor or "").strip()
    if not valor:
        return None
    fecha = parse_date(valor)
    if fecha is not None and "T" not in valor and " " not in valor:
        return timezone.make_aware(datetime.combine(fecha, time.min))
    fecha = parse_datetime(valor)
    if fecha is None:
        return None
    return fecha if timezone.is_aware(fecha) else timezone.make_aware(fecha)


def _fecha_hasta(valor):
    """Convierte el filtro final en un límite exclusivo del día siguiente."""
    valor = (valor or "").strip()
    if not valor:
        return None
    dia = parse_date(valor)
    if dia is not None and "T" not in valor and " " not in valor:
        siguiente = dia + timedelta(days=1)
        return timezone.make_aware(datetime.combine(siguiente, time.min))
    fecha = parse_datetime(valor)
    if fecha is None:
        return None
    return fecha if timezone.is_aware(fecha) else timezone.make_aware(fecha)


@panel_required(User.Role.ADMIN)
@require_http_methods(["GET"])
def auditoria_list(request):
    """Listado paginado y filtrable de registros de auditoría."""
    registros = RegistroAuditoria.objects.select_related("actor").all()

    operacion = (request.GET.get("operacion") or "").strip()
    if operacion in RegistroAuditoria.Operacion.values:
        registros = registros.filter(operacion=operacion)
    else:
        operacion = ""

    actor = (request.GET.get("actor") or "").strip()
    if actor.isdigit():
        registros = registros.filter(actor_id=int(actor))
    else:
        actor = ""

    desde = _fecha_desde(request.GET.get("desde"))
    if desde is not None:
        registros = registros.filter(fecha__gte=desde)

    hasta = _fecha_hasta(request.GET.get("hasta"))
    if hasta is not None:
        registros = registros.filter(fecha__lt=hasta)

    paginador = Paginator(registros, 25)
    pagina = paginador.get_page(request.GET.get("page"))
    parametros = request.GET.copy()
    parametros.pop("page", None)

    return render(
        request,
        "audit/auditoria_list.html",
        {
            "page_obj": pagina,
            "registros": pagina.object_list,
            "operaciones": RegistroAuditoria.Operacion.choices,
            "usuarios": usuarios_con_auditorias(),
            "filtros": {
                "operacion": operacion,
                "actor": actor,
                "desde": (request.GET.get("desde") or "").strip(),
                "hasta": (request.GET.get("hasta") or "").strip(),
            },
            "filtros_qs": parametros.urlencode(),
        },
    )


@panel_required(User.Role.ADMIN)
@require_http_methods(["GET"])
def auditoria_detalle(request, pk):
    """Ficha de solo lectura de un registro de auditoría."""
    registro = RegistroAuditoria.objects.select_related("actor").filter(pk=pk)
    if not registro.exists():
        raise Http404("El registro de auditoría no existe.")

    return render(
        request,
        "audit/auditoria_detalle.html",
        {"registro": registro.get()},
    )
