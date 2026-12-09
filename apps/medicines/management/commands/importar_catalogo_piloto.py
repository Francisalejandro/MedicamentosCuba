"""Importador controlado del catálogo piloto de medicamentos.

El comando valida el JSON completo antes de tocar la base de datos. Por defecto
solo simula: no crea, modifica ni elimina registros. La escritura requiere el
argumento explícito ``--escribir`` y se ejecuta dentro de una única transacción
atómica.

Reglas principales:

- La clave de importación es el CUP de 14 dígitos. El nombre normalizado no es
  un identificador único.
- Los campos heredados (``principio_activo``, ``presentacion``) se rellenan de
  forma determinista, sin mezclarlos con los campos nuevos.
- Los principios activos solo se crean si figuran en el JSON y su presencia y
  orden fueron confirmados en la verificación visual.
- No se dividen concentraciones combinadas: ``concentracion_componente`` queda
  nulo salvo que el JSON identifique cada componente por separado.
- No se importan niveles de distribución, inventarios ni movimientos.
- Si un registro existente difiere de lo que el JSON declara, se informa como
  conflicto y no se sobrescribe.
- El nombre comercial del JSON se importa como alias de tipo comercial con
  origen «catálogo»; un alias existente con tipo u origen distintos no se
  sobrescribe: se informa como conflicto y no se escribe nada.

Uso:

    py manage.py importar_catalogo_piloto
    py manage.py importar_catalogo_piloto --detalle
    py manage.py importar_catalogo_piloto --escribir   # no usar sin autorización
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import IntegrityError, transaction
from django.db.models import Q

from apps.medicines.models import (
    AliasMedicamento,
    FuenteCatalogo,
    Medicamento,
    MedicamentoPrincipio,
    PrincipioActivo,
    RegistroProcedenciaMedicamento,
)
from apps.medicines.normalizacion import normalizar_espacios, normalizar_nombre

ARCHIVO_POR_DEFECTO = (
    Path(settings.BASE_DIR) / "data" / "medicamentos" / "catalogo_piloto_20.json"
)

TOTAL_ESPERADO = 20
INSTITUCION = "Ministerio de Salud Pública de Cuba (MINSAP)"
NOMBRE_DOCUMENTO = (
    "Cuadro Básico de Medicamentos y Productos Naturales de Cuba 2025"
)
ANIO_DOCUMENTO = 2025
URL_FUENTE = (
    "https://cdn.who.int/media/docs/default-source/essential-medicines/"
    "national-essential-medicines-lists-(neml)/paho_neml/cuba-neml-2025.pdf"
    "?sfvrsn=738c8bae_1&download=true"
)
SHA256_FUENTE = (
    "3FC4A5A14236EE44DB7BA9ED363E4F669004308F4DF48AFB14FFF19111271814"
)
DOCUMENTO = "cuba-neml-2025.pdf"

OBSERVACIONES_FUENTE = (
    "Documento de referencia del Cuadro Básico de Medicamentos y Productos "
    "Naturales de Cuba 2025 (MINSAP), publicado por OMS/OPS. El SHA-256 es el "
    "declarado para el PDF en el catálogo piloto. La inclusión en el documento "
    "no certifica disponibilidad actual en farmacias ni vigencia regulatoria "
    "en noviembre de 2026."
)

_CAMPOS_VISUALES_OBLIGATORIOS = {
    "codigo_cup",
    "nombre",
    "principios_activos",
    "concentracion",
    "forma_farmaceutica",
    "pagina_fuente",
}


@dataclass(frozen=True)
class PrincipioPlan:
    """Principio activo que se relacionará con un medicamento."""

    nombre: str
    orden: int
    concentracion_componente: str | None = None

    @property
    def clave(self) -> str:
        return normalizar_nombre(self.nombre)


@dataclass(frozen=True)
class RegistroPlan:
    """Medicamento validado y listo para simular o importar."""

    codigo_cup: str
    nombre: str
    principios: tuple[PrincipioPlan, ...]
    concentracion: str
    forma_farmaceutica: str
    presentacion_comercial: str | None
    contenido_envase: str | None
    descripcion_original: str
    pagina_fuente: int
    estado_verificacion: str
    metodo_verificacion: str
    observaciones: str
    es_edicion_actual: bool
    nombre_comercial: str | None = None

    @property
    def principio_activo(self) -> str:
        """Texto heredado, en el orden documentado de los componentes."""
        return " + ".join(principio.nombre for principio in self.principios)

    @property
    def presentacion(self) -> str:
        """Texto heredado: la forma farmacéutica, no el recipiente."""
        return self.forma_farmaceutica


@dataclass
class Planificacion:
    """Resultado de comparar el JSON con el estado actual de la base."""

    fuente: FuenteCatalogo | None = None
    fuente_es_nueva: bool = False
    registros: list[RegistroPlan] = field(default_factory=list)
    pendientes: list[str] = field(default_factory=list)
    conflictos: list[str] = field(default_factory=list)
    advertencias: list[str] = field(default_factory=list)
    distribucion_ignorada: list[str] = field(default_factory=list)
    principios_existentes: dict[str, PrincipioActivo] = field(default_factory=dict)
    principios_nuevos: set[str] = field(default_factory=set)
    medicamentos: dict[str, Medicamento | None] = field(default_factory=dict)
    procedencias_existentes: set[str] = field(default_factory=set)
    relaciones_nuevas: int = 0
    relaciones_existentes: int = 0
    alias_nuevos: int = 0
    alias_existentes: int = 0
    alias_conflictos: int = 0

    @property
    def medicamentos_nuevos(self) -> int:
        return sum(
            1 for registro in self.registros
            if self.medicamentos.get(registro.codigo_cup) is None
        )

    @property
    def medicamentos_existentes(self) -> int:
        return len(self.registros) - self.medicamentos_nuevos

    @property
    def procedencias_nuevas(self) -> int:
        return sum(
            1 for registro in self.registros
            if registro.codigo_cup not in self.procedencias_existentes
        )

    @property
    def procedencias_existentes_total(self) -> int:
        return len(self.registros) - self.procedencias_nuevas


class Command(BaseCommand):
    """Valida, simula y, con autorización explícita, importa el catálogo."""

    help = (
        "Valida el catálogo piloto de 20 medicamentos y muestra el plan de "
        "importación. Solo escribe con --escribir."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--archivo",
            default=str(ARCHIVO_POR_DEFECTO),
            help="Ruta del JSON del catálogo piloto.",
        )
        parser.add_argument(
            "--escribir",
            action="store_true",
            help=(
                "Aplica el plan en una transacción atómica. Sin este argumento "
                "el comando solo simula."
            ),
        )
        parser.add_argument(
            "--simular",
            action="store_true",
            help="Fuerza el modo de simulación (comportamiento por defecto).",
        )
        parser.add_argument(
            "--detalle",
            action="store_true",
            help="Muestra el estado previsto de cada uno de los 20 registros.",
        )

    def handle(self, *args, **opciones):
        if opciones["escribir"] and opciones["simular"]:
            raise CommandError(
                "Use --escribir o --simular, no ambos a la vez."
            )

        escribir = bool(opciones["escribir"])
        ruta = self._ruta(opciones["archivo"])
        documento = self._leer(ruta)
        registros, pendientes = self._validar_documento(documento)
        plan = self._planificar(registros)
        plan.pendientes.extend(pendientes)
        plan.distribucion_ignorada.extend(
            self._distribucion_no_importada(documento)
        )

        self._mostrar_resumen(
            plan, ruta, escribir, detalle=opciones["detalle"]
        )

        if not escribir:
            self.stdout.write(
                self.style.WARNING(
                    "Modo simulación: no se ha escrito ningún registro."
                )
            )
            return

        if plan.pendientes:
            raise CommandError(
                "Hay registros pendientes de revisión. No se escribió nada. "
                + " | ".join(plan.pendientes)
            )
        if plan.conflictos:
            raise CommandError(
                "Hay conflictos con datos existentes. No se escribió nada. "
                + " | ".join(plan.conflictos)
            )

        try:
            with transaction.atomic():
                self._escribir(plan)
        except (IntegrityError, ValidationError) as error:
            raise CommandError(
                "La importación se revirtió por un error de integridad: "
                f"{error}"
            ) from error

        self.stdout.write(
            self.style.SUCCESS(
                "Importación terminada: "
                f"{plan.medicamentos_nuevos} medicamentos nuevos, "
                f"{plan.medicamentos_existentes} existentes; "
                f"{len(plan.principios_nuevos)} principios nuevos, "
                f"{len(plan.principios_existentes)} existentes."
            )
        )

    # ------------------------------------------------------------------
    # Lectura y validación del documento
    # ------------------------------------------------------------------

    @staticmethod
    def _ruta(valor):
        ruta = Path(valor)
        if not ruta.is_absolute():
            ruta = Path(settings.BASE_DIR) / ruta
        return ruta

    def _leer(self, ruta):
        if not ruta.is_file():
            raise CommandError(f"No se encontró el archivo del catálogo: {ruta}")
        try:
            return json.loads(ruta.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            raise CommandError(
                f"No se pudo leer el catálogo piloto: {error}"
            ) from error

    def _validar_documento(self, documento):
        if not isinstance(documento, dict):
            raise CommandError("El catálogo debe ser un objeto JSON.")

        for clave in (
            "nombre",
            "version",
            "fecha_preparacion",
            "fuente",
            "total_registros",
            "medicamentos",
        ):
            if not documento.get(clave):
                raise CommandError(
                    f"Falta la metadata obligatoria del catálogo: {clave}."
                )

        if documento["total_registros"] != TOTAL_ESPERADO:
            raise CommandError(
                "El catálogo declara "
                f"{documento['total_registros']} registros; se esperaban "
                f"{TOTAL_ESPERADO}."
            )

        medicamentos = documento["medicamentos"]
        if not isinstance(medicamentos, list):
            raise CommandError("«medicamentos» debe ser una lista.")
        if len(medicamentos) != TOTAL_ESPERADO:
            raise CommandError(
                f"El catálogo contiene {len(medicamentos)} registros; se "
                f"esperaban {TOTAL_ESPERADO}."
            )

        self._validar_fuente_documento(documento["fuente"])

        registros = []
        pendientes = []
        cups = set()
        for indice, bruto in enumerate(medicamentos, start=1):
            if not isinstance(bruto, dict):
                raise CommandError(
                    f"El registro {indice} no es un objeto JSON."
                )
            self._validar_fuente_registro(bruto, indice)
            registro, motivo = self._preparar_registro(bruto, indice)
            if motivo:
                pendientes.append(motivo)
                continue
            if registro.codigo_cup in cups:
                raise CommandError(
                    f"CUP duplicado en el catálogo: {registro.codigo_cup}."
                )
            cups.add(registro.codigo_cup)
            registros.append(registro)

        return registros, pendientes

    def _validar_fuente_documento(self, fuente):
        if not isinstance(fuente, dict):
            raise CommandError("La metadata «fuente» debe ser un objeto JSON.")

        if not self._misma_institucion(fuente.get("institucion")):
            raise CommandError(
                "La institución de la fuente no corresponde a MINSAP."
            )
        if fuente.get("nombre_documento") != NOMBRE_DOCUMENTO:
            raise CommandError(
                "El nombre del documento no coincide con el CBM 2025."
            )
        if fuente.get("anio_documento") != ANIO_DOCUMENTO:
            raise CommandError("El año del documento no es 2025.")
        if fuente.get("url") != URL_FUENTE:
            raise CommandError("La URL de la fuente no coincide con la esperada.")
        if str(fuente.get("sha256_documento") or "").lower() != (
            SHA256_FUENTE.lower()
        ):
            raise CommandError(
                "El SHA-256 de la fuente no coincide con el esperado."
            )

    def _validar_fuente_registro(self, bruto, indice):
        if bruto.get("documento") != DOCUMENTO:
            raise CommandError(
                f"El registro {indice} no declara el documento {DOCUMENTO}."
            )
        if bruto.get("anio_documento") != ANIO_DOCUMENTO:
            raise CommandError(
                f"El registro {indice} no declara el año 2025."
            )
        if bruto.get("url_fuente") != URL_FUENTE:
            raise CommandError(
                f"El registro {indice} tiene una URL de fuente distinta."
            )
        if str(bruto.get("sha256_documento") or "").lower() != (
            SHA256_FUENTE.lower()
        ):
            raise CommandError(
                f"El registro {indice} tiene un SHA-256 de fuente distinto."
            )

    def _preparar_registro(self, bruto, indice):
        codigo_cup = self._cup(bruto.get("codigo_cup"), indice)
        nombre = self._texto_obligatorio(
            bruto.get("nombre"), f"nombre del registro {indice}", 200
        )

        if bruto.get("requiere_revision") is True:
            return None, f"CUP {codigo_cup}: marcado «requiere_revision»."

        principios = self._preparar_principios(
            bruto.get("principios_activos"), codigo_cup
        )
        if not principios:
            return (
                None,
                f"CUP {codigo_cup}: sin principios activos documentados; "
                "queda pendiente de revisión.",
            )

        concentracion = self._texto_obligatorio(
            bruto.get("concentracion"),
            f"concentración del CUP {codigo_cup}",
            100,
        )
        forma = self._texto_obligatorio(
            bruto.get("forma_farmaceutica"),
            f"forma farmacéutica del CUP {codigo_cup}",
            100,
        )
        presentacion_comercial = self._texto_opcional(
            bruto.get("presentacion_comercial"),
            f"presentación comercial del CUP {codigo_cup}",
            100,
        )
        contenido_envase = self._texto_opcional(
            bruto.get("contenido_envase"),
            f"contenido del envase del CUP {codigo_cup}",
            100,
        )
        nombre_comercial = self._texto_opcional(
            bruto.get("nombre_comercial"),
            f"nombre comercial del CUP {codigo_cup}",
            200,
        )

        verificacion = bruto.get("verificacion_visual")
        if not isinstance(verificacion, dict):
            return (
                None,
                f"CUP {codigo_cup}: sin bloque de verificación visual.",
            )
        estado_visual = verificacion.get("estado")
        if estado_visual not in {"verificado", "discrepancia"}:
            return (
                None,
                f"CUP {codigo_cup}: verificación visual en estado "
                f"«{estado_visual}»; requiere revisión.",
            )

        confirmados = verificacion.get("campos_confirmados_visualmente")
        if not isinstance(confirmados, list):
            return (
                None,
                f"CUP {codigo_cup}: no se declaran campos confirmados "
                "visualmente.",
            )
        faltantes = _CAMPOS_VISUALES_OBLIGATORIOS - set(confirmados)
        if faltantes:
            return (
                None,
                f"CUP {codigo_cup}: faltan confirmaciones visuales: "
                f"{', '.join(sorted(faltantes))}.",
            )
        if len(principios) > 1 and "orden_principios" not in confirmados:
            return (
                None,
                f"CUP {codigo_cup}: el orden de principios no está "
                "confirmado visualmente.",
            )
        if presentacion_comercial and "presentacion_comercial" not in confirmados:
            return (
                None,
                f"CUP {codigo_cup}: la presentación comercial no está "
                "confirmada visualmente.",
            )
        if contenido_envase and "contenido_envase" not in confirmados:
            return (
                None,
                f"CUP {codigo_cup}: el contenido del envase no está "
                "confirmado visualmente.",
            )
        if (
            estado_visual == "discrepancia"
            and not str(verificacion.get("discrepancia_detectada") or "").strip()
        ):
            return (
                None,
                f"CUP {codigo_cup}: discrepancia sin descripción; requiere "
                "revisión.",
            )

        pagina = bruto.get("pagina_fuente")
        if not isinstance(pagina, int) or isinstance(pagina, bool) or pagina < 1:
            return (
                None,
                f"CUP {codigo_cup}: página de fuente ausente o inválida.",
            )

        descripcion = bruto.get("descripcion_original")
        if descripcion is None:
            descripcion = ""
        if not isinstance(descripcion, str):
            raise CommandError(
                f"La descripción original del CUP {codigo_cup} no es texto."
            )

        return (
            RegistroPlan(
                codigo_cup=codigo_cup,
                nombre=nombre,
                principios=tuple(principios),
                concentracion=concentracion,
                forma_farmaceutica=forma,
                presentacion_comercial=presentacion_comercial,
                contenido_envase=contenido_envase,
                descripcion_original=descripcion.strip(),
                pagina_fuente=pagina,
                # «discrepancia» se acepta solo si está descrita y con todos
                # los campos confirmados tras la corrección; el modelo no
                # tiene un estado «discrepancia», así que queda como
                # «verificado» y la discrepancia se conserva en observaciones.
                estado_verificacion=(
                    RegistroProcedenciaMedicamento.Estado.VERIFICADO
                ),
                metodo_verificacion=(
                    RegistroProcedenciaMedicamento.Metodo.REVISION_VISUAL
                ),
                observaciones=self._observaciones(bruto, verificacion),
                es_edicion_actual=True,
                nombre_comercial=nombre_comercial,
            ),
            None,
        )

    def _preparar_principios(self, valores, codigo_cup):
        if valores is None:
            return []
        if not isinstance(valores, list):
            raise CommandError(
                f"«principios_activos» del CUP {codigo_cup} debe ser una lista."
            )
        principios = []
        claves = set()
        for posicion, valor in enumerate(valores, start=1):
            nombre = self._texto_obligatorio(
                valor,
                f"principio activo {posicion} del CUP {codigo_cup}",
                200,
            )
            clave = normalizar_nombre(nombre)
            if clave in claves:
                raise CommandError(
                    f"Principio activo duplicado en el CUP {codigo_cup}: "
                    f"{nombre!r}."
                )
            claves.add(clave)
            principios.append(
                PrincipioPlan(
                    nombre=nombre,
                    orden=posicion,
                    # El JSON solo ofrece la concentración combinada. No se
                    # divide automáticamente entre componentes.
                    concentracion_componente=None,
                )
            )
        return principios

    @staticmethod
    def _cup(valor, indice):
        if not isinstance(valor, str) or not valor.strip():
            raise CommandError(f"Falta el CUP del registro {indice}.")
        cup = valor.strip()
        if not re.fullmatch(r"\d{14}", cup):
            raise CommandError(
                f"El CUP {cup!r} del registro {indice} no tiene 14 dígitos."
            )
        return cup

    @staticmethod
    def _texto_obligatorio(valor, etiqueta, maximo):
        if not isinstance(valor, str) or not valor.strip():
            raise CommandError(f"Falta {etiqueta}.")
        texto = normalizar_espacios(valor)
        if len(texto) > maximo:
            raise CommandError(
                f"{etiqueta} supera el máximo de {maximo} caracteres."
            )
        return texto

    @staticmethod
    def _texto_opcional(valor, etiqueta, maximo):
        if valor is None:
            return None
        if not isinstance(valor, str):
            raise CommandError(f"{etiqueta} no es texto.")
        texto = normalizar_espacios(valor)
        if not texto:
            return None
        if len(texto) > maximo:
            raise CommandError(
                f"{etiqueta} supera el máximo de {maximo} caracteres."
            )
        return texto

    @staticmethod
    def _misma_institucion(valor):
        return "minsap" in normalizar_nombre(valor or "")

    def _observaciones(self, bruto, verificacion):
        partes = []
        notas = bruto.get("revision_notas")
        if isinstance(notas, str) and notas.strip():
            partes.append(normalizar_espacios(notas))
        elif verificacion.get("observaciones"):
            partes.append(normalizar_espacios(verificacion["observaciones"]))

        discrepancia = verificacion.get("discrepancia_detectada")
        if discrepancia:
            texto = f"Discrepancia corregida: {normalizar_espacios(discrepancia)}"
            if texto not in " ".join(partes):
                partes.append(texto)

        if bruto.get("niveles_distribucion") not in (None, {}, [], ""):
            partes.append(
                "No se importaron niveles de distribución no verificados."
            )

        texto = " ".join(partes)
        if not ("vigencia" in texto.lower() and "disponibilidad" in texto.lower()):
            texto = (
                f"{texto} La presencia en el CBM 2025 no implica vigencia "
                "regulatoria ni disponibilidad actual en farmacias."
            ).strip()
        return texto

    @staticmethod
    def _distribucion_no_importada(documento):
        return [
            registro["codigo_cup"]
            for registro in documento["medicamentos"]
            if registro.get("niveles_distribucion") not in (None, {}, [], "")
        ]

    # ------------------------------------------------------------------
    # Comparación con la base de datos (solo lectura)
    # ------------------------------------------------------------------

    def _planificar(self, registros):
        plan = Planificacion(registros=list(registros))
        plan.fuente, plan.fuente_es_nueva = self._planificar_fuente(plan)
        self._planificar_principios(plan)

        for registro in plan.registros:
            existente = self._buscar_medicamento(registro)
            plan.medicamentos[registro.codigo_cup] = existente
            self._planificar_alias(registro, existente, plan)
            if existente is None:
                self._comprobar_colision_identidad(registro, plan)
                plan.relaciones_nuevas += len(registro.principios)
                continue

            self._comparar_medicamento(registro, existente, plan)
            self._comparar_relaciones(registro, existente, plan)
            self._comparar_procedencia(registro, existente, plan)

        return plan

    def _planificar_fuente(self, plan):
        coincidencias = list(
            FuenteCatalogo.objects.filter(
                Q(sha256__iexact=SHA256_FUENTE)
                | Q(
                    nombre_documento=NOMBRE_DOCUMENTO,
                    anio=ANIO_DOCUMENTO,
                )
            )
        )
        if len(coincidencias) > 1:
            plan.conflictos.append(
                "Existen varias fuentes del catálogo que coinciden con el "
                "documento; se requiere revisión manual."
            )
            return coincidencias[0], False
        if not coincidencias:
            return None, True

        fuente = coincidencias[0]
        if not self._fuente_coincide(fuente):
            plan.conflictos.append(
                "La fuente existente "
                f"«{fuente.nombre_documento}» ({fuente.anio}) difiere de la "
                "metadata del catálogo; no se sobrescribirá."
            )
        return fuente, False

    def _fuente_coincide(self, fuente):
        return (
            self._misma_institucion(fuente.institucion)
            and fuente.nombre_documento == NOMBRE_DOCUMENTO
            and fuente.anio == ANIO_DOCUMENTO
            and fuente.url == URL_FUENTE
            and (fuente.sha256 or "").lower() == SHA256_FUENTE.lower()
        )

    def _planificar_principios(self, plan):
        nombres = {}
        for registro in plan.registros:
            for principio in registro.principios:
                nombres.setdefault(principio.clave, principio.nombre)

        for clave, nombre in nombres.items():
            existentes = list(
                PrincipioActivo.objects.filter(nombre_normalizado=clave)
            )
            if len(existentes) > 1:
                plan.conflictos.append(
                    f"Hay varios principios activos con la clave «{clave}»."
                )
                continue
            if not existentes:
                plan.principios_nuevos.add(clave)
                continue
            existente = existentes[0]
            if not existente.habilitado:
                plan.conflictos.append(
                    f"El principio activo «{existente.nombre}» está "
                    "deshabilitado; se requiere revisión manual."
                )
                continue
            plan.principios_existentes[clave] = existente
            if existente.nombre != nombre:
                plan.advertencias.append(
                    f"Se reutiliza el principio «{existente.nombre}» para "
                    f"«{nombre}» (misma clave normalizada)."
                )

    @staticmethod
    def _buscar_medicamento(registro):
        existentes = list(
            Medicamento.objects.filter(codigo_cup=registro.codigo_cup)
        )
        if len(existentes) > 1:
            raise CommandError(
                f"Hay varios medicamentos con el CUP {registro.codigo_cup}."
            )
        return existentes[0] if existentes else None

    def _planificar_alias(self, registro, medicamento, plan):
        """Planifica el alias comercial del registro sin sobrescribir nada.

        Un alias puede compartirse entre varios medicamentos válidos: se
        informa como advertencia y se conservan todos. Un alias existente
        con tipo u origen distintos es un conflicto y bloquea la escritura.
        """
        if not registro.nombre_comercial:
            return
        clave = normalizar_nombre(registro.nombre_comercial)
        nombre_referencia = (
            medicamento.nombre if medicamento is not None else registro.nombre
        )
        if clave == normalizar_nombre(nombre_referencia):
            plan.advertencias.append(
                f"CUP {registro.codigo_cup}: el nombre comercial coincide con "
                "el nombre del medicamento; no se crea alias redundante."
            )
            return
        if medicamento is not None:
            existente = AliasMedicamento.objects.filter(
                medicamento=medicamento, nombre_normalizado=clave
            ).first()
            if existente is not None:
                mismo_alias = (
                    existente.activo
                    and existente.tipo == AliasMedicamento.TipoAlias.COMERCIAL
                    and existente.origen == AliasMedicamento.OrigenAlias.CATALOGO
                )
                if mismo_alias:
                    plan.alias_existentes += 1
                    return
                plan.alias_conflictos += 1
                plan.conflictos.append(
                    f"CUP {registro.codigo_cup}: ya existe un alias "
                    f"«{existente.nombre}» con tipo u origen distintos; no se "
                    "sobrescribirá."
                )
                return
        compartidos = AliasMedicamento.objects.filter(
            nombre_normalizado=clave
        ).exclude(medicamento=medicamento)
        if compartidos.exists():
            plan.advertencias.append(
                f"CUP {registro.codigo_cup}: el alias "
                f"«{registro.nombre_comercial}» también pertenece a otros "
                "medicamentos; se conservarán todos."
            )
        plan.alias_nuevos += 1

    @staticmethod
    def _comprobar_colision_identidad(registro, plan):
        colision = Medicamento.objects.filter(
            nombre=registro.nombre,
            principio_activo=registro.principio_activo,
            concentracion=registro.concentracion,
            presentacion=registro.presentacion,
        ).first()
        if colision is not None:
            plan.conflictos.append(
                f"El CUP {registro.codigo_cup} coincide en identidad con el "
                f"medicamento existente «{colision}» (pk {colision.pk}) pero "
                f"tiene CUP {colision.codigo_cup!r}; no se duplicará."
            )

    def _comparar_medicamento(self, registro, existente, plan):
        campos = (
            ("nombre", existente.nombre, registro.nombre),
            (
                "principio_activo",
                normalizar_espacios(existente.principio_activo),
                registro.principio_activo,
            ),
            ("concentracion", existente.concentracion, registro.concentracion),
            (
                "presentacion",
                normalizar_espacios(existente.presentacion),
                registro.presentacion,
            ),
            (
                "forma_farmaceutica",
                existente.forma_farmaceutica,
                registro.forma_farmaceutica,
            ),
            (
                "presentacion_comercial",
                existente.presentacion_comercial,
                registro.presentacion_comercial,
            ),
            (
                "contenido_envase",
                existente.contenido_envase,
                registro.contenido_envase,
            ),
        )
        for campo, actual, esperado in campos:
            if (actual or None) != (esperado or None):
                plan.conflictos.append(
                    f"CUP {registro.codigo_cup}: el campo «{campo}» existente "
                    f"({actual!r}) difiere del catálogo ({esperado!r}); no se "
                    "sobrescribirá."
                )

        if not existente.activo:
            plan.advertencias.append(
                f"CUP {registro.codigo_cup}: el medicamento existente está "
                "inactivo; se conserva su estado."
            )

    def _comparar_relaciones(self, registro, existente, plan):
        actuales = list(
            existente.principios_detalle.select_related("principio_activo")
        )
        por_clave = {
            normalizar_nombre(relacion.principio_activo.nombre): relacion
            for relacion in actuales
        }
        esperadas = {principio.clave: principio for principio in registro.principios}

        if set(por_clave) != set(esperadas):
            plan.conflictos.append(
                f"CUP {registro.codigo_cup}: las relaciones de principios "
                "existentes no coinciden con el catálogo; no se añadirán ni "
                "eliminarán automáticamente."
            )
            return

        for clave, esperada in esperadas.items():
            actual = por_clave[clave]
            if (
                actual.orden != esperada.orden
                or actual.concentracion_componente
                != esperada.concentracion_componente
            ):
                plan.conflictos.append(
                    f"CUP {registro.codigo_cup}: la relación con "
                    f"«{esperada.nombre}» tiene orden/concentración distintos; "
                    "no se sobrescribirá."
                )
                continue
            plan.relaciones_existentes += 1

    def _comparar_procedencia(self, registro, existente, plan):
        if plan.fuente is None:
            return
        actuales = list(
            existente.procedencias.filter(fuente=plan.fuente)
        )
        if len(actuales) > 1:
            plan.conflictos.append(
                f"CUP {registro.codigo_cup}: hay varias procedencias para la "
                "misma fuente; se requiere revisión manual."
            )
            return
        if not actuales:
            return

        actual = actuales[0]
        esperada = self._datos_procedencia(registro)
        campos = (
            "codigo_cup_fuente",
            "descripcion_original",
            "pagina_fuente",
            "estado_verificacion",
            "metodo_verificacion",
            "observaciones",
            "es_edicion_actual",
        )
        for campo in campos:
            if getattr(actual, campo) != esperada[campo]:
                plan.conflictos.append(
                    f"CUP {registro.codigo_cup}: la procedencia existente "
                    f"difiere en «{campo}»; no se sobrescribirá."
                )
                return
        plan.procedencias_existentes.add(registro.codigo_cup)

    @staticmethod
    def _datos_procedencia(registro):
        return {
            "codigo_cup_fuente": registro.codigo_cup,
            "descripcion_original": registro.descripcion_original,
            "pagina_fuente": registro.pagina_fuente,
            "estado_verificacion": registro.estado_verificacion,
            "metodo_verificacion": registro.metodo_verificacion,
            "observaciones": registro.observaciones,
            "es_edicion_actual": registro.es_edicion_actual,
        }

    # ------------------------------------------------------------------
    # Resumen y escritura
    # ------------------------------------------------------------------

    def _mostrar_resumen(self, plan, ruta, escribir, detalle=False):
        hash_archivo = hashlib.sha256(ruta.read_bytes()).hexdigest()
        modo = "escritura" if escribir else "simulación"

        self.stdout.write("Importador del catálogo piloto — " + modo)
        self.stdout.write(f"Archivo: {ruta}")
        self.stdout.write(f"SHA-256 del archivo: {hash_archivo}")
        self.stdout.write(f"Documento: {NOMBRE_DOCUMENTO}")
        self.stdout.write(f"Institución: {INSTITUCION}")
        self.stdout.write(f"SHA-256 de la fuente: {SHA256_FUENTE}")
        self.stdout.write(
            f"Registros validados: {len(plan.registros)}; "
            f"pendientes: {len(plan.pendientes)}; "
            f"conflictos: {len(plan.conflictos)}."
        )
        self.stdout.write(
            "Fuente documental: "
            + ("se reutilizará" if not plan.fuente_es_nueva else "se creará")
            + "."
        )
        self.stdout.write(
            f"Medicamentos: {plan.medicamentos_nuevos} nuevos, "
            f"{plan.medicamentos_existentes} existentes."
        )
        self.stdout.write(
            f"Principios activos únicos: {len(plan.principios_nuevos)} nuevos, "
            f"{len(plan.principios_existentes)} existentes."
        )
        self.stdout.write(
            f"Relaciones MedicamentoPrincipio: {plan.relaciones_nuevas} nuevas, "
            f"{plan.relaciones_existentes} existentes."
        )
        self.stdout.write(
            f"Alias de medicamentos: {plan.alias_nuevos} nuevos, "
            f"{plan.alias_existentes} existentes, "
            f"{plan.alias_conflictos} con conflicto."
        )
        self.stdout.write(
            f"Procedencias: {plan.procedencias_nuevas} nuevas, "
            f"{plan.procedencias_existentes_total} existentes."
        )
        self.stdout.write(
            "Niveles de distribución ignorados: "
            f"{len(plan.distribucion_ignorada)}."
        )
        self.stdout.write(f"Escritura: {'sí' if escribir else 'no'}.")

        if plan.advertencias:
            self.stdout.write("")
            self.stdout.write(self.style.WARNING("Advertencias:"))
            for advertencia in plan.advertencias:
                self.stdout.write(f"  - {advertencia}")

        if plan.pendientes:
            self.stdout.write("")
            self.stdout.write(self.style.WARNING("Pendientes de revisión:"))
            for pendiente in plan.pendientes:
                self.stdout.write(f"  - {pendiente}")

        if plan.conflictos:
            self.stdout.write("")
            self.stdout.write(self.style.ERROR("Conflictos:"))
            for conflicto in plan.conflictos:
                self.stdout.write(f"  - {conflicto}")

        if detalle:
            self.stdout.write("")
            self.stdout.write("Detalle por registro:")
            for registro in plan.registros:
                existente = plan.medicamentos.get(registro.codigo_cup)
                estado = "existente" if existente is not None else "nuevo"
                procedencia = (
                    "existente"
                    if registro.codigo_cup in plan.procedencias_existentes
                    else "nueva"
                )
                self.stdout.write(
                    f"  {registro.codigo_cup} | {registro.nombre} | "
                    f"{estado} | principios: "
                    f"{', '.join(p.nombre for p in registro.principios)} | "
                    f"procedencia: {procedencia} | "
                    f"alias: {registro.nombre_comercial or '—'}"
                )

    def _escribir(self, plan):
        fuente = plan.fuente
        if fuente is None:
            fuente = FuenteCatalogo.objects.create(
                institucion=INSTITUCION,
                nombre_documento=NOMBRE_DOCUMENTO,
                anio=ANIO_DOCUMENTO,
                url=URL_FUENTE,
                sha256=SHA256_FUENTE,
                observaciones=OBSERVACIONES_FUENTE,
            )
            plan.fuente = fuente

        for registro in plan.registros:
            medicamento = plan.medicamentos.get(registro.codigo_cup)
            if medicamento is None:
                medicamento = Medicamento.objects.create(
                    codigo_cup=registro.codigo_cup,
                    nombre=registro.nombre,
                    principio_activo=registro.principio_activo,
                    concentracion=registro.concentracion,
                    forma_farmaceutica=registro.forma_farmaceutica,
                    presentacion_comercial=registro.presentacion_comercial,
                    contenido_envase=registro.contenido_envase,
                    presentacion=registro.presentacion,
                    descripcion="",
                    activo=True,
                )
                plan.medicamentos[registro.codigo_cup] = medicamento

            for principio_plan in registro.principios:
                principio = plan.principios_existentes.get(
                    principio_plan.clave
                )
                if principio is None:
                    principio, _ = PrincipioActivo.objects.get_or_create(
                        nombre_normalizado=principio_plan.clave,
                        defaults={"nombre": principio_plan.nombre},
                    )
                    plan.principios_existentes[principio_plan.clave] = principio

                MedicamentoPrincipio.objects.get_or_create(
                    medicamento=medicamento,
                    principio_activo=principio,
                    defaults={
                        "orden": principio_plan.orden,
                        "concentracion_componente": (
                            principio_plan.concentracion_componente
                        ),
                    },
                )

            if registro.codigo_cup not in plan.procedencias_existentes:
                RegistroProcedenciaMedicamento.objects.get_or_create(
                    medicamento=medicamento,
                    fuente=fuente,
                    defaults=self._datos_procedencia(registro),
                )

            if registro.nombre_comercial:
                AliasMedicamento.objects.get_or_create(
                    medicamento=medicamento,
                    nombre_normalizado=normalizar_nombre(
                        registro.nombre_comercial
                    ),
                    defaults={
                        "nombre": registro.nombre_comercial,
                        "tipo": AliasMedicamento.TipoAlias.COMERCIAL,
                        "origen": AliasMedicamento.OrigenAlias.CATALOGO,
                        "activo": True,
                    },
                )
