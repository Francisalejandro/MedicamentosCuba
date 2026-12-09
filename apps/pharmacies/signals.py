"""Señales que mantienen coherentes las cuentas y su historial laboral.

La aplicación ``accounts`` no importa modelos de ``pharmacies``. Estas señales
viven en ``pharmacies`` y se conectan cuando la aplicación termina de cargarse.

Reglas que se aplican en el guardado de un usuario:

- Si se desactiva una cuenta, sus asignaciones activas se cierran con la fecha
  local actual (o con la fecha de inicio si la asignación empieza en el futuro).
  Nunca se eliminan: el historial se conserva.
- Si se intenta cambiar el rol mientras existe una asignación activa, se
  rechaza el guardado. La persona debe cerrar primero la asignación.

``User.save()`` envuelve la desactivación en ``transaction.atomic()``, de modo
que el cierre realizado aquí y el guardado del usuario se confirman o se
revierten juntos. Para dar de baja a un trabajador debe usarse el servicio
centralizado ``apps.accounts.services.desactivar_trabajador()``: cierra las
asignaciones y guarda la desactivación en una sola transacción, sin depender de
``QuerySet.update(is_active=False)``, que no dispara señales ni validaciones.
Esta señal permanece como red de seguridad para guardados ordinarios.
"""

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db.models.signals import pre_save
from django.dispatch import receiver
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from .models import AsignacionFarmacia

User = get_user_model()


@receiver(pre_save, sender=User)
def proteger_asignaciones_al_modificar_usuario(
    sender, instance, update_fields=None, **kwargs
):
    """Cierra asignaciones al desactivar y bloquea cambios de rol incompatibles."""
    if instance.pk is None:
        return

    campos_actualizados = set(update_fields) if update_fields is not None else None
    asignaciones = AsignacionFarmacia.objects.filter(trabajador_id=instance.pk)

    if campos_actualizados is None or "role" in campos_actualizados:
        rol_anterior = (
            sender._default_manager.filter(pk=instance.pk)
            .values_list("role", flat=True)
            .first()
        )
        if (
            rol_anterior is not None
            and rol_anterior != instance.role
            and asignaciones.filter(fecha_fin__isnull=True).exists()
        ):
            raise ValidationError(
                {
                    "role": _(
                        "No se puede cambiar el rol mientras el trabajador tenga "
                        "una asignación activa. Cierre primero la asignación."
                    )
                }
            )

    if not instance.is_active and (
        campos_actualizados is None or "is_active" in campos_actualizados
    ):
        fecha_cierre = timezone.localdate()
        for asignacion in asignaciones.filter(fecha_fin__isnull=True):
            # Si la asignación empieza en el futuro, se cierra en su fecha de
            # inicio para no violar la restricción fecha_fin >= fecha_inicio.
            asignacion.cerrar(max(fecha_cierre, asignacion.fecha_inicio))
