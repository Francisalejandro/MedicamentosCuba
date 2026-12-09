"""Parser e interpretación de consultas del Buscador V2.

Convierte el texto libre de la ciudadanía en una estructura determinista:
términos de identidad, estado de la concentración y, cuando un número sin
unidad puede ser identidad o concentración, dos interpretaciones con su
origen.

Módulo puro de Python: solo usa la normalización del catálogo y el
vocabulario del proyecto; no accede a la base de datos ni al resto del
proyecto.

Reglas clave
------------

- ``NO_INDICADA`` significa que no se identificó una concentración; **no**
  que falten números: ``Omega 3`` contiene un número que pertenece a la
  identidad y la concentración queda en ``NO_INDICADA``.
- Las identidades numéricas protegidas (Omega 3, Vitamina B12, Vitamina D3,
  Coenzima Q10, Vitamina B6, Vitamina B3) jamás se eliminan ni se convierten
  en concentración. La protección es léxica y no depende de que exista una
  coincidencia en el catálogo.
- Un número grande sin unidad admite dos interpretaciones: identidad
  literal y concentración sin unidad. Ambas se devuelven con su origen y la
  información numérica nunca se pierde.
- Las concentraciones combinadas se listan como componentes en el orden
  declarado; jamás se atribuyen a principios activos.
- Los rangos, los formatos numéricos ambiguos (posible separador de miles),
  las unidades desconocidas y los grupos de números sin separador claro
  producen ``NO_INTERPRETABLE`` con motivo visible; nunca un
  ``NO_INDICADA`` silencioso.
"""

from __future__ import annotations

import enum
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from apps.medicines.normalizacion import normalizar_nombre

from . import vocabulario

__all__ = [
    "EstadoConcentracion",
    "OrigenInterpretacionNumerica",
    "ComponenteConcentracion",
    "ConcentracionInterpretada",
    "ConsultaInterpretada",
    "ResultadoInterpretacion",
    "AVISO_AMBIGUEDAD_NUMERICA",
    "AVISO_CONSULTA_SIN_IDENTIDAD",
    "AVISO_CONSULTA_VACIA",
    "AVISO_COMPONENTES_SIN_ATRIBUCION",
    "AVISO_NUMERO_COMO_IDENTIDAD",
    "interpretar",
]


class EstadoConcentracion(enum.Enum):
    """Estado de interpretación de la concentración indicada en la consulta.

    ``NO_INDICADA`` no implica ausencia de números: un número protegido como
    identidad (``Omega 3``) deja la concentración en ``NO_INDICADA``.
    """

    NO_INDICADA = "no_indicada"
    INTERPRETADA = "interpretada"
    NUMERICA_SIN_UNIDAD = "numerica_sin_unidad"
    NO_INTERPRETABLE = "no_interpretable"


class OrigenInterpretacionNumerica(enum.Enum):
    """Origen de la lectura cuando hay números sin unidad."""

    NO_AMBIGUA = "no_ambigua"
    IDENTIDAD_LITERAL = "identidad_literal"
    CONCENTRACION_SIN_UNIDAD = "concentracion_sin_unidad"


AVISO_AMBIGUEDAD_NUMERICA = (
    "La consulta admite dos interpretaciones del número sin unidad: como "
    "parte de la identidad o como concentración; ambas se evalúan."
)
AVISO_CONSULTA_SIN_IDENTIDAD = (
    "La consulta solo contiene números o unidades; no hay un término de "
    "identidad buscable."
)
AVISO_CONSULTA_VACIA = "La consulta está vacía."
AVISO_COMPONENTES_SIN_ATRIBUCION = (
    "La concentración declara varios componentes; no se asignan a principios "
    "activos porque el catálogo no establece esa relación."
)
AVISO_NUMERO_COMO_IDENTIDAD = (
    "El número pequeño sin unidad se conservó como parte de la identidad y "
    "no se interpretó como concentración."
)


# ---------------------------------------------------------------------------
# Contrato público
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ComponenteConcentracion:
    """Componente numérico de una concentración, en el orden declarado.

    ``unidad`` es la unidad canónica (o ``None`` si el número no declaró
    unidad). ``valor_canonico`` aplica las conversiones seguras dentro de la
    familia (masa a mg, volumen a ml); porcentajes y unidades
    internacionales se conservan sin conversión.
    """

    valor: Decimal
    unidad: str | None
    valor_canonico: Decimal
    texto_original: str


@dataclass(frozen=True)
class ConcentracionInterpretada:
    """Resultado de interpretar la parte numérica de una consulta."""

    estado: EstadoConcentracion
    componentes: tuple[ComponenteConcentracion, ...]
    texto_original: str
    motivo: str | None


@dataclass(frozen=True)
class ConsultaInterpretada:
    """Una lectura completa de la consulta.

    Cuando un número sin unidad es ambiguo existen dos lecturas: la literal
    (el número pertenece a la identidad) y la de concentración (el número se
    interpreta como concentración sin unidad). Ambas conservan toda la
    información numérica.
    """

    texto_original: str
    terminos_identidad: tuple[str, ...]
    concentracion: ConcentracionInterpretada
    origen_interpretacion: OrigenInterpretacionNumerica
    avisos: tuple[str, ...] = ()


@dataclass(frozen=True)
class ResultadoInterpretacion:
    """Todas las lecturas posibles de una consulta, en orden de preferencia."""

    texto_original: str
    variantes: tuple[ConsultaInterpretada, ...]
    ambigua: bool

    @property
    def variante_principal(self) -> ConsultaInterpretada:
        """Primera lectura: identidad literal cuando existe ambigüedad."""
        return self.variantes[0]

    @property
    def avisos(self) -> tuple[str, ...]:
        """Avisos únicos de todas las variantes, más el de ambigüedad."""
        return _avisos(
            (AVISO_AMBIGUEDAD_NUMERICA,) if self.ambigua else (),
            *(variante.avisos for variante in self.variantes),
        )


# ---------------------------------------------------------------------------
# Tokenización
# ---------------------------------------------------------------------------

# Un token es un símbolo «%» suelto o una secuencia alfanumérica, admitiendo
# un decimal con coma o punto y un «%» final. «b12», «q10» y «500mg» son
# tokens completos; los separadores (+, /, -) quedan fuera del token.
_TOKEN_RE = re.compile(r"%|[a-zñ0-9]+(?:[.,][0-9]+)?%?")
_NUMERO_CON_SUFIJO_RE = re.compile(r"^(\d+(?:[.,]\d+)?)([a-z%]+)$")
_LETRAS_RE = re.compile(r"^[a-zñ]+$")
_NUMERO_PURO_RE = re.compile(r"^\d+(?:[.,]\d+)?$")
# Formatos ambiguos tipo «1.000» o «0,500»: posible separador de miles.
_NUMERO_MILES_RE = re.compile(r"^\d{1,3}(?:[.,]\d{3})+$")
_NUMERO_SOLO_RE = re.compile(r"^\d+(?:\.\d+)?$")
_SEPARADOR_RANGO_RE = re.compile(r"^(?:[-\u2013\u2014]|a|al|hasta)$")

_TIPO_IDENTIDAD = "identidad"
_TIPO_NUMERO = "numero"
_TIPO_NUMERO_UNIDAD = "numero_unidad"
_TIPO_UNIDAD = "unidad"


@dataclass(frozen=True)
class _Token:
    texto: str
    tipo: str
    unidad: str | None
    inicio: int
    fin: int


@dataclass(frozen=True)
class _Expresion:
    numero: Decimal
    texto_numero: str
    unidad: str | None
    texto_unidad: str | None
    unidad_conocida: bool
    inicio: int
    fin: int


def _preparar_texto(consulta: str) -> str:
    """Normaliza la consulta y aplica los reemplazos previos del vocabulario."""
    texto = normalizar_nombre(consulta)
    for viejo, nuevo in vocabulario.REEMPLAZOS_PREVIOS:
        texto = texto.replace(viejo, nuevo)
    return texto


def _a_decimal(texto: str) -> Decimal:
    """Convierte «0,5» o «0.5» en ``Decimal``; la coma equivale al punto."""
    try:
        return Decimal(texto.replace(",", "."))
    except InvalidOperation:  # defensivo: los tokens ya están validados
        return Decimal("0")


def _clave_decimal(texto: str) -> str:
    """Forma canónica de un número para usarlo como token de identidad."""
    return texto.replace(",", ".")


def _separar_numero_y_sufijo(texto_token: str) -> tuple[Decimal, str, str]:
    coincidencia = _NUMERO_CON_SUFIJO_RE.match(texto_token)
    numero_texto, sufijo = coincidencia.group(1), coincidencia.group(2)
    return _a_decimal(numero_texto), numero_texto, sufijo


def _tokenizar(texto: str) -> tuple[_Token, ...]:
    tokens: list[_Token] = []
    for coincidencia in _TOKEN_RE.finditer(texto):
        texto_token = coincidencia.group(0)
        if texto_token == "%":
            tokens.append(
                _Token(
                    texto=texto_token,
                    tipo=_TIPO_UNIDAD,
                    unidad=vocabulario.UNIDAD_PORCENTAJE,
                    inicio=coincidencia.start(),
                    fin=coincidencia.end(),
                )
            )
            continue
        con_sufijo = _NUMERO_CON_SUFIJO_RE.match(texto_token)
        if con_sufijo is not None:
            unidad = vocabulario.unidad_canonica(con_sufijo.group(2))
            tokens.append(
                _Token(
                    texto=texto_token,
                    tipo=_TIPO_NUMERO_UNIDAD,
                    unidad=unidad,
                    inicio=coincidencia.start(),
                    fin=coincidencia.end(),
                )
            )
            continue
        if _NUMERO_PURO_RE.match(texto_token):
            tokens.append(
                _Token(
                    texto=texto_token,
                    tipo=_TIPO_NUMERO,
                    unidad=None,
                    inicio=coincidencia.start(),
                    fin=coincidencia.end(),
                )
            )
            continue
        tokens.append(
            _Token(
                texto=texto_token,
                tipo=_TIPO_IDENTIDAD,
                unidad=None,
                inicio=coincidencia.start(),
                fin=coincidencia.end(),
            )
        )
    return tuple(tokens)


def _marcar_protegidos(tokens: tuple[_Token, ...]) -> frozenset[int]:
    """Índices de tokens que pertenecen a identidades numéricas protegidas."""
    textos = [token.texto for token in tokens]
    protegidos: set[int] = set()
    total = len(textos)
    for patron in vocabulario.PATRONES_IDENTIDAD_PROTEGIDA:
        largo = len(patron)
        for inicio in range(total - largo + 1):
            if tuple(textos[inicio:inicio + largo]) == patron:
                protegidos.update(range(inicio, inicio + largo))
    return frozenset(protegidos)


def _extraer_expresiones(
    tokens: tuple[_Token, ...], protegidos: frozenset[int]
) -> tuple[tuple[_Expresion, ...], frozenset[int]]:
    """Agrupa números (con o sin unidad adjunta) y las palabras pegadas a ellos.

    Devuelve las expresiones numéricas en orden y los índices de tokens
    consumidos como unidad o como palabra de unidad desconocida (que no son
    identidad).
    """
    expresiones: list[_Expresion] = []
    consumidos: set[int] = set()
    total = len(tokens)
    i = 0
    while i < total:
        token = tokens[i]
        if i in protegidos or token.tipo not in (_TIPO_NUMERO, _TIPO_NUMERO_UNIDAD):
            i += 1
            continue
        if token.tipo == _TIPO_NUMERO_UNIDAD:
            numero, texto_numero, sufijo = _separar_numero_y_sufijo(token.texto)
            expresiones.append(
                _Expresion(
                    numero=numero,
                    texto_numero=texto_numero,
                    unidad=token.unidad,
                    texto_unidad=sufijo,
                    unidad_conocida=token.unidad is not None,
                    inicio=token.inicio,
                    fin=token.fin,
                )
            )
            i += 1
            continue
        # Número puro: la unidad puede ir como token separado («500 mg», «5 %»).
        unidad = None
        texto_unidad = None
        conocida = False
        fin = token.fin
        j = i + 1
        if j < total:
            siguiente = tokens[j]
            if siguiente.tipo in (_TIPO_IDENTIDAD, _TIPO_UNIDAD) and vocabulario.es_unidad(
                siguiente.texto
            ):
                unidad = vocabulario.unidad_canonica(siguiente.texto)
                texto_unidad = siguiente.texto
                conocida = True
                fin = siguiente.fin
                consumidos.add(j)
                j += 1
            elif siguiente.tipo == _TIPO_IDENTIDAD and _LETRAS_RE.match(siguiente.texto):
                # Palabra pegada al número que no es una unidad conocida.
                texto_unidad = siguiente.texto
                fin = siguiente.fin
                consumidos.add(j)
                j += 1
        expresiones.append(
            _Expresion(
                numero=_a_decimal(token.texto),
                texto_numero=token.texto,
                unidad=unidad,
                texto_unidad=texto_unidad,
                unidad_conocida=conocida,
                inicio=token.inicio,
                fin=fin,
            )
        )
        i = j
    return tuple(expresiones), frozenset(consumidos)


# ---------------------------------------------------------------------------
# Identidad
# ---------------------------------------------------------------------------


def _texto_identidad_token(token: _Token) -> str:
    if token.tipo in (_TIPO_NUMERO, _TIPO_NUMERO_UNIDAD):
        return _clave_decimal(token.texto)
    return token.texto


def _identidad_base(
    tokens: tuple[_Token, ...],
    protegidos: frozenset[int],
    consumidos: frozenset[int],
) -> tuple[str, ...]:
    """Tokens de identidad comunes a todas las lecturas, sin duplicados."""
    base: list[str] = []
    for indice, token in enumerate(tokens):
        if indice in protegidos:
            base.append(_texto_identidad_token(token))
        elif indice in consumidos:
            continue
        elif token.tipo == _TIPO_IDENTIDAD:
            base.append(token.texto)
    sin_duplicados: list[str] = []
    for texto in base:
        if texto not in sin_duplicados:
            sin_duplicados.append(texto)
    return tuple(sin_duplicados)


def _depurar_identidad(terminos: tuple[str, ...]) -> tuple[tuple[str, ...], bool]:
    """Vacía la identidad cuando solo contiene números.

    Devuelve la identidad depurada y un indicador de que la consulta no tiene
    un término de identidad buscable.
    """
    if not terminos:
        return (), True
    if all(_NUMERO_SOLO_RE.match(termino) for termino in terminos):
        return (), True
    return terminos, False


# ---------------------------------------------------------------------------
# Concentración
# ---------------------------------------------------------------------------


def _componente_de_expresion(expresion: _Expresion) -> ComponenteConcentracion:
    factor = vocabulario.FACTOR_A_BASE.get(expresion.unidad)
    if factor is None:
        canonico = expresion.numero
    else:
        canonico = expresion.numero * factor
    if expresion.unidad is None:
        texto = expresion.texto_numero
    elif expresion.texto_unidad and expresion.texto_unidad != expresion.unidad:
        texto = f"{expresion.texto_numero} {expresion.texto_unidad}"
    else:
        texto = f"{expresion.texto_numero} {expresion.unidad}"
    return ComponenteConcentracion(
        valor=expresion.numero,
        unidad=expresion.unidad,
        valor_canonico=canonico,
        texto_original=texto,
    )


def _fragmento_concentracion(texto: str, expresiones: tuple[_Expresion, ...]) -> str:
    inicio = min(expresion.inicio for expresion in expresiones)
    fin = max(expresion.fin for expresion in expresiones)
    return texto[inicio:fin].strip()


def _separadores_entre(texto: str, expresiones: tuple[_Expresion, ...]) -> list[str]:
    separadores = []
    for actual, siguiente in zip(expresiones, expresiones[1:]):
        separadores.append(texto[actual.fin:siguiente.inicio].strip().lower())
    return separadores


def _tipo_separador(fragmento: str) -> str:
    if fragmento == "":
        return "SEPARADO"
    if vocabulario.SEPARADOR_SUMA in fragmento:
        return "SUMA"
    if vocabulario.SEPARADOR_RAZON in fragmento:
        return "RAZON"
    if _SEPARADOR_RANGO_RE.match(fragmento):
        return "RANGO"
    return "OTRO"


def _es_entero_pequeno(numero: Decimal) -> bool:
    return numero == numero.to_integral_value() and 1 <= numero < vocabulario.UMBRAL_NUMERO_GRANDE


def _avisos(*grupos: tuple[str, ...]) -> tuple[str, ...]:
    unicos: list[str] = []
    for grupo in grupos:
        for aviso in grupo:
            if aviso not in unicos:
                unicos.append(aviso)
    return tuple(unicos)


# ---------------------------------------------------------------------------
# Interpretación
# ---------------------------------------------------------------------------


def _resultado_simple(
    texto_original: str,
    identidad: tuple[str, ...],
    concentracion: ConcentracionInterpretada,
    avisos: tuple[str, ...],
) -> ResultadoInterpretacion:
    variante = ConsultaInterpretada(
        texto_original=texto_original,
        terminos_identidad=identidad,
        concentracion=concentracion,
        origen_interpretacion=OrigenInterpretacionNumerica.NO_AMBIGUA,
        avisos=tuple(avisos),
    )
    return ResultadoInterpretacion(
        texto_original=texto_original, variantes=(variante,), ambigua=False
    )


def _interpretar_unica(
    texto_original: str,
    base: tuple[str, ...],
    avisos_base: tuple[str, ...],
    fragmento: str,
    expresion: _Expresion,
) -> ResultadoInterpretacion:
    if _NUMERO_MILES_RE.match(expresion.texto_numero):
        return _resultado_simple(
            texto_original,
            base,
            ConcentracionInterpretada(
                estado=EstadoConcentracion.NO_INTERPRETABLE,
                componentes=(),
                texto_original=fragmento,
                motivo=(
                    "Formato numérico ambiguo (posible separador de miles); "
                    "no se interpreta."
                ),
            ),
            avisos_base,
        )
    if not expresion.unidad_conocida and expresion.texto_unidad is not None:
        return _resultado_simple(
            texto_original,
            base,
            ConcentracionInterpretada(
                estado=EstadoConcentracion.NO_INTERPRETABLE,
                componentes=(),
                texto_original=fragmento,
                motivo=f"Unidad no reconocida: «{expresion.texto_unidad}».",
            ),
            avisos_base,
        )
    if expresion.unidad is not None:
        return _resultado_simple(
            texto_original,
            base,
            ConcentracionInterpretada(
                estado=EstadoConcentracion.INTERPRETADA,
                componentes=(_componente_de_expresion(expresion),),
                texto_original=fragmento,
                motivo=None,
            ),
            avisos_base,
        )
    # Número sin unidad.
    if _es_entero_pequeno(expresion.numero):
        identidad, sin_identidad = _depurar_identidad(
            base + (_clave_decimal(expresion.texto_numero),)
        )
        avisos = _avisos(
            avisos_base,
            (AVISO_CONSULTA_SIN_IDENTIDAD,) if sin_identidad else (),
            (AVISO_NUMERO_COMO_IDENTIDAD,),
        )
        return ResultadoInterpretacion(
            texto_original=texto_original,
            variantes=(
                ConsultaInterpretada(
                    texto_original=texto_original,
                    terminos_identidad=identidad,
                    concentracion=ConcentracionInterpretada(
                        estado=EstadoConcentracion.NO_INDICADA,
                        componentes=(),
                        texto_original=fragmento,
                        motivo=None,
                    ),
                    origen_interpretacion=OrigenInterpretacionNumerica.IDENTIDAD_LITERAL,
                    avisos=avisos,
                ),
            ),
            ambigua=False,
        )
    # Doble interpretación: identidad literal y concentración sin unidad.
    identidad_literal, literal_sin_identidad = _depurar_identidad(
        base + (_clave_decimal(expresion.texto_numero),)
    )
    variante_literal = ConsultaInterpretada(
        texto_original=texto_original,
        terminos_identidad=identidad_literal,
        concentracion=ConcentracionInterpretada(
            estado=EstadoConcentracion.NO_INDICADA,
            componentes=(),
            texto_original=fragmento,
            motivo=None,
        ),
        origen_interpretacion=OrigenInterpretacionNumerica.IDENTIDAD_LITERAL,
        avisos=_avisos(
            avisos_base,
            (AVISO_CONSULTA_SIN_IDENTIDAD,) if literal_sin_identidad else (),
        ),
    )
    variante_concentracion = ConsultaInterpretada(
        texto_original=texto_original,
        terminos_identidad=base,
        concentracion=ConcentracionInterpretada(
            estado=EstadoConcentracion.NUMERICA_SIN_UNIDAD,
            componentes=(
                ComponenteConcentracion(
                    valor=expresion.numero,
                    unidad=None,
                    valor_canonico=expresion.numero,
                    texto_original=expresion.texto_numero,
                ),
            ),
            texto_original=fragmento,
            motivo=None,
        ),
        origen_interpretacion=OrigenInterpretacionNumerica.CONCENTRACION_SIN_UNIDAD,
        avisos=avisos_base,
    )
    return ResultadoInterpretacion(
        texto_original=texto_original,
        variantes=(variante_literal, variante_concentracion),
        ambigua=True,
    )


def _interpretar_multiple(
    texto_original: str,
    base: tuple[str, ...],
    avisos_base: tuple[str, ...],
    fragmento: str,
    expresiones: tuple[_Expresion, ...],
    texto: str,
) -> ResultadoInterpretacion:
    tipos = [_tipo_separador(fragmento) for fragmento in _separadores_entre(texto, expresiones)]
    if "RANGO" in tipos:
        motivo = "La concentración está expresada como un rango; no se interpreta."
    elif any(_NUMERO_MILES_RE.match(e.texto_numero) for e in expresiones):
        motivo = "Formato numérico ambiguo (posible separador de miles); no se interpreta."
    elif any(not e.unidad_conocida and e.texto_unidad is not None for e in expresiones):
        desconocida = next(
            e.texto_unidad
            for e in expresiones
            if not e.unidad_conocida and e.texto_unidad is not None
        )
        motivo = f"Unidad no reconocida: «{desconocida}»."
    elif all(e.unidad is not None for e in expresiones):
        componentes = tuple(_componente_de_expresion(e) for e in expresiones)
        avisos = _avisos(
            avisos_base,
            (AVISO_COMPONENTES_SIN_ATRIBUCION,) if len(componentes) > 1 else (),
        )
        return _resultado_simple(
            texto_original,
            base,
            ConcentracionInterpretada(
                estado=EstadoConcentracion.INTERPRETADA,
                componentes=componentes,
                texto_original=fragmento,
                motivo=None,
            ),
            avisos,
        )
    else:
        motivo = (
            "La consulta contiene varios números sin separador o unidades "
            "claras; no se interpreta."
        )
    return _resultado_simple(
        texto_original,
        base,
        ConcentracionInterpretada(
            estado=EstadoConcentracion.NO_INTERPRETABLE,
            componentes=(),
            texto_original=fragmento,
            motivo=motivo,
        ),
        avisos_base,
    )


def interpretar(consulta: str | None) -> ResultadoInterpretacion:
    """Interpreta una consulta y devuelve todas sus lecturas posibles.

    La primera variante es la de identidad literal cuando hay ambigüedad;
    el servicio de búsqueda evaluará todas las variantes y deduplicará los
    candidatos conservando sus orígenes.
    """
    texto_original = consulta if isinstance(consulta, str) else ""
    texto = _preparar_texto(texto_original)

    if not texto:
        variante = ConsultaInterpretada(
            texto_original=texto_original,
            terminos_identidad=(),
            concentracion=ConcentracionInterpretada(
                estado=EstadoConcentracion.NO_INDICADA,
                componentes=(),
                texto_original="",
                motivo=None,
            ),
            origen_interpretacion=OrigenInterpretacionNumerica.NO_AMBIGUA,
            avisos=(AVISO_CONSULTA_VACIA,),
        )
        return ResultadoInterpretacion(
            texto_original=texto_original, variantes=(variante,), ambigua=False
        )

    tokens = _tokenizar(texto)
    protegidos = _marcar_protegidos(tokens)
    expresiones, consumidos = _extraer_expresiones(tokens, protegidos)

    base = _identidad_base(tokens, protegidos, consumidos)
    base, base_sin_identidad = _depurar_identidad(base)
    avisos_base = (AVISO_CONSULTA_SIN_IDENTIDAD,) if base_sin_identidad else ()

    if not expresiones:
        return _resultado_simple(
            texto_original,
            base,
            ConcentracionInterpretada(
                estado=EstadoConcentracion.NO_INDICADA,
                componentes=(),
                texto_original="",
                motivo=None,
            ),
            avisos_base,
        )

    fragmento = _fragmento_concentracion(texto, expresiones)

    if len(expresiones) == 1:
        return _interpretar_unica(
            texto_original, base, avisos_base, fragmento, expresiones[0]
        )
    return _interpretar_multiple(
        texto_original, base, avisos_base, fragmento, expresiones, texto
    )
