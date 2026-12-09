"""Pruebas de la interfaz pública de búsqueda (subfase 12E).

Todas las pruebas se ejecutan con ``config.settings_tests`` (SQLite en memoria)
y crean sus datos con los modelos reales. No se escribe nada en PostgreSQL.
"""

import json
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.db import connection
from django.urls import reverse
from django.utils import timezone

from apps.audit.models import RegistroAuditoria
from apps.audit.services import registrar_auditoria
from apps.inventory.models import Inventario
from apps.medicines.models import (
    Medicamento,
    MedicamentoPrincipio,
    PrincipioActivo,
)
from apps.search.services import detalle_publico_medicamento
from apps.pharmacies.models import (
    AsignacionFarmacia,
    Farmacia,
    Municipio,
    Provincia,
)

User = get_user_model()


class BaseVistasPublicasTests(TestCase):
    """Escenario territorial, de catálogo y de inventarios."""

    @classmethod
    def setUpTestData(cls):
        cls._crear_territorio()
        cls._crear_farmacias()
        cls._crear_catalogo()
        cls._crear_inventarios()

    @classmethod
    def _crear_territorio(cls):
        cls.provincia_scu = Provincia.objects.create(
            codigo="12", nombre="Santiago de Cuba"
        )
        cls.municipio_scu = Municipio.objects.create(
            codigo="1201",
            nombre="Santiago de Cuba",
            provincia=cls.provincia_scu,
        )
        cls.municipio_palma = Municipio.objects.create(
            codigo="1202", nombre="Palma Soriano", provincia=cls.provincia_scu
        )
        cls.provincia_lt = Provincia.objects.create(
            codigo="10", nombre="Las Tunas"
        )
        cls.municipio_lt = Municipio.objects.create(
            codigo="1001", nombre="Las Tunas", provincia=cls.provincia_lt
        )

    @classmethod
    def _farmacia(
        cls,
        codigo,
        nombre,
        municipio,
        *,
        telefono="",
        punto="",
        latitud=None,
        longitud=None,
    ):
        return Farmacia.objects.create(
            codigo=codigo,
            nombre=nombre,
            municipio=municipio,
            direccion=f"Dirección privada de {nombre}",
            punto_referencia=punto,
            telefono=telefono,
            latitud=latitud,
            longitud=longitud,
            estado=Farmacia.Estado.ACTIVA,
        )

    @classmethod
    def _crear_farmacias(cls):
        cls.farmacia_scu = cls._farmacia(
            "F-SCU-1",
            "Farmacia Central",
            cls.municipio_scu,
            telefono="+53 555 0001",
            punto="Junto al mercado central",
            latitud="20.02",
            longitud="-75.81",
        )
        cls.farmacia_palma = cls._farmacia(
            "F-PAL-1",
            "Farmacia Palma",
            cls.municipio_palma,
            telefono="+53 555 0002",
        )
        cls.farmacia_lt = cls._farmacia(
            "F-LT-1",
            "Farmacia Tunas",
            cls.municipio_lt,
        )
        cls.farmacia_susp = cls._farmacia(
            "F-SUS-1",
            "Farmacia Suspendida",
            cls.municipio_scu,
            telefono="+53 555 9999",
            punto="Referencia interna",
            latitud="20.99",
            longitud="-75.99",
        )

    @classmethod
    def _principio(cls, nombre):
        principio, _ = PrincipioActivo.objects.get_or_create(nombre=nombre)
        return principio

    @classmethod
    def _medicamento(
        cls,
        nombre,
        concentracion,
        presentacion,
        principios,
        *,
        activo=True,
        cup=None,
        forma=None,
        comercial=None,
        envase=None,
    ):
        medicamento = Medicamento.objects.create(
            nombre=nombre,
            principio_activo=" + ".join(principios),
            concentracion=concentracion,
            presentacion=presentacion,
            forma_farmaceutica=forma or presentacion,
            presentacion_comercial=comercial,
            contenido_envase=envase,
            codigo_cup=cup,
            activo=activo,
        )
        for orden, nombre_principio in enumerate(principios, start=1):
            MedicamentoPrincipio.objects.create(
                medicamento=medicamento,
                principio_activo=cls._principio(nombre_principio),
                orden=orden,
            )
        return medicamento

    @classmethod
    def _crear_catalogo(cls):
        cls.acetazolamida = cls._medicamento(
            "Acetazolamida",
            "250 mg",
            "Tabletas",
            ["Acetazolamida"],
            cup="33891885350000",
            forma="Tabletas",
            comercial="Estuche",
            envase="20 tabletas",
        )
        cls.acido_folico = cls._medicamento(
            "Ácido fólico", "1 mg", "Tabletas", ["Ácido fólico"]
        )
        cls.amox_sulbactam = cls._medicamento(
            "Amoxicilina + Sulbactam",
            "500 mg + 250 mg",
            "Polvo liofilizado para solución inyectable",
            ["Amoxicilina", "Sulbactam"],
        )
        cls.amoxicilina = cls._medicamento(
            "Amoxicilina", "500 mg", "Cápsulas", ["Amoxicilina"]
        )
        cls.ibuprofeno = cls._medicamento(
            "Ibuprofeno", "400 mg", "Tabletas", ["Ibuprofeno"], activo=False
        )

    @classmethod
    def _inventario(cls, farmacia, medicamento, cantidad):
        return Inventario.objects.create(
            farmacia=farmacia, medicamento=medicamento, cantidad=cantidad
        )

    @classmethod
    def _crear_inventarios(cls):
        cls._inventario(cls.farmacia_scu, cls.acetazolamida, 12)
        cls._inventario(cls.farmacia_lt, cls.acetazolamida, 0)
        cls._inventario(cls.farmacia_susp, cls.acetazolamida, 30)
        cls._inventario(cls.farmacia_palma, cls.acido_folico, 0)
        cls._inventario(cls.farmacia_scu, cls.amox_sulbactam, 5)
        cls._inventario(cls.farmacia_scu, cls.ibuprofeno, 7)
        cls.farmacia_susp.estado = Farmacia.Estado.SUSPENDIDA
        cls.farmacia_susp.save()


class PortadaPublicaTests(BaseVistasPublicasTests):
    def test_portada_publica_sin_autenticacion(self):
        respuesta = self.client.get(reverse("home"))

        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "Encuentra tu medicamento")
        self.assertContains(respuesta, "Buscar medicamentos")
        self.assertContains(respuesta, 'role="search"')
        self.assertContains(respuesta, "Existencias reportadas")
        self.assertContains(respuesta, "Sin existencias reportadas")
        self.assertContains(respuesta, "Sin información de inventario")
        self.assertContains(respuesta, "No garantiza la disponibilidad")

    @override_settings(BUSCADOR_V2_ACTIVO=False)
    def test_formulario_incluye_tipo_y_filtros_territoriales(self):
        respuesta = self.client.get(reverse("home"))

        self.assertContains(respuesta, 'name="q"')
        self.assertContains(respuesta, 'name="tipo"')
        self.assertContains(respuesta, 'name="provincia"')
        self.assertContains(respuesta, 'name="municipio"')
        self.assertContains(respuesta, 'name="existencias"')
        self.assertContains(respuesta, "data-filtro-provincia")
        self.assertContains(respuesta, "data-filtro-municipio")
        # Las provincias se ofrecen siempre; los municipios solo aparecen
        # después de elegir una provincia (sin JS el selector llega vacío).
        self.assertContains(respuesta, "Santiago de Cuba")
        self.assertNotContains(respuesta, "Palma Soriano")

    def test_estructura_responsive_y_recursos(self):
        respuesta = self.client.get(reverse("home"))
        contenido = respuesta.content.decode()

        self.assertIn('name="viewport"', contenido)
        self.assertIn("css/main.css", contenido)
        self.assertIn("search-form", contenido)
        self.assertIn("stock-guide", contenido)

        css = (Path(settings.BASE_DIR) / "static/css/main.css").read_text(
            encoding="utf-8"
        )
        self.assertIn(".search-form", css)
        self.assertIn(".search-results", css)
        self.assertIn(".medicine-card", css)
        self.assertIn("@media (max-width: 640px)", css)


class BusquedaVistasTests(BaseVistasPublicasTests):
    def _buscar(self, **parametros):
        return self.client.get(reverse("buscar_medicamentos"), parametros)

    def test_busqueda_por_nombre_completo(self):
        respuesta = self._buscar(q="Acetazolamida", tipo="nombre")

        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "Acetazolamida")
        self.assertNotContains(respuesta, "CUP 33891885350000")
        self.assertContains(respuesta, "250 mg")

    def test_busqueda_parcial(self):
        respuesta = self._buscar(q="etazol", tipo="nombre")
        self.assertContains(respuesta, "Acetazolamida")

    def test_busqueda_sin_distinguir_mayusculas(self):
        respuesta = self._buscar(q="aCeTaZoLaMiDa", tipo="nombre")
        self.assertContains(respuesta, "Acetazolamida")

    def test_busqueda_con_y_sin_tildes(self):
        for termino in ("acido folico", "Ácido fólico", "ACIDO FOLICO"):
            with self.subTest(termino=termino):
                respuesta = self._buscar(q=termino, tipo="nombre")
                self.assertContains(respuesta, "Ácido fólico")

    def test_busqueda_por_principio_activo(self):
        respuesta = self._buscar(q="sulbactam", tipo="principio")

        self.assertContains(respuesta, "Amoxicilina + Sulbactam")
        self.assertContains(respuesta, "Sulbactam")
        self.assertNotContains(respuesta, "Ibuprofeno")

    def test_busqueda_combinada_por_nombre_o_principio(self):
        respuesta = self._buscar(q="sulbactam", tipo="ambos")
        self.assertContains(respuesta, "Amoxicilina + Sulbactam")

        respuesta = self._buscar(q="amoxicilina", tipo="ambos")
        self.assertContains(respuesta, "Amoxicilina + Sulbactam")
        self.assertContains(respuesta, "Amoxicilina</a>")
        contenido = respuesta.content.decode()
        self.assertGreaterEqual(contenido.count("Principios activos"), 2)

    @override_settings(BUSCADOR_V2_ACTIVO=False)
    def test_parametros_get_se_conservan_en_formulario(self):
        respuesta = self._buscar(
            q="acido folico",
            tipo="principio",
            provincia=self.provincia_scu.pk,
            municipio=self.municipio_scu.pk,
            existencias="agotado",
        )

        self.assertContains(respuesta, 'value="acido folico"')
        self.assertContains(respuesta, 'value="principio" selected')
        self.assertContains(
            respuesta, f'value="{self.provincia_scu.pk}" selected'
        )
        self.assertContains(
            respuesta, f'value="{self.municipio_scu.pk}" selected'
        )
        self.assertContains(respuesta, 'value="agotado" selected')

    def test_resultado_sin_coincidencias(self):
        respuesta = self._buscar(q="zzzsinresultados", tipo="nombre")

        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "No encontramos medicamentos")
        self.assertContains(respuesta, "zzzsinresultados")
        self.assertContains(respuesta, "Ver todo el catálogo")

    def test_medicamentos_inactivos_excluidos(self):
        respuesta = self._buscar(q="ibuprofeno", tipo="ambos")

        self.assertNotContains(respuesta, "Ibuprofeno")
        self.assertContains(respuesta, "No encontramos medicamentos")

    @override_settings(BUSCADOR_V2_ACTIVO=False)
    def test_catalogo_completo_sin_termino(self):
        respuesta = self._buscar()

        self.assertContains(respuesta, "Acetazolamida")
        self.assertContains(respuesta, "Ácido fólico")
        self.assertContains(respuesta, "Amoxicilina + Sulbactam")
        self.assertNotContains(respuesta, "Ibuprofeno")


class FiltrosTerritorialesVistasTests(BaseVistasPublicasTests):
    def _buscar(self, **parametros):
        return self.client.get(reverse("buscar_medicamentos"), parametros)

    def test_filtro_por_provincia(self):
        respuesta = self._buscar(
            q="Acetazolamida",
            tipo="nombre",
            provincia=self.provincia_scu.pk,
        )

        self.assertContains(respuesta, "Existencias reportadas")
        self.assertContains(respuesta, "1 farmacia con registro")
        self.assertNotContains(respuesta, "30 unidades")

        detalle = self.client.get(
            reverse("detalle_medicamento", args=[self.acetazolamida.pk]),
            {"provincia": self.provincia_scu.pk},
        )
        self.assertContains(detalle, "Farmacia Central")
        self.assertNotContains(detalle, "Farmacia Tunas")
        self.assertNotContains(detalle, "Farmacia Suspendida")

    def test_filtro_por_municipio(self):
        respuesta = self._buscar(
            q="Acetazolamida",
            tipo="nombre",
            municipio=self.municipio_palma.pk,
        )

        self.assertContains(respuesta, "Sin información de inventario")
        self.assertNotContains(respuesta, "Farmacia Central")

        detalle = self.client.get(
            reverse("detalle_medicamento", args=[self.acetazolamida.pk]),
            {"municipio": self.municipio_palma.pk},
        )
        self.assertContains(detalle, "No hay información de inventario registrada")
        self.assertNotContains(detalle, "Farmacia Central")

    def test_municipio_implica_su_provincia_si_no_se_indica(self):
        respuesta = self._buscar(
            q="Ácido fólico",
            tipo="nombre",
            municipio=self.municipio_palma.pk,
        )

        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "Sin existencias reportadas")
        self.assertContains(respuesta, "1 farmacia con registro")
        self.assertContains(
            respuesta, f'value="{self.provincia_scu.pk}" selected'
        )

        detalle = self.client.get(
            reverse("detalle_medicamento", args=[self.acido_folico.pk]),
            {"municipio": self.municipio_palma.pk},
        )
        self.assertContains(detalle, "Farmacia Palma")

    def test_combinacion_territorial_incoherente_rechazada(self):
        respuesta = self._buscar(
            q="Acetazolamida",
            tipo="nombre",
            provincia=self.provincia_lt.pk,
            municipio=self.municipio_scu.pk,
        )

        self.assertEqual(respuesta.status_code, 400)
        self.assertContains(
            respuesta,
            "no pertenece a la provincia",
            status_code=400,
        )
        self.assertContains(respuesta, "Revisa los filtros", status_code=400)

    def test_identificadores_territoriales_no_numericos_rechazados(self):
        for parametros in (
            {"provincia": "abc"},
            {"municipio": "12x"},
            {"provincia": "-1"},
        ):
            with self.subTest(parametros=parametros):
                respuesta = self._buscar(q="Acetazolamida", **parametros)
                self.assertEqual(respuesta.status_code, 400)

    def test_provincia_inexistente_rechazada(self):
        respuesta = self._buscar(provincia=99999)
        self.assertEqual(respuesta.status_code, 400)
        self.assertContains(respuesta, "no existe", status_code=400)


class ExistenciasVistasTests(BaseVistasPublicasTests):
    def _buscar(self, **parametros):
        return self.client.get(reverse("buscar_medicamentos"), parametros)

    def test_resultado_con_existencias_reportadas(self):
        respuesta = self._buscar(q="Acetazolamida", tipo="nombre")

        self.assertContains(respuesta, "stock--disponible")
        self.assertContains(respuesta, "Existencias reportadas")
        self.assertContains(respuesta, "2 farmacias con registro")
        self.assertContains(respuesta, "1 con existencias reportadas")

    def test_resultado_agotado_es_distinto_de_sin_informacion(self):
        respuesta = self._buscar(q="Ácido fólico", tipo="nombre")

        self.assertContains(respuesta, "stock--agotado")
        self.assertContains(respuesta, "Sin existencias reportadas")
        self.assertContains(respuesta, "1 farmacia con registro")

    def test_resultado_sin_informacion_no_crea_cantidad_cero(self):
        respuesta = self._buscar(q="Amoxicilina", tipo="nombre")

        self.assertContains(respuesta, "stock--sin-informacion")
        self.assertContains(respuesta, "Sin información de inventario")
        self.assertContains(respuesta, "No hay inventarios registrados")
        self.assertNotContains(respuesta, "0 unidades")

        detalle = self.client.get(
            reverse("detalle_medicamento", args=[self.amoxicilina.pk])
        )
        self.assertNotContains(detalle, "0 unidades")
        self.assertContains(detalle, "No hay información de inventario registrada")

    def test_farmacia_suspendida_excluida(self):
        respuesta = self._buscar(q="Acetazolamida", tipo="nombre")

        self.assertNotContains(respuesta, "Farmacia Suspendida")
        self.assertNotContains(respuesta, "30 unidades")

        detalle = self.client.get(
            reverse("detalle_medicamento", args=[self.acetazolamida.pk]),
            {"provincia": self.provincia_scu.pk},
        )
        self.assertNotContains(detalle, "Farmacia Suspendida")
        self.assertNotContains(detalle, "30 unidades")

    def test_aviso_cuando_ningun_resultado_tiene_inventario(self):
        respuesta = self._buscar(
            q="Amoxicilina",
            tipo="nombre",
            municipio=self.municipio_palma.pk,
        )

        self.assertContains(
            respuesta, "Ninguno de los medicamentos de esta búsqueda"
        )
        self.assertContains(
            respuesta, "distinto de que las existencias"
        )

    @override_settings(BUSCADOR_V2_ACTIVO=False)
    def test_filtro_por_estado_de_existencias(self):
        respuesta = self._buscar(existencias="con_existencias")
        self.assertContains(respuesta, "Acetazolamida")
        self.assertNotContains(respuesta, "Ácido fólico")

        respuesta = self._buscar(existencias="agotado")
        self.assertContains(respuesta, "Ácido fólico")
        self.assertNotContains(respuesta, "Acetazolamida")

        respuesta = self._buscar(existencias="sin_informacion")
        self.assertContains(respuesta, "Amoxicilina")
        self.assertNotContains(respuesta, "Ácido fólico")

    def test_estado_de_existencias_invalido_rechazado(self):
        respuesta = self._buscar(existencias="disponible")

        self.assertEqual(respuesta.status_code, 400)
        self.assertContains(
            respuesta,
            "El estado de existencias seleccionado no es válido",
            status_code=400,
        )


class DetallePublicoTests(BaseVistasPublicasTests):
    def test_ficha_de_medicamento_activo(self):
        respuesta = self.client.get(
            reverse("detalle_medicamento", args=[self.acetazolamida.pk])
        )

        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "Acetazolamida")
        self.assertNotContains(respuesta, "Código CUP")
        self.assertNotContains(respuesta, "33891885350000")
        self.assertContains(respuesta, "250 mg")
        self.assertContains(respuesta, "Tabletas")
        self.assertContains(respuesta, "Estuche")
        self.assertContains(respuesta, "20 tabletas")
        self.assertContains(respuesta, "Principios activos")
        self.assertContains(respuesta, "Farmacia Central")
        self.assertContains(respuesta, "Farmacia Tunas")
        self.assertContains(respuesta, "12 unidades")
        self.assertContains(respuesta, "0 unidades")
        self.assertContains(respuesta, "Existencia reportada")
        self.assertContains(respuesta, "Registro agotado")
        self.assertContains(respuesta, "Fecha de actualización")

    def test_principios_combinados_en_orden_documentado(self):
        respuesta = self.client.get(
            reverse("detalle_medicamento", args=[self.amox_sulbactam.pk])
        )
        contenido = respuesta.content.decode()

        self.assertIn(
            "Amoxicilina</li>", contenido
        )
        self.assertIn(
            "Sulbactam</li>", contenido
        )
        self.assertLess(contenido.index("Amoxicilina"), contenido.index("Sulbactam"))

    def test_medicamento_inexistente_responde_404(self):
        respuesta = self.client.get(
            reverse("detalle_medicamento", args=[999999])
        )
        self.assertEqual(respuesta.status_code, 404)

    def test_medicamento_inactivo_responde_404(self):
        respuesta = self.client.get(
            reverse("detalle_medicamento", args=[self.ibuprofeno.pk])
        )
        self.assertEqual(respuesta.status_code, 404)

    def test_detalle_respeta_ambito_territorial(self):
        respuesta = self.client.get(
            reverse("detalle_medicamento", args=[self.acetazolamida.pk]),
            {"provincia": self.provincia_lt.pk},
        )

        self.assertContains(respuesta, "Farmacia Tunas")
        self.assertNotContains(respuesta, "Farmacia Central")
        self.assertContains(respuesta, "stock--agotado")
        self.assertContains(respuesta, "Las Tunas")

    def test_detalle_sin_inventario_muestra_estado_propio(self):
        respuesta = self.client.get(
            reverse("detalle_medicamento", args=[self.amoxicilina.pk]),
            {"municipio": self.municipio_lt.pk},
        )

        self.assertContains(respuesta, "No hay información de inventario registrada")
        self.assertContains(respuesta, "Consultar en todo el país")
        self.assertContains(respuesta, "no significa que la cantidad sea cero")

    def test_enlace_de_regreso_conserva_filtros(self):
        respuesta = self.client.get(
            reverse("detalle_medicamento", args=[self.acetazolamida.pk]),
            {"q": "acetazolamida", "tipo": "nombre", "page": "1"},
        )
        contenido = respuesta.content.decode()

        self.assertIn("q=acetazolamida", contenido)
        self.assertIn("tipo=nombre", contenido)
        self.assertIn("page=1", contenido)
        self.assertIn("Volver a los resultados", contenido)

    def test_parametros_territoriales_incoherentes_en_detalle(self):
        respuesta = self.client.get(
            reverse("detalle_medicamento", args=[self.acetazolamida.pk]),
            {
                "provincia": self.provincia_lt.pk,
                "municipio": self.municipio_scu.pk,
            },
        )

        self.assertEqual(respuesta.status_code, 400)
        self.assertContains(respuesta, "no pertenece a la provincia", status_code=400)


class PrivacidadVistasTests(BaseVistasPublicasTests):
    def setUp(self):
        self.trabajador = User.objects.create_user(
            username="trabajador-privado",
            email="trabajador-privado@example.com",
            password="Clave-Fuerte-2026!",
            role=User.Role.PHARMACY_WORKER,
        )
        AsignacionFarmacia.objects.create(
            trabajador=self.trabajador,
            farmacia=self.farmacia_scu,
            fecha_inicio=timezone.localdate(),
        )
        registrar_auditoria(
            actor=self.trabajador,
            operacion=RegistroAuditoria.Operacion.CREAR_MEDICAMENTO,
            objeto_tipo="Medicamento",
            objeto_id=self.acetazolamida.pk,
            descripcion="MARCADOR-AUDITORIA-SECRETA-12E",
        )

    def _volcado(self):
        listado = self.client.get(
            reverse("buscar_medicamentos"), {"q": "Acetazolamida"}
        )
        detalle = self.client.get(
            reverse("detalle_medicamento", args=[self.acetazolamida.pk])
        )
        return (listado.content + detalle.content).decode()

    def test_no_expone_datos_privados_de_farmacias(self):
        contenido = self._volcado()
        privados = (
            "+53 555 0001",
            "+53 555 0002",
            "+53 555 9999",
            "F-SCU-1",
            "F-PAL-1",
            "F-LT-1",
            "F-SUS-1",
            "20.02",
            "-75.81",
            "20.99",
            "-75.99",
            "Junto al mercado central",
            "Referencia interna",
            "Dirección privada de Farmacia Central",
            "Dirección privada de Farmacia Suspendida",
        )
        for privado in privados:
            with self.subTest(dato=privado):
                self.assertNotIn(privado, contenido)

    def test_no_expone_trabajadores(self):
        contenido = self._volcado()
        self.assertNotIn("trabajador-privado", contenido)
        self.assertNotIn("trabajador-privado@example.com", contenido)
        self.assertIn("Farmacia Central", contenido)

    def test_no_expone_auditorias(self):
        contenido = self._volcado()
        self.assertNotIn("MARCADOR-AUDITORIA-SECRETA-12E", contenido)
        self.assertNotIn("RegistroAuditoria", contenido)
        self.assertIn("Farmacia Central", contenido)


class CupOcultoPublicamenteTests(BaseVistasPublicasTests):
    """El CUP debe seguir existiendo internamente, pero no presentarse públicamente."""

    def _buscar(self, **parametros):
        return self.client.get(reverse("buscar_medicamentos"), parametros)

    def test_cup_no_aparece_en_resultados_publicos(self):
        respuesta = self._buscar(q="Acetazolamida", tipo="nombre")

        self.assertEqual(respuesta.status_code, 200)
        self.assertNotContains(respuesta, "CUP 33891885350000")
        self.assertNotContains(respuesta, "CUP")
        # Los demás datos públicos siguen visibles.
        self.assertContains(respuesta, "Acetazolamida")
        self.assertContains(respuesta, "250 mg")
        self.assertContains(respuesta, "Tabletas")

    def test_cup_no_aparece_en_ficha_publica(self):
        respuesta = self.client.get(
            reverse("detalle_medicamento", args=[self.acetazolamida.pk])
        )

        self.assertEqual(respuesta.status_code, 200)
        self.assertNotContains(respuesta, "Código CUP")
        self.assertNotContains(respuesta, "33891885350000")
        # Los demás datos públicos siguen visibles.
        self.assertContains(respuesta, "Acetazolamida")
        self.assertContains(respuesta, "250 mg")
        self.assertContains(respuesta, "Tabletas")
        self.assertContains(respuesta, "Estuche")
        self.assertContains(respuesta, "20 tabletas")
        self.assertContains(respuesta, "Existencias reportadas")

    def test_cup_sigue_disponible_internamente(self):
        """El campo CUP del modelo y los servicios siguen funcionando."""
        medicamento = Medicamento.objects.get(pk=self.acetazolamida.pk)
        self.assertEqual(medicamento.codigo_cup, "33891885350000")

        ficha = detalle_publico_medicamento(self.acetazolamida.pk)
        self.assertIsNotNone(ficha)
        self.assertEqual(ficha.codigo_cup, "33891885350000")


class PaginacionVistasTests(BaseVistasPublicasTests):
    def setUp(self):
        principio = self._principio("Principio Paginado")
        for numero in range(1, 13):
            medicamento = Medicamento.objects.create(
                nombre=f"Medicamento Paginado {numero:02d}",
                principio_activo="Principio Paginado",
                concentracion="100 mg",
                presentacion="Tabletas",
                forma_farmaceutica="Tabletas",
                activo=True,
            )
            MedicamentoPrincipio.objects.create(
                medicamento=medicamento,
                principio_activo=principio,
                orden=1,
            )

    def _pagina(self, pagina):
        return self.client.get(
            reverse("buscar_medicamentos"),
            {"q": "medicamento paginado", "tipo": "nombre", "page": pagina},
        )

    def test_primera_pagina_muestra_nueve_tarjetas(self):
        respuesta = self._pagina(1)
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(
            respuesta.content.count(b'class="medicine-card"'), 9
        )
        self.assertContains(respuesta, "Página 1 de 2")

    def test_segunda_pagina_muestra_el_resto(self):
        respuesta = self._pagina(2)
        self.assertEqual(
            respuesta.content.count(b'class="medicine-card"'), 3
        )
        self.assertContains(respuesta, "Página 2 de 2")
        self.assertContains(respuesta, "Medicamento Paginado 12")

    def test_paginacion_conserva_los_filtros(self):
        respuesta = self._pagina(1)
        contenido = respuesta.content.decode()

        self.assertIn("q=medicamento+paginado", contenido)
        self.assertIn("tipo=nombre", contenido)
        self.assertIn("page=2", contenido)

        respuesta = self._pagina(2)
        self.assertContains(respuesta, 'value="medicamento paginado"')
        self.assertIn("page=1", respuesta.content.decode())

    def test_pagina_fuera_de_rango_no_falla(self):
        respuesta = self._pagina(99)
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(
            respuesta.content.count(b'class="medicine-card"'), 3
        )

    def test_hay_inventarios_se_calcula_sobre_todos_los_resultados_no_solo_la_pagina(self):
        # 10 medicamentos sin inventario llenan la página 1; el medicamento con
        # inventario (nombre alfabéticamente posterior) cae en la página 2. El
        # aviso «ninguno tiene inventario» no debe mostrarse en la página 1
        # porque existe al menos uno en el conjunto completo de resultados.
        principio = self._principio("Paginación Inventario")
        for numero in range(1, 11):
            medicamento_sin = Medicamento.objects.create(
                nombre=f"Medicamento Sin Inventario {numero:02d}",
                principio_activo="Paginación Inventario",
                concentracion="100 mg",
                presentacion="Tabletas",
                forma_farmaceutica="Tabletas",
                activo=True,
            )
            MedicamentoPrincipio.objects.create(
                medicamento=medicamento_sin,
                principio_activo=principio,
                orden=1,
            )
        medicamento_con_inventario = Medicamento.objects.create(
            nombre="Medicamento Z Inventario 01",
            principio_activo="Paginación Inventario",
            concentracion="100 mg",
            presentacion="Tabletas",
            forma_farmaceutica="Tabletas",
            activo=True,
        )
        MedicamentoPrincipio.objects.create(
            medicamento=medicamento_con_inventario,
            principio_activo=principio,
            orden=1,
        )
        self._inventario(self.farmacia_scu, medicamento_con_inventario, 5)

        respuesta = self.client.get(
            reverse("buscar_medicamentos"),
            {"q": "Paginación Inventario", "tipo": "ambos", "page": "1"},
        )
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(
            respuesta.content.count(b'class="medicine-card"'), 9
        )
        # hay_inventarios se calcula sobre todos los resultados, no solo la página.
        self.assertTrue(respuesta.context["hay_inventarios"])
        self.assertNotContains(
            respuesta, "Ninguno de los medicamentos de esta búsqueda"
        )


class RendimientoVistasTests(BaseVistasPublicasTests):
    def test_listado_no_genera_consultas_n_plus_1(self):
        with CaptureQueriesContext(connection) as consultas:
            respuesta = self.client.get(
                reverse("buscar_medicamentos"), {"q": "a", "tipo": "ambos"}
            )

        self.assertEqual(respuesta.status_code, 200)
        self.assertLessEqual(len(consultas), 12)

    def test_detalle_no_genera_consultas_n_plus_1(self):
        with CaptureQueriesContext(connection) as consultas:
            respuesta = self.client.get(
                reverse("detalle_medicamento", args=[self.acetazolamida.pk])
            )

        self.assertEqual(respuesta.status_code, 200)
        self.assertLessEqual(len(consultas), 10)


class MunicipiosPorProvinciaEndpointTests(BaseVistasPublicasTests):
    """Pruebas del endpoint público de municipios por provincia."""

    def _endpoint(self, provincia_id):
        return self.client.get(
            reverse("municipios_publicos_por_provincia"),
            {"provincia": provincia_id},
        )

    def test_devuelve_municipios_de_la_provincia(self):
        respuesta = self._endpoint(self.provincia_scu.pk)

        self.assertEqual(respuesta.status_code, 200)
        datos = respuesta.json()
        self.assertEqual(datos["provincia_id"], self.provincia_scu.pk)
        nombres = {m["nombre"] for m in datos["municipios"]}
        self.assertIn("Santiago de Cuba", nombres)
        self.assertIn("Palma Soriano", nombres)
        self.assertNotIn("Las Tunas", nombres)

    def test_no_devuelve_municipios_de_otra_provincia(self):
        respuesta = self._endpoint(self.provincia_lt.pk)

        self.assertEqual(respuesta.status_code, 200)
        datos = respuesta.json()
        nombres = {m["nombre"] for m in datos["municipios"]}
        self.assertIn("Las Tunas", nombres)
        self.assertNotIn("Santiago de Cuba", nombres)

    def test_provincia_inexistente_devuelve_404(self):
        respuesta = self._endpoint(99999)

        self.assertEqual(respuesta.status_code, 404)
        self.assertIn("error", respuesta.json())

    def test_provincia_no_numerica_devuelve_400(self):
        respuesta = self._endpoint("abc")

        self.assertEqual(respuesta.status_code, 400)
        self.assertIn("error", respuesta.json())

    def test_provincia_negativa_devuelve_400(self):
        respuesta = self._endpoint("-1")

        self.assertEqual(respuesta.status_code, 400)

    def test_provincia_vacía_devuelve_400(self):
        respuesta = self.client.get(
            reverse("municipios_publicos_por_provincia"), {"provincia": ""}
        )

        self.assertEqual(respuesta.status_code, 400)


class SelectorTerritorialSinJavaScriptTests(BaseVistasPublicasTests):
    """Pruebas de la alternativa sin JavaScript del selector territorial.

    Sin JavaScript, el usuario elige provincia y municipio y pulsa «Buscar»;
    el servidor valida la coherencia y devuelve los resultados.
    """

    def test_formulario_resultados_incluye_selectores(self):
        respuesta = self.client.get(reverse("buscar_medicamentos"))

        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, 'name="provincia"')
        self.assertContains(respuesta, 'name="municipio"')
        self.assertContains(respuesta, "data-endpoint-municipios")
        # No debe haber instrucciones técnicas de «Sin JavaScript».
        self.assertNotContains(respuesta, "Sin JavaScript")

    def test_envio_sin_javascript_con_provincia_y_municipio(self):
        respuesta = self.client.get(
            reverse("buscar_medicamentos"),
            {
                "q": "Acetazolamida",
                "tipo": "nombre",
                "provincia": self.provincia_scu.pk,
                "municipio": self.municipio_scu.pk,
            },
        )

        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "Existencias reportadas")
        self.assertContains(respuesta, "1 farmacia con registro")

    def test_envio_sin_javascript_solo_provincia(self):
        respuesta = self.client.get(
            reverse("buscar_medicamentos"),
            {
                "q": "Acetazolamida",
                "tipo": "nombre",
                "provincia": self.provincia_scu.pk,
            },
        )

        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "Existencias reportadas")

    def test_combinacion_incoherente_sin_javascript_rechazada(self):
        respuesta = self.client.get(
            reverse("buscar_medicamentos"),
            {
                "q": "Acetazolamida",
                "tipo": "nombre",
                "provincia": self.provincia_lt.pk,
                "municipio": self.municipio_scu.pk,
            },
        )

        self.assertEqual(respuesta.status_code, 400)
        self.assertContains(
            respuesta, "no pertenece a la provincia", status_code=400
        )


class SelectorTerritorialRenderizadoTests(BaseVistasPublicasTests):
    """El servidor renderiza el selector de municipios según la provincia.

    Regla fundamental: los municipios ofrecidos pertenecen siempre a la
    provincia seleccionada, con o sin JavaScript. Sin provincia el selector
    queda vacío y deshabilitado.
    """

    def test_renderiza_exclusivamente_los_municipios_de_la_provincia(self):
        respuesta = self.client.get(
            reverse("buscar_medicamentos"),
            {"provincia": self.provincia_scu.pk},
        )

        self.assertEqual(respuesta.status_code, 200)
        municipios_contexto = respuesta.context["municipios"]
        self.assertEqual(
            {municipio.pk for municipio in municipios_contexto},
            {self.municipio_scu.pk, self.municipio_palma.pk},
        )
        self.assertNotIn(self.municipio_lt.pk, {
            municipio.pk for municipio in municipios_contexto
        })

    def test_otra_provincia_renderiza_exclusivamente_sus_municipios(self):
        respuesta = self.client.get(
            reverse("buscar_medicamentos"),
            {"provincia": self.provincia_lt.pk},
        )

        self.assertEqual(respuesta.status_code, 200)
        municipios_contexto = respuesta.context["municipios"]
        self.assertEqual(
            {municipio.pk for municipio in municipios_contexto},
            {self.municipio_lt.pk},
        )

    def test_sin_provincia_no_ofrece_municipios(self):
        respuesta = self.client.get(reverse("buscar_medicamentos"))

        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(respuesta.context["municipios"], [])
        # El select de municipio llega deshabilitado sin provincia elegida.
        contenido = respuesta.content.decode()
        self.assertRegex(
            contenido,
            r'id="resultados-municipio"[\s\S]{0,400}?disabled',
        )

    def test_portada_sin_provincia_no_ofrece_municipios(self):
        respuesta = self.client.get(reverse("home"))

        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(respuesta.context["municipios"], [])

    def test_seleccion_previa_de_municipio_se_conserva_con_su_provincia(self):
        respuesta = self.client.get(
            reverse("buscar_medicamentos"),
            {
                "q": "Acetazolamida",
                "tipo": "nombre",
                "provincia": self.provincia_scu.pk,
                "municipio": self.municipio_scu.pk,
            },
        )

        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(
            respuesta, f'value="{self.municipio_scu.pk}" selected'
        )
        self.assertContains(
            respuesta, f'value="{self.provincia_scu.pk}" selected'
        )

    def test_municipio_de_otra_provincia_no_se_renderiza_como_opcion(self):
        # Con provincia Santiago de Cuba, el municipio de Las Tunas no puede
        # aparecer como opción del selector de municipios.
        respuesta = self.client.get(
            reverse("buscar_medicamentos"),
            {"provincia": self.provincia_scu.pk},
        )
        contenido = respuesta.content.decode()
        inicio = contenido.index('id="resultados-municipio"')
        fin = contenido.index("</select>", inicio)
        bloque_municipio = contenido[inicio:fin]

        self.assertNotIn(f'value="{self.municipio_lt.pk}"', bloque_municipio)
        self.assertIn(f'value="{self.municipio_scu.pk}"', bloque_municipio)


class MensajesSelectorTerritorialTests(BaseVistasPublicasTests):
    """Tratamiento de los mensajes del selector territorial.

    La validación territorial vive en el backend y no se anuncia en la
    interfaz. La carga solo muestra un indicador discreto y temporal; los
    avisos de error solo aparecen ante fallos reales y son breves.
    """

    def _paginas_publicas(self):
        home = self.client.get(reverse("home"))
        resultados = self.client.get(
            reverse("buscar_medicamentos"),
            {"provincia": self.provincia_scu.pk},
        )
        return home, resultados

    def test_no_aparece_mensaje_tecnico_de_validacion_territorial(self):
        for respuesta in self._paginas_publicas():
            self.assertNotContains(
                respuesta, "El municipio debe pertenecer a la provincia"
            )

    def test_cargando_es_indicador_discreto_y_oculto_por_defecto(self):
        for respuesta in self._paginas_publicas():
            # El texto antiguo permanente ya no existe.
            self.assertNotContains(respuesta, "Cargando municipios…")
            contenido = respuesta.content.decode()
            # El contenedor existe, oculto por defecto, con etiqueta oculta
            # para lectores de pantalla y sin texto visible.
            self.assertRegex(contenido, r'search-form__cargando" hidden')
            self.assertRegex(
                contenido,
                r'search-form__cargando"[\s\S]{0,200}?visually-hidden',
            )

    def test_error_breve_oculto_por_defecto(self):
        for respuesta in self._paginas_publicas():
            # El texto antiguo y técnico ya no existe.
            self.assertNotContains(
                respuesta, "de la provincia seleccionada. Inténtalo"
            )
            # El aviso breve existe en el DOM pero oculto por defecto.
            self.assertContains(
                respuesta,
                "No se pudieron cargar los municipios.",
            )
            contenido = respuesta.content.decode()
            self.assertRegex(contenido, r'search-form__error" hidden')

    def test_la_salvaguarda_de_oculto_esta_en_la_hoja_de_estilos(self):
        """Causa raíz corregida: [hidden] gana a las reglas display de autor."""
        css = (Path(settings.BASE_DIR) / "static/css/main.css").read_text(
            encoding="utf-8"
        )
        self.assertIn("[hidden]", css)
        self.assertIn("display: none !important", css)
