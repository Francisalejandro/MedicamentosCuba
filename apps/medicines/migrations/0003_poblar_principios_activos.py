# Generada manualmente: migra los principios activos existentes al nuevo catálogo.

from django.db import migrations


def poblar_principios_activos(apps, schema_editor):
    """Crea los principios citados en los medicamentos y los asocia.

    Conserva el texto original de ``Medicamento.principio_activo`` y evita
    duplicados sin distinción de mayúsculas. Los nombres compuestos con ``+``
    se separan en varios principios del catálogo.
    """
    Medicamento = apps.get_model("medicines", "Medicamento")
    PrincipioActivo = apps.get_model("medicines", "PrincipioActivo")
    Through = Medicamento.principios_activos.through

    for medicamento in Medicamento.objects.all().iterator():
        nombres = [
            " ".join(parte.split())
            for parte in (medicamento.principio_activo or "").split("+")
            if parte.strip()
        ]
        principios = []
        for nombre in nombres:
            if not nombre:
                continue
            principio = next(
                (
                    item
                    for item in PrincipioActivo.objects.all()
                    if item.nombre.casefold() == nombre.casefold()
                ),
                None,
            )
            if principio is None:
                principio = PrincipioActivo.objects.create(
                    nombre=nombre, habilitado=True
                )
            if principio not in principios:
                principios.append(principio)
        for principio in principios:
            Through.objects.get_or_create(
                medicamento=medicamento,
                principioactivo=principio,
            )


def limpiar_principios_activos(apps, schema_editor):
    """Elimina el catálogo creado por la migración forward."""
    PrincipioActivo = apps.get_model("medicines", "PrincipioActivo")
    PrincipioActivo.objects.all().delete()


class Migration(migrations.Migration):
    dependencies = [
        ("medicines", "0002_principioactivo_medicamento_principios_activos"),
    ]

    operations = [
        migrations.RunPython(
            poblar_principios_activos,
            limpiar_principios_activos,
        ),
    ]
