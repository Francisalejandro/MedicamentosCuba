"""Clasificación pura de candidatos del Buscador V2 (Etapa C).

Recibe candidatos ya recuperados (con su contexto precalculado) y una
interpretación de consulta del parser de la Etapa A, y devuelve items
clasificados con su orden definitivo. **No importa Django ni accede a la base
de datos**: toda la información llega en ``Candidato``.

Reglas de identidad (R-ORDEN)
-----------------------------
- La identidad se compara como **conjuntos de tokens normalizados**; el orden
  de las palabras no altera la identidad.
- ``EXACTA`` = identidad exacta: el conjunto de tokens de la consulta coincide
  con el nombre, un alias registrado o el conjunto completo de principios
  activos. No depende de la concentración ni de la presentación.
- La concentración y la forma nunca cambian el nivel: solo alimentan estados,
  etiquetas y criterios de orden dentro del mismo nivel.
- Buscar un solo componente de un medicamento combinado nunca produce
  ``EXACTA``: la vía real de coincidencia decide entre ``NOMBRE_PARCIAL``
  (el token forma parte del nombre del producto) y ``POR_PRINCIPIO`` (el
  token solo casa vía principios activos).

Filtros explícitos (etapa D)
----------------------------
Este módulo aporta los evaluadores puros de los filtros explícitos:
``evaluar_filtro_concentracion`` (igualdad canónica del conjunto completo;
parcial solo incluible con ``incluir_parciales``) y ``evaluar_filtro_forma``
(igualdad normalizada, sin diccionario de equivalencias). Su aplicación, la
combinación AND y el conteo de exclusiones viven en el servicio: ningún
filtro altera el nivel de identidad ni el orden de prioridades.

Búsqueda aproximada (etapa E)
-----------------------------
``puntuar_fuzzy`` calcula la similitud (0–100) con ``fuzz.ratio`` de
RapidFuzz y ``clasificar_aproximada`` construye items ``APROXIMADA`` con
``valor_fuzzy``. El servicio solo la invoca cuando la recuperación
estructural no devolvió candidatos: nunca degrada una coincidencia exacta,
nunca crea alias ni modifica el catálogo, y las reglas de concentración de
la etapa D se aplican igual.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from rapidfuzz import fuzz

from .contrato import (
    CoincidenciaConcentracionTexto,
    EtiquetaCoincidencia,
    EstadoFiltroConcentracion,
    EstadoFiltroForma,
    EstadoFormaTexto,
    ItemResultado,
    NivelCoincidencia,
    ViaCoincidencia,
)
from apps.medicines.normalizacion import normalizar_nombre

from .interpretacion import (
    ConcentracionInterpretada,
    ConsultaInterpretada,
    EstadoConcentracion,
    OrigenInterpretacionNumerica,
)

# Motivos de exclusión por filtros (agregados en ResultadoBusquedaV2).
MOTIVO_CONCENTRACION_DISTINTA = "concentracion_distinta"
MOTIVO_CONCENTRACION_NO_VERIFICABLE = "concentracion_no_verificable"
MOTIVO_CONCENTRACION_PARCIAL_NO_PERMITIDA = (
    "concentracion_parcial_no_permitida"
)
MOTIVO_FORMA_DISTINTA = "forma_distinta"
MOTIVO_FORMA_NO_VERIFICABLE = "forma_no_verificable"

# Búsqueda aproximada (etapa E): RapidFuzz, umbral de precisión y límites.
UMBRAL_FUZZY = 85.0
_LONGITUD_MINIMA_FUZZY = 4
MAX_RESULTADOS_FUZZY = 10

__all__ = [
    "AliasCandidato",
    "Candidato",
    "tokenizar",
    "jaccard",
    "clasificar",
    "clave_orden",
    "ordenar",
    "concentracion_canonica",
    "componentes_canonicos",
    "evaluar_filtro_concentracion",
    "evaluar_filtro_forma",
    "MOTIVO_CONCENTRACION_DISTINTA",
    "MOTIVO_CONCENTRACION_NO_VERIFICABLE",
    "MOTIVO_CONCENTRACION_PARCIAL_NO_PERMITIDA",
    "MOTIVO_FORMA_DISTINTA",
    "MOTIVO_FORMA_NO_VERIFICABLE",
    "UMBRAL_FUZZY",
    "MAX_RESULTADOS_FUZZY",
    "puntuar_fuzzy",
    "habilitar_fuzzy",
    "clasificar_aproximada",
]

_TOKEN_RE = re.compile(r"[a-zñ0-9]+")
_FRAGMENTO_MINIMO = 2


# ---------------------------------------------------------------------------
# Contexto del candidato (precalculado por el servicio, sin Django)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class AliasCandidato:
    """Un alias activo del candidato, ya tokenizado."""

    clave: str
    nombre: str
    tipo: str
    es_comercial: bool
    tokens: frozenset[str]


@dataclass(frozen=True)
class Candidato:
    """Contexto de un medicamento candidato, listo para clasificar."""

    medicamento: "MedicamentoPublicoV2"  # noqa: F821 (contrato, evita ciclo)
    tokens_nombre: frozenset[str]
    aliases: tuple[AliasCandidato, ...]
    tokens_principios: frozenset[str]
    concentracion_catalogo: ConcentracionInterpretada
    alias_compartidos: dict[str, int]


# ---------------------------------------------------------------------------
# Tokens y completitud
# ---------------------------------------------------------------------------


def tokenizar(texto: str) -> frozenset[str]:
    """Conjunto de tokens alfanuméricos de un texto ya normalizado.

    Los tokens unidos letra+dígito (``b12``, ``q10``) se conservan completos:
    son identidades protegidas.
    """
    return frozenset(_TOKEN_RE.findall(texto))


def jaccard(a: frozenset[str], b: frozenset[str]) -> float:
    """|A ∩ B| / |A ∪ B|: cobertura de identidad, sin concentración ni forma."""
    if not a and not b:
        return 0.0
    union = len(a | b)
    if union == 0:
        return 0.0
    return len(a & b) / union


def concentracion_canonica(
    texto: str, concentracion: ConcentracionInterpretada
) -> str:
    """Forma canónica y determinista de la concentración del catálogo.

    Se usa solo como desempate de ordenamiento: decimales con punto, unidades
    canónicas, componentes en el orden declarado. Si el catálogo no se pudo
    interpretar, se devuelve el texto normalizado.
    """
    if concentracion.estado is EstadoConcentracion.INTERPRETADA and (
        concentracion.componentes
    ):
        partes = []
        for componente in concentracion.componentes:
            valor = str(componente.valor_canonico)
            partes.append(
                f"{valor} {componente.unidad}" if componente.unidad else valor
            )
        return " + ".join(partes)
    return _TOKEN_RE.sub(" ", texto.lower()).strip()


# ---------------------------------------------------------------------------
# Rutas de coincidencia de identidad
# ---------------------------------------------------------------------------


def _resolver_coincidencia(
    terminos: frozenset[str], candidato: Candidato
) -> tuple[ViaCoincidencia, NivelCoincidencia, frozenset[str], "AliasCandidato | None", list[EtiquetaCoincidencia]] | None:
    """Determina la vía real de coincidencia y el nivel de identidad.

    Orden de evaluación: identidad completa por nombre, por alias y por
    principios; después subconjunto por nombre, alias y principios; por
    último coincidencia parcial por fragmento. La primera ruta que aplica
    gana: es la vía real por la que la consulta identificó al medicamento.
    """
    nombre = candidato.tokens_nombre

    if terminos == nombre:
        return (ViaCoincidencia.NOMBRE, NivelCoincidencia.EXACTA, nombre, None, [])

    for alias in candidato.aliases:
        if terminos == alias.tokens:
            etiquetas = _etiquetas_alias(alias, candidato)
            return (
                ViaCoincidencia.ALIAS,
                NivelCoincidencia.EXACTA,
                alias.tokens,
                alias,
                etiquetas,
            )

    if candidato.tokens_principios and terminos == candidato.tokens_principios:
        return (
            ViaCoincidencia.PRINCIPIO,
            NivelCoincidencia.EXACTA,
            candidato.tokens_principios,
            None,
            [],
        )

    if terminos < nombre:
        return (
            ViaCoincidencia.NOMBRE,
            NivelCoincidencia.NOMBRE_PARCIAL,
            nombre,
            None,
            [EtiquetaCoincidencia.CONTIENE_ADICIONALES],
        )

    for alias in candidato.aliases:
        if terminos < alias.tokens:
            etiquetas = [EtiquetaCoincidencia.CONTIENE_ADICIONALES]
            etiquetas.extend(_etiquetas_alias(alias, candidato))
            return (
                ViaCoincidencia.ALIAS,
                NivelCoincidencia.NOMBRE_PARCIAL,
                alias.tokens,
                alias,
                etiquetas,
            )

    if candidato.tokens_principios and terminos < candidato.tokens_principios:
        return (
            ViaCoincidencia.PRINCIPIO,
            NivelCoincidencia.POR_PRINCIPIO,
            candidato.tokens_principios,
            None,
            [EtiquetaCoincidencia.CONTIENE_ADICIONALES],
        )

    identidad_fragmento = _todos_los_tokens(candidato)
    if _coincide_por_fragmento(terminos, identidad_fragmento):
        identidad = _mejor_identidad_por_cobertura(terminos, candidato)
        return (
            ViaCoincidencia.TOKEN_PARCIAL,
            NivelCoincidencia.PARCIAL,
            identidad,
            None,
            [],
        )

    return None


def _todos_los_tokens(candidato: Candidato) -> frozenset[str]:
    todos = set(candidato.tokens_nombre) | set(candidato.tokens_principios)
    for alias in candidato.aliases:
        todos |= alias.tokens
    return frozenset(todos)


def _coincide_por_fragmento(
    terminos: frozenset[str], identidad: frozenset[str]
) -> bool:
    """Coincidencia substring/prefijo con guarda mínima de 2 caracteres."""
    for termino in terminos:
        if len(termino) < _FRAGMENTO_MINIMO:
            continue
        for token in identidad:
            if termino != token and (termino in token or token in termino):
                return True
    return False


def _mejor_identidad_por_cobertura(
    terminos: frozenset[str], candidato: Candidato
) -> frozenset[str]:
    """Conjunto de identidad con mayor cobertura (desempate: nombre primero)."""
    candidatas: list[frozenset[str]] = [candidato.tokens_nombre]
    candidatas.extend(alias.tokens for alias in candidato.aliases)
    if candidato.tokens_principios:
        candidatas.append(candidato.tokens_principios)
    mejor = candidato.tokens_nombre
    mejor_valor = -1.0
    for tokens in candidatas:
        valor = jaccard(terminos, tokens)
        if valor > mejor_valor:
            mejor_valor = valor
            mejor = tokens
    return mejor


def _etiquetas_alias(
    alias: AliasCandidato, candidato: Candidato
) -> list[EtiquetaCoincidencia]:
    etiquetas: list[EtiquetaCoincidencia] = []
    if alias.es_comercial:
        etiquetas.append(EtiquetaCoincidencia.ALIAS_COMERCIAL)
    if candidato.alias_compartidos.get(alias.clave, 1) > 1:
        etiquetas.append(EtiquetaCoincidencia.ALIAS_COMPARTIDO)
    return etiquetas


# ---------------------------------------------------------------------------
# Concentración escrita en la consulta frente al catálogo
# ---------------------------------------------------------------------------


_UNIDAD_BASE = {"mg": "mg", "g": "mg", "mcg": "mg", "ml": "ml", "l": "ml"}


def componentes_canonicos(
    concentracion: ConcentracionInterpretada,
) -> frozenset:
    """Conjunto canónico (valor, unidad base) de los componentes declarados.

    La comparación usa la **unidad base de la familia** (masa→mg, volumen→ml)
    con el valor ya convertido: así «1 g» y «1000 mg» producen el mismo
    par (1000, mg) y las conversiones seguras g↔mg, mcg↔mg y l↔ml valen en
    ambas direcciones. Los porcentajes y las unidades internacionales se
    comparan sin conversión, con su propia unidad.
    """
    componentes = frozenset()
    if concentracion is not None:
        componentes = frozenset(
            (
                componente.valor_canonico,
                _UNIDAD_BASE.get(componente.unidad, componente.unidad),
            )
            for componente in concentracion.componentes
        )
    return componentes


def _etiquetas_componentes_combinados(candidato: Candidato) -> tuple[EtiquetaCoincidencia, ...]:
    """Etiqueta de mapeo cuando la concentración del catálogo es combinada.

    Solo aplica si el catálogo declara varios componentes **y** el medicamento
    tiene varios principios activos: en ese caso el catálogo no indica a qué
    principio corresponde cada componente. Un medicamento de un solo principio
    con masa y volumen (p. ej. 250 mg/10 ml) no es una combinación: es una
    concentración más específica.
    """
    if candidato.concentracion_catalogo.componentes and len(
        candidato.concentracion_catalogo.componentes
    ) > 1 and len(candidato.medicamento.principios) > 1:
        return (EtiquetaCoincidencia.CONCENTRACION_COMPONENTES_SIN_MAPEO,)
    return ()


def _evaluar_concentracion(
    variante: ConsultaInterpretada, candidato: Candidato
) -> tuple[CoincidenciaConcentracionTexto, tuple[EtiquetaCoincidencia, ...]]:
    """Coincidencia de la concentración indicada; nunca altera el nivel."""
    consulta = variante.concentracion
    if consulta.estado is EstadoConcentracion.NO_INDICADA:
        return (CoincidenciaConcentracionTexto.NO_APLICA, ())

    catalogo = candidato.concentracion_catalogo
    if catalogo.estado is not EstadoConcentracion.INTERPRETADA:
        return (
            CoincidenciaConcentracionTexto.CATALOGO_NO_VERIFICABLE,
            (EtiquetaCoincidencia.CATALOGO_CONCENTRACION_NO_INTERPRETABLE,),
        )

    if consulta.estado is EstadoConcentracion.NO_INTERPRETABLE:
        return (
            CoincidenciaConcentracionTexto.TEXTO_NO_INTERPRETABLE,
            (EtiquetaCoincidencia.CONCENTRACION_TEXTO_NO_INTERPRETABLE,),
        )

    if consulta.estado is EstadoConcentracion.NUMERICA_SIN_UNIDAD:
        numero = consulta.componentes[0].valor
        valores = {componente.valor for componente in catalogo.componentes}
        etiquetas = _etiquetas_componentes_combinados(candidato)
        if numero in valores:
            return (
                CoincidenciaConcentracionTexto.SIN_UNIDAD_COINCIDE,
                (EtiquetaCoincidencia.NUMERO_SIN_UNIDAD,) + etiquetas,
            )
        return (
            CoincidenciaConcentracionTexto.SIN_UNIDAD_SIN_COINCIDENCIA,
            (EtiquetaCoincidencia.NUMERO_SIN_COINCIDENCIA,) + etiquetas,
        )

    # INTERPRETADA: comparación de conjuntos canónicos (valor, unidad).
    consulta_componentes = componentes_canonicos(consulta)
    catalogo_componentes = componentes_canonicos(catalogo)
    if consulta_componentes == catalogo_componentes:
        return (CoincidenciaConcentracionTexto.COINCIDE_TOTAL, ())
    if consulta_componentes < catalogo_componentes:
        if len(catalogo_componentes) > 1 and len(candidato.medicamento.principios) > 1:
            etiqueta = EtiquetaCoincidencia.CONCENTRACION_COMPONENTES_SIN_MAPEO
        else:
            etiqueta = (
                EtiquetaCoincidencia.CONCENTRACION_MAS_ESPECIFICA_EN_CATALOGO
            )
        return (CoincidenciaConcentracionTexto.COINCIDE_PARCIAL, (etiqueta,))
    return (
        CoincidenciaConcentracionTexto.NO_COINCIDE,
        (EtiquetaCoincidencia.CONCENTRACION_DISTINTA,),
    )


def evaluar_filtro_concentracion(
    componentes_filtro: frozenset,
    catalogo: ConcentracionInterpretada,
) -> tuple[EstadoFiltroConcentracion | None, str | None]:
    """Cumplimiento del filtro explícito de concentración (etapa D).

    Devuelve el estado del candidato frente al filtro y el motivo de
    exclusión cuando el estado no permite inclusión en modo estricto:

    - ``COMPLETO``: igualdad del conjunto canónico completo (incluye las
      conversiones seguras g↔mg, mcg↔mg y l↔ml).
    - ``PARCIAL``: el filtro es subconjunto propio del catálogo; solo puede
      incluirse con ``incluir_parciales=True``.
    - ``NO_VERIFICABLE``: la concentración del catálogo no se pudo
      interpretar; excluido en modo estricto.
    - ``None``: el conjunto del catálogo no contiene al del filtro
      (concentración distinta: siempre excluido).

    Los componentes combinados jamás se atribuyen a principios activos; no
    existe equivalencia entre 500 mg y 250 mg ni entre porcentajes y masa.
    """
    if catalogo.estado is not EstadoConcentracion.INTERPRETADA:
        return (
            EstadoFiltroConcentracion.NO_VERIFICABLE,
            MOTIVO_CONCENTRACION_NO_VERIFICABLE,
        )
    componentes_catalogo = componentes_canonicos(catalogo)
    if componentes_filtro == componentes_catalogo:
        return (EstadoFiltroConcentracion.COMPLETO, None)
    if componentes_filtro < componentes_catalogo:
        return (
            EstadoFiltroConcentracion.PARCIAL,
            MOTIVO_CONCENTRACION_PARCIAL_NO_PERMITIDA,
        )
    return (None, MOTIVO_CONCENTRACION_DISTINTA)


def evaluar_filtro_forma(
    forma_filtro: str | None, forma_catalogo: str | None
) -> tuple[bool, str | None]:
    """Cumplimiento del filtro explícito de forma farmacéutica (etapa D).

    Comparación por igualdad de la clave normalizada, **sin** diccionario de
    equivalencias: tabletas ≠ comprimidos y «solución inyectable» ≠ «polvo
    liofilizado para solución inyectable». ``presentacion_comercial`` (el
    empaque) no participa. Si el catálogo no tiene forma verificable, el
    candidato no cumple y se excluye cuando el filtro está aplicado; la
    inclusión parcial de forma no existe.
    """
    if forma_filtro is None:
        return (True, None)
    clave_filtro = normalizar_nombre(forma_filtro)
    if not clave_filtro:
        return (True, None)
    if not forma_catalogo or not normalizar_nombre(forma_catalogo):
        return (False, MOTIVO_FORMA_NO_VERIFICABLE)
    if normalizar_nombre(forma_catalogo) == clave_filtro:
        return (True, None)
    return (False, MOTIVO_FORMA_DISTINTA)


_NOTAS_CONCENTRACION = {
    CoincidenciaConcentracionTexto.NO_APLICA: "",
    CoincidenciaConcentracionTexto.COINCIDE_TOTAL: "",
    CoincidenciaConcentracionTexto.COINCIDE_PARCIAL: (
        "La concentración indicada forma parte de la del catálogo ({catalogo})."
    ),
    CoincidenciaConcentracionTexto.SIN_UNIDAD_COINCIDE: (
        "El número sin unidad coincide con la concentración registrada "
        "({catalogo})."
    ),
    CoincidenciaConcentracionTexto.SIN_UNIDAD_SIN_COINCIDENCIA: (
        "El número sin unidad no coincide con la concentración registrada "
        "({catalogo})."
    ),
    CoincidenciaConcentracionTexto.NO_COINCIDE: (
        "La concentración indicada no coincide con la del catálogo ({catalogo})."
    ),
    CoincidenciaConcentracionTexto.CATALOGO_NO_VERIFICABLE: (
        "La concentración del catálogo no se pudo interpretar ({catalogo})."
    ),
    CoincidenciaConcentracionTexto.TEXTO_NO_INTERPRETABLE: (
        "La concentración indicada no se pudo interpretar."
    ),
}


def _motivo(
    nivel: NivelCoincidencia,
    via: ViaCoincidencia,
    alias: "AliasCandidato | None",
    identidad: frozenset[str],
    terminos: frozenset[str],
    coincidencia: CoincidenciaConcentracionTexto,
    candidato: Candidato,
) -> str:
    if nivel is NivelCoincidencia.EXACTA:
        if via is ViaCoincidencia.NOMBRE:
            base = "Coincidencia exacta por nombre."
        elif via is ViaCoincidencia.ALIAS:
            compartido = candidato.alias_compartidos.get(alias.clave, 1) > 1
            base = (
                f"Coincidencia exacta por el alias «{alias.nombre}»"
                + (" (compartido por varios medicamentos)." if compartido else ".")
            )
        else:
            base = (
                "Coincidencia exacta por el conjunto completo de principios "
                "activos."
            )
    elif nivel is NivelCoincidencia.NOMBRE_PARCIAL:
        adicionales = ", ".join(sorted(identidad - terminos))
        if via is ViaCoincidencia.ALIAS:
            base = (
                f"Coincidencia parcial por el alias «{alias.nombre}»; el "
                f"medicamento contiene además: {adicionales}."
            )
        else:
            base = (
                "Coincidencia parcial por nombre; el medicamento contiene "
                f"además: {adicionales}."
            )
    elif nivel is NivelCoincidencia.POR_PRINCIPIO:
        adicionales = ", ".join(sorted(identidad - terminos))
        base = (
            "Coincidencia por principios activos; el medicamento contiene "
            f"además: {adicionales}."
        )
    elif nivel is NivelCoincidencia.PARCIAL:
        base = "Coincidencia parcial por un fragmento del nombre."
    else:
        base = "Coincidencia aproximada."

    nota = _NOTAS_CONCENTRACION[coincidencia]
    if nota:
        catalogo = candidato.medicamento.concentracion
        return f"{base} {nota.format(catalogo=catalogo)}"
    return base


# ---------------------------------------------------------------------------
# Clasificación y orden
# ---------------------------------------------------------------------------


def clasificar(
    variante: ConsultaInterpretada, candidato: Candidato
) -> ItemResultado | None:
    """Clasifica un candidato para una variante de consulta, o ``None``.

    La concentración jamás altera el nivel: alimenta ``concentracion_texto``,
    etiquetas y orden. El filtro de concentración y la forma no existen aún en
    la Etapa C (quedan en ``NO_APLICADO``/``NO_APLICA``) y ``valor_fuzzy`` es
    ``None`` porque la búsqueda aproximada no está autorizada.
    """
    terminos = frozenset(variante.terminos_identidad)
    if not terminos:
        return None

    coincidencia = _resolver_coincidencia(terminos, candidato)
    if coincidencia is None:
        return None
    via, nivel, identidad, alias, etiquetas = coincidencia

    concentracion_texto, etiquetas_concentracion = _evaluar_concentracion(
        variante, candidato
    )
    etiquetas = tuple(etiquetas) + etiquetas_concentracion
    motivo = _motivo(
        nivel, via, alias, identidad, terminos, concentracion_texto, candidato
    )

    return ItemResultado(
        medicamento=candidato.medicamento,
        via=via,
        tipo_alias=alias.tipo if alias is not None else None,
        nivel=nivel,
        origen_interpretacion=variante.origen_interpretacion,
        concentracion_texto=concentracion_texto,
        concentracion_filtro=EstadoFiltroConcentracion.NO_APLICADO,
        forma_texto=EstadoFormaTexto.NO_APLICA,
        forma_filtro=EstadoFiltroForma.NO_APLICADO,
        etiquetas=etiquetas,
        motivo=motivo,
        completitud=jaccard(terminos, identidad),
        valor_fuzzy=None,
    )


ORDEN_NIVEL = {
    NivelCoincidencia.EXACTA: 0,
    NivelCoincidencia.NOMBRE_PARCIAL: 1,
    NivelCoincidencia.POR_PRINCIPIO: 2,
    NivelCoincidencia.PARCIAL: 3,
    NivelCoincidencia.APROXIMADA: 4,
}

ORDEN_FILTRO_CONCENTRACION = {
    EstadoFiltroConcentracion.COMPLETO: 0,
    EstadoFiltroConcentracion.PARCIAL: 1,
    EstadoFiltroConcentracion.NO_VERIFICABLE: 2,
    EstadoFiltroConcentracion.NO_APLICADO: 3,
}

ORDEN_ORIGEN = {
    OrigenInterpretacionNumerica.IDENTIDAD_LITERAL: 0,
    OrigenInterpretacionNumerica.NO_AMBIGUA: 0,
    OrigenInterpretacionNumerica.CONCENTRACION_SIN_UNIDAD: 1,
}

ORDEN_CONCENTRACION_TEXTO = {
    CoincidenciaConcentracionTexto.COINCIDE_TOTAL: 0,
    CoincidenciaConcentracionTexto.COINCIDE_PARCIAL: 1,
    CoincidenciaConcentracionTexto.SIN_UNIDAD_COINCIDE: 2,
    CoincidenciaConcentracionTexto.NO_APLICA: 3,
    CoincidenciaConcentracionTexto.CATALOGO_NO_VERIFICABLE: 4,
    CoincidenciaConcentracionTexto.SIN_UNIDAD_SIN_COINCIDENCIA: 5,
    CoincidenciaConcentracionTexto.NO_COINCIDE: 6,
    CoincidenciaConcentracionTexto.TEXTO_NO_INTERPRETABLE: 7,
}

ORDEN_FORMA_TEXTO = {
    EstadoFormaTexto.COINCIDE: 0,
    EstadoFormaTexto.NO_APLICA: 1,
    EstadoFormaTexto.TEXTO_NO_INTERPRETABLE: 2,
    EstadoFormaTexto.CATALOGO_NO_VERIFICABLE: 3,
    EstadoFormaTexto.DISTINTA: 4,
}

ORDEN_FILTRO_FORMA = {
    EstadoFiltroForma.CUMPLE: 0,
    EstadoFiltroForma.NO_APLICADO: 1,
}


def clave_orden(item: ItemResultado) -> tuple:
    """Clave determinista de 10 componentes (R-ORDEN).

    La identidad manda (1); la concentración y la forma solo ordenan dentro
    del mismo nivel; el ``id`` cierra cualquier empate.
    """
    fuzzy = 0.0
    if (
        item.nivel is NivelCoincidencia.APROXIMADA
        and item.valor_fuzzy is not None
    ):
        fuzzy = -item.valor_fuzzy
    return (
        ORDEN_NIVEL[item.nivel],
        ORDEN_FILTRO_CONCENTRACION[item.concentracion_filtro],
        ORDEN_ORIGEN[item.origen_interpretacion],
        ORDEN_CONCENTRACION_TEXTO[item.concentracion_texto],
        ORDEN_FILTRO_FORMA[item.forma_filtro],
        ORDEN_FORMA_TEXTO[item.forma_texto],
        -item.completitud,
        fuzzy,
        item.medicamento.nombre_normalizado,
        item.medicamento.concentracion_canonica,
        item.medicamento.id,
    )


def ordenar(items: list[ItemResultado]) -> list[ItemResultado]:
    """Ordena con la clave determinista; estable ante entradas repetidas."""
    return sorted(items, key=clave_orden)


# ---------------------------------------------------------------------------
# Búsqueda aproximada (etapa E)
# ---------------------------------------------------------------------------


def puntuar_fuzzy(texto_consulta: str, texto_candidato: str) -> float:
    """Similitud 0–100 entre textos normalizados (fuzz.ratio de RapidFuzz).

    ``fuzz.ratio`` (similitud Indel normalizada, en C) es el algoritmo más
    adecuado para erratas puntuales en nombres de medicamentos: castiga de
    forma uniforme inserciones, omisiones y sustituciones, y no otorga
    ventajas por reordenamientos de palabras largas. La comparación es sobre
    los nombres normalizados; la concentración no participa.
    """
    return float(fuzz.ratio(texto_consulta, texto_candidato))


def habilitar_fuzzy(terminos) -> bool:
    """Guarda de longitud: consultas demasiado cortas no se aproximan.

    Con menos de ``_LONGITUD_MINIMA_FUZZY`` caracteres la similitud textual
    produce falsos positivos; se prefiere devolver vacío.
    """
    return len(" ".join(terminos).strip()) >= _LONGITUD_MINIMA_FUZZY


def clasificar_aproximada(
    variante: ConsultaInterpretada,
    candidato: Candidato,
    puntuacion: float,
    alias: AliasCandidato | None = None,
) -> ItemResultado | None:
    """Item ``APROXIMADA`` por similitud de identidad (etapa E).

    El servicio solo la invoca cuando la recuperación estructural no devolvió
    candidatos, de modo que nunca degrada ni desplaza coincidencias
    estructurales. ``valor_fuzzy`` solo se rellena en este nivel; la
    concentración se evalúa igual que en la clasificación estructural (no
    altera el nivel) y la vía es ``FUZZY``.
    """
    terminos = frozenset(variante.terminos_identidad)
    if not terminos:
        return None
    concentracion_texto, etiquetas_concentracion = _evaluar_concentracion(
        variante, candidato
    )
    etiquetas = [EtiquetaCoincidencia.RESULTADO_APROXIMADO]
    tipo_alias = None
    if alias is not None:
        tipo_alias = alias.tipo
        etiquetas.extend(_etiquetas_alias(alias, candidato))
    etiquetas = tuple(etiquetas) + etiquetas_concentracion
    base = (
        "Coincidencia aproximada: la consulta se parece a "
        f"«{candidato.medicamento.nombre}» (similitud {puntuacion:.0f} %)."
    )
    nota = _NOTAS_CONCENTRACION[concentracion_texto]
    motivo = base
    if nota:
        motivo = (
            f"{base} "
            f"{nota.format(catalogo=candidato.medicamento.concentracion)}"
        )
    identidad = alias.tokens if alias is not None else candidato.tokens_nombre
    return ItemResultado(
        medicamento=candidato.medicamento,
        via=ViaCoincidencia.FUZZY,
        tipo_alias=tipo_alias,
        nivel=NivelCoincidencia.APROXIMADA,
        origen_interpretacion=variante.origen_interpretacion,
        concentracion_texto=concentracion_texto,
        concentracion_filtro=EstadoFiltroConcentracion.NO_APLICADO,
        forma_texto=EstadoFormaTexto.NO_APLICA,
        forma_filtro=EstadoFiltroForma.NO_APLICADO,
        etiquetas=etiquetas,
        motivo=motivo,
        completitud=jaccard(terminos, identidad),
        valor_fuzzy=puntuacion,
    )
