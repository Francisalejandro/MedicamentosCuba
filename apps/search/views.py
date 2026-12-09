"""Vistas públicas de búsqueda de medicamentos.

La ciudadanía no necesita autenticarse para consultar el catálogo ni las
existencias reportadas. Las vistas se limitan a leer parámetros GET, validarlos,
delegar en los servicios de ``apps.search.services`` y preparar el contexto de
las plantillas. Ninguna regla de inventario ni consulta compleja vive aquí ni en
las plantillas.

Privacidad
----------
Los servicios devuelven objetos de datos con solo campos públicos. Las vistas y
plantillas nunca reciben instancias de ``Farmacia`` ni de ``Inventario``, así
que no pueden exponer el código interno, teléfonos, coordenadas, puntos de
referencia, trabajadores, movimientos o auditorías.
"""

import re
from dataclasses import dataclass
from datetime import datetime

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.http import Http404, JsonResponse
from django.shortcuts import render
from django.views.decorators.http import require_http_methods

from apps.pharmacies.models import Municipio, Provincia

from .clasificacion import NivelCoincidencia
from .contrato import EtiquetaCoincidencia, ItemResultado
from .services import (
    EstadoExistencias,
    MedicamentoPublico,
    buscar_medicamentos,
    buscar_medicamentos_por_nombre,
    buscar_medicamentos_por_principio_activo,
    detalle_publico_medicamento,
    resolver_filtros_territoriales,
)
from .services_v2 import buscar_medicamentos_v2

RESULTADOS_POR_PAGINA = 9
LONGITUD_MAXIMA_TERMINO = 120

TIPOS_BUSQUEDA = (
    ("ambos", "Nombre o principio activo"),
    ("nombre", "Nombre del medicamento"),
    ("principio", "Principio activo"),
)
VALORES_TIPO = {valor for valor, _ in TIPOS_BUSQUEDA}
VALORES_EXISTENCIAS = {valor for valor, _ in EstadoExistencias.choices}

ESTADOS_PRESENTACION = {
    EstadoExistencias.CON_EXISTENCIAS: {
        "clase": "disponible",
        "etiqueta": "Existencias reportadas",
        "descripcion": (
            "Al menos una farmacia activa del ámbito consultado reportó una "
            "cantidad mayor que cero."
        ),
        "ayuda": (
            "No garantiza disponibilidad: confirma en la farmacia y revisa la "
            "fecha de actualización."
        ),
    },
    EstadoExistencias.AGOTADO: {
        "clase": "agotado",
        "etiqueta": "Sin existencias reportadas",
        "descripcion": (
            "Hay registros de inventario en el ámbito consultado, pero todas "
            "las cantidades reportadas son cero."
        ),
        "ayuda": (
            "Las existencias pueden cambiar; vuelve a consultar más tarde."
        ),
    },
    EstadoExistencias.SIN_INFORMACION: {
        "clase": "sin-informacion",
        "etiqueta": "Sin información de inventario",
        "descripcion": (
            "No hay inventarios registrados para este medicamento en el ámbito "
            "consultado."
        ),
        "ayuda": (
            "La ausencia de registro no significa que la cantidad sea cero ni "
            "que el medicamento no exista."
        ),
    },
}

ESTADOS_INVENTARIO = {
    "reportada": {
        "clase": "disponible",
        "etiqueta": "Existencia reportada",
    },
    "agotada": {
        "clase": "agotado",
        "etiqueta": "Registro agotado",
    },
}

# Etiquetas comprensibles para los niveles de coincidencia del Buscador V2.
ETIQUETAS_NIVEL_V2 = {
    NivelCoincidencia.EXACTA: {
        "etiqueta": "Coincidencia exacta",
        "clase": "exacta",
    },
    NivelCoincidencia.NOMBRE_PARCIAL: {
        "etiqueta": "Coincidencia parcial por nombre",
        "clase": "nombre-parcial",
    },
    NivelCoincidencia.POR_PRINCIPIO: {
        "etiqueta": "Coincidencia por principio activo",
        "clase": "por-principio",
    },
    NivelCoincidencia.PARCIAL: {
        "etiqueta": "Coincidencia parcial",
        "clase": "parcial",
    },
    NivelCoincidencia.APROXIMADA: {
        "etiqueta": "Coincidencia aproximada",
        "clase": "aproximada",
    },
}

# Textos comprensibles para las etiquetas de coincidencia.
TEXTOS_ETIQUETAS_V2 = {
    EtiquetaCoincidencia.CONCENTRACION_DISTINTA: (
        "La concentración indicada no coincide con la del catálogo"
    ),
    EtiquetaCoincidencia.NUMERO_SIN_UNIDAD: (
        "El número indicado coincide con la concentración registrada"
    ),
    EtiquetaCoincidencia.NUMERO_SIN_COINCIDENCIA: (
        "El número indicado no coincide con la concentración registrada"
    ),
    EtiquetaCoincidencia.CONCENTRACION_MAS_ESPECIFICA_EN_CATALOGO: (
        "El catálogo registra una concentración más específica"
    ),
    EtiquetaCoincidencia.CONCENTRACION_COMPONENTES_SIN_MAPEO: (
        "Medicamento combinado: el catálogo no indica qué concentración "
        "corresponde a cada principio"
    ),
    EtiquetaCoincidencia.CONCENTRACION_TEXTO_NO_INTERPRETABLE: (
        "No se pudo interpretar la concentración escrita"
    ),
    EtiquetaCoincidencia.CATALOGO_CONCENTRACION_NO_INTERPRETABLE: (
        "La concentración del catálogo no se pudo interpretar"
    ),
    EtiquetaCoincidencia.ALIAS_COMERCIAL: "Nombre comercial registrado",
    EtiquetaCoincidencia.ALIAS_COMPARTIDO: (
        "Nombre compartido por varios medicamentos"
    ),
    EtiquetaCoincidencia.CONTIENE_ADICIONALES: (
        "Contiene principios adicionales"
    ),
    EtiquetaCoincidencia.RESULTADO_APROXIMADO: (
        "El nombre se parece al término buscado"
    ),
    EtiquetaCoincidencia.AMBIGUEDAD_NUMERICA: (
        "El número puede ser parte del nombre o una concentración"
    ),
}


@dataclass(frozen=True)
class TarjetaMedicamento:
    """Ficha pública con los datos derivados que necesita el listado."""

    medicamento: MedicamentoPublico

    @property
    def estado(self):
        return ESTADOS_PRESENTACION[self.medicamento.estado_existencias]

    @property
    def farmacias_reportadas(self) -> int:
        return len(self.medicamento.inventarios)

    @property
    def farmacias_con_existencias(self) -> int:
        return sum(
            1
            for inventario in self.medicamento.inventarios
            if inventario.cantidad > 0
        )

    @property
    def ultima_actualizacion(self) -> datetime | None:
        fechas = [
            inventario.fecha_actualizacion
            for inventario in self.medicamento.inventarios
            if inventario.fecha_actualizacion is not None
        ]
        return max(fechas) if fechas else None


@dataclass(frozen=True)
class TarjetaV2:
    """Tarjeta de un resultado V2 con los datos derivados para la plantilla.

    Envuelve un ``ItemResultado`` del contrato V2: no añade lógica de
    búsqueda, solo traduce niveles y etiquetas a textos comprensibles y
    expone los mismos datos derivados de disponibilidad que V1.
    """

    item: ItemResultado

    @property
    def medicamento(self):
        return self.item.medicamento

    @property
    def estado(self):
        return ESTADOS_PRESENTACION[self.medicamento.estado_existencias]

    @property
    def farmacias_reportadas(self) -> int:
        return len(self.medicamento.inventarios)

    @property
    def farmacias_con_existencias(self) -> int:
        return sum(
            1
            for inventario in self.medicamento.inventarios
            if inventario.cantidad > 0
        )

    @property
    def ultima_actualizacion(self) -> datetime | None:
        fechas = [
            inventario.fecha_actualizacion
            for inventario in self.medicamento.inventarios
            if inventario.fecha_actualizacion is not None
        ]
        return max(fechas) if fechas else None

    @property
    def coincidencia(self):
        """Etiqueta y clase CSS del nivel de coincidencia."""
        return ETIQUETAS_NIVEL_V2[self.item.nivel]

    @property
    def motivo(self) -> str:
        """Motivo del contrato V2, sin porcentajes en los aproximados.

        Los porcentajes de similitud no son garantías y son técnicos: se
        omiten en la presentación.
        """
        motivo = self.item.motivo
        if self.item.nivel is NivelCoincidencia.APROXIMADA:
            motivo = re.sub(r"\s*\(similitud \d+ %\)", "", motivo)
        return motivo

    @property
    def etiquetas_texto(self) -> list[str]:
        return [
            TEXTOS_ETIQUETAS_V2[etiqueta]
            for etiqueta in self.item.etiquetas
            if etiqueta in TEXTOS_ETIQUETAS_V2
        ]


def _mensajes_de_error(error: ValidationError) -> list[str]:
    """Aplana un ``ValidationError`` en mensajes legibles."""

    datos = getattr(error, "message_dict", None)
    if datos:
        return [mensaje for mensajes in datos.values() for mensaje in mensajes]
    return list(error.messages)


def _entero_positivo(valor):
    """Convierte un identificador de la URL en entero positivo o ``None``."""

    if valor is None or str(valor).strip() == "":
        return None
    try:
        numero = int(str(valor).strip())
    except (TypeError, ValueError):
        return False
    return numero if numero > 0 else False


def _leer_territorio(request):
    """Lee y valida provincia y municipio, conservando los valores elegidos."""

    errores = []
    provincia_id = _entero_positivo(request.GET.get("provincia"))
    municipio_id = _entero_positivo(request.GET.get("municipio"))
    if provincia_id is False:
        errores.append("La provincia indicada no es válida.")
        provincia_id = None
    if municipio_id is False:
        errores.append("El municipio indicado no es válido.")
        municipio_id = None

    provincia = None
    municipio = None
    if not errores:
        try:
            provincia, municipio = resolver_filtros_territoriales(
                provincia_id, municipio_id
            )
        except ValidationError as error:
            errores.extend(_mensajes_de_error(error))

    if provincia is not None:
        provincia_id = provincia.pk
    if municipio is not None:
        municipio_id = municipio.pk

    return {
        "provincia_id": provincia_id,
        "municipio_id": municipio_id,
        "provincia": provincia,
        "municipio": municipio,
        "errores": errores,
    }


def _leer_filtros(request):
    """Valida todos los parámetros de la búsqueda pública."""

    territorio = _leer_territorio(request)
    errores = list(territorio["errores"])

    termino = (request.GET.get("q") or "").strip()
    if len(termino) > LONGITUD_MAXIMA_TERMINO:
        errores.append(
            "El texto de búsqueda no puede superar los "
            f"{LONGITUD_MAXIMA_TERMINO} caracteres."
        )

    tipo = (request.GET.get("tipo") or "ambos").strip()
    if tipo not in VALORES_TIPO:
        errores.append("El tipo de búsqueda seleccionado no es válido.")
        tipo = "ambos"

    existencias = (request.GET.get("existencias") or "").strip() or None
    if existencias is not None and existencias not in VALORES_EXISTENCIAS:
        errores.append("El estado de existencias seleccionado no es válido.")
        existencias = None

    # Filtros opcionales del Buscador V2 (ignorados por el motor V1).
    concentracion = (request.GET.get("concentracion") or "").strip()
    if len(concentracion) > LONGITUD_MAXIMA_TERMINO:
        errores.append(
            "El filtro de concentración no puede superar los "
            f"{LONGITUD_MAXIMA_TERMINO} caracteres."
        )

    forma_farmaceutica = (request.GET.get("forma_farmaceutica") or "").strip()
    if len(forma_farmaceutica) > LONGITUD_MAXIMA_TERMINO:
        errores.append(
            "El filtro de forma farmacéutica no puede superar los "
            f"{LONGITUD_MAXIMA_TERMINO} caracteres."
        )

    incluir_parciales = request.GET.get(
        "incluir_parciales", ""
    ).lower() in {"on", "1", "true"}

    return {
        **territorio,
        "q": termino,
        "tipo": tipo,
        "existencias": existencias,
        "concentracion": concentracion,
        "forma_farmaceutica": forma_farmaceutica,
        "incluir_parciales": incluir_parciales,
        "errores": errores,
    }


def _opciones_territoriales(provincia_id=None):
    """Provincias y municipios habilitados para los selectores públicos.

    Solo se ofrecen municipios cuando hay una provincia elegida, y exclusiva-
    mente los de esa provincia: el selector renderizado por el servidor nunca
    muestra municipios de otras provincias, con o sin JavaScript. Sin
    provincia, el selector de municipio llega vacío y deshabilitado.
    """

    provincias = list(
        Provincia.objects.filter(habilitado=True).order_by("nombre")
    )
    municipios = []
    if provincia_id is not None:
        municipios = list(
            Municipio.objects.filter(
                provincia__habilitado=True, provincia_id=provincia_id
            )
            .select_related("provincia")
            .order_by("nombre")
        )
    return provincias, municipios


def _contexto_formulario(filtros):
    """Contexto compartido por la portada y la página de resultados."""

    provincias, municipios = _opciones_territoriales(
        filtros.get("provincia_id")
    )
    return {
        "provincias": provincias,
        "municipios": municipios,
        "tipos_busqueda": TIPOS_BUSQUEDA,
        "estados_existencias": EstadoExistencias.choices,
        "buscador_v2": settings.BUSCADOR_V2_ACTIVO,
        "filtros": {
            "q": filtros.get("q", ""),
            "tipo": filtros.get("tipo", "ambos"),
            "provincia_id": filtros.get("provincia_id"),
            "municipio_id": filtros.get("municipio_id"),
            "existencias": filtros.get("existencias") or "",
            "concentracion": filtros.get("concentracion", ""),
            "forma_farmaceutica": filtros.get("forma_farmaceutica", ""),
            "incluir_parciales": filtros.get("incluir_parciales", False),
        },
    }


def _ambito(filtros):
    """Descripción legible del ámbito territorial aplicado."""

    municipio = filtros.get("municipio")
    provincia = filtros.get("provincia")
    if municipio is not None and provincia is not None:
        return f"{municipio.nombre}, {provincia.nombre}"
    if provincia is not None:
        return provincia.nombre
    return "Todo el país"


def _buscar(filtros):
    """Delegación en el servicio correspondiente al tipo de búsqueda."""

    argumentos = {
        "provincia_id": filtros.get("provincia_id"),
        "municipio_id": filtros.get("municipio_id"),
        "existencias": filtros.get("existencias"),
    }
    termino = filtros.get("q") or None

    if filtros.get("tipo") == "nombre":
        return buscar_medicamentos_por_nombre(termino, **argumentos)
    if filtros.get("tipo") == "principio":
        return buscar_medicamentos_por_principio_activo(termino, **argumentos)
    return buscar_medicamentos(termino, **argumentos)


def _querystring_sin_pagina(request):
    parametros = request.GET.copy()
    parametros.pop("page", None)
    return parametros.urlencode()


def home(request):
    """Portada pública con el buscador como elemento central."""

    return render(
        request,
        "home.html",
        {
            **_contexto_formulario({}),
            "ambito": "Todo el país",
        },
    )


def buscar(request):
    """Resultados paginados de la búsqueda pública.

    Con ``BUSCADOR_V2_ACTIVO`` (False por defecto) la vista delega en el
    motor V2; sin activar, el motor V1 intacto sigue respondiendo.
    """

    filtros = _leer_filtros(request)
    errores = list(filtros["errores"])
    if settings.BUSCADOR_V2_ACTIVO:
        return _buscar_con_v2(request, filtros, errores)
    medicamentos = []

    if not errores:
        try:
            medicamentos = _buscar(filtros)
        except ValidationError as error:
            errores.extend(_mensajes_de_error(error))

    tarjetas = [TarjetaMedicamento(medicamento) for medicamento in medicamentos]
    hay_inventarios = any(t.medicamento.inventarios for t in tarjetas)
    paginador = Paginator(tarjetas, RESULTADOS_POR_PAGINA)
    pagina = paginador.get_page(request.GET.get("page"))

    contexto = {
        **_contexto_formulario(filtros),
        "page_obj": pagina,
        "resultados": pagina.object_list,
        "total": len(tarjetas),
        "hay_inventarios": hay_inventarios,
        "errores": errores,
        "ambito": _ambito(filtros),
        "filtros_qs": _querystring_sin_pagina(request),
        "consulta_qs": request.GET.urlencode(),
    }
    return render(
        request,
        "search/resultados.html",
        contexto,
        status=400 if errores else 200,
    )


def _buscar_con_v2(request, filtros, errores):
    """Vista del Buscador V2: intermediaria sin lógica de búsqueda propia.

    Solo lee los parámetros ya validados, delega en ``buscar_medicamentos_v2``
    (parser, recuperación, clasificación, fuzzy y filtros), aplica el filtro
    opcional de estado de existencias sobre los resultados —igual que V1— y
    pagina. Una consulta vacía y un resultado vacío son estados distintos.
    """

    resultado = None
    tarjetas = []
    consulta_vacia = False
    if not errores:
        if not filtros["q"]:
            consulta_vacia = True
        else:
            try:
                resultado = buscar_medicamentos_v2(
                    filtros["q"],
                    concentracion=filtros["concentracion"] or None,
                    incluir_parciales=filtros["incluir_parciales"],
                    forma_farmaceutica=filtros["forma_farmaceutica"] or None,
                    provincia_id=filtros["provincia_id"],
                    municipio_id=filtros["municipio_id"],
                )
            except ValidationError as error:
                errores.extend(_mensajes_de_error(error))

    if resultado is not None:
        items = list(resultado.items)
        existencias = filtros["existencias"]
        if existencias:
            items = [
                item
                for item in items
                if item.medicamento.estado_existencias == existencias
            ]
        tarjetas = [TarjetaV2(item) for item in items]

    hay_inventarios = any(t.medicamento.inventarios for t in tarjetas)
    paginador = Paginator(tarjetas, RESULTADOS_POR_PAGINA)
    pagina = paginador.get_page(request.GET.get("page"))

    contexto = {
        **_contexto_formulario(filtros),
        "buscador_v2": True,
        "consulta_vacia": consulta_vacia,
        "page_obj": pagina,
        "resultados": pagina.object_list,
        "total": len(tarjetas),
        "hay_inventarios": hay_inventarios,
        "errores": errores,
        "avisos": list(resultado.avisos) if resultado is not None else [],
        "excluidos_por_filtros": (
            resultado.excluidos_por_filtros if resultado is not None else 0
        ),
        "ambito": _ambito(filtros),
        "filtros_qs": _querystring_sin_pagina(request),
        "consulta_qs": request.GET.urlencode(),
    }
    return render(
        request,
        "search/resultados.html",
        contexto,
        status=400 if errores else 200,
    )


def detalle(request, pk):
    """Ficha pública de un medicamento activo.

    Un identificador inexistente o de un medicamento inactivo responde 404.
    Los filtros territoriales solo acotan las farmacias mostradas.
    """

    territorio = _leer_territorio(request)
    if territorio["errores"]:
        return render(
            request,
            "search/error.html",
            {
                "titulo": "No se pudo abrir la ficha",
                "errores": territorio["errores"],
            },
            status=400,
        )

    ficha = detalle_publico_medicamento(
        pk,
        provincia_id=territorio["provincia_id"],
        municipio_id=territorio["municipio_id"],
    )
    if ficha is None:
        raise Http404("El medicamento solicitado no está disponible.")

    return render(
        request,
        "search/detalle_medicamento.html",
        {
            "ficha": ficha,
            "estado": ESTADOS_PRESENTACION[ficha.estado_existencias],
            "estados_inventario": ESTADOS_INVENTARIO,
            "ambito": _ambito(territorio),
            "con_ambito": territorio["provincia"] is not None,
            "consulta_qs": request.GET.urlencode(),
            "hay_inventarios": bool(ficha.inventarios),
        },
    )


@require_http_methods(["GET"])
def municipios_por_provincia(request):
    """Devuelve los municipios de una provincia para el selector público.

    Es una consulta de solo lectura sin autenticación, usada por el selector
    dependiente de la búsqueda pública. La respuesta es JSON para que el
    cliente pueda reconstruir el selector sin recargar la página.

    Respeta el endpoint de administración existente
    (``apps.pharmacies.views.municipios_por_provincia``), que permanece
    protegido para el panel de administración. Este endpoint es público
    porque la búsqueda ciudadana no requiere iniciar sesión.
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
        provincia.municipios.order_by("nombre").values("id", "nombre")
    )
    return JsonResponse(
        {"provincia_id": provincia.pk, "municipios": municipios}
    )
