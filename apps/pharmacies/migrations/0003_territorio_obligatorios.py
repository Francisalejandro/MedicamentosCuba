# Convierte en obligatorios los campos territoriales añadidos en 0002.
#
# Esta migración no rellena códigos ni claves normalizadas: si existiera una
# fila con NULL, PostgreSQL rechazaría el ``SET NOT NULL`` y la migración
# fallaría. Ese fallo es deliberado. La base verificada en la Subfase 11B tiene
# las tablas ``pharmacies_provincia`` y ``pharmacies_municipio`` vacías, por lo
# que la operación es segura. En cualquier otro entorno, los datos deben
# corregirse con un procedimiento administrativo antes de aplicarla.

import django.core.validators
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("pharmacies", "0002_territorio_codigos"),
    ]

    operations = [
        migrations.AlterField(
            model_name="provincia",
            name="codigo",
            field=models.CharField(
                help_text=(
                    "Código oficial de dos dígitos del CoDPA. El código 40 "
                    "corresponde al Municipio Especial Isla de la Juventud."
                ),
                max_length=2,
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
        migrations.AlterField(
            model_name="provincia",
            name="nombre_normalizado",
            field=models.CharField(
                editable=False,
                help_text=(
                    "Clave de búsqueda sin tildes ni distinción de mayúsculas."
                ),
                max_length=120,
                unique=True,
                verbose_name="nombre normalizado",
            ),
        ),
        migrations.AlterField(
            model_name="municipio",
            name="codigo",
            field=models.CharField(
                help_text=(
                    "Código oficial de cuatro dígitos. Los dos primeros "
                    "coinciden con el código de la provincia."
                ),
                max_length=4,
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
        migrations.AlterField(
            model_name="municipio",
            name="nombre_normalizado",
            field=models.CharField(
                editable=False,
                help_text=(
                    "Clave de búsqueda sin tildes ni distinción de mayúsculas."
                ),
                max_length=120,
                verbose_name="nombre normalizado",
            ),
        ),
    ]
