"""Pruebas del catálogo reutilizable de principios activos."""

from datetime import date

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import F
from django.test import Client, TestCase
from django.urls import reverse

from apps.audit.models import RegistroAuditoria
from apps.pharmacies.models import (
    AsignacionFarmacia,
    Farmacia,
    Municipio,
    Provincia,
)
from apps.medicines.forms import MedicamentoAdminForm, MedicamentoForm
from apps.medicines.models import (
    Medicamento,
    PrincipioActivo,
    SolicitudMedicamento,
)
from apps.medicines.services import (
    actualizar_principio_activo,
    cambiar_estado_principio_activo,
    crear_medicamento,
    crear_principio_activo,
)

User = get_user_model()
PASSWORD = "Clave-Principios-2026!"


class BasePrincipiosActivosTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            "admin_principios",
            "admin_principios@example.com",
            PASSWORD,
            role=User.Role.ADMIN,
        )
        self.trabajador = User.objects.create_user(
            "trabajador_principios",
            "trabajador_principios@example.com",
            PASSWORD,
            role=User.Role.PHARMACY_WORKER,
        )
        self.ciudadano = User.objects.create_user(
            "ciudadano_principios",
            "ciudadano_principios@example.com",
            PASSWORD,
            role=User.Role.CITIZEN,
        )
        self.paracetamol = PrincipioActivo.objects.create(nombre="Paracetamol")
        self.ibuprofeno = PrincipioActivo.objects.create(nombre="Ibuprofeno")
        self.client.force_login(self.admin)

    def datos_medicamento(self, **cambios):
        datos = {
            "nombre": "Paracetamol 500",
            "principios_activos": [self.paracetamol.pk],
            "principio_activo_nuevo": "",
            "principio_activo": "",
            "concentracion_modo": "simple",
            "concentracion_valor": "500",
            "unidad_opcion": "mg",
            "concentracion_completa": "",
            "presentacion_opcion": "Tableta",
            "presentacion_otra": "",
            "descripcion": "",
            "activo": "on",
        }
        datos.update(cambios)
        return datos


class CatalogoPrincipiosActivosTests(BasePrincipiosActivosTests):
    def test_nuevo_principio_se_crea_habilitado_y_se_audita(self):
        principio = crear_principio_activo(
            nombre="Ácido clavulánico", ejecutor=self.admin
        )

        principio.refresh_from_db()
        self.assertTrue(principio.habilitado)
        self.assertIsNotNone(principio.fecha_creacion)
        self.assertIsNotNone(principio.fecha_actualizacion)
        self.assertTrue(
            RegistroAuditoria.objects.filter(
                operacion=RegistroAuditoria.Operacion.CREAR_PRINCIPIO_ACTIVO,
                objeto_tipo="medicines.PrincipioActivo",
                objeto_id=principio.pk,
                actor=self.admin,
            ).exists()
        )

    def test_administrador_puede_deshabilitar_y_rehabilitar(self):
        cambiar_estado_principio_activo(
            self.paracetamol, habilitado=False, ejecutor=self.admin
        )
        self.paracetamol.refresh_from_db()
        self.assertFalse(self.paracetamol.habilitado)

        cambiar_estado_principio_activo(
            self.paracetamol, habilitado=True, ejecutor=self.admin
        )
        self.paracetamol.refresh_from_db()
        self.assertTrue(self.paracetamol.habilitado)

        for operacion in (
            RegistroAuditoria.Operacion.DESHABILITAR_PRINCIPIO_ACTIVO,
            RegistroAuditoria.Operacion.HABILITAR_PRINCIPIO_ACTIVO,
        ):
            self.assertTrue(
                RegistroAuditoria.objects.filter(
                    operacion=operacion, objeto_id=self.paracetamol.pk
                ).exists()
            )

    def test_deshabilitados_no_aparecen_al_crear_medicamento(self):
        cambiar_estado_principio_activo(
            self.ibuprofeno, habilitado=False, ejecutor=self.admin
        )

        formulario = MedicamentoForm()
        nombres = [p.nombre for p in formulario.fields["principios_activos"].queryset]
        self.assertIn("Paracetamol", nombres)
        self.assertNotIn("Ibuprofeno", nombres)

        respuesta = self.client.get(reverse("medicamento_create"))
        contenido = respuesta.content.decode()
        self.assertIn("Paracetamol", contenido)
        self.assertNotIn("Ibuprofeno", contenido)

        formulario = MedicamentoForm(
            data=self.datos_medicamento(
                principios_activos=[self.ibuprofeno.pk]
            )
        )
        self.assertFalse(formulario.is_valid())

    def test_medicamento_existente_conserva_su_texto_y_relaciones(self):
        medicamento = crear_medicamento(
            nombre="Amoxicilina + Clavulánico",
            principio_activo="Amoxicilina + Ácido clavulánico",
            concentracion="500 mg + 125 mg",
            presentacion="Tableta",
            ejecutor=self.admin,
        )

        self.assertEqual(
            medicamento.principio_activo,
            "Amoxicilina + Ácido clavulánico",
        )
        self.assertEqual(medicamento.principios_activos.count(), 2)
        nombres = set(
            medicamento.principios_activos.values_list("nombre", flat=True)
        )
        self.assertEqual(nombres, {"Amoxicilina", "Ácido clavulánico"})

        clavulanico = PrincipioActivo.objects.get(nombre="Ácido clavulánico")
        cambiar_estado_principio_activo(
            clavulanico, habilitado=False, ejecutor=self.admin
        )
        medicamento.refresh_from_db()
        self.assertEqual(
            medicamento.principio_activo,
            "Amoxicilina + Ácido clavulánico",
        )
        self.assertEqual(medicamento.principios_activos.count(), 2)

    def test_editar_medicamento_con_principio_deshabilitado(self):
        medicamento = crear_medicamento(
            nombre="Ibuprofeno 400",
            principio_activo="Ibuprofeno",
            concentracion="400 mg",
            presentacion="Tableta",
            ejecutor=self.admin,
        )
        cambiar_estado_principio_activo(
            self.ibuprofeno, habilitado=False, ejecutor=self.admin
        )

        formulario = MedicamentoForm(instance=medicamento)
        nombres = [p.nombre for p in formulario.fields["principios_activos"].queryset]
        self.assertIn("Ibuprofeno", nombres)
        self.assertEqual(
            [p.nombre for p in formulario.fields["principios_activos"].initial],
            ["Ibuprofeno"],
        )

        respuesta = self.client.post(
            reverse("medicamento_update", args=[medicamento.pk]),
            self.datos_medicamento(
                nombre="Ibuprofeno 400 Editado",
                principios_activos=[self.ibuprofeno.pk],
            ),
        )
        medicamento.refresh_from_db()
        self.assertRedirects(
            respuesta, reverse("medicamento_detail", args=[medicamento.pk])
        )
        self.assertEqual(medicamento.nombre, "Ibuprofeno 400 Editado")
        self.assertEqual(medicamento.principio_activo, "Ibuprofeno")
        self.ibuprofeno.refresh_from_db()
        self.assertFalse(self.ibuprofeno.habilitado)

    def test_evita_duplicados_por_mayusculas_y_espacios(self):
        principio = crear_principio_activo(
            nombre="  Ácido salicílico  ", ejecutor=self.admin
        )
        self.assertEqual(principio.nombre, "Ácido salicílico")

        with self.assertRaises(ValidationError):
            crear_principio_activo(
                nombre="ácido salicílico", ejecutor=self.admin
            )
        self.assertEqual(PrincipioActivo.objects.count(), 3)

    def test_medicamento_con_varios_principios(self):
        respuesta = self.client.post(
            reverse("medicamento_create"),
            self.datos_medicamento(
                nombre="Amoxicilina + Clavulánico",
                principios_activos=[
                    self.paracetamol.pk,
                    self.ibuprofeno.pk,
                ],
            ),
        )

        medicamento = Medicamento.objects.get(
            nombre="Amoxicilina + Clavulánico"
        )
        self.assertEqual(respuesta.status_code, 302)
        self.assertEqual(medicamento.principio_activo, "Paracetamol + Ibuprofeno")
        self.assertEqual(medicamento.principios_activos.count(), 2)

    def test_principio_asociado_no_se_puede_eliminar(self):
        crear_medicamento(
            nombre="Paracetamol 500",
            principio_activo="Paracetamol",
            concentracion="500 mg",
            presentacion="Tableta",
            ejecutor=self.admin,
        )

        with self.assertRaises(ValidationError):
            self.paracetamol.delete()

        self.assertTrue(
            PrincipioActivo.objects.filter(pk=self.paracetamol.pk).exists()
        )

    def test_modificacion_del_nombre_se_audita(self):
        actualizado = actualizar_principio_activo(
            self.paracetamol,
            nombre="Paracetamol USP",
            ejecutor=self.admin,
        )

        self.assertEqual(actualizado.nombre, "Paracetamol USP")
        self.assertTrue(
            RegistroAuditoria.objects.filter(
                operacion=RegistroAuditoria.Operacion.MODIFICAR_PRINCIPIO_ACTIVO,
                objeto_id=self.paracetamol.pk,
            ).exists()
        )

    def test_listado_busqueda_y_filtro_por_estado(self):
        respuesta = self.client.get(reverse("principioactivo_list"))
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "Paracetamol")
        self.assertContains(respuesta, "Habilitado")

        respuesta = self.client.get(
            reverse("principioactivo_list"), {"q": "Ibuprofeno"}
        )
        self.assertContains(respuesta, "Ibuprofeno")
        self.assertNotContains(respuesta, ">Paracetamol<")

        cambiar_estado_principio_activo(
            self.ibuprofeno, habilitado=False, ejecutor=self.admin
        )
        respuesta = self.client.get(
            reverse("principioactivo_list"), {"estado": "deshabilitados"}
        )
        self.assertContains(respuesta, "Deshabilitado")
        self.assertContains(respuesta, "Ibuprofeno")

    def test_usuarios_sin_permisos_no_acceden(self):
        urls = (
            reverse("principioactivo_list"),
            reverse("principioactivo_create"),
            reverse("principioactivo_toggle", args=[self.paracetamol.pk]),
        )
        for usuario in (self.trabajador, self.ciudadano):
            with self.subTest(usuario=usuario.username):
                cliente = Client()
                cliente.force_login(usuario)
                for url in urls:
                    self.assertEqual(cliente.get(url).status_code, 403)
                self.assertEqual(
                    cliente.post(reverse("principioactivo_create")).status_code,
                    403,
                )

        self.client.logout()
        self.assertEqual(
            self.client.get(reverse("principioactivo_list")).status_code, 302
        )

    def test_cambios_de_estado_por_post_y_csrf(self):
        self.client.get(
            reverse("principioactivo_toggle", args=[self.paracetamol.pk])
        )
        self.paracetamol.refresh_from_db()
        self.assertTrue(self.paracetamol.habilitado)

        cliente = Client(enforce_csrf_checks=True)
        cliente.force_login(self.admin)
        respuesta = cliente.post(
            reverse("principioactivo_toggle", args=[self.paracetamol.pk])
        )
        self.assertEqual(respuesta.status_code, 403)
        self.paracetamol.refresh_from_db()
        self.assertTrue(self.paracetamol.habilitado)

    def test_busquedas_y_unicidad_de_medicamentos_siguen_funcionando(self):
        crear_medicamento(
            nombre="Paracetamol 500",
            principio_activo="Paracetamol",
            concentracion="500 mg",
            presentacion="Tableta",
            ejecutor=self.admin,
        )
        crear_medicamento(
            nombre="Ibuprofeno 400",
            principio_activo="Ibuprofeno",
            concentracion="400 mg",
            presentacion="Tableta",
            ejecutor=self.admin,
        )

        respuesta = self.client.get(
            reverse("medicamento_list"), {"q": "Paracetamol"}
        )
        self.assertContains(respuesta, "Paracetamol 500")
        self.assertNotContains(respuesta, ">Ibuprofeno 400<")

        respuesta = self.client.post(
            reverse("medicamento_create"),
            self.datos_medicamento(nombre="Paracetamol 500"),
        )
        self.assertEqual(respuesta.status_code, 200)
        self.assertTrue(respuesta.context["form"].errors)
        self.assertEqual(Medicamento.objects.count(), 2)


class RevisionCatalogoPrincipiosTests(BasePrincipiosActivosTests):
    """Protección a nivel de BD y sincronización en todas las rutas."""

    def test_bulk_create_rechaza_duplicado_por_mayusculas(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                PrincipioActivo.objects.bulk_create(
                    [PrincipioActivo(nombre="paracetamol")]
                )

        self.assertEqual(PrincipioActivo.objects.count(), 2)

    def test_bulk_create_rechaza_duplicado_por_espacios(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                PrincipioActivo.objects.bulk_create(
                    [PrincipioActivo(nombre="   Paracetamol   ")]
                )

        self.assertEqual(PrincipioActivo.objects.count(), 2)

    def test_objects_create_rechaza_espacios_y_mayusculas(self):
        with self.assertRaises(ValidationError):
            PrincipioActivo.objects.create(nombre="  pArAcEtAmOl  ")

        self.assertEqual(PrincipioActivo.objects.count(), 2)

    def test_servicio_rechaza_espacios_y_mayusculas(self):
        with self.assertRaises(ValidationError):
            crear_principio_activo(
                nombre="   PARACETAMOL   ", ejecutor=self.admin
            )

        self.assertEqual(PrincipioActivo.objects.count(), 2)

    def test_creacion_sincroniza_texto_y_relacion(self):
        medicamento = crear_medicamento(
            nombre="Paracetamol 500",
            principio_activo="Paracetamol",
            concentracion="500 mg",
            presentacion="Tableta",
            ejecutor=self.admin,
        )

        self.assertEqual(medicamento.principio_activo, "Paracetamol")
        self.assertEqual(
            list(
                medicamento.principios_activos.values_list("nombre", flat=True)
            ),
            ["Paracetamol"],
        )

    def test_edicion_actualiza_texto_y_relacion(self):
        medicamento = crear_medicamento(
            nombre="Combinado",
            principio_activo="Paracetamol",
            concentracion="500 mg",
            presentacion="Tableta",
            ejecutor=self.admin,
        )

        self.client.post(
            reverse("medicamento_update", args=[medicamento.pk]),
            self.datos_medicamento(
                nombre="Combinado editado",
                principios_activos=[
                    self.paracetamol.pk,
                    self.ibuprofeno.pk,
                ],
            ),
        )

        medicamento.refresh_from_db()
        self.assertEqual(medicamento.nombre, "Combinado editado")
        self.assertEqual(
            medicamento.principio_activo, "Paracetamol + Ibuprofeno"
        )
        self.assertEqual(medicamento.principios_activos.count(), 2)

    def test_editar_otros_atributos_no_altera_principios(self):
        medicamento = crear_medicamento(
            nombre="Combinado",
            principio_activo="Paracetamol + Ibuprofeno",
            concentracion="500 mg + 125 mg",
            presentacion="Tableta",
            ejecutor=self.admin,
        )
        texto_original = medicamento.principio_activo
        pks_originales = set(
            medicamento.principios_activos.values_list("pk", flat=True)
        )

        from apps.medicines.services import actualizar_medicamento

        actualizar_medicamento(
            medicamento,
            datos={"nombre": "Combinado Actualizado"},
            ejecutor=self.admin,
        )

        medicamento.refresh_from_db()
        self.assertEqual(medicamento.nombre, "Combinado Actualizado")
        self.assertEqual(medicamento.principio_activo, texto_original)
        self.assertEqual(
            set(medicamento.principios_activos.values_list("pk", flat=True)),
            pks_originales,
        )

    def test_combinados_conservan_todos_sus_principios(self):
        medicamento = crear_medicamento(
            nombre="Amoxicilina + Clavulánico",
            principio_activo="Amoxicilina + Ácido clavulánico",
            concentracion="500 mg + 125 mg",
            presentacion="Tableta",
            ejecutor=self.admin,
        )

        nombres = set(
            medicamento.principios_activos.values_list("nombre", flat=True)
        )
        self.assertEqual(nombres, {"Amoxicilina", "Ácido clavulánico"})
        self.assertEqual(
            medicamento.principio_activo,
            "Amoxicilina + Ácido clavulánico",
        )

    def test_deshabilitado_existente_se_conserva_al_editar(self):
        medicamento = crear_medicamento(
            nombre="Ibuprofeno 400",
            principio_activo="Ibuprofeno",
            concentracion="400 mg",
            presentacion="Tableta",
            ejecutor=self.admin,
        )
        cambiar_estado_principio_activo(
            self.ibuprofeno, habilitado=False, ejecutor=self.admin
        )

        formulario = MedicamentoAdminForm(instance=medicamento)
        self.assertIn(
            self.ibuprofeno,
            formulario.fields["principios_activos"].queryset,
        )

        datos = {
            "nombre": "Ibuprofeno 400",
            "principios_activos": [self.ibuprofeno.pk],
            "concentracion": "400 mg",
            "presentacion": "Tableta",
            "descripcion": "",
            "activo": True,
        }
        formulario = MedicamentoAdminForm(data=datos, instance=medicamento)
        self.assertTrue(formulario.is_valid(), formulario.errors)
        self.assertEqual(
            formulario.instance.principio_activo, "Ibuprofeno"
        )
        self.ibuprofeno.refresh_from_db()
        self.assertFalse(self.ibuprofeno.habilitado)

    def test_auditoria_registra_principios_anteriores_y_nuevos(self):
        medicamento = crear_medicamento(
            nombre="Combinado",
            principio_activo="Paracetamol",
            concentracion="500 mg",
            presentacion="Tableta",
            ejecutor=self.admin,
        )

        from apps.medicines.services import actualizar_medicamento

        actualizar_medicamento(
            medicamento,
            datos={
                "principios_activos": [self.ibuprofeno],
                "principio_activo": "Ibuprofeno",
            },
            ejecutor=self.admin,
        )

        registro = RegistroAuditoria.objects.filter(
            operacion=RegistroAuditoria.Operacion.MODIFICAR_MEDICAMENTO
        ).latest("pk")
        self.assertIn("Paracetamol", registro.descripcion)
        self.assertIn("Ibuprofeno", registro.descripcion)
        self.assertNotIn("contraseña", registro.descripcion.lower())

    def test_solicitud_aprobada_sincroniza_catalogo(self):
        provincia = Provincia.objects.create(
            codigo="23", nombre="La Habana"
        )
        municipio = Municipio.objects.create(
            codigo="2303", nombre="Centro Habana", provincia=provincia
        )
        farmacia = Farmacia.objects.create(
            codigo="FAR-SOL-001",
            nombre="Farmacia Solicitud",
            municipio=municipio,
            direccion="Calle 1",
        )
        AsignacionFarmacia.objects.create(
            trabajador=self.trabajador,
            farmacia=farmacia,
            fecha_inicio=date(2025, 1, 10),
        )
        solicitud = SolicitudMedicamento.objects.create(
            trabajador=self.trabajador,
            farmacia=farmacia,
            nombre="Amoxicilina Compuesto",
            principio_activo="Amoxicilina + Ácido clavulánico",
            concentracion="500 mg + 125 mg",
            presentacion="Tableta",
        )

        medicamento = solicitud.aprobar(self.admin)

        self.assertEqual(
            medicamento.principio_activo,
            "Amoxicilina + Ácido clavulánico",
        )
        self.assertEqual(medicamento.principios_activos.count(), 2)

    def test_busquedas_y_unicidad_de_medicamentos_intactas(self):
        crear_medicamento(
            nombre="Paracetamol 500",
            principio_activo="Paracetamol",
            concentracion="500 mg",
            presentacion="Tableta",
            ejecutor=self.admin,
        )
        crear_medicamento(
            nombre="Ibuprofeno 400",
            principio_activo="Ibuprofeno",
            concentracion="400 mg",
            presentacion="Tableta",
            ejecutor=self.admin,
        )

        respuesta = self.client.get(
            reverse("medicamento_list"), {"q": "Paracetamol"}
        )
        self.assertContains(respuesta, "Paracetamol 500")
        self.assertNotContains(respuesta, ">Ibuprofeno 400<")

        respuesta = self.client.post(
            reverse("medicamento_create"),
            self.datos_medicamento(nombre="Paracetamol 500"),
        )
        self.assertEqual(respuesta.status_code, 200)
        self.assertTrue(respuesta.context["form"].errors)
        self.assertEqual(Medicamento.objects.count(), 2)


class ActualizacionDirectaPrincipiosTests(BasePrincipiosActivosTests):
    """``QuerySet.update()`` mantiene sincronizados nombre y clave."""

    def test_update_nombre_recalcula_la_clave(self):
        PrincipioActivo.objects.filter(pk=self.ibuprofeno.pk).update(
            nombre="Ibuprofeno infantil"
        )

        self.ibuprofeno.refresh_from_db()
        self.assertEqual(self.ibuprofeno.nombre, "Ibuprofeno infantil")
        self.assertEqual(
            self.ibuprofeno.nombre_normalizado, "ibuprofeno infantil"
        )

    def test_update_nombre_normaliza_espacios_sobrantes(self):
        PrincipioActivo.objects.filter(pk=self.ibuprofeno.pk).update(
            nombre="   Ácido   acetilsalicílico   "
        )

        self.ibuprofeno.refresh_from_db()
        self.assertEqual(
            self.ibuprofeno.nombre, "Ácido acetilsalicílico"
        )
        self.assertEqual(
            self.ibuprofeno.nombre_normalizado, "acido acetilsalicilico"
        )

    def test_update_nombre_ignora_mayusculas_en_la_clave(self):
        PrincipioActivo.objects.filter(pk=self.ibuprofeno.pk).update(
            nombre="  IBUPROFENO  "
        )

        self.ibuprofeno.refresh_from_db()
        self.assertEqual(self.ibuprofeno.nombre, "IBUPROFENO")
        self.assertEqual(self.ibuprofeno.nombre_normalizado, "ibuprofeno")

    def test_update_que_genera_duplicado_lo_rechaza_la_base_de_datos(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                PrincipioActivo.objects.filter(pk=self.ibuprofeno.pk).update(
                    nombre="  pArAcEtAmOl  "
                )

        self.ibuprofeno.refresh_from_db()
        self.assertEqual(self.ibuprofeno.nombre, "Ibuprofeno")
        self.assertEqual(self.ibuprofeno.nombre_normalizado, "ibuprofeno")
        self.assertEqual(PrincipioActivo.objects.count(), 2)

    def test_update_no_permite_modificar_la_clave_normalizada(self):
        with self.assertRaises(ValidationError):
            PrincipioActivo.objects.filter(pk=self.ibuprofeno.pk).update(
                nombre_normalizado="otra-clave"
            )

        self.ibuprofeno.refresh_from_db()
        self.assertEqual(self.ibuprofeno.nombre_normalizado, "ibuprofeno")

    def test_update_no_permite_expresiones_para_el_nombre(self):
        with self.assertRaises(ValidationError):
            PrincipioActivo.objects.filter(pk=self.ibuprofeno.pk).update(
                nombre=F("nombre")
            )

        self.ibuprofeno.refresh_from_db()
        self.assertEqual(self.ibuprofeno.nombre_normalizado, "ibuprofeno")

    def test_update_de_otros_campos_sigue_funcionando(self):
        PrincipioActivo.objects.filter(pk=self.ibuprofeno.pk).update(
            habilitado=False
        )

        self.ibuprofeno.refresh_from_db()
        self.assertFalse(self.ibuprofeno.habilitado)
        self.assertEqual(self.ibuprofeno.nombre, "Ibuprofeno")
        self.assertEqual(self.ibuprofeno.nombre_normalizado, "ibuprofeno")

    def test_update_del_nombre_conserva_relaciones_muchos_a_muchos(self):
        medicamento = crear_medicamento(
            nombre="Ibuprofeno 400",
            principio_activo="Ibuprofeno",
            concentracion="400 mg",
            presentacion="Tableta",
            ejecutor=self.admin,
        )
        medicamento.refresh_from_db()
        self.assertEqual(
            set(
                medicamento.principios_activos.values_list("pk", flat=True)
            ),
            {self.ibuprofeno.pk},
        )

        PrincipioActivo.objects.filter(pk=self.ibuprofeno.pk).update(
            nombre="Ibuprofeno renombrado"
        )

        medicamento.refresh_from_db()
        self.assertEqual(
            set(
                medicamento.principios_activos.values_list("pk", flat=True)
            ),
            {self.ibuprofeno.pk},
        )
        self.assertEqual(
            medicamento.principios_activos.get().nombre,
            "Ibuprofeno renombrado",
        )
