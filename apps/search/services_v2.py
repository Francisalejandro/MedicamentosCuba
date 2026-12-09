"""Servicios de búsqueda V2 del Buscador V2 (Etapa C).

Núcleo de recuperación y clasificación, **separado de la V1**:
``apps.search.services`` (V1) no se modifica; este módulo reutiliza de ella
únicamente las fichas públicas de inventario (``DisponibilidadPublica``) y el
enum de estados de existencias (``EstadoExistencias``), importándolos sin
alterarlos.

Flujo
-----
1. ``interpretar`` (Etapa A) produce todas las lecturas de la consulta; con
   números ambiguos son dos variantes (identidad literal y concentración sin
   unidad).
2. Recuperación: una única consulta por unión de los tokens de identidad de
   todas las variantes, sobre nombre, alias activos y principios activos.
   Así un alias compartido devuelve **todos** sus medicamentos y no hay
   consultas N+1.
3. Clasificación pura (``apps.search.clasificacion``) por variante, con
   deduplicación por medicamento conservando la procedencia: se prioriza la
   interpretación de identidad literal y se etiqueta ``AMBIGUEDAD_NUMERICA``
   cuando ambas variantes recuperaron al mismo candidato.
4. Filtros explícitos (etapa D): concentración (con ``incluir_parciales``),
   forma farmacéutica y ámbito territorial. Se combinan con AND, excluyen
   **antes** del ordenamiento y ningún nivel de coincidencia compensa su
   incumplimiento. Los filtros territoriales acotan las existencias
   mostradas, no el catálogo (semántica intacta de V1): un medicamento sin
   inventario en el ámbito sigue apareciendo como «sin información» y jamás
   como cantidad cero.
5. Vía aproximada (etapa E): **solo** cuando la recuperación estructural no
   devolvió candidatos. RapidFuzz (``fuzz.ratio``, umbral 85/100) compara la
   identidad base de la consulta (la variante con menos tokens: sin el
   número ambiguo) contra nombres, alias activos y principios activos; se
   clasifica ``APROXIMADA`` con ``valor_fuzzy`` y jamás degrada
   coincidencias estructurales ni sustituye las reglas de concentración.
6. Orden determinista (R-ORDEN): el nivel depende solo de la identidad; la
   concentración y la forma solo ordenan dentro del mismo nivel.

Privacidad: ``MedicamentoPublicoV2`` no incluye ``codigo_cup`` ni datos
internos. La búsqueda es de solo lectura.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import replace

from django.core.exceptions import ValidationError
from django.db.models import Count, Prefetch, Q

from apps.inventory.models import Inventario
from apps.medicines.models import (
    AliasMedicamento,
    Medicamento,
    MedicamentoPrincipio,
)
from apps.pharmacies.models import Farmacia

from .clasificacion import (
    MAX_RESULTADOS_FUZZY,
    UMBRAL_FUZZY,
    AliasCandidato,
    Candidato,
    clasificar,
    clasificar_aproximada,
    componentes_canonicos,
    concentracion_canonica,
    evaluar_filtro_concentracion,
    evaluar_filtro_forma,
    habilitar_fuzzy,
    ordenar,
    puntuar_fuzzy,
    tokenizar,
)
from .contrato import (
    EstadoFiltroConcentracion,
    EstadoFiltroForma,
    EtiquetaCoincidencia,
    ItemResultado,
    MedicamentoPublicoV2,
    ResultadoBusquedaV2,
)
from .interpretacion import (
    EstadoConcentracion,
    OrigenInterpretacionNumerica,
    interpretar,
)
from .services import (
    DisponibilidadPublica,
    EstadoExistencias,
    resolver_filtros_territoriales,
)

__all__ = ["buscar_medicamentos_v2"]

_PRIORIDAD_ORIGEN = {
    OrigenInterpretacionNumerica.IDENTIDAD_LITERAL: 0,
    OrigenInterpretacionNumerica.NO_AMBIGUA: 0,
    OrigenInterpretacionNumerica.CONCENTRACION_SIN_UNIDAD: 1,
}

AVISO_FILTRO_CONCENTRACION_PREVALECE = (
    "El filtro explícito de concentración prevalece sobre la concentración "
    "escrita en la consulta."
)


def buscar_medicamentos_v2(
    consulta: str | None,
    *,
    concentracion: str | None = None,
    incluir_parciales: bool = False,
    forma_farmaceutica: str | None = None,
    provincia_id: int | None = None,
    municipio_id: int | None = None,
) -> ResultadoBusquedaV2:
    """Busca medicamentos activos con el motor V2 (solo lectura).

    Filtros explícitos (se combinan con AND y excluyen antes del orden):

    - ``concentracion``: concentración con unidad (p. ej. ``500 mg``); se
      compara por valores canónicos con las conversiones seguras g↔mg,
      mcg↔mg y l↔ml; porcentajes y UI sin conversión. Un número sin unidad
      no es un filtro válido. ``incluir_parciales`` admite coincidencias
      parciales y concentraciones no verificables, siempre etiquetadas.
    - ``forma_farmaceutica``: igualdad normalizada exacta, sin
      equivalencias; ``presentacion_comercial`` no la sustituye.
    - ``provincia_id``/``municipio_id``: acotan las existencias mostradas;
      el municipio debe pertenecer a la provincia indicada.

    La concentración escrita en la consulta (``concentracion_texto``) nunca
    excluye: manda el filtro explícito, y la coexistencia de ambos se
    informa con un aviso.
    """
    provincia, municipio = resolver_filtros_territoriales(
        provincia_id, municipio_id
    )
    componentes_filtro = _componentes_filtro_concentracion(concentracion)
    forma_filtro = (forma_farmaceutica or "").strip() or None

    interpretacion = interpretar(consulta)
    variantes = [
        variante
        for variante in interpretacion.variantes
        if variante.terminos_identidad
    ]
    if not variantes:
        return _sin_items(consulta, interpretacion)

    tokens_union: set[str] = set()
    for variante in variantes:
        tokens_union.update(variante.terminos_identidad)

    medicamentos = _recuperar(tokens_union, provincia, municipio)
    compartidos = {}
    candidatos_por_id = {}
    items_crudos = []
    if medicamentos:
        compartidos = _alias_compartidos(medicamentos, tokens_union)
        candidatos = [
            _candidato(medicamento, compartidos)
            for medicamento in medicamentos
        ]
        items_crudos = _clasificar_y_deduplicar(variantes, candidatos)
        candidatos_por_id = {
            candidato.medicamento.id: candidato for candidato in candidatos
        }
    if not items_crudos:
        # Vía secundaria: ninguna coincidencia estructural sobrevivió a la
        # clasificación (la recuperación puede haber encontrado candidatos
        # que el clasificador descartó por identidad incompleta).
        items_crudos, candidatos_por_id = _via_aproximada(
            variantes, provincia, municipio
        )
    items, motivos = _aplicar_filtros(
        items_crudos,
        candidatos_por_id,
        componentes_filtro,
        incluir_parciales,
        forma_filtro,
    )
    avisos = interpretacion.avisos
    if componentes_filtro is not None and _consulta_indica_concentracion(
        interpretacion
    ):
        avisos = avisos + (AVISO_FILTRO_CONCENTRACION_PREVALECE,)
    return ResultadoBusquedaV2(
        consulta=consulta,
        interpretacion=interpretacion,
        items=tuple(ordenar(items)),
        total=len(items),
        excluidos_por_filtros=sum(motivos.values()),
        motivos_exclusion=tuple(sorted(motivos.items())),
        avisos=avisos,
    )


# ---------------------------------------------------------------------------
# Recuperación
# ---------------------------------------------------------------------------


def _recuperar(
    tokens_union: set[str],
    provincia=None,
    municipio=None,
) -> list[Medicamento]:
    """Candidatos activos por nombre, alias activos o principios activos.

    Una sola consulta con OR por token cubre todas las variantes del parser:
    la recuperación es intencionalmente amplia; la clasificación decide el
    nivel exacto y descarta lo que no corresponda. El ámbito territorial no
    reduce el catálogo: solo acota los inventarios cargados.
    """
    condiciones = Q()
    for token in sorted(tokens_union):
        condiciones |= Q(nombre_normalizado__icontains=token)
        condiciones |= Q(
            alias__nombre_normalizado__icontains=token, alias__activo=True
        )
        condiciones |= Q(principios_activos__nombre_normalizado__icontains=token)
    return list(
        Medicamento.objects.filter(activo=True)
        .filter(condiciones)
        .distinct()
        .prefetch_related(
            Prefetch(
                "principios_detalle",
                queryset=MedicamentoPrincipio.objects.select_related(
                    "principio_activo"
                ),
            ),
            Prefetch(
                "alias",
                queryset=AliasMedicamento.objects.filter(activo=True),
            ),
            Prefetch(
                "inventarios",
                queryset=_inventarios_publicos(provincia, municipio),
            ),
        )
    )


def _inventarios_publicos(provincia=None, municipio=None):
    """Inventarios de farmacias activas del ámbito, semántica pública de V1.

    Los filtros territoriales acotan los inventarios considerados, no el
    catálogo: la ausencia de registro no se convierte en cantidad cero.
    """
    consultas = Inventario.objects.filter(
        farmacia__estado=Farmacia.Estado.ACTIVA
    ).select_related("farmacia__municipio__provincia")
    if provincia is not None:
        consultas = consultas.filter(farmacia__municipio__provincia=provincia)
    if municipio is not None:
        consultas = consultas.filter(farmacia__municipio=municipio)
    return consultas.order_by(
        "farmacia__municipio__provincia__nombre",
        "farmacia__municipio__nombre",
        "farmacia__nombre",
    )


def _alias_compartidos(medicamentos, tokens_union: set[str]) -> dict[str, int]:
    """Número de medicamentos que comparten cada alias relevante.

    Una sola consulta agregada evita el N+1 y permite etiquetar
    ``ALIAS_COMPARTIDO`` sin seleccionar arbitrariamente un medicamento.
    """
    claves = set()
    for medicamento in medicamentos:
        for alias in medicamento.alias.all():
            if any(token in alias.nombre_normalizado for token in tokens_union):
                claves.add(alias.nombre_normalizado)
    return _alias_compartidos_por_claves(claves)


def _alias_compartidos_por_claves(claves) -> dict[str, int]:
    """Número de medicamentos que comparten cada alias activo (1 consulta)."""
    if not claves:
        return {}
    filas = (
        AliasMedicamento.objects.filter(
            activo=True, nombre_normalizado__in=claves
        )
        .values("nombre_normalizado")
        .annotate(total=Count("medicamento", distinct=True))
    )
    return {fila["nombre_normalizado"]: fila["total"] for fila in filas}


# ---------------------------------------------------------------------------
# Contexto de clasificación
# ---------------------------------------------------------------------------


def _candidato(medicamento: Medicamento, compartidos: dict[str, int]) -> Candidato:
    relaciones = list(medicamento.principios_detalle.all())
    inventarios = _inventarios_de(medicamento)
    concentracion_catalogo = interpretar(
        medicamento.concentracion
    ).variante_principal.concentracion
    publico = MedicamentoPublicoV2(
        id=medicamento.pk,
        nombre=medicamento.nombre,
        nombre_normalizado=medicamento.nombre_normalizado,
        concentracion=medicamento.concentracion,
        concentracion_canonica=concentracion_canonica(
            medicamento.concentracion, concentracion_catalogo
        ),
        forma_farmaceutica=medicamento.forma_farmaceutica,
        presentacion_comercial=medicamento.presentacion_comercial,
        contenido_envase=medicamento.contenido_envase,
        principios=tuple(
            relacion.principio_activo.nombre for relacion in relaciones
        ),
        inventarios=inventarios,
        estado_existencias=_estado_existencias(inventarios),
    )
    aliases = tuple(
        AliasCandidato(
            clave=alias.nombre_normalizado,
            nombre=alias.nombre,
            tipo=alias.tipo,
            es_comercial=alias.tipo == AliasMedicamento.TipoAlias.COMERCIAL,
            tokens=tokenizar(alias.nombre_normalizado),
        )
        for alias in medicamento.alias.all()
    )
    tokens_principios = frozenset().union(
        *(
            tokenizar(relacion.principio_activo.nombre_normalizado)
            for relacion in relaciones
        )
    ) if relaciones else frozenset()
    return Candidato(
        medicamento=publico,
        tokens_nombre=tokenizar(medicamento.nombre_normalizado),
        aliases=aliases,
        tokens_principios=tokens_principios,
        concentracion_catalogo=concentracion_catalogo,
        alias_compartidos=compartidos,
    )


def _inventarios_de(medicamento: Medicamento) -> tuple[DisponibilidadPublica, ...]:
    filas = sorted(
        medicamento.inventarios.all(),
        key=lambda inventario: (
            inventario.farmacia.municipio.provincia.nombre,
            inventario.farmacia.municipio.nombre,
            inventario.farmacia.nombre,
        ),
    )
    return tuple(
        DisponibilidadPublica(
            farmacia=inventario.farmacia.nombre,
            municipio=inventario.farmacia.municipio.nombre,
            provincia=inventario.farmacia.municipio.provincia.nombre,
            cantidad=inventario.cantidad,
            fecha_actualizacion=inventario.fecha_actualizacion,
        )
        for inventario in filas
    )


def _estado_existencias(inventarios: tuple[DisponibilidadPublica, ...]) -> str:
    """Los tres estados no se mezclan (semántica intacta de V1)."""
    if any(inventario.cantidad > 0 for inventario in inventarios):
        return EstadoExistencias.CON_EXISTENCIAS.value
    if inventarios:
        return EstadoExistencias.AGOTADO.value
    return EstadoExistencias.SIN_INFORMACION.value


# ---------------------------------------------------------------------------
# Clasificación con deduplicación por variantes
# ---------------------------------------------------------------------------


def _clasificar_y_deduplicar(variantes, candidatos) -> list[ItemResultado]:
    """Clasifica con cada variante y deduplica conservando la procedencia.

    Un medicamento aparece una sola vez aunque lo hayan recuperado varias
    variantes o varias vías. Cuando dos variantes lo clasifican, se conserva
    la de identidad literal (la de origen con mayor prioridad) y se añade la
    etiqueta ``AMBIGUEDAD_NUMERICA``: nunca se selecciona arbitrariamente ni
    se pierde el origen.
    """
    por_medicamento: dict[int, list] = {}
    for indice, variante in enumerate(variantes):
        for candidato in candidatos:
            item = clasificar(variante, candidato)
            if item is None:
                continue
            previo = por_medicamento.get(item.medicamento.id)
            if previo is None:
                por_medicamento[item.medicamento.id] = [item, {indice}]
                continue
            previo[1].add(indice)
            if _PRIORIDAD_ORIGEN[
                item.origen_interpretacion
            ] < _PRIORIDAD_ORIGEN[previo[0].origen_interpretacion]:
                previo[0] = item

    items: list[ItemResultado] = []
    for item, indices in por_medicamento.values():
        if (
            len(indices) > 1
            and EtiquetaCoincidencia.AMBIGUEDAD_NUMERICA not in item.etiquetas
        ):
            item = replace(
                item,
                etiquetas=item.etiquetas
                + (EtiquetaCoincidencia.AMBIGUEDAD_NUMERICA,),
            )
        items.append(item)
    return items


# ---------------------------------------------------------------------------
# Filtros explícitos (etapa D)
# ---------------------------------------------------------------------------


def _componentes_filtro_concentracion(texto):
    """Valida el filtro explícito de concentración y lo canoniza.

    Exige una concentración interpretada con unidad en cada componente: un
    número sin unidad no puede verificarse contra el catálogo. Devuelve
    ``None`` cuando no se pide filtro (texto vacío).
    """
    if texto is None:
        return None
    texto = texto.strip()
    if not texto:
        return None
    filtro = interpretar(texto).variante_principal.concentracion
    if (
        filtro.estado is not EstadoConcentracion.INTERPRETADA
        or not filtro.componentes
    ):
        raise ValidationError(
            "El filtro de concentración no es válido: indique una "
            "concentración con unidad (por ejemplo, 500 mg)."
        )
    if any(componente.unidad is None for componente in filtro.componentes):
        raise ValidationError(
            "El filtro de concentración requiere la unidad: un número sin "
            "unidad no puede verificarse contra el catálogo."
        )
    return componentes_canonicos(filtro)


def _consulta_indica_concentracion(interpretacion) -> bool:
    return any(
        variante.concentracion.estado is not EstadoConcentracion.NO_INDICADA
        for variante in interpretacion.variantes
    )


_NOTA_FILTRO_CONCENTRACION = {
    EstadoFiltroConcentracion.PARCIAL: (
        "El filtro de concentración se cumple parcialmente (catálogo: "
        "{catalogo})."
    ),
    EstadoFiltroConcentracion.NO_VERIFICABLE: (
        "La concentración del catálogo no se pudo verificar frente al filtro "
        "de concentración."
    ),
}


def _con_estado_concentracion(item, estado, candidato):
    """Fija el estado del filtro y añade la nota explicativa al motivo."""
    item = replace(item, concentracion_filtro=estado)
    nota = _NOTA_FILTRO_CONCENTRACION.get(estado)
    if nota:
        item = replace(
            item,
            motivo=f"{item.motivo} {nota.format(catalogo=candidato.medicamento.concentracion)}",
        )
    return item


def _aplicar_filtros(
    items,
    candidatos_por_id,
    componentes_filtro,
    incluir_parciales,
    forma_filtro,
):
    """Aplica los filtros explícitos mediante AND, antes del ordenamiento.

    Un candidato excluido por un filtro no llega al ordenamiento: ningún
    nivel de coincidencia compensa el incumplimiento. Los filtros
    territoriales no excluyen candidatos: acotan las existencias cargadas.
    Devuelve (items que cumplen, Counter de motivos de exclusión).
    """
    items_finales = []
    motivos: Counter = Counter()
    for item in items:
        candidato = candidatos_por_id[item.medicamento.id]
        nuevo = item
        if componentes_filtro is not None:
            estado, motivo = evaluar_filtro_concentracion(
                componentes_filtro, candidato.concentracion_catalogo
            )
            if estado is None:
                motivos[motivo] += 1
                continue
            if (
                estado is EstadoFiltroConcentracion.PARCIAL
                and not incluir_parciales
            ):
                motivos[motivo] += 1
                continue
            if (
                estado is EstadoFiltroConcentracion.NO_VERIFICABLE
                and not incluir_parciales
            ):
                motivos[motivo] += 1
                continue
            nuevo = _con_estado_concentracion(nuevo, estado, candidato)
        if forma_filtro is not None:
            cumple, motivo = evaluar_filtro_forma(
                forma_filtro, candidato.medicamento.forma_farmaceutica
            )
            if not cumple:
                motivos[motivo] += 1
                continue
            nuevo = replace(nuevo, forma_filtro=EstadoFiltroForma.CUMPLE)
        items_finales.append(nuevo)
    return items_finales, motivos


# ---------------------------------------------------------------------------
# Búsqueda aproximada (etapa E)
# ---------------------------------------------------------------------------


def _via_aproximada(variantes, provincia, municipio):
    """Vía secundaria: RapidFuzz solo cuando ninguna coincidencia
    estructural sobrevivió a la clasificación.

    Compara la identidad base de la consulta (la variante con menos tokens:
    sin el número ambiguo) contra nombres, alias activos y principios
    activos; nunca crea alias, nunca modifica el catálogo, nunca atribuye
    concentraciones y jamás produce niveles superiores a ``APROXIMADA``.
    Devuelve (items, candidatos por id) para que los filtros de la etapa D
    se apliquen igual que en la vía estructural.
    """
    base = min(variantes, key=lambda variante: len(variante.terminos_identidad))
    if not habilitar_fuzzy(base.terminos_identidad):
        return [], {}
    pool = _pool_fuzzy()
    coincidencias = _puntuar_pool(" ".join(base.terminos_identidad), pool)
    if not coincidencias:
        return [], {}
    claves = {
        coincidencia["alias"]["clave"]
        for coincidencia in coincidencias
        if coincidencia["alias"] is not None
    }
    compartidos = _alias_compartidos_por_claves(claves)
    ids = [coincidencia["med"]["id"] for coincidencia in coincidencias]
    inventarios = _inventarios_de_ids(ids, provincia, municipio)
    items = []
    candidatos_por_id = {}
    for coincidencia in coincidencias:
        candidato = _candidato_aproximado(coincidencia, inventarios, compartidos)
        item = clasificar_aproximada(
            base,
            candidato,
            coincidencia["puntuacion"],
            alias=_alias_candidato_de(coincidencia, candidato),
        )
        if item is None:
            continue
        items.append(item)
        candidatos_por_id[item.medicamento.id] = candidato
    return items, candidatos_por_id


def _pool_fuzzy():
    """Pool ligero (``values_list``): solo los campos necesarios para puntuar.

    Tres consultas con las columnas mínimas; no se cargan instancias
    completas ni inventarios (estos se cargan después, solo para los
    ganadores). Alias inactivos quedan excluidos.
    """
    medicamentos = {
        fila[0]: {
            "id": fila[0],
            "nombre": fila[1],
            "clave": fila[2],
            "concentracion": fila[3],
            "forma": fila[4],
            "presentacion_comercial": fila[5],
            "contenido_envase": fila[6],
            "aliases": [],
            "principios": [],
        }
        for fila in Medicamento.objects.filter(activo=True).values_list(
            "id",
            "nombre",
            "nombre_normalizado",
            "concentracion",
            "forma_farmaceutica",
            "presentacion_comercial",
            "contenido_envase",
        )
    }
    for med_id, nombre, clave, tipo in AliasMedicamento.objects.filter(
        activo=True
    ).values_list("medicamento_id", "nombre", "nombre_normalizado", "tipo"):
        if med_id in medicamentos:
            medicamentos[med_id]["aliases"].append(
                {"nombre": nombre, "clave": clave, "tipo": tipo}
            )
    for med_id, nombre, clave in (
        MedicamentoPrincipio.objects.select_related("principio_activo")
        .order_by("medicamento_id", "orden", "pk")
        .values_list(
            "medicamento_id",
            "principio_activo__nombre",
            "principio_activo__nombre_normalizado",
        )
    ):
        if med_id in medicamentos:
            medicamentos[med_id]["principios"].append(
                {"nombre": nombre, "clave": clave}
            )
    return medicamentos


def _puntuar_pool(texto_consulta, pool):
    """Mejor similitud de la consulta por medicamento, sobre el pool.

    Fuentes evaluadas por medicamento: nombre, alias activos y principios
    activos (todos normalizados; la concentración no participa). Devuelve
    las coincidencias con puntuación ≥ ``UMBRAL_FUZZY``, ordenadas por
    puntuación descendente con desempates deterministas y tope
    ``MAX_RESULTADOS_FUZZY``.
    """
    coincidencias = []
    for medicamento in pool.values():
        mejor = None
        fuentes = [(medicamento["clave"], "nombre", None)]
        fuentes.extend(
            (alias["clave"], "alias", alias)
            for alias in medicamento["aliases"]
        )
        fuentes.extend(
            (principio["clave"], "principio", None)
            for principio in medicamento["principios"]
        )
        for texto, fuente, alias in fuentes:
            if not texto:
                continue
            puntuacion = puntuar_fuzzy(texto_consulta, texto)
            if mejor is None or puntuacion > mejor["puntuacion"]:
                mejor = {
                    "puntuacion": puntuacion,
                    "fuente": fuente,
                    "alias": alias,
                }
        if mejor is not None and mejor["puntuacion"] >= UMBRAL_FUZZY:
            coincidencias.append({"med": medicamento, **mejor})
    coincidencias.sort(
        key=lambda coincidencia: (
            -coincidencia["puntuacion"],
            coincidencia["med"]["clave"],
            coincidencia["med"]["id"],
        )
    )
    return coincidencias[:MAX_RESULTADOS_FUZZY]


def _inventarios_de_ids(ids, provincia, municipio):
    """Inventarios públicos de los candidatos aproximados (1 consulta)."""
    if not ids:
        return {}
    por_medicamento = {}
    for inventario in _inventarios_publicos(
        provincia, municipio
    ).filter(medicamento_id__in=ids):
        por_medicamento.setdefault(inventario.medicamento_id, []).append(
            inventario
        )
    resultado = {}
    for med_id, filas in por_medicamento.items():
        ordenadas = sorted(
            filas,
            key=lambda inventario: (
                inventario.farmacia.municipio.provincia.nombre,
                inventario.farmacia.municipio.nombre,
                inventario.farmacia.nombre,
            ),
        )
        resultado[med_id] = tuple(
            DisponibilidadPublica(
                farmacia=inventario.farmacia.nombre,
                municipio=inventario.farmacia.municipio.nombre,
                provincia=inventario.farmacia.municipio.provincia.nombre,
                cantidad=inventario.cantidad,
                fecha_actualizacion=inventario.fecha_actualizacion,
            )
            for inventario in ordenadas
        )
    return resultado


def _alias_candidato_de(coincidencia, candidato):
    if coincidencia["fuente"] != "alias":
        return None
    clave = coincidencia["alias"]["clave"]
    for alias in candidato.aliases:
        if alias.clave == clave:
            return alias
    return None


def _candidato_aproximado(coincidencia, inventarios, compartidos):
    """Candidato clasificable construido desde las filas ligeras del pool."""
    medicamento = coincidencia["med"]
    concentracion_catalogo = interpretar(
        medicamento["concentracion"]
    ).variante_principal.concentracion
    aliases = tuple(
        AliasCandidato(
            clave=alias["clave"],
            nombre=alias["nombre"],
            tipo=alias["tipo"],
            es_comercial=alias["tipo"] == AliasMedicamento.TipoAlias.COMERCIAL,
            tokens=tokenizar(alias["clave"]),
        )
        for alias in medicamento["aliases"]
    )
    tokens_principios = (
        frozenset().union(
            *(
                tokenizar(principio["clave"])
                for principio in medicamento["principios"]
            )
        )
        if medicamento["principios"]
        else frozenset()
    )
    inventarios_del_medicamento = inventarios.get(medicamento["id"], ())
    publico = MedicamentoPublicoV2(
        id=medicamento["id"],
        nombre=medicamento["nombre"],
        nombre_normalizado=medicamento["clave"],
        concentracion=medicamento["concentracion"],
        concentracion_canonica=concentracion_canonica(
            medicamento["concentracion"], concentracion_catalogo
        ),
        forma_farmaceutica=medicamento["forma"],
        presentacion_comercial=medicamento["presentacion_comercial"],
        contenido_envase=medicamento["contenido_envase"],
        principios=tuple(
            principio["nombre"] for principio in medicamento["principios"]
        ),
        inventarios=inventarios_del_medicamento,
        estado_existencias=_estado_existencias(inventarios_del_medicamento),
    )
    return Candidato(
        medicamento=publico,
        tokens_nombre=tokenizar(medicamento["clave"]),
        aliases=aliases,
        tokens_principios=tokens_principios,
        concentracion_catalogo=concentracion_catalogo,
        alias_compartidos=compartidos,
    )


def _sin_items(consulta, interpretacion) -> ResultadoBusquedaV2:
    """Consulta sin identidad buscable: vacío y con avisos, sin consultar."""
    return ResultadoBusquedaV2(
        consulta=consulta,
        interpretacion=interpretacion,
        items=(),
        total=0,
        excluidos_por_filtros=0,
        motivos_exclusion=(),
        avisos=interpretacion.avisos,
    )
