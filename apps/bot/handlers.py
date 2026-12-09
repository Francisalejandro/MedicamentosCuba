"""Manejadores del bot de MedicamentosCuba (Fase 4, Tarea 2).

Comandos: ``/start`` y ``/ayuda``. Búsqueda: cualquier mensaje de texto que
no sea un comando se interpreta como consulta y se delega en el Buscador V2
(``buscar_medicamentos_v2``) mediante ``sync_to_async``. El bot es una capa
de presentación: no consulta la base de datos directamente y no duplica la
lógica del buscador (contrato de la Etapa G).

Los mensajes usan texto plano y no exponen datos internos del catálogo ni
del sistema.
"""

import logging

from asgiref.sync import sync_to_async
from django.core.exceptions import ValidationError
from telegram import Update
from telegram.ext import ContextTypes

from apps.bot import presentacion
from apps.search.services_v2 import buscar_medicamentos_v2

logger = logging.getLogger(__name__)

LONGITUD_MAXIMA_CONSULTA = 120

TEXTO_BIENVENIDA = (
    "¡Bienvenido a MedicamentosCuba! 💊\n\n"
    "Te ayudamos a encontrar medicamentos en Cuba y consultar información "
    "sobre su disponibilidad.\n\n"
    "Escribe el nombre del medicamento que deseas buscar para comenzar."
)

TEXTO_AYUDA = (
    "Puedes buscar medicamentos escribiendo su nombre —comercial o "
    "genérico—, un principio activo o un término aproximado: el bot tolera "
    "pequeñas erratas.\n\n"
    "Ejemplos: amoxicilina · estracip · amoxilina\n\n"
    "También puedes indicar la concentración, por ejemplo: "
    "amoxicilina 500 mg.\n\n"
    "Recuerda: la información de existencias es reportada por las farmacias "
    "y puede cambiar; no garantiza la disponibilidad física del medicamento."
)

TEXTO_ERROR_INESPERADO = presentacion.TEXTO_ERROR_INESPERADO


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Responde a ``/start`` con la bienvenida y el propósito del bot."""
    await update.message.reply_text(TEXTO_BIENVENIDA)


async def ayuda(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Responde a ``/ayuda`` explicando cómo buscar medicamentos."""
    await update.message.reply_text(TEXTO_AYUDA)


async def mensaje(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Interpreta un mensaje de texto como consulta del Buscador V2."""
    consulta = (update.message.text or "").strip()
    if not consulta:
        await update.message.reply_text(presentacion.TEXTO_CONSULTA_VACIA)
        return
    if len(consulta) > LONGITUD_MAXIMA_CONSULTA:
        await update.message.reply_text(
            presentacion.TEXTO_ERROR_CONSULTA_LARGA
        )
        return

    try:
        resultado = await sync_to_async(
            buscar_medicamentos_v2, thread_sensitive=True
        )(consulta)
    except ValidationError as error:
        await update.message.reply_text("\n".join(error.messages))
        return
    except Exception:
        # Sin trazas, tokens, URLs ni datos de conexión al usuario.
        logger.exception("Error inesperado al buscar desde el bot")
        await update.message.reply_text(presentacion.TEXTO_ERROR_INESPERADO)
        return

    await update.message.reply_text(presentacion.formatear_resultado(resultado))
