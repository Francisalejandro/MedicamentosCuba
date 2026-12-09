# Migración de esquema del modelo ampliado de medicamentos.
#
# No carga el catálogo piloto y no transforma datos de forma ambigua. Los campos
# nuevos se añaden opcionales; la clave normalizada se calcula desde el nombre
# original y luego se vuelve obligatoria. No se eliminan campos heredados.

import django.core.validators
from django.db import migrations, models
import django.db.models.deletion
import django.utils.timezone


def normalizar_actual(valor):
    from apps.medicines.normalizacion import normalizar_nombre

    return normalizar_nombre(valor)


def normalizar_antiguo(valor):
    return " ".join((valor or "").split()).casefold()


def recalcular_claves(apps, schema_editor):
    Medicamento = apps.get_model("medicines", "Medicamento")
    PrincipioActivo = apps.get_model("medicines", "PrincipioActivo")
    for medicamento in Medicamento.objects.all().iterator():
        Medicamento.objects.filter(pk=medicamento.pk).update(
            nombre_normalizado=normalizar_actual(medicamento.nombre)
        )
    for principio in PrincipioActivo.objects.all().iterator():
        PrincipioActivo.objects.filter(pk=principio.pk).update(
            nombre_normalizado=normalizar_actual(principio.nombre)
        )


def restaurar_claves(apps, schema_editor):
    Medicamento = apps.get_model("medicines", "Medicamento")
    PrincipioActivo = apps.get_model("medicines", "PrincipioActivo")
    for medicamento in Medicamento.objects.all().iterator():
        Medicamento.objects.filter(pk=medicamento.pk).update(
            nombre_normalizado=normalizar_antiguo(medicamento.nombre)
        )
    for principio in PrincipioActivo.objects.all().iterator():
        PrincipioActivo.objects.filter(pk=principio.pk).update(
            nombre_normalizado=normalizar_antiguo(principio.nombre)
        )


class Migration(migrations.Migration):

    dependencies = [
        ("medicines", "0004_principioactivo_nombre_normalizado"),
    ]

    operations = [
        migrations.AddField(
            model_name="medicamento",
            name="codigo_cup",
            field=models.CharField(
                blank=True,
                help_text=(
                    "Código oficial de 14 dígitos del Cuadro Básico de "
                    "Medicamentos."
                ),
                max_length=14,
                null=True,
                validators=[
                    django.core.validators.RegexValidator(
                        "^\\d{14}$",
                        "El código CUP debe tener exactamente catorce dígitos.",
                    )
                ],
                verbose_name="código CUP",
            ),
        ),
        migrations.AddField(
            model_name="medicamento",
            name="nombre_normalizado",
            field=models.CharField(
                db_index=True,
                default="",
                editable=False,
                help_text=(
                    "Clave de búsqueda sin tildes ni distinción de mayúsculas. "
                    "No es única."
                ),
                max_length=200,
                verbose_name="nombre normalizado",
            ),
        ),
        migrations.AddField(
            model_name="medicamento",
            name="forma_farmaceutica",
            field=models.CharField(
                blank=True,
                help_text="Por ejemplo: tabletas, cápsulas, crema, colirio.",
                max_length=100,
                null=True,
                verbose_name="forma farmacéutica",
            ),
        ),
        migrations.AddField(
            model_name="medicamento",
            name="presentacion_comercial",
            field=models.CharField(
                blank=True,
                help_text="Recipiente: estuche, frasco, tubo, ampolla, bulbo.",
                max_length=100,
                null=True,
                verbose_name="presentación comercial",
            ),
        ),
        migrations.AddField(
            model_name="medicamento",
            name="contenido_envase",
            field=models.CharField(
                blank=True,
                help_text="Por ejemplo: 20 tabletas, 60 ml, 5 ml.",
                max_length=100,
                null=True,
                verbose_name="contenido del envase",
            ),
        ),
        # La M2M original creó la tabla medicines_medicamento_principios_activos
        # con id, medicamento_id y principioactivo_id. El modelo intermedio se
        # asocia a esa misma tabla: solo cambia el estado de Django y se añaden
        # dos columnas nuevas, sin recrear la tabla ni perder relaciones.
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.CreateModel(
                    name="MedicamentoPrincipio",
                    fields=[
                        (
                            "id",
                            models.BigAutoField(
                                auto_created=True,
                                primary_key=True,
                                serialize=False,
                                verbose_name="ID",
                            ),
                        ),
                        (
                            "medicamento",
                            models.ForeignKey(
                                on_delete=django.db.models.deletion.CASCADE,
                                related_name="principios_detalle",
                                to="medicines.medicamento",
                                verbose_name="medicamento",
                            ),
                        ),
                        (
                            "principio_activo",
                            models.ForeignKey(
                                db_column="principioactivo_id",
                                on_delete=django.db.models.deletion.PROTECT,
                                related_name="medicamentos_detalle",
                                to="medicines.principioactivo",
                                verbose_name="principio activo",
                            ),
                        ),
                    ],
                    options={
                        "db_table": "medicines_medicamento_principios_activos",
                        "verbose_name": "principio activo del medicamento",
                        "verbose_name_plural": (
                            "principios activos del medicamento"
                        ),
                        "ordering": ("orden", "pk"),
                        # Restricción única ya presente en la tabla M2M creada
                        # por 0002: se registra en el estado, sin DDL nuevo.
                        "constraints": [
                            models.UniqueConstraint(
                                fields=("medicamento", "principio_activo"),
                                name=(
                                    "medicines_medicamento_pr_medicamento_id_"
                                    "principio_206c39fc_uniq"
                                ),
                            ),
                        ],
                    },
                ),
                migrations.AlterField(
                    model_name="medicamento",
                    name="principios_activos",
                    field=models.ManyToManyField(
                        blank=True,
                        help_text=(
                            "Permite representar medicamentos con más de un "
                            "principio activo."
                        ),
                        related_name="medicamentos",
                        through="medicines.MedicamentoPrincipio",
                        to="medicines.principioactivo",
                        verbose_name="principios activos",
                    ),
                ),
            ],
            database_operations=[],
        ),
        migrations.AddField(
            model_name="medicamentoprincipio",
            name="orden",
            field=models.PositiveSmallIntegerField(
                blank=True, null=True, verbose_name="orden"
            ),
        ),
        migrations.AddField(
            model_name="medicamentoprincipio",
            name="concentracion_componente",
            field=models.CharField(
                blank=True,
                max_length=100,
                null=True,
                verbose_name="concentración del componente",
            ),
        ),
        migrations.CreateModel(
            name="FuenteCatalogo",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("institucion", models.CharField(max_length=200, verbose_name="institución")),
                (
                    "nombre_documento",
                    models.CharField(
                        max_length=200, verbose_name="nombre del documento"
                    ),
                ),
                (
                    "anio",
                    models.PositiveSmallIntegerField(
                        blank=True, null=True, verbose_name="año o edición"
                    ),
                ),
                ("url", models.URLField(blank=True, verbose_name="URL de referencia")),
                ("sha256", models.CharField(blank=True, max_length=64, verbose_name="SHA-256")),
                ("observaciones", models.TextField(blank=True, verbose_name="observaciones")),
            ],
            options={
                "verbose_name": "fuente del catálogo",
                "verbose_name_plural": "fuentes del catálogo",
                "ordering": ("institucion", "nombre_documento"),
            },
        ),
        migrations.CreateModel(
            name="RegistroProcedenciaMedicamento",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                (
                    "codigo_cup_fuente",
                    models.CharField(
                        blank=True, max_length=14, verbose_name="CUP en la fuente"
                    ),
                ),
                (
                    "descripcion_original",
                    models.TextField(blank=True, verbose_name="descripción original"),
                ),
                (
                    "pagina_fuente",
                    models.PositiveSmallIntegerField(
                        blank=True, null=True, verbose_name="página de la fuente"
                    ),
                ),
                (
                    "estado_verificacion",
                    models.CharField(
                        choices=[
                            ("pendiente", "Pendiente"),
                            ("verificado", "Verificado"),
                            ("rechazado", "Rechazado"),
                        ],
                        db_index=True,
                        default="pendiente",
                        max_length=20,
                        verbose_name="estado de verificación",
                    ),
                ),
                (
                    "metodo_verificacion",
                    models.CharField(
                        choices=[
                            ("extraccion_textual", "Extracción textual"),
                            ("contraste_documental", "Contraste documental"),
                            ("revision_visual", "Revisión visual"),
                        ],
                        default="extraccion_textual",
                        max_length=25,
                        verbose_name="método de verificación",
                    ),
                ),
                ("observaciones", models.TextField(blank=True, verbose_name="observaciones")),
                (
                    "es_edicion_actual",
                    models.BooleanField(
                        default=False, verbose_name="edición de referencia"
                    ),
                ),
                (
                    "fecha_incorporacion",
                    models.DateTimeField(
                        default=django.utils.timezone.now,
                        editable=False,
                        verbose_name="fecha de incorporación",
                    ),
                ),
                (
                    "fuente",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="registros",
                        to="medicines.fuentecatalogo",
                        verbose_name="fuente",
                    ),
                ),
                (
                    "medicamento",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="procedencias",
                        to="medicines.medicamento",
                        verbose_name="medicamento",
                    ),
                ),
            ],
            options={
                "verbose_name": "procedencia del medicamento",
                "verbose_name_plural": "procedencias de medicamentos",
                "ordering": ("-fecha_incorporacion", "-pk"),
            },
        ),
        migrations.RunPython(recalcular_claves, restaurar_claves),
        migrations.AlterField(
            model_name="medicamento",
            name="nombre_normalizado",
            field=models.CharField(
                db_index=True,
                editable=False,
                help_text=(
                    "Clave de búsqueda sin tildes ni distinción de mayúsculas. "
                    "No es única."
                ),
                max_length=200,
                verbose_name="nombre normalizado",
            ),
        ),
        migrations.AddConstraint(
            model_name="medicamento",
            constraint=models.UniqueConstraint(
                condition=models.Q(("codigo_cup__isnull", False)),
                fields=("codigo_cup",),
                name="medicamento_cup_unico",
                violation_error_message="Ya existe un medicamento con ese código CUP.",
            ),
        ),
        migrations.AlterField(
            model_name="medicamento",
            name="presentacion",
            field=models.CharField(
                help_text="Campo heredado: texto original de presentación.",
                max_length=100,
                verbose_name="presentación",
            ),
        ),
    ]
