# Migración de esquema del catálogo territorial.
#
# Estrategia segura en dos pasos:
#   1. Esta migración añade los campos como opcionales y crea las restricciones.
#   2. ``0003_territorio_obligatorios`` los convierte en obligatorios.
#
# La base de datos verificada en la Subfase 11B tiene las tablas territoriales
# vacías, por lo que el paso 2 es seguro. Si en otro entorno existieran filas
# sin código, el paso 2 fallará en lugar de inventar códigos: la corrección
# debe hacerse con un procedimiento administrativo controlado.

import django.core.validators
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("pharmacies", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="provincia",
            name="codigo",
            field=models.CharField(
                help_text=(
                    "Código oficial de dos dígitos del CoDPA. El código 40 "
                    "corresponde al Municipio Especial Isla de la Juventud."
                ),
                max_length=2,
                null=True,
                unique=True,
                validators=[
                    django.core.validators.RegexValidator(
                        "^\\d{2}$",
                        "El código territorial debe tener exactamente dos "
                        "dígitos.",
                    )
                ],
                verbose_name="código CoDPA",
            ),
        ),
        migrations.AddField(
            model_name="provincia",
            name="nombre_normalizado",
            field=models.CharField(
                editable=False,
                help_text=(
                    "Clave de búsqueda sin tildes ni distinción de mayúsculas."
                ),
                max_length=120,
                null=True,
                unique=True,
                verbose_name="nombre normalizado",
            ),
        ),
        migrations.AddField(
            model_name="provincia",
            name="tipo",
            field=models.CharField(
                choices=[
                    ("provincia", "Provincia"),
                    ("municipio_especial", "Municipio especial"),
                ],
                default="provincia",
                help_text=(
                    "Se deriva del código: el código 40 es un municipio "
                    "especial."
                ),
                max_length=20,
                verbose_name="tipo",
            ),
        ),
        migrations.AddField(
            model_name="provincia",
            name="habilitado",
            field=models.BooleanField(
                default=True,
                help_text=(
                    "Las divisiones deshabilitadas se conservan, pero no se "
                    "ofrecen para registros nuevos."
                ),
                verbose_name="habilitado",
            ),
        ),
        migrations.AddField(
            model_name="municipio",
            name="codigo",
            field=models.CharField(
                help_text=(
                    "Código oficial de cuatro dígitos. Los dos primeros "
                    "coinciden con el código de la provincia."
                ),
                max_length=4,
                null=True,
                unique=True,
                validators=[
                    django.core.validators.RegexValidator(
                        "^\\d{4}$",
                        "El código territorial debe tener exactamente cuatro "
                        "dígitos.",
                    )
                ],
                verbose_name="código CoDPA",
            ),
        ),
        migrations.AddField(
            model_name="municipio",
            name="nombre_normalizado",
            field=models.CharField(
                editable=False,
                help_text=(
                    "Clave de búsqueda sin tildes ni distinción de mayúsculas."
                ),
                max_length=120,
                null=True,
                verbose_name="nombre normalizado",
            ),
        ),
        migrations.AddConstraint(
            model_name="municipio",
            constraint=models.UniqueConstraint(
                fields=("nombre_normalizado", "provincia"),
                name="municipio_normalizado_unico_por_provincia",
                violation_error_message=(
                    "Ya existe un municipio con ese nombre normalizado en la "
                    "provincia."
                ),
            ),
        ),
        migrations.AddConstraint(
            model_name="municipio",
            constraint=models.CheckConstraint(
                condition=models.Q(("codigo__regex", "^\\d{4}$")),
                name="municipio_codigo_cuatro_digitos",
                violation_error_message=(
                    "El código del municipio debe tener cuatro dígitos."
                ),
            ),
        ),
        migrations.AddConstraint(
            model_name="provincia",
            constraint=models.CheckConstraint(
                condition=models.Q(("codigo__regex", "^\\d{2}$")),
                name="provincia_codigo_dos_digitos",
                violation_error_message=(
                    "El código de la provincia debe tener dos dígitos."
                ),
            ),
        ),
        migrations.AddConstraint(
            model_name="provincia",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(("tipo", "municipio_especial"), _negated=True),
                    ("codigo", "40"),
                    _connector="OR",
                ),
                name="provincia_especial_codigo_40",
                violation_error_message=(
                    "Solo el código 40 puede ser un municipio especial."
                ),
            ),
        ),
        migrations.AddConstraint(
            model_name="provincia",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(("codigo", "40"), _negated=True),
                    ("tipo", "municipio_especial"),
                    _connector="OR",
                ),
                name="provincia_codigo_40_especial",
                violation_error_message=(
                    "El código 40 debe registrarse como municipio especial."
                ),
            ),
        ),
        migrations.AddConstraint(
            model_name="farmacia",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("estado__in", ["activa", "suspendida"])
                ),
                name="farmacia_estado_valido",
                violation_error_message=(
                    "El estado de la farmacia debe ser «activa» o "
                    "«suspendida»."
                ),
            ),
        ),
    ]
