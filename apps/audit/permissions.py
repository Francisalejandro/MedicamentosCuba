"""Control interno de escritura del historial de auditoría.

Los registros solo se crean desde ``apps.audit.services.registrar_auditoria()``.
El modelo y su QuerySet comprueban esta bandera antes de insertar. El contexto
es local a cada hilo/tarea, por lo que no altera las transacciones ni afecta a
otras peticiones concurrentes.

Código con privilegios podría importar este módulo y abrir el contexto; es una
decisión consciente y documentada, no un mecanismo de seguridad frente a
código arbitrario del servidor. SQL directo tampoco puede bloquearse aquí.
"""

from contextlib import contextmanager
from contextvars import ContextVar

_escritura_autorizada = ContextVar(
    "auditoria_escritura_autorizada", default=False
)


@contextmanager
def escritura_desde_servicio():
    """Autoriza temporalmente una inserción realizada por el servicio."""
    token = _escritura_autorizada.set(True)
    try:
        yield
    finally:
        _escritura_autorizada.reset(token)


def escritura_autorizada():
    """Indica si la inserción actual proviene del servicio centralizado."""
    return _escritura_autorizada.get()
