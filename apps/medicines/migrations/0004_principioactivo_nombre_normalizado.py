# Generada manualmente: añade la clave normalizada y la vuelve única.

from django.db import migrations, models


def normalizar_nombres(apps, schema_editor):
    """Rellena la clave normalizada de los registros existentes."""
    PrincipioActivo = apps.get_model("medicines", "PrincipioActivo")
    for principio in PrincipioActivo.objects.all().iterator():
        texto = " ".join((principio.nombre or "").split())
        PrincipioActivo.objects.filter(pk=principio.pk).update(
            nombre=texto,
            nombre_normalizado=texto.casefold(),
        )


def limpiar_normalizacion(apps, schema_editor):
    """La reversión elimina la columna añadida."""
    pass


class Migration(migrations.Migration):
    dependencies = [
        ("medicines", "0003_poblar_principios_activos"),
    ]

    operations = [
        migrations.AddField(
            model_name="principioactivo",
            name="nombre_normalizado",
            field=models.CharField(
                default="",
                editable=False,
                help_text="Clave casefold del nombre, sin espacios sobrantes.",
                max_length=200,
                verbose_name="nombre normalizado",
            ),
        ),
        migrations.RunPython(
            normalizar_nombres,
            limpiar_normalizacion,
        ),
        migrations.AlterField(
            model_name="principioactivo",
            name="nombre_normalizado",
            field=models.CharField(
                editable=False,
                help_text="Clave casefold del nombre, sin espacios sobrantes.",
                max_length=200,
                unique=True,
                verbose_name="nombre normalizado",
            ),
        ),
    ]
