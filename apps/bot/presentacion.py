"""Presentación de resultados del Buscador V2 para mensajes de Telegram.

Módulo puro: convierte un ``ResultadoBusquedaV2`` (contrato de la Etapa G)
en texto plano para Telegram. No consulta la base de datos y no altera el
orden ni el contenido del contrato.

Reglas de presentación (Etapa G):

- Máximo 5 medicamentos por mensaje; si hay más, se indica cuántos
  resultados adicionales existen.
- Límite de Telegram: 4096 caracteres por mensaje (con margen de seguridad).
- Los tres estados de existencias se presentan de forma comprensible; la
  ausencia de registro nunca se muestra como cantidad cero.
- Los resultados aproximados se etiquetan sin porcentajes.
- Solo información pública del contrato: sin CUP ni datos internos.
"""

import re

from apps.search.contrato import NivelCoincidencia, ResultadoBusquedaV2

LONGITUD_MAXIMA_TELEGRAM = 4096
LONGITUD_SEGURA = 3900
LIMITE_RESULTADOS = 5
_LIMITE_FARMACIAS_POR_ITEM = 3

ETIQUETAS_NIVEL = {
    NivelCoincidencia.EXACTA: "Coincidencia exacta",
    NivelCoincidencia.NOMBRE_PARCIAL: "Coincidencia parcial por nombre",
    NivelCoincidencia.POR_PRINCIPIO: "Coincidencia por principio activo",
    NivelCoincidencia.PARCIAL: "Coincidencia parcial",
    NivelCoincidencia.APROXIMADA: "Coincidencia aproximada (el nombre se parece al buscado)",
}

TEXTO_CONSULTA_VACIA = (
    "Escribe el nombre del medicamento que deseas buscar (comercial o "
    "genérico), un principio activo o un término aproximado. También puedes "
    "incluir la concentración, por ejemplo: amoxicilina 500 mg."
)

TEXTO_ERROR_CONSULTA_LARGA = (
    "Tu búsqueda es demasiado larga. Escribe un nombre de medicamento de "
    "hasta 120 caracteres."
)

TEXTO_SIN_RESULTADOS = (
    "No encontramos medicamentos que coincidan con tu búsqueda.\n\n"
    "Revisa la ortografía o prueba con otro nombre: también aceptamos "
    "principios activos y pequeñas erratas."
)

TEXTO_ERROR_INESPERADO = (
    "No fue posible completar la búsqueda en este momento. Inténtalo "
    "nuevamente en unos minutos."
)

TEXTO_AVISO_EXISTENCIAS = (
    "ℹ️ La información de existencias es reportada por las farmacias y puede "
    "cambiar; no garantiza la disponibilidad física. Confírmalo en la "
    "farmacia correspondiente."
)

TEXTOS_EXISTENCIAS = {
    "con_existencias": "✅ Existencias reportadas",
    "agotado": "⚠️ Sin existencias reportadas (los registros indican cantidad cero)",
    "sin_informacion": "ℹ️ Sin registro de inventario",
}


def _limpiar_porcentajes(motivo: str) -> str:
    """Quita el porcentaje de similitud de los motivos aproximados."""
    return re.sub(r"\s*\(similitud \d+ %\)", "", motivo)


def _formatear_inventarios(medicamento) -> list[str]:
    lineas: list[str] = []
    inventarios = list(medicamento.inventarios)
    if not inventarios:
        return lineas
    for inventario in inventarios[:_LIMITE_FARMACIAS_POR_ITEM]:
        fecha = (
            inventario.fecha_actualizacion.strftime("%d/%m/%Y")
            if inventario.fecha_actualizacion is not None
            else "sin fecha"
        )
        lineas.append(
            f"  • {inventario.farmacia} ({inventario.municipio}, "
            f"{inventario.provincia}) — {inventario.cantidad} reportadas "
            f"— actualizado {fecha}"
        )
    restantes = len(inventarios) - _LIMITE_FARMACIAS_POR_ITEM
    if restantes > 0:
        lineas.append(f"  • y {restantes} farmacia(s) más")
    return lineas


def _formatear_item(item) -> str:
    medicamento = item.medicamento
    lineas = [
        f"💊 {medicamento.nombre} — {medicamento.concentracion}",
    ]
    if medicamento.forma_farmaceutica:
        lineas.append(f"Forma: {medicamento.forma_farmaceutica}")
    if medicamento.presentacion_comercial:
        lineas.append(f"Presentación: {medicamento.presentacion_comercial}")
    if medicamento.principios:
        lineas.append("Principios: " + " + ".join(medicamento.principios))
    lineas.append(f"[{ETIQUETAS_NIVEL[item.nivel]}] {_limpiar_porcentajes(item.motivo)}")
    lineas.append(TEXTOS_EXISTENCIAS[medicamento.estado_existencias])
    lineas.extend(_formatear_inventarios(medicamento))
    return "\n".join(lineas)


def formatear_resultado(resultado: ResultadoBusquedaV2) -> str:
    """Convierte un resultado V2 en un mensaje de Telegram seguro (≤4096)."""
    if resultado.total == 0:
        partes = [TEXTO_SIN_RESULTADOS]
    else:
        partes = [
            f"🔍 Resultados para «{resultado.consulta}» ({resultado.total}):",
            "",
        ]
        for item in resultado.items[:LIMITE_RESULTADOS]:
            partes.append(_formatear_item(item))
            partes.append("")
        adicionales = resultado.total - min(LIMITE_RESULTADOS, len(resultado.items))
        if adicionales > 0:
            partes.append(f"…y {adicionales} resultado(s) más. Afina tu búsqueda para verlos.")
        partes.append(TEXTO_AVISO_EXISTENCIAS)

    for aviso in resultado.avisos:
        partes.append(f"⚠️ {aviso}")

    texto = "\n".join(partes)
    if len(texto) > LONGITUD_MAXIMA_TELEGRAM:
        texto = texto[:LONGITUD_SEGURA].rstrip() + "\n\n…(mensaje resumido por longitud)"
    return texto
