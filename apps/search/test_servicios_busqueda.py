"""Pruebas de los servicios de búsqueda pública de medicamentos (12D).

Todo se ejecuta en el entorno de pruebas (``config.settings_tests``, SQLite en
memoria). Los datos de escenario se crean con los modelos y servicios reales;
no se introduce ningún dato en PostgreSQL.

Escenario: dos provincias (Santiago de Cuba y Las Tunas), tres municipios,
cuatro farmacias (una suspendida) y cinco medicamentos, uno de ellos inactivo,
con inventarios que cubren los tres estados de existencias.
"""

import json

from django.core.exceptions import ValidationError
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.accounts.models import User
from apps.inventory.models import Inventario
from apps.medicines.models import (
    Medicamento,
    MedicamentoPrincipio,
    PrincipioActivo,
)
from apps.pharmacies.models import (
    AsignacionFarmacia,
    Farmacia,
    Municipio,
    Provincia,
)

from . import services
from .services import (
    DisponibilidadPublica,
    EstadoExistencias,
    buscar_medicamentos,
    buscar_medicamentos_por_nombre,
    buscar_medicamentos_por_principio_activo,
    consultar_disponibilidad,
    detalle_publico_medicamento,
    normalizar_termino,
    resolver_filtros_territoriales,
)

PASSWORD = "Clave-Fuerte-2026!"


class BaseBusquedaPublicaTests(TestCase):
    """Escenario territorial, de catálogo y de inventarios para las pruebas."""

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
        # La farmacia suspendida se crea activa, recibe su inventario y luego
        # se suspende: así existe un inventario asociado a una farmacia
        # inactiva, como puede ocurrir en la realidad.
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
    def _farmacia(cls, codigo, nombre, municipio, *, telefono="",
                  punto="", latitud=None, longitud=None):
        return Farmacia.objects.create(
            codigo=codigo,
            nombre=nombre,
            municipio=municipio,
            direccion=f"Dirección de {nombre}",
            punto_referencia=punto,
            telefono=telefono,
            latitud=latitud,
            longitud=longitud,
            estado=Farmacia.Estado.ACTIVA,
        )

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
    def _medicamento(cls, nombre, concentracion, presentacion, principios,
                     *, activo=True, cup=None, forma=None, comercial=None,
                     envase=None):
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
            principio = cls._principio(nombre_principio)
            MedicamentoPrincipio.objects.create(
                medicamento=medicamento,
                principio_activo=principio,
                orden=orden,
            )
        return medicamento

    @classmethod
    def _principio(cls, nombre):
        principio, _ = PrincipioActivo.objects.get_or_create(nombre=nombre)
        return principio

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

    @classmethod
    def _inventario(cls, farmacia, medicamento, cantidad):
        return Inventario.objects.create(
            farmacia=farmacia, medicamento=medicamento, cantidad=cantidad
        )


class NormalizacionTerminosTests(BaseBusquedaPublicaTests):
    """La normalización coincide con las claves calculadas en los modelos."""

    def test_quita_tildes_y_minimiza(self):
        self.assertEqual(
            normalizar_termino("Ácido fólico"), normalizar_termino("acido folico")
        )
        self.assertEqual(normalizar_termino("Acetazolamida"), "acetazolamida")

    def test_preserva_ene_y_colapsa_espacios(self):
        self.assertEqual(
            normalizar_termino("  Lomustina   con  Ñandú  "),
            "lomustina con ñandu",
        )

    def test_vacio_o_nulo_devuelve_cadena_vacia(self):
        self.assertEqual(normalizar_termino(None), "")
        self.assertEqual(normalizar_termino("   "), "")


class BusquedaPorNombreTests(BaseBusquedaPublicaTests):
    """Búsqueda de medicamentos activos por nombre normalizado."""

    def test_nombre_completo_devuelve_la_ficha_publica(self):
        resultados = buscar_medicamentos_por_nombre("Acetazolamida")

        self.assertEqual(len(resultados), 1)
        ficha = resultados[0]
        self.assertEqual(ficha.nombre, "Acetazolamida")
        self.assertEqual(ficha.codigo_cup, "33891885350000")
        self.assertEqual(ficha.concentracion, "250 mg")
        self.assertEqual(ficha.forma_farmaceutica, "Tabletas")
        self.assertEqual(ficha.presentacion_comercial, "Estuche")
        self.assertEqual(ficha.contenido_envase, "20 tabletas")
        self.assertEqual(ficha.principios, ("Acetazolamida",))

    def test_parte_del_nombre(self):
        self.assertEqual(
            [f.nombre for f in buscar_medicamentos_por_nombre("etazol")],
            ["Acetazolamida"],
        )
        nombres = {f.nombre for f in buscar_medicamentos_por_nombre("moxicilina")}
        self.assertEqual(nombres, {"Amoxicilina", "Amoxicilina + Sulbactam"})

    def test_mayusculas_y_minusculas_son_equivalentes(self):
        variantes = ("acetazolamida", "ACETAZOLAMIDA", "aCeTaZoLaMiDa")
        for variante in variantes:
            with self.subTest(termino=variante):
                resultados = buscar_medicamentos_por_nombre(variante)
                self.assertEqual(
                    [f.nombre for f in resultados], ["Acetazolamida"]
                )

    def test_busqueda_con_y_sin_tildes(self):
        for termino in ("acido folico", "Ácido fólico", "ACIDO FOLICO"):
            with self.subTest(termino=termino):
                resultados = buscar_medicamentos_por_nombre(termino)
                self.assertEqual([f.nombre for f in resultados], ["Ácido fólico"])

    def test_termino_sin_coincidencias_devuelve_lista_vacia(self):
        self.assertEqual(buscar_medicamentos_por_nombre("paracetamol"), [])

    def test_termino_vacio_devuelve_todo_el_catalogo_activo(self):
        resultados = buscar_medicamentos_por_nombre("")
        self.assertEqual(
            {f.nombre for f in resultados},
            {
                "Acetazolamida",
                "Ácido fólico",
                "Amoxicilina",
                "Amoxicilina + Sulbactam",
            },
        )

    def test_excluye_medicamentos_inactivos(self):
        for termino in ("Ibuprofeno", "ibupro", ""):
            with self.subTest(termino=termino):
                self.assertNotIn(
                    "Ibuprofeno",
                    {f.nombre for f in buscar_medicamentos_por_nombre(termino)},
                )
        self.assertIsNone(
            detalle_publico_medicamento(self.ibuprofeno.pk)
        )


class BusquedaPorPrincipioActivoTests(BaseBusquedaPublicaTests):
    """La búsqueda por principio devuelve cada medicamento con su ficha."""

    def test_principio_simple(self):
        resultados = buscar_medicamentos_por_principio_activo("acetazolamida")
        self.assertEqual([f.nombre for f in resultados], ["Acetazolamida"])

    def test_principio_de_medicamento_combinado(self):
        resultados = buscar_medicamentos_por_principio_activo("sulbactam")
        self.assertEqual(len(resultados), 1)
        self.assertEqual(resultados[0].nombre, "Amoxicilina + Sulbactam")
        self.assertEqual(
            resultados[0].principios, ("Amoxicilina", "Sulbactam")
        )

    def test_principio_compartido_no_fusiona_medicamentos(self):
        resultados = buscar_medicamentos_por_principio_activo("amoxicilina")
        fichas = {(f.nombre, f.concentracion) for f in resultados}
        self.assertEqual(
            fichas,
            {
                ("Amoxicilina", "500 mg"),
                ("Amoxicilina + Sulbactam", "500 mg + 250 mg"),
            },
        )

    def test_principio_con_y_sin_tildes(self):
        for termino in ("acido folico", "Ácido fólico"):
            with self.subTest(termino=termino):
                resultados = buscar_medicamentos_por_principio_activo(termino)
                self.assertEqual(
                    [f.nombre for f in resultados], ["Ácido fólico"]
                )

    def test_principio_de_medicamento_inactivo_excluido(self):
        self.assertEqual(
            buscar_medicamentos_por_principio_activo("ibuprofeno"), []
        )


class BusquedaCombinadaTests(BaseBusquedaPublicaTests):
    """La búsqueda general ataca nombre y principios a la vez."""

    def test_encuentra_por_principio_aunque_no_este_en_el_nombre(self):
        resultados = buscar_medicamentos("sulbactam")
        self.assertEqual(
            [f.nombre for f in resultados], ["Amoxicilina + Sulbactam"]
        )

    def test_encuentra_por_nombre(self):
        resultados = buscar_medicamentos("acetazolamida")
        self.assertEqual([f.nombre for f in resultados], ["Acetazolamida"])

    def test_sin_coincidencias(self):
        self.assertEqual(buscar_medicamentos("zzzsinresultados"), [])

    def test_sin_termino_devuelve_el_catalogo_activo(self):
        self.assertEqual(len(buscar_medicamentos()), 4)


class FiltrosTerritorialesTests(BaseBusquedaPublicaTests):
    """Provincia y municipio se validan y acotan los inventarios."""

    def test_resuelve_provincia_y_municipio(self):
        provincia, municipio = resolver_filtros_territoriales(
            self.provincia_scu.pk, self.municipio_scu.pk
        )
        self.assertEqual(provincia, self.provincia_scu)
        self.assertEqual(municipio, self.municipio_scu)

    def test_sin_filtros_devuelve_nada(self):
        self.assertEqual(
            resolver_filtros_territoriales(), (None, None)
        )

    def test_municipio_sin_provincia_implica_su_provincia(self):
        provincia, municipio = resolver_filtros_territoriales(
            municipio_id=self.municipio_palma.pk
        )
        self.assertEqual(provincia, self.provincia_scu)
        self.assertEqual(municipio, self.municipio_palma)

    def test_municipio_de_otra_provincia_es_incoherente(self):
        with self.assertRaises(ValidationError) as captura:
            resolver_filtros_territoriales(
                self.provincia_lt.pk, self.municipio_scu.pk
            )
        self.assertIn("municipio", captura.exception.message_dict)

    def test_provincia_inexistente_rechazada(self):
        with self.assertRaises(ValidationError) as captura:
            resolver_filtros_territoriales(provincia_id=99999)
        self.assertIn("provincia", captura.exception.message_dict)

    def test_municipio_inexistente_rechazado(self):
        with self.assertRaises(ValidationError) as captura:
            resolver_filtros_territoriales(municipio_id=99999)
        self.assertIn("municipio", captura.exception.message_dict)

    def test_filtro_provincia_acota_la_disponibilidad(self):
        resultados = buscar_medicamentos_por_nombre(
            "acetazolamida", provincia_id=self.provincia_scu.pk
        )
        self.assertEqual(resultados[0].estado_existencias, "con_existencias")
        self.assertEqual(
            [(d.farmacia, d.cantidad) for d in resultados[0].inventarios],
            [("Farmacia Central", 12)],
        )

        resultados_lt = buscar_medicamentos_por_nombre(
            "acetazolamida", provincia_id=self.provincia_lt.pk
        )
        self.assertEqual(resultados_lt[0].estado_existencias, "agotado")
        self.assertEqual(
            [(d.farmacia, d.cantidad) for d in resultados_lt[0].inventarios],
            [("Farmacia Tunas", 0)],
        )

    def test_filtro_municipio_acota_la_disponibilidad(self):
        resultados = buscar_medicamentos_por_nombre(
            "acetazolamida", municipio_id=self.municipio_scu.pk
        )
        self.assertEqual(
            [d.farmacia for d in resultados[0].inventarios],
            ["Farmacia Central"],
        )

        resultados_palma = buscar_medicamentos_por_nombre(
            "acetazolamida", municipio_id=self.municipio_palma.pk
        )
        self.assertEqual(resultados_palma[0].inventarios, ())
        self.assertEqual(
            resultados_palma[0].estado_existencias, "sin_informacion"
        )


class EstadosDeExistenciasTests(BaseBusquedaPublicaTests):
    """Los tres estados de existencias son distintos entre sí."""

    def test_con_existencias_reportadas(self):
        resultados = buscar_medicamentos_por_nombre("Acetazolamida")
        ficha = resultados[0]
        self.assertEqual(ficha.estado_existencias, "con_existencias")
        estados = {d.farmacia: d.estado for d in ficha.inventarios}
        self.assertEqual(
            estados,
            {
                "Farmacia Central": "reportada",
                "Farmacia Tunas": "agotada",
            },
        )
        central = next(
            d for d in ficha.inventarios if d.farmacia == "Farmacia Central"
        )
        self.assertEqual(central.cantidad, 12)
        self.assertIsNotNone(central.fecha_actualizacion)

    def test_agotado_no_es_sin_informacion(self):
        ficha = buscar_medicamentos_por_nombre("Ácido fólico")[0]
        self.assertEqual(ficha.estado_existencias, "agotado")
        self.assertEqual(len(ficha.inventarios), 1)
        self.assertEqual(ficha.inventarios[0].cantidad, 0)
        self.assertEqual(ficha.inventarios[0].estado, "agotada")

    def test_sin_informacion_no_crea_cantidad_cero(self):
        ficha = buscar_medicamentos_por_nombre("Amoxicilina")[0]
        self.assertEqual(ficha.estado_existencias, "sin_informacion")
        self.assertEqual(ficha.inventarios, ())
        cantidades = [d.cantidad for d in ficha.inventarios]
        self.assertEqual(cantidades, [])

    def test_inventario_en_farmacia_suspendida_excluido(self):
        ficha = buscar_medicamentos_por_nombre("Acetazolamida")[0]
        nombres = [d.farmacia for d in ficha.inventarios]
        self.assertNotIn("Farmacia Suspendida", nombres)
        self.assertNotIn(30, [d.cantidad for d in ficha.inventarios])

    def test_varios_inventarios_ordenados_por_territorio(self):
        ficha = buscar_medicamentos_por_nombre("Acetazolamida")[0]
        provincias = [d.provincia for d in ficha.inventarios]
        self.assertEqual(
            provincias, ["Las Tunas", "Santiago de Cuba"]
        )

    def test_consultar_disponibilidad_directa(self):
        disponible = consultar_disponibilidad(self.acetazolamida)
        self.assertEqual(
            [(d.farmacia, d.cantidad, d.provincia) for d in disponible],
            [
                ("Farmacia Tunas", 0, "Las Tunas"),
                ("Farmacia Central", 12, "Santiago de Cuba"),
            ],
        )
        oculta = consultar_disponibilidad(
            self.acetazolamida, municipio_id=self.municipio_palma.pk
        )
        self.assertEqual(oculta, ())

    def test_filtro_por_estado_de_existencias(self):
        con_existencias = buscar_medicamentos(existencias="con_existencias")
        self.assertEqual(
            {f.nombre for f in con_existencias},
            {"Acetazolamida", "Amoxicilina + Sulbactam"},
        )
        agotados = buscar_medicamentos(existencias="agotado")
        self.assertEqual({f.nombre for f in agotados}, {"Ácido fólico"})
        sin_informacion = buscar_medicamentos(existencias="sin_informacion")
        self.assertEqual({f.nombre for f in sin_informacion}, {"Amoxicilina"})

    def test_filtro_invalido_rechazado(self):
        with self.assertRaises(ValidationError):
            buscar_medicamentos(existencias="disponible")


class PrivacidadTests(BaseBusquedaPublicaTests):
    """La salida pública solo contiene datos públicos autorizados."""

    CAMPOS_DISPONIBILIDAD = {
        "farmacia",
        "municipio",
        "provincia",
        "cantidad",
        "fecha_actualizacion",
    }

    def _volcado_publico(self):
        resultados = buscar_medicamentos()
        fichas = [
            {
                "id": f.id,
                "nombre": f.nombre,
                "concentracion": f.concentracion,
                "forma_farmaceutica": f.forma_farmaceutica,
                "presentacion_comercial": f.presentacion_comercial,
                "contenido_envase": f.contenido_envase,
                "codigo_cup": f.codigo_cup,
                "principios": list(f.principios),
                "inventarios": [
                    {
                        "farmacia": d.farmacia,
                        "municipio": d.municipio,
                        "provincia": d.provincia,
                        "cantidad": d.cantidad,
                        "fecha_actualizacion": (
                            d.fecha_actualizacion.isoformat()
                            if d.fecha_actualizacion
                            else None
                        ),
                    }
                    for d in f.inventarios
                ],
                "estado_existencias": f.estado_existencias,
            }
            for f in resultados
        ]
        return json.dumps(fichas, ensure_ascii=False)

    def test_disponibilidad_solo_tiene_campos_publicos(self):
        self.assertEqual(
            set(DisponibilidadPublica.__dataclass_fields__),
            self.CAMPOS_DISPONIBILIDAD,
        )

    def test_no_expone_datos_privados_de_farmacias(self):
        volcado = self._volcado_publico()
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
            "Dirección de Farmacia Central",
        )
        for privado in privados:
            with self.subTest(dato=privado):
                self.assertNotIn(privado, volcado)

    def test_no_expone_trabajadores_ni_auditoria(self):
        trabajador = User.objects.create_user(
            username="trabajador-busqueda",
            email="trabajador-busqueda@example.com",
            password="Clave-Fuerte-2026!",
            role=User.Role.PHARMACY_WORKER,
        )
        asignacion = AsignacionFarmacia.objects.create(
            trabajador=trabajador,
            farmacia=self.farmacia_scu,
            fecha_inicio=timezone.localdate(),
        )
        from apps.inventory.services import registrar_inventario

        registrar_inventario(
            farmacia=self.farmacia_scu,
            medicamento=self.acido_folico,
            cantidad=3,
            trabajador=trabajador,
            asignacion=asignacion,
            observacion="Carga con auditoría",
        )
        volcado = self._volcado_publico()
        self.assertNotIn("trabajador-busqueda", volcado)
        self.assertNotIn("Carga con auditoría", volcado)
        self.assertIn("Farmacia Central", volcado)


class DetallePublicoTests(BaseBusquedaPublicaTests):
    """El detalle público responde por identificador y respeta el ámbito."""

    def test_detalle_completo_de_medicamento_activo(self):
        ficha = detalle_publico_medicamento(self.acetazolamida.pk)
        self.assertIsNotNone(ficha)
        self.assertEqual(ficha.nombre, "Acetazolamida")
        self.assertEqual(ficha.codigo_cup, "33891885350000")
        self.assertEqual(ficha.principios, ("Acetazolamida",))
        self.assertEqual(len(ficha.inventarios), 2)
        self.assertEqual(ficha.estado_existencias, "con_existencias")

    def test_detalle_inexistente_o_inactivo_devuelve_none(self):
        self.assertIsNone(detalle_publico_medicamento(999999))
        self.assertIsNone(detalle_publico_medicamento(self.ibuprofeno.pk))

    def test_detalle_con_ambito_territorial(self):
        ficha = detalle_publico_medicamento(
            self.acetazolamida.pk, provincia_id=self.provincia_lt.pk
        )
        self.assertEqual(ficha.estado_existencias, "agotado")
        self.assertEqual(
            [d.farmacia for d in ficha.inventarios], ["Farmacia Tunas"]
        )


class RendimientoTests(BaseBusquedaPublicaTests):
    """La carga relacionada evita consultas N+1."""

    def test_listado_sin_consultas_n_plus_1(self):
        for numero in range(1, 11):
            medicamento = self._medicamento(
                f"Med Busqueda {numero}",
                "100 mg",
                "Tabletas",
                ["PrincipioBusqueda"],
            )
            self._inventario(self.farmacia_scu, medicamento, numero)
            self._inventario(self.farmacia_lt, medicamento, 0)

        with CaptureQueriesContext(connection) as consultas:
            resultados = buscar_medicamentos("med busqueda")

        self.assertEqual(len(resultados), 10)
        for ficha in resultados:
            self.assertEqual(len(ficha.principios), 1)
            self.assertEqual(len(ficha.inventarios), 2)
            self.assertEqual(ficha.estado_existencias, "con_existencias")
        self.assertLessEqual(len(consultas), 4)

    def test_detalle_sin_consultas_n_plus_1(self):
        with CaptureQueriesContext(connection) as consultas:
            ficha = detalle_publico_medicamento(self.acetazolamida.pk)

        self.assertIsNotNone(ficha)
        self.assertEqual(len(ficha.inventarios), 2)
        self.assertEqual(len(ficha.principios), 1)
        self.assertLessEqual(len(consultas), 4)
