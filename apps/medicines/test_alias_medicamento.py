"""Pruebas del sistema de alias de medicamentos (Etapa B del Buscador V2).

Se ejecutan con ``config.settings_tests`` (SQLite en memoria). No crean
datos permanentes ni conectan con PostgreSQL.

La importación de alias se prueba contra el catálogo piloto real: el único
nombre comercial del JSON es «Estracip» (CUP 33893441110000,
Ciproterona + Etinilestradiol).
"""

from io import StringIO

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse

from apps.medicines.models import (
    AliasMedicamento,
    FuenteCatalogo,
    Medicamento,
    MedicamentoPrincipio,
    PrincipioActivo,
    RegistroProcedenciaMedicamento,
)

User = get_user_model()
PASSWORD = "Clave-Alias-2026!"


def crear_medicamento(
    nombre="Amoxicilina",
    concentracion="500 mg",
    presentacion="Cápsulas",
):
    """Crea un medicamento válido con identidad única."""
    return Medicamento.objects.create(
        nombre=nombre,
        principio_activo=nombre,
        concentracion=concentracion,
        presentacion=presentacion,
    )


def importar(*argumentos):
    """Ejecuta el importador capturando su salida."""
    salida = StringIO()
    call_command("importar_catalogo_piloto", *argumentos, stdout=salida)
    return salida.getvalue()


class CreacionYNormalizacionTests(TestCase):
    """Creación, normalización y unicidad por medicamento."""

    def test_crea_alias_y_normaliza_la_clave(self):
        medicamento = crear_medicamento()
        alias = AliasMedicamento.objects.create(
            medicamento=medicamento, nombre="  Estracip  "
        )
        self.assertEqual(alias.nombre, "Estracip")
        self.assertEqual(alias.nombre_normalizado, "estracip")
        self.assertEqual(medicamento.alias.count(), 1)

    def test_el_nombre_original_conserva_tildes(self):
        medicamento = crear_medicamento()
        alias = AliasMedicamento.objects.create(
            medicamento=medicamento, nombre="Ácido nalidíxico"
        )
        self.assertEqual(alias.nombre, "Ácido nalidíxico")
        self.assertEqual(alias.nombre_normalizado, "acido nalidixico")

    def test_rechaza_alias_vacio(self):
        medicamento = crear_medicamento()
        with self.assertRaises(ValidationError):
            AliasMedicamento.objects.create(medicamento=medicamento, nombre="   ")

    def test_rechaza_duplicado_para_el_mismo_medicamento(self):
        medicamento = crear_medicamento()
        AliasMedicamento.objects.create(medicamento=medicamento, nombre="Estracip")
        with self.assertRaises(ValidationError):
            AliasMedicamento.objects.create(
                medicamento=medicamento, nombre="ESTRACIP"
            )
        self.assertEqual(AliasMedicamento.objects.count(), 1)

    def test_la_base_de_datos_impone_la_unicidad_por_medicamento(self):
        """La restricción única (medicamento, nombre_normalizado) existe.

        ``bulk_create`` no pasa por ``save()``, así que la clave se fija
        explícitamente para comprobar la restricción al nivel de la base de
        datos (el modelo ya la valida en Python en los demás casos).
        """
        medicamento = crear_medicamento()
        AliasMedicamento.objects.create(medicamento=medicamento, nombre="Estracip")
        with self.assertRaises(IntegrityError), transaction.atomic():
            AliasMedicamento.objects.bulk_create(
                [
                    AliasMedicamento(
                        medicamento=medicamento,
                        nombre="Estracip",
                        nombre_normalizado="estracip",
                    )
                ]
            )


class AliasCompartidoTests(TestCase):
    """Un mismo alias puede pertenecer a varios medicamentos válidos."""

    def test_mismo_alias_en_dos_medicamentos(self):
        primero = crear_medicamento("Medicamento Uno", "1 mg", "Tabletas")
        segundo = crear_medicamento("Medicamento Dos", "2 mg", "Tabletas")
        AliasMedicamento.objects.create(medicamento=primero, nombre="Marca Compartida")
        AliasMedicamento.objects.create(medicamento=segundo, nombre="Marca Compartida")
        self.assertEqual(AliasMedicamento.objects.count(), 2)

    def test_recupera_todos_los_medicamentos_de_un_alias_compartido(self):
        """Sin alias compartido se selecciona arbitrariamente uno solo."""
        primero = crear_medicamento("Medicamento Uno", "1 mg", "Tabletas")
        segundo = crear_medicamento("Medicamento Dos", "2 mg", "Tabletas")
        AliasMedicamento.objects.create(medicamento=primero, nombre="Marca Compartida")
        AliasMedicamento.objects.create(medicamento=segundo, nombre="Marca Compartida")
        medicamentos = set(
            AliasMedicamento.objects.filter(
                nombre_normalizado="marca compartida"
            ).values_list("medicamento_id", flat=True)
        )
        self.assertEqual(medicamentos, {primero.pk, segundo.pk})


class TipoOrigenYActualizacionTests(TestCase):
    """Valores por defecto, opciones válidas y recálculo de la clave."""

    def test_valores_por_defecto(self):
        alias = AliasMedicamento.objects.create(
            medicamento=crear_medicamento(), nombre="Estracip"
        )
        self.assertEqual(alias.tipo, AliasMedicamento.TipoAlias.COMERCIAL)
        self.assertEqual(alias.origen, AliasMedicamento.OrigenAlias.MANUAL)
        self.assertTrue(alias.activo)
        self.assertIsNotNone(alias.fecha_creacion)
        self.assertIsNotNone(alias.fecha_actualizacion)

    def test_tipo_invalido_rechazado(self):
        with self.assertRaises(ValidationError):
            AliasMedicamento.objects.create(
                medicamento=crear_medicamento(),
                nombre="Estracip",
                tipo="fantasma",
            )

    def test_update_fields_recalcula_la_clave(self):
        alias = AliasMedicamento.objects.create(
            medicamento=crear_medicamento(), nombre="Estracip"
        )
        alias.nombre = "Estracíp Modificado"
        alias.save(update_fields=["nombre"])
        alias.refresh_from_db()
        self.assertEqual(alias.nombre, "Estracíp Modificado")
        self.assertEqual(alias.nombre_normalizado, "estracip modificado")


class RelacionesYBorradoTests(TestCase):
    """Propiedad del alias respecto al medicamento."""

    def test_eliminar_medicamento_elimina_sus_alias(self):
        medicamento = crear_medicamento()
        AliasMedicamento.objects.create(medicamento=medicamento, nombre="Estracip")
        medicamento.delete()
        self.assertEqual(AliasMedicamento.objects.count(), 0)

    def test_eliminar_alias_no_toca_el_medicamento(self):
        medicamento = crear_medicamento()
        alias = AliasMedicamento.objects.create(
            medicamento=medicamento, nombre="Estracip"
        )
        alias.delete()
        self.assertTrue(Medicamento.objects.filter(pk=medicamento.pk).exists())

    def test_str(self):
        medicamento = crear_medicamento()
        alias = AliasMedicamento.objects.create(
            medicamento=medicamento, nombre="Estracip"
        )
        self.assertTrue(str(alias).startswith("Estracip → Amoxicilina"))


class AdministracionAliasTests(TestCase):
    """El panel de administración lista alias y los edita inline."""

    def setUp(self):
        self.admin = User.objects.create_user(
            "admin_alias",
            "admin_alias@example.com",
            PASSWORD,
            role=User.Role.ADMIN,
        )
        self.medicamento = crear_medicamento(
            "Ciproterona + Etinilestradiol", "2 mg + 0,03 mg", "Tabletas"
        )
        self.alias = AliasMedicamento.objects.create(
            medicamento=self.medicamento, nombre="Estracip"
        )

    def test_el_listado_muestra_los_alias(self):
        self.client.force_login(self.admin)
        respuesta = self.client.get(
            reverse("admin:medicines_aliasmedicamento_changelist")
        )
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "Estracip")

    def test_el_medicamento_muestra_el_inline_de_alias(self):
        self.client.force_login(self.admin)
        respuesta = self.client.get(
            reverse(
                "admin:medicines_medicamento_change", args=[self.medicamento.pk]
            )
        )
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "Estracip")

    def test_un_ciudadano_no_entra_al_listado(self):
        ciudadano = User.objects.create_user(
            "ciudadano_alias",
            "ciudadano_alias@example.com",
            PASSWORD,
            role=User.Role.CITIZEN,
        )
        self.client.force_login(ciudadano)
        respuesta = self.client.get(
            reverse("admin:medicines_aliasmedicamento_changelist")
        )
        self.assertEqual(respuesta.status_code, 302)
        self.assertIn("login", respuesta["Location"])


class ImportacionAliasTests(TestCase):
    """El importador crea el alias comercial «Estracip» de forma idempotente."""

    def test_simulacion_no_crea_alias(self):
        importar()
        self.assertEqual(AliasMedicamento.objects.count(), 0)
        self.assertEqual(Medicamento.objects.count(), 0)

    def test_importacion_crea_el_alias_comercial_estracip(self):
        importar("--escribir")
        medicamento = Medicamento.objects.get(
            nombre="Ciproterona + Etinilestradiol"
        )
        alias = AliasMedicamento.objects.get(medicamento=medicamento)
        self.assertEqual(alias.nombre, "Estracip")
        self.assertEqual(alias.nombre_normalizado, "estracip")
        self.assertEqual(alias.tipo, AliasMedicamento.TipoAlias.COMERCIAL)
        self.assertEqual(alias.origen, AliasMedicamento.OrigenAlias.CATALOGO)
        self.assertTrue(alias.activo)
        # Único alias de todo el catálogo: no se inventan alias.
        self.assertEqual(AliasMedicamento.objects.count(), 1)

    def test_importacion_no_modifica_datos_ajenos_al_alias(self):
        importar("--escribir")
        medicamento = Medicamento.objects.get(
            nombre="Ciproterona + Etinilestradiol"
        )
        self.assertEqual(medicamento.concentracion, "2 mg + 0,03 mg")
        self.assertEqual(medicamento.forma_farmaceutica, "Tabletas")
        relaciones = medicamento.principios_detalle.order_by("orden")
        self.assertEqual(
            list(
                relaciones.values_list("principio_activo__nombre", flat=True)
            ),
            ["Ciproterona", "Etinilestradiol"],
        )
        # No se atribuyen componentes de concentraciones combinadas.
        self.assertEqual(
            relaciones.filter(concentracion_componente__isnull=False).count(),
            0,
        )

    def test_segunda_importacion_no_duplica_alias(self):
        importar("--escribir")
        salida = importar("--escribir")
        self.assertEqual(AliasMedicamento.objects.count(), 1)
        self.assertIn(
            "Alias de medicamentos: 0 nuevos, 1 existentes, 0 con conflicto.",
            salida,
        )

    def test_alias_manual_no_se_sobrescribe(self):
        importar("--escribir")
        alias = AliasMedicamento.objects.get(nombre="Estracip")
        alias.origen = AliasMedicamento.OrigenAlias.MANUAL
        alias.save(update_fields=["origen"])
        alias.refresh_from_db()

        with self.assertRaises(CommandError) as contexto:
            importar("--escribir")

        self.assertIn("alias", str(contexto.exception))
        alias.refresh_from_db()
        self.assertEqual(
            alias.origen, AliasMedicamento.OrigenAlias.MANUAL
        )
        self.assertEqual(AliasMedicamento.objects.count(), 1)
        # El medicamento queda intacto: nada se escribió.
        medicamento = Medicamento.objects.get(
            nombre="Ciproterona + Etinilestradiol"
        )
        self.assertEqual(medicamento.concentracion, "2 mg + 0,03 mg")

    def test_alias_compartido_se_conserva_en_importacion(self):
        previo = crear_medicamento("Medicamento Previo", "1 mg", "Tabletas")
        AliasMedicamento.objects.create(medicamento=previo, nombre="Estracip")

        salida = importar("--escribir")

        self.assertIn("también pertenece a otros medicamentos", salida)
        compartidos = AliasMedicamento.objects.filter(
            nombre_normalizado="estracip"
        )
        self.assertEqual(compartidos.count(), 2)
        medicamentos = set(
            compartidos.values_list("medicamento_id", flat=True)
        )
        self.assertIn(previo.pk, medicamentos)
        cipro = Medicamento.objects.get(nombre="Ciproterona + Etinilestradiol")
        self.assertIn(cipro.pk, medicamentos)
