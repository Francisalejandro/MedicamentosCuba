"""Pruebas del sistema de auditoría de MedicamentosCuba.

Se ejecutan con ``config.settings_tests`` (SQLite en memoria y ``syncdb``).
No crean datos permanentes ni conectan con PostgreSQL.
"""

from datetime import date, timedelta
from unittest.mock import patch

from django.contrib import admin
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.services import (
    cambiar_estado_cuenta,
    crear_administrador,
    crear_trabajador,
    finalizar_cambio_contrasena,
    regenerar_contrasena_temporal,
)
from apps.audit.models import RegistroAuditoria
from apps.audit.services import registrar_auditoria
from apps.inventory.services import (
    corregir_existencias,
    registrar_entrada,
    registrar_inventario,
    registrar_salida,
)
from apps.medicines.models import Medicamento, SolicitudMedicamento
from apps.pharmacies.models import (
    AsignacionFarmacia,
    Farmacia,
    Municipio,
    Provincia,
)
from apps.pharmacies.services import (
    asignar_trabajador,
    cerrar_asignacion,
    transferir_trabajador,
)

User = get_user_model()
PASSWORD = "Clave-Auditoria-2026!"
FECHA_INICIO = date(2025, 1, 10)


class BaseAuditoriaTests(TestCase):
    """Territorio, cuentas, asignación y catálogo compartidos."""

    def setUp(self):
        self.admin = User.objects.create_user(
            "admin_auditor",
            "admin_auditor@example.com",
            PASSWORD,
            role=User.Role.ADMIN,
        )
        self.otro_admin = User.objects.create_user(
            "otro_admin_auditor",
            "otro_admin_auditor@example.com",
            PASSWORD,
            role=User.Role.ADMIN,
        )
        self.trabajador = User.objects.create_user(
            "trabajador_auditor",
            "trabajador_auditor@example.com",
            PASSWORD,
            role=User.Role.PHARMACY_WORKER,
        )
        self.ciudadano = User.objects.create_user(
            "ciudadano_auditor",
            "ciudadano_auditor@example.com",
            PASSWORD,
            role=User.Role.CITIZEN,
        )

        provincia = Provincia.objects.create(
            codigo="23", nombre="La Habana"
        )
        municipio = Municipio.objects.create(
            codigo="2303", nombre="Centro Habana", provincia=provincia
        )
        self.farmacia = Farmacia.objects.create(
            codigo="F-AUD-001",
            nombre="Farmacia Auditoría",
            municipio=municipio,
            direccion="Calle 1",
        )
        self.otra_farmacia = Farmacia.objects.create(
            codigo="F-AUD-002",
            nombre="Farmacia Auditoría Dos",
            municipio=municipio,
            direccion="Calle 2",
        )
        self.asignacion = AsignacionFarmacia.objects.create(
            trabajador=self.trabajador,
            farmacia=self.farmacia,
            fecha_inicio=FECHA_INICIO,
        )
        self.medicamento = Medicamento.objects.create(
            nombre="Paracetamol",
            principio_activo="Paracetamol",
            concentracion="500 mg",
            presentacion="tabletas",
        )

    def crear_solicitud(self, **cambios):
        datos = {
            "trabajador": self.trabajador,
            "farmacia": self.farmacia,
            "nombre": "Ibuprofeno",
            "principio_activo": "Ibuprofeno",
            "concentracion": "400 mg",
            "presentacion": "tabletas",
            "descripcion": "Antiinflamatorio.",
        }
        datos.update(cambios)
        return SolicitudMedicamento.objects.create(**datos)

    def crear_inventario(self, cantidad=10):
        return registrar_inventario(
            farmacia=self.farmacia,
            medicamento=self.medicamento,
            cantidad=cantidad,
            trabajador=self.trabajador,
            asignacion=self.asignacion,
        )

    def ultimo_registro(self):
        return RegistroAuditoria.objects.order_by("-pk").first()

    def crear_registro(
        self, operacion, actor=None, fecha=None, objeto_id=1
    ):
        """Crea un registro de prueba a través del servicio centralizado."""
        return registrar_auditoria(
            actor=actor or self.admin,
            operacion=operacion,
            objeto_tipo="accounts.User",
            objeto_id=objeto_id,
            descripcion="Operación de prueba.",
            fecha=fecha,
        )


class RegistroDeOperacionesTests(BaseAuditoriaTests):
    """Cada operación administrativa genera exactamente un registro."""

    def test_crear_trabajador_registra_al_responsable_y_el_objeto(self):
        antes = timezone.now()

        trabajador, temporal = crear_trabajador(
            username="nuevo_trabajador",
            email="nuevo_trabajador@example.com",
            first_name="Nuevo",
            last_name="Trabajador",
            farmacia=self.farmacia,
            ejecutor=self.admin,
        )
        despues = timezone.now()

        registro = self.ultimo_registro()
        self.assertEqual(
            registro.operacion, RegistroAuditoria.Operacion.CREAR_TRABAJADOR
        )
        self.assertEqual(registro.actor, self.admin)
        self.assertEqual(registro.actor_username, self.admin.username)
        self.assertEqual(registro.objeto_tipo, "accounts.User")
        self.assertEqual(registro.objeto_id, trabajador.pk)
        self.assertIn(trabajador.username, registro.descripcion)
        self.assertTrue(antes <= registro.fecha <= despues)
        self.assertNotIn(temporal, str(registro.__dict__))
        self.assertNotIn(trabajador.password, registro.descripcion)
        self.assertEqual(
            RegistroAuditoria.objects.filter(
                operacion=RegistroAuditoria.Operacion.CREAR_TRABAJADOR
            ).count(),
            1,
        )

    def test_crear_administrador_registra_al_responsable(self):
        administrador, temporal = crear_administrador(
            username="nuevo_admin",
            email="nuevo_admin@example.com",
            first_name="Nuevo",
            last_name="Admin",
            ejecutor=self.admin,
        )

        registro = self.ultimo_registro()
        self.assertEqual(
            registro.operacion, RegistroAuditoria.Operacion.CREAR_ADMINISTRADOR
        )
        self.assertEqual(registro.actor, self.admin)
        self.assertEqual(registro.objeto_id, administrador.pk)
        self.assertIn(administrador.username, registro.descripcion)
        self.assertNotIn(temporal, registro.descripcion)
        self.assertNotIn(administrador.password, registro.descripcion)

    def test_activacion_y_desactivacion_registran_fecha_y_responsable(self):
        self.trabajador.is_active = False
        self.trabajador.save(update_fields=["is_active"])
        antes = timezone.now()

        cambiar_estado_cuenta(
            self.trabajador, activar=True, ejecutor=self.admin
        )
        activacion = self.ultimo_registro()
        cambiar_estado_cuenta(
            self.trabajador, activar=False, ejecutor=self.otro_admin
        )
        desactivacion = self.ultimo_registro()

        self.assertEqual(
            activacion.operacion, RegistroAuditoria.Operacion.ACTIVAR_CUENTA
        )
        self.assertEqual(activacion.actor, self.admin)
        self.assertEqual(
            desactivacion.operacion,
            RegistroAuditoria.Operacion.DESACTIVAR_CUENTA,
        )
        self.assertEqual(desactivacion.actor, self.otro_admin)
        self.assertGreaterEqual(desactivacion.fecha, antes)

    def test_desactivar_trabajador_no_duplica_el_cierre_de_asignacion(self):
        cambiar_estado_cuenta(
            self.trabajador, activar=False, ejecutor=self.admin
        )

        self.asignacion.refresh_from_db()
        self.assertFalse(self.asignacion.activa)
        self.assertEqual(
            RegistroAuditoria.objects.filter(
                operacion=RegistroAuditoria.Operacion.DESACTIVAR_CUENTA
            ).count(),
            1,
        )
        self.assertEqual(
            RegistroAuditoria.objects.filter(
                operacion=RegistroAuditoria.Operacion.CERRAR_ASIGNACION
            ).count(),
            0,
        )

    def test_regenerar_contrasena_registra_sin_revelar_el_secreto(self):
        _, temporal = regenerar_contrasena_temporal(
            self.trabajador, ejecutor=self.admin
        )

        registro = self.ultimo_registro()
        self.assertEqual(
            registro.operacion,
            RegistroAuditoria.Operacion.REGENERAR_CONTRASENA,
        )
        self.assertEqual(registro.actor, self.admin)
        self.assertEqual(registro.objeto_id, self.trabajador.pk)
        self.assertIn(self.trabajador.username, registro.descripcion)
        for campo in (
            registro.descripcion,
            registro.actor_username,
            registro.objeto_tipo,
        ):
            self.assertNotIn(temporal, campo)
        self.assertNotIn(self.trabajador.password, registro.descripcion)

    def test_cambio_de_contrasena_registra_al_propio_usuario(self):
        usuario = User.objects.create_user(
            "cambia_clave", "cambia_clave@example.com", PASSWORD
        )
        usuario.set_password("Clave-Nueva-2026!Auditoria")

        finalizar_cambio_contrasena(usuario)

        registro = self.ultimo_registro()
        self.assertEqual(
            registro.operacion, RegistroAuditoria.Operacion.CAMBIAR_CONTRASENA
        )
        self.assertEqual(registro.actor, usuario)
        self.assertEqual(registro.objeto_id, usuario.pk)
        self.assertNotIn("Clave-Nueva-2026!Auditoria", registro.descripcion)
        self.assertNotIn(PASSWORD, registro.descripcion)

    def test_asignacion_transferencia_y_cierre_registran_una_cada_uno(self):
        trabajador = User.objects.create_user(
            "sin_asignacion",
            "sin_asignacion@example.com",
            PASSWORD,
            role=User.Role.PHARMACY_WORKER,
        )
        asignacion = asignar_trabajador(
            trabajador, self.farmacia, self.admin
        )
        asignada = self.ultimo_registro()
        transferida = transferir_trabajador(
            trabajador, self.otra_farmacia, self.admin
        )
        transferencia = self.ultimo_registro()
        cerrar_asignacion(transferida, self.admin)
        cierre = self.ultimo_registro()

        self.assertEqual(
            asignada.operacion,
            RegistroAuditoria.Operacion.ASIGNAR_TRABAJADOR,
        )
        self.assertEqual(
            transferencia.operacion,
            RegistroAuditoria.Operacion.TRANSFERIR_TRABAJADOR,
        )
        self.assertEqual(
            cierre.operacion,
            RegistroAuditoria.Operacion.CERRAR_ASIGNACION,
        )
        for registro in (asignada, transferencia, cierre):
            self.assertEqual(registro.actor, self.admin)
            self.assertEqual(registro.objeto_tipo, "pharmacies.AsignacionFarmacia")
        self.assertEqual(asignada.objeto_id, asignacion.pk)
        self.assertEqual(transferencia.objeto_id, transferida.pk)
        self.assertEqual(cierre.objeto_id, transferida.pk)

    def test_aprobacion_y_rechazo_registran_al_revisor(self):
        aprobada = self.crear_solicitud(nombre="Ibuprofeno Aprobado")
        rechazada = self.crear_solicitud(nombre="Ibuprofeno Rechazado")

        aprobada.aprobar(self.admin, "Observación privada de aprobación")
        aprobado = self.ultimo_registro()
        rechazada.rechazar(self.admin, "Motivo privado del rechazo")
        rechazado = self.ultimo_registro()

        self.assertEqual(
            aprobado.operacion,
            RegistroAuditoria.Operacion.APROBAR_SOLICITUD,
        )
        self.assertEqual(
            rechazado.operacion,
            RegistroAuditoria.Operacion.RECHAZAR_SOLICITUD,
        )
        self.assertEqual(aprobado.actor, self.admin)
        self.assertEqual(rechazado.actor, self.admin)
        self.assertEqual(aprobado.objeto_id, aprobada.pk)
        self.assertEqual(rechazado.objeto_id, rechazada.pk)
        self.assertNotIn("Observación privada", aprobado.descripcion)
        self.assertNotIn("Motivo privado", rechazado.descripcion)

    def test_inventario_registra_cada_tipo_de_movimiento(self):
        inventario = self.crear_inventario()
        inicial = self.ultimo_registro()

        registrar_entrada(
            inventario, 5, self.trabajador, self.asignacion
        )
        entrada = self.ultimo_registro()
        registrar_salida(
            inventario, 3, self.trabajador, self.asignacion
        )
        salida = self.ultimo_registro()
        corregir_existencias(
            inventario,
            20,
            self.trabajador,
            self.asignacion,
            "Motivo privado de corrección",
        )
        correccion = self.ultimo_registro()

        self.assertEqual(
            inicial.operacion, RegistroAuditoria.Operacion.INVENTARIO_INICIAL
        )
        self.assertEqual(
            entrada.operacion, RegistroAuditoria.Operacion.ENTRADA_INVENTARIO
        )
        self.assertEqual(
            salida.operacion, RegistroAuditoria.Operacion.SALIDA_INVENTARIO
        )
        self.assertEqual(
            correccion.operacion,
            RegistroAuditoria.Operacion.CORRECCION_INVENTARIO,
        )
        for registro in (inicial, entrada, salida, correccion):
            self.assertEqual(registro.actor, self.trabajador)
            self.assertNotIn("Motivo privado", registro.descripcion)
        self.assertEqual(inicial.objeto_id, inventario.pk)


class TransaccionesYErroresTests(BaseAuditoriaTests):
    """Si falla la operación o el registro, nada queda guardado."""

    def test_fallo_al_crear_trabajador_no_deja_registro(self):
        with patch(
            "apps.accounts.services.AsignacionFarmacia.objects.create",
            side_effect=RuntimeError("Fallo simulado"),
        ):
            with self.assertRaises(RuntimeError):
                crear_trabajador(
                    username="fallo_trabajador",
                    email="fallo_trabajador@example.com",
                    first_name="Fallo",
                    last_name="Prueba",
                    farmacia=self.farmacia,
                    ejecutor=self.admin,
                )

        self.assertFalse(
            User.objects.filter(username="fallo_trabajador").exists()
        )
        self.assertFalse(RegistroAuditoria.objects.exists())

    def test_fallo_al_registrar_no_confirma_la_operacion(self):
        with patch(
            "apps.audit.services.RegistroAuditoria.objects.create",
            side_effect=RuntimeError("Fallo de auditoría"),
        ):
            with self.assertRaises(RuntimeError):
                crear_administrador(
                    username="fallo_admin",
                    email="fallo_admin@example.com",
                    first_name="Fallo",
                    last_name="Admin",
                    ejecutor=self.admin,
                )

        self.assertFalse(User.objects.filter(username="fallo_admin").exists())
        self.assertFalse(RegistroAuditoria.objects.exists())

    def test_fallo_en_inventario_no_deja_registro_de_entrada(self):
        inventario = self.crear_inventario()

        with patch(
            "apps.inventory.services.MovimientoInventario.objects.create",
            side_effect=RuntimeError("Fallo simulado"),
        ):
            with self.assertRaises(RuntimeError):
                registrar_entrada(
                    inventario, 2, self.trabajador, self.asignacion
                )

        self.assertEqual(
            RegistroAuditoria.objects.filter(
                operacion=RegistroAuditoria.Operacion.ENTRADA_INVENTARIO
            ).count(),
            0,
        )

    def test_fallo_en_aprobacion_no_deja_registro(self):
        solicitud = self.crear_solicitud()

        with patch(
            "apps.medicines.models.Medicamento.objects.create",
            side_effect=RuntimeError("Fallo simulado"),
        ):
            with self.assertRaises(RuntimeError):
                solicitud.aprobar(self.admin)

        solicitud.refresh_from_db()
        self.assertTrue(solicitud.pendiente)
        self.assertFalse(
            RegistroAuditoria.objects.filter(
                operacion=RegistroAuditoria.Operacion.APROBAR_SOLICITUD
            ).exists()
        )

    def test_registrar_auditoria_rechaza_operacion_desconocida(self):
        with self.assertRaises(ValueError):
            registrar_auditoria(
                actor=self.admin,
                operacion="operacion_inexistente",
                objeto_tipo="accounts.User",
                objeto_id=self.admin.pk,
            )

        self.assertFalse(RegistroAuditoria.objects.exists())

    def test_registrar_auditoria_rechaza_descripcion_con_secreto(self):
        with self.assertRaises(ValueError):
            registrar_auditoria(
                actor=self.admin,
                operacion=RegistroAuditoria.Operacion.CREAR_ADMINISTRADOR,
                objeto_tipo="accounts.User",
                objeto_id=self.admin.pk,
                descripcion="password=ClaveSuperSecreta123!",
            )

        self.assertFalse(RegistroAuditoria.objects.exists())


class ProteccionesEInmutabilidadTests(BaseAuditoriaTests):
    """El historial no se edita, no se borra y no se inserta a mano."""

    def test_no_esta_registrado_en_el_admin_de_django(self):
        self.assertFalse(admin.site.is_registered(RegistroAuditoria))

    def test_objects_create_directo_esta_bloqueado(self):
        with self.assertRaises(ValidationError) as contexto:
            RegistroAuditoria.objects.create(
                actor=self.admin,
                operacion=RegistroAuditoria.Operacion.CREAR_ADMINISTRADOR,
                objeto_tipo="accounts.User",
                objeto_id=1,
                descripcion="Inserción manual.",
            )

        self.assertIn("registrar_auditoria", str(contexto.exception))
        self.assertFalse(RegistroAuditoria.objects.exists())

    def test_instancia_guardada_directamente_esta_bloqueada(self):
        registro = RegistroAuditoria(
            actor=self.admin,
            operacion=RegistroAuditoria.Operacion.CREAR_ADMINISTRADOR,
            objeto_tipo="accounts.User",
            objeto_id=1,
            descripcion="Inserción manual.",
        )

        with self.assertRaises(ValidationError):
            registro.save()

        self.assertFalse(RegistroAuditoria.objects.exists())

    def test_get_or_create_directo_esta_bloqueado(self):
        with self.assertRaises(ValidationError):
            RegistroAuditoria.objects.get_or_create(
                actor=self.admin,
                operacion=RegistroAuditoria.Operacion.CREAR_ADMINISTRADOR,
                objeto_tipo="accounts.User",
                objeto_id=1,
                descripcion="Inserción manual.",
            )

        self.assertFalse(RegistroAuditoria.objects.exists())

    def test_el_servicio_no_deja_el_contexto_de_escritura_abierto(self):
        registrar_auditoria(
            actor=self.admin,
            operacion=RegistroAuditoria.Operacion.CREAR_ADMINISTRADOR,
            objeto_tipo="accounts.User",
            objeto_id=1,
        )

        with self.assertRaises(ValidationError):
            RegistroAuditoria.objects.create(
                actor=self.admin,
                operacion=RegistroAuditoria.Operacion.CREAR_ADMINISTRADOR,
                objeto_tipo="accounts.User",
                objeto_id=2,
            )

        self.assertEqual(RegistroAuditoria.objects.count(), 1)

    def test_el_servicio_acepta_una_fecha_explicita(self):
        fecha = timezone.now() - timedelta(days=3)

        registro = registrar_auditoria(
            actor=self.admin,
            operacion=RegistroAuditoria.Operacion.CREAR_ADMINISTRADOR,
            objeto_tipo="accounts.User",
            objeto_id=1,
            fecha=fecha,
        )

        self.assertEqual(registro.fecha, fecha)

    def test_no_se_puede_modificar_ni_eliminar_un_registro(self):
        registrar_auditoria(
            actor=self.admin,
            operacion=RegistroAuditoria.Operacion.CREAR_ADMINISTRADOR,
            objeto_tipo="accounts.User",
            objeto_id=self.admin.pk,
        )
        registro = self.ultimo_registro()

        registro.descripcion = "Modificado"
        with self.assertRaises(ValidationError):
            registro.save()
        with self.assertRaises(ValidationError):
            registro.delete()
        with self.assertRaises(ValidationError):
            RegistroAuditoria.objects.filter(pk=registro.pk).update(
                descripcion="Modificado"
            )
        with self.assertRaises(ValidationError):
            RegistroAuditoria.objects.filter(pk=registro.pk).delete()
        with self.assertRaises(ValidationError):
            RegistroAuditoria.objects.bulk_create(
                [
                    RegistroAuditoria(
                        actor=self.admin,
                        operacion=RegistroAuditoria.Operacion.CREAR_ADMINISTRADOR,
                        objeto_tipo="accounts.User",
                    )
                ]
            )

        registro.refresh_from_db()
        self.assertNotEqual(registro.descripcion, "Modificado")

    def test_la_ruta_de_consulta_no_acepta_post(self):
        self.client.force_login(self.admin)

        respuesta = self.client.post(reverse("audit_list"))

        self.assertEqual(respuesta.status_code, 405)


class InterfazYAccesoTests(BaseAuditoriaTests):
    """Solo el administrador consulta, filtra y pagina el historial."""

    def test_administrador_ve_el_historial_y_el_detalle(self):
        registro = self.crear_registro(
            RegistroAuditoria.Operacion.CREAR_ADMINISTRADOR
        )
        self.client.force_login(self.admin)

        respuesta = self.client.get(reverse("audit_list"))

        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "Historial de auditoría")
        self.assertContains(respuesta, "Creación de administrador")
        self.assertContains(respuesta, self.admin.username)

        detalle = self.client.get(reverse("audit_detail", args=[registro.pk]))
        self.assertEqual(detalle.status_code, 200)
        self.assertContains(detalle, "Operación de prueba.")

    def test_ciudadano_y_trabajador_no_pueden_consultar(self):
        registro = self.crear_registro(
            RegistroAuditoria.Operacion.CREAR_ADMINISTRADOR
        )

        for usuario in (self.ciudadano, self.trabajador):
            with self.subTest(usuario=usuario.username):
                cliente = Client()
                cliente.force_login(usuario)
                self.assertEqual(
                    cliente.get(reverse("audit_list")).status_code, 403
                )
                self.assertEqual(
                    cliente.get(
                        reverse("audit_detail", args=[registro.pk])
                    ).status_code,
                    403,
                )

    def test_usuario_anonimo_es_redirigido_al_login(self):
        respuesta = self.client.get(reverse("audit_list"))

        self.assertEqual(respuesta.status_code, 302)
        self.assertIn(reverse("login"), respuesta["Location"])

    def test_filtros_por_operacion_actor_y_fecha(self):
        fuera = timezone.now() - timedelta(days=10)
        self.crear_registro(
            RegistroAuditoria.Operacion.CREAR_ADMINISTRADOR, fecha=fuera
        )
        dentro = self.crear_registro(
            RegistroAuditoria.Operacion.DESACTIVAR_CUENTA
        )
        self.crear_registro(
            RegistroAuditoria.Operacion.DESACTIVAR_CUENTA,
            actor=self.otro_admin,
        )
        self.client.force_login(self.admin)

        hoy = timezone.localdate().isoformat()
        respuesta = self.client.get(
            reverse("audit_list"),
            {
                "operacion": RegistroAuditoria.Operacion.DESACTIVAR_CUENTA,
                "actor": self.admin.pk,
                "desde": hoy,
                "hasta": hoy,
            },
        )

        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(len(respuesta.context["registros"]), 1)
        self.assertEqual(respuesta.context["registros"][0].pk, dentro.pk)

    def test_paginacion_de_registros(self):
        for numero in range(30):
            self.crear_registro(
                RegistroAuditoria.Operacion.CREAR_ADMINISTRADOR,
                objeto_id=numero,
            )
        self.client.force_login(self.admin)

        primera = self.client.get(reverse("audit_list"))
        segunda = self.client.get(reverse("audit_list"), {"page": 2})

        self.assertEqual(len(primera.context["registros"]), 25)
        self.assertEqual(len(segunda.context["registros"]), 5)
        self.assertContains(primera, "Página 1 de 2")

    def test_panel_de_administracion_ofrece_la_seccion(self):
        self.client.force_login(self.admin)

        respuesta = self.client.get(reverse("admin_dashboard"))

        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "Historial de auditoría")
        self.assertContains(respuesta, reverse("audit_list"))


class ConservacionDelHistorialTests(BaseAuditoriaTests):
    """Los registros sobreviven a la desactivación o eliminación del actor."""

    def test_historial_se_conserva_al_desactivar_al_responsable(self):
        registro = self.crear_registro(
            RegistroAuditoria.Operacion.CREAR_ADMINISTRADOR
        )

        cambiar_estado_cuenta(
            self.admin, activar=False, ejecutor=self.otro_admin
        )

        registro.refresh_from_db()
        self.assertEqual(registro.actor_id, self.admin.pk)
        self.assertEqual(registro.actor_username, self.admin.username)
        self.assertFalse(registro.actor.is_active)

    def test_historial_se_conserva_al_eliminar_al_responsable(self):
        actor = User.objects.create_user(
            "actor_temporal",
            "actor_temporal@example.com",
            PASSWORD,
            role=User.Role.ADMIN,
        )
        registrar_auditoria(
            actor=actor,
            operacion=RegistroAuditoria.Operacion.CREAR_ADMINISTRADOR,
            objeto_tipo="accounts.User",
            objeto_id=actor.pk,
        )
        registro = self.ultimo_registro()

        actor.delete()
        registro.refresh_from_db()

        self.assertIsNone(registro.actor)
        self.assertEqual(registro.actor_username, "actor_temporal")
