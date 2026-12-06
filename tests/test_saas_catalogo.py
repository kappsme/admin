"""Catálogo por versiones en admin (acciones 12 a 27 de /crud_saas): borrador, Publicar e inmutabilidad. ONVO parcheado, sin red.

    MSYS_NO_PATHCONV=1 docker exec -w /app/codigo tx-admin-1 python3 -m unittest tests.test_saas_catalogo -v

Usa la base de desarrollo dentro de una transacción que se revierte. El bloqueo y la foto del catálogo del módulo son los de
test_saas_pagos (mismo bloqueo `kapps_tests_catalogo`: una sola suite a la vez toca el catálogo)."""
import os
import random
import unittest
from decimal import Decimal
from unittest import mock

import saas_planes
from tests.test_saas_pagos import main, publicar_versiones, restaurar_versiones, saas_onvo, setUpModule, tearDownModule  # noqa: F401  (los dos últimos los ejecuta unittest)

FUTURO = ("2030-01-01 00:00", "2030-02-01 00:00")


class Base(unittest.TestCase):
    def setUp(self):
        self.con = main.DBConn()
        self.cur = self.con.cursor(dictionary=True)
        self.llamadas, self.precios, self.falla = [], {}, None
        self.clave = os.environ.get("ONVO_SECRET_KEY")
        os.environ["ONVO_SECRET_KEY"] = "onvo_test_secret_key_zz"
        self.api = mock.patch.object(saas_onvo, "_api", side_effect=self.falso)
        self.api.start()
        self.cur.execute("select * from kapps_db.saas_planes where codigo='pro'")
        self.plan = self.cur.fetchone()

    def tearDown(self):
        self.api.stop()
        if self.clave is None:
            os.environ.pop("ONVO_SECRET_KEY", None)
        else:
            os.environ["ONVO_SECRET_KEY"] = self.clave
        self.con.rollback()
        self.con.close()

    def falso(self, metodo, ruta, datos=None, idempotencia=None):
        self.llamadas.append((metodo, ruta, datos))
        if self.falla and (metodo, ruta) == self.falla[0]:
            raise self.falla[1]
        if metodo == "GET":
            if ruta not in self.precios:
                raise saas_onvo.OnvoError(404, {})
            return self.precios[ruta]
        return {"id": "prod_zz" if ruta == "/products" else "price_zz%d" % len(self.llamadas)}

    def creaciones(self):
        return [c for c in self.llamadas if c[0] == "POST" and c[1] == "/prices"]

    def pro_v1(self, estado="publicada", precio=15000, price_id="price_zzviejo"):
        """PRO-v1 (borrador de desarrollo) con el estado y precio que pida la prueba, dentro de la transacción."""
        self.cur.execute("update kapps_db.saas_plan_versiones set estado=%s, precio_mensual=%s, onvo_price_id=%s where codigo='PRO-v1'", [estado, precio, price_id])
        return self.version("PRO-v1")

    def version(self, codigo):
        self.cur.execute("select * from kapps_db.saas_plan_versiones where codigo=%s", [codigo])
        return self.cur.fetchone()

    def borrador_nuevo(self, origen, precio=18000):
        main._saas_version_nueva(self.cur, {"plan_id": self.plan["id"], "version_id": origen["id"]})
        v = self.version("PRO-v%d" % (origen["numero"] + 1))
        self.cur.execute("update kapps_db.saas_plan_versiones set precio_mensual=%s where id=%s", [precio, v["id"]])
        return self.version(v["codigo"])


class TestVersionesDePlan(Base):
    def test_editar_crea_borrador(self):
        v1 = self.pro_v1()
        main._saas_version_nueva(self.cur, {"plan_id": self.plan["id"], "version_id": v1["id"]})
        v2 = self.version("PRO-v2")
        self.assertEqual((v2["estado"], v2["numero"], v2["precio_mensual"], v2["wa_incluidos"]), ("borrador", 2, v1["precio_mensual"], v1["wa_incluidos"]))
        self.assertIsNone(v2["onvo_price_id"])  # el precio de ONVO no se hereda
        self.assertEqual(self.version("PRO-v1")["estado"], "publicada")
        cargar = "select clave, valor from kapps_db.saas_plan_version_limites where version_id=%s order by clave"
        self.cur.execute(cargar, [v1["id"]])
        origen = self.cur.fetchall()
        self.cur.execute(cargar, [v2["id"]])
        self.assertEqual(self.cur.fetchall(), origen)
        self.assertTrue(origen)
        with self.assertRaises(main.SaasError) as e:  # un solo borrador por plan
            main._saas_version_nueva(self.cur, {"plan_id": self.plan["id"]})
        self.assertIn("borrador", str(e.exception))

    def test_publicar_version_retira_anterior_y_crea_precio_onvo(self):
        v1 = self.pro_v1()
        v2 = self.borrador_nuevo(v1, 18000)
        main._saas_version_publicar(self.cur, {"version_id": v2["id"], "_actor": "tester"})
        self.assertEqual(self.version("PRO-v1")["estado"], "retirada")
        nueva = self.version("PRO-v2")
        self.assertEqual((nueva["estado"], nueva["publicado_por"]), ("publicada", "tester"))
        self.assertIsNotNone(nueva["publicado"])
        creado = self.creaciones()
        self.assertEqual(len(creado), 1)
        self.assertEqual((creado[0][2]["unitAmount"], creado[0][2]["currency"], creado[0][2]["recurring"]), (1800000, "CRC", {"interval": "month", "intervalCount": 1}))
        self.assertEqual(nueva["onvo_price_id"], "price_zz%d" % len(self.llamadas))
        self.cur.execute("select count(*) n from kapps_db.saas_plan_versiones where plan_id=%s and estado='publicada'", [self.plan["id"]])
        self.assertEqual(self.cur.fetchone()["n"], 1)

    def test_publicar_reutiliza_precio_copiado_solo_si_coincide(self):
        casos = [("coincide", {"unitAmount": 1500000, "currency": "crc", "recurring": {"interval": "month", "intervalCount": 1}}, False),
                 ("monto distinto", {"unitAmount": 1400000, "currency": "CRC", "recurring": {"interval": "month", "intervalCount": 1}}, True),
                 ("moneda distinta", {"unitAmount": 1500000, "currency": "USD", "recurring": {"interval": "month", "intervalCount": 1}}, True),
                 ("recurrencia distinta", {"unitAmount": 1500000, "currency": "CRC", "recurring": {"interval": "year", "intervalCount": 1}}, True),
                 ("sin recurrencia", {"unitAmount": 1500000, "currency": "CRC"}, True),
                 ("ONVO no lo conoce", None, True)]
        for nombre, respuesta, crea in casos:
            with self.subTest(nombre):
                self.llamadas.clear()
                self.precios = {"/prices/price_zzcopiado": respuesta} if respuesta else {}
                self.cur.execute("savepoint s")
                v1 = self.pro_v1("borrador", 15000, "price_zzcopiado")
                main._saas_version_publicar(self.cur, {"version_id": v1["id"]})
                self.assertEqual(bool(self.creaciones()), crea)
                final = self.version("PRO-v1")["onvo_price_id"]
                self.assertEqual(final == "price_zzcopiado", not crea)
                self.cur.execute("rollback to savepoint s")

    def test_version_gratuita_no_crea_precio_en_onvo(self):
        v1 = self.pro_v1("borrador", 0, "price_zzcopiado")
        main._saas_version_publicar(self.cur, {"version_id": v1["id"]})
        self.assertEqual(self.llamadas, [])
        v = self.version("PRO-v1")
        self.assertEqual((v["estado"], v["onvo_price_id"]), ("publicada", None))

    def test_publicado_no_editable(self):
        v1 = self.pro_v1()
        datos = {"version_id": v1["id"], "precio_mensual": "1", "wa_incluidos": "1",
                 "limites": {c: "1" for c in main.SAAS_CLAVES_LIMITE}}
        for estado in ("publicada", "retirada"):
            self.cur.execute("update kapps_db.saas_plan_versiones set estado=%s where id=%s", [estado, v1["id"]])
            with self.assertRaises(main.SaasError) as e:
                main._saas_version_guardar(self.cur, datos)
            self.assertIn("no se edita", str(e.exception))
            with self.assertRaises(main.SaasError):  # tampoco se publica dos veces
                main._saas_version_publicar(self.cur, {"version_id": v1["id"]})
        self.assertEqual(self.version("PRO-v1")["precio_mensual"], 15000)
        # y el borrador sí se edita
        v2 = self.borrador_nuevo(self.version("PRO-v1"))
        datos.update(version_id=v2["id"], precio_mensual="19000.50", wa_incluidos="250")
        datos["limites"] = dict(datos["limites"], usuarios="", caja="0")
        main._saas_version_guardar(self.cur, datos)
        v2 = self.version("PRO-v2")
        self.assertEqual((v2["precio_mensual"], v2["wa_incluidos"]), (19000.50, 250))
        self.cur.execute("select clave, valor from kapps_db.saas_plan_version_limites where version_id=%s", [v2["id"]])
        lim = {f["clave"]: f["valor"] for f in self.cur.fetchall()}
        self.assertEqual((lim["usuarios"], lim["caja"], lim["sucursales"]), (None, 0, 1))

    def test_publicar_sin_onvo_falla_sin_cambios(self):
        v1 = self.pro_v1()
        v2 = self.borrador_nuevo(v1)
        self.falla = (("POST", "/prices"), saas_onvo.OnvoError(500, {}))
        with self.assertRaises(main.SaasError) as e:
            main._saas_version_publicar(self.cur, {"version_id": v2["id"]})
        self.assertIn("ONVO", str(e.exception))
        self.assertFalse(e.exception.confirmar)  # crud_saas revierte
        os.environ.pop("ONVO_SECRET_KEY")
        self.llamadas.clear()
        with self.assertRaises(main.SaasError):
            main._saas_version_publicar(self.cur, {"version_id": v2["id"]})
        self.assertEqual(self.llamadas, [])
        self.assertEqual(self.version("PRO-v1")["estado"], "publicada")
        nueva = self.version("PRO-v2")
        self.assertEqual((nueva["estado"], nueva["onvo_price_id"], nueva["publicado"]), ("borrador", None, None))

    def test_editor_viejo_rechazado(self):
        for n in "1234":
            with self.assertRaises(main.SaasError) as e:
                main.SAAS_ACCIONES[n](self.cur, {"plan_id": self.plan["id"], "precio_mensual": "99"})
            self.assertIn("catálogo por versiones", str(e.exception))
        self.cur.execute("select precio_mensual from kapps_db.saas_planes where id=%s", [self.plan["id"]])
        self.assertEqual(self.cur.fetchone()["precio_mensual"], self.plan["precio_mensual"])
        main._saas_plan_visibilidad(self.cur, {"plan_id": self.plan["id"], "visible": 1, "activo": 1, "orden": "7"})
        self.cur.execute("select visible, activo, orden from kapps_db.saas_planes where id=%s", [self.plan["id"]])
        self.assertEqual(self.cur.fetchone(), {"visible": 1, "activo": 1, "orden": 7})


class TestPaquetesYMatriz(Base):
    def paquete_v1(self):
        self.cur.execute("select * from kapps_db.saas_paquete_versiones where codigo='WA100-v1'")
        return self.cur.fetchone()

    def test_paquete_publicar_retira_anterior_y_no_se_edita(self):
        q1 = self.paquete_v1()
        main._saas_paquete_publicar(self.cur, {"version_id": q1["id"]})
        self.assertEqual(self.llamadas, [])  # sin ONVO
        datos = {"version_id": q1["id"], "descriptor": "x", "mensajes": 1, "vigencia_dias": 1}
        with self.assertRaises(main.SaasError):
            main._saas_paquete_guardar(self.cur, datos)
        main._saas_paquete_nuevo(self.cur, {"paquete_id": q1["paquete_id"]})
        self.cur.execute("select * from kapps_db.saas_paquete_versiones where codigo='WA100-v2'")
        q2 = self.cur.fetchone()
        self.assertEqual((q2["estado"], q2["mensajes"], q2["vigencia_dias"]), ("borrador", q1["mensajes"], q1["vigencia_dias"]))
        main._saas_paquete_guardar(self.cur, dict(datos, version_id=q2["id"], descriptor="Más", mensajes=150, vigencia_dias=45))
        main._saas_paquete_publicar(self.cur, {"version_id": q2["id"]})
        self.assertEqual(self.paquete_v1()["estado"], "retirada")
        # activar/desactivar y fechas sí se pueden en lo publicado
        main._saas_paquete_venta(self.cur, {"version_id": q2["id"], "activo": 0, "venta_desde": "2030-01-01T08:00"})
        self.cur.execute("select activo, venta_desde, mensajes from kapps_db.saas_paquete_versiones where id=%s", [q2["id"]])
        f = self.cur.fetchone()
        self.assertEqual((f["activo"], f["venta_desde"].year, f["mensajes"]), (0, 2030, 150))
        with self.assertRaises(main.SaasError):
            main._saas_paquete_venta(self.cur, {"version_id": q2["id"], "venta_desde": "2030-02-01", "venta_hasta": "2030-01-01"})

    def test_matriz_precio_publicado_inmutable(self):
        q = self.paquete_v1()
        v1 = self.pro_v1()
        self.cur.execute("select id, precio, estado from kapps_db.saas_paquete_precios where paquete_version_id=%s and plan_version_id=%s", [q["id"], v1["id"]])
        sembrado = self.cur.fetchone()
        self.assertEqual((sembrado["estado"], sembrado["precio"]), ("borrador", 1200))
        main._saas_precio_publicar(self.cur, {"precio_id": sembrado["id"]})
        with self.assertRaises(main.SaasError) as e:  # editar la fila publicada por id
            main._saas_precio_guardar(self.cur, {"paquete_version_id": q["id"], "plan_version_id": v1["id"], "precio": "999", "precio_id": sembrado["id"]})
        self.assertIn("no se edita", str(e.exception))
        main._saas_precio_guardar(self.cur, {"paquete_version_id": q["id"], "plan_version_id": v1["id"], "precio": "1500"})  # sin id: fila nueva en borrador
        self.cur.execute("select id, precio, estado from kapps_db.saas_paquete_precios where paquete_version_id=%s and plan_version_id=%s order by id", [q["id"], v1["id"]])
        filas = self.cur.fetchall()
        self.assertEqual([(f["estado"], f["precio"]) for f in filas], [("publicada", 1200), ("borrador", 1500)])
        main._saas_precio_guardar(self.cur, {"paquete_version_id": q["id"], "plan_version_id": v1["id"], "precio": "1600"})  # el borrador se reutiliza
        main._saas_precio_publicar(self.cur, {"precio_id": filas[1]["id"]})
        self.cur.execute("select estado, precio from kapps_db.saas_paquete_precios where paquete_version_id=%s and plan_version_id=%s order by id", [q["id"], v1["id"]])
        self.assertEqual([(f["estado"], f["precio"]) for f in self.cur.fetchall()], [("retirada", 1200), ("publicada", 1600)])
        with self.assertRaises(main.SaasError):
            main._saas_precio_publicar(self.cur, {"precio_id": filas[1]["id"]})
        main._saas_precio_quitar(self.cur, {"precio_id": filas[1]["id"]})  # quitar lo publicado lo retira, no lo borra
        self.cur.execute("select estado from kapps_db.saas_paquete_precios where id=%s", [filas[1]["id"]])
        self.assertEqual(self.cur.fetchone()["estado"], "retirada")
        with self.assertRaises(main.SaasError):
            main._saas_precio_guardar(self.cur, {"paquete_version_id": q["id"], "plan_version_id": v1["id"], "precio": "0"})


class TestPreciosDePaquetesConLaVersion(Base):
    def test_editar_copia_precios_y_publicar_los_publica(self):
        v1 = self.pro_v1()
        self.cur.execute("select id from kapps_db.saas_paquete_precios where plan_version_id=%s", [v1["id"]])
        ids = [f["id"] for f in self.cur.fetchall()]
        self.assertEqual(len(ids), 5)
        main._saas_precio_publicar(self.cur, {"precio_id": ids[0]})  # uno publicado, cuatro en borrador
        self.cur.execute("select paquete_version_id from kapps_db.saas_paquete_precios where id=%s", [ids[0]])
        pub_pq = self.cur.fetchone()["paquete_version_id"]
        self.cur.execute("update kapps_db.saas_paquete_versiones set estado='retirada' where id=(select paquete_version_id from kapps_db.saas_paquete_precios where id=%s)", [ids[1]])
        v2 = self.borrador_nuevo(v1)
        self.cur.execute("select paquete_version_id, precio, estado from kapps_db.saas_paquete_precios where plan_version_id=%s", [v2["id"]])
        copia = self.cur.fetchall()
        self.assertEqual(len(copia), 4)  # el del paquete retirado no se copia
        self.assertTrue(all(f["estado"] == "borrador" for f in copia))
        self.assertIn(pub_pq, [f["paquete_version_id"] for f in copia])
        main._saas_version_publicar(self.cur, {"version_id": v2["id"]})
        self.cur.execute("select estado, count(*) n from kapps_db.saas_paquete_precios where plan_version_id=%s group by estado", [v2["id"]])
        self.assertEqual({f["estado"]: f["n"] for f in self.cur.fetchall()}, {"publicada": 4})

    def vista(self):
        """Renderiza /saas con la conexión de la prueba (ve lo no confirmado y nada se confirma)."""
        con = self.con

        class Proxy:
            def cursor(self, **k):
                return con.cursor(**k)

            def close(self):
                pass
        with mock.patch.dict(main.saas.__globals__, {"DBConn": lambda: Proxy()}), main.kapps_admin.test_request_context("/saas"):
            return main.saas()

    def test_resumen_dice_cuantos_precios_se_publican(self):
        v1 = self.pro_v1()
        v2 = self.borrador_nuevo(v1)
        self.assertIn("Se publican junto con ella 5 precios de paquetes", self.vista())
        self.cur.execute("delete from kapps_db.saas_paquete_precios where plan_version_id=%s", [v2["id"]])
        self.assertIn("ATENCIÓN: no tiene precios de paquetes en borrador", self.vista())

    def test_publicar_version_retira_el_precio_publicado_del_mismo_par(self):
        v1 = self.pro_v1("borrador", 15000)
        self.cur.execute("select id, paquete_version_id from kapps_db.saas_paquete_precios where plan_version_id=%s order by id limit 1", [v1["id"]])
        fila = self.cur.fetchone()
        main._saas_precio_publicar(self.cur, {"precio_id": fila["id"]})  # se puede publicar el precio de una versión aún borrador
        main._saas_precio_guardar(self.cur, {"paquete_version_id": fila["paquete_version_id"], "plan_version_id": v1["id"], "precio": "1700"})
        main._saas_version_publicar(self.cur, {"version_id": v1["id"]})
        self.cur.execute("select estado, precio from kapps_db.saas_paquete_precios where plan_version_id=%s and paquete_version_id=%s order by id", [v1["id"], fila["paquete_version_id"]])
        self.assertEqual([(f["estado"], f["precio"]) for f in self.cur.fetchall()], [("retirada", 1200), ("publicada", 1700)])


class TestPromociones(Base):
    def datos(self, **extra):
        v1 = self.version("PRO-v1")
        d = {"nombre": "Lanzamiento", "aplica": "plan", "plan_version_id": v1["id"], "tipo": "porcentaje", "valor": "20", "meses": "3",
             "desde": FUTURO[0], "hasta": FUTURO[1]}
        d.update(extra)
        return d

    def test_promocion_valida_campos(self):
        self.pro_v1("borrador", 15000)
        malos = [("porcentaje 0", dict(valor="0")), ("porcentaje 101", dict(valor="101")), ("monto 0", dict(tipo="monto", valor="0")),
                 ("monto igual al precio", dict(tipo="monto", valor="15000")), ("monto mayor", dict(tipo="monto", valor="16000")),
                 ("sin meses", dict(meses="")), ("meses 0", dict(meses="0")), ("desde igual a hasta", dict(hasta=FUTURO[0])),
                 ("desde posterior", dict(desde=FUTURO[1], hasta=FUTURO[0])), ("fecha mala", dict(desde="ayer")),
                 ("sin nombre", dict(nombre=" ")), ("tipo raro", dict(tipo="otro")), ("aplica raro", dict(aplica="todo"))]
        for nombre, extra in malos:
            with self.subTest(nombre), self.assertRaises(main.SaasError):
                main._saas_promo_guardar(self.cur, self.datos(**extra))
        main._saas_promo_guardar(self.cur, self.datos(valor="100"))  # 100 % es válido
        main._saas_promo_guardar(self.cur, self.datos(tipo="monto", valor="14999.99"))
        self.cur.execute("select count(*) n from kapps_db.saas_promociones where nombre='Lanzamiento'")
        self.assertEqual(self.cur.fetchone()["n"], 2)

    def test_promocion_de_paquete_sin_meses_y_precio_de_matriz(self):
        v1 = self.pro_v1("borrador", 15000)
        self.cur.execute("select id from kapps_db.saas_paquete_versiones where codigo='WA100-v1'")
        q = self.cur.fetchone()["id"]
        base = self.datos(aplica="paquete", paquete_version_id=q, meses="", tipo="monto", valor="1200")  # el paquete cuesta 1200
        with self.assertRaises(main.SaasError):
            main._saas_promo_guardar(self.cur, base)
        main._saas_promo_guardar(self.cur, dict(base, valor="300"))
        self.cur.execute("select meses, estado, paquete_version_id from kapps_db.saas_promociones where aplica='paquete' order by id desc limit 1")
        self.assertEqual(self.cur.fetchone(), {"meses": None, "estado": "borrador", "paquete_version_id": q})
        with self.assertRaises(main.SaasError):
            main._saas_promo_guardar(self.cur, dict(base, paquete_version_id=""))

    def test_publicar_promocion_de_paquete_exige_precio_publicado(self):
        self.pro_v1("borrador", 15000)
        self.cur.execute("select id from kapps_db.saas_paquete_versiones where codigo='WA100-v1'")
        q = self.cur.fetchone()["id"]
        main._saas_promo_guardar(self.cur, self.datos(aplica="paquete", paquete_version_id=q, meses="", tipo="monto", valor="300"))  # guarda contra el borrador
        promo_id = self.cur.lastrowid
        with self.assertRaises(main.SaasError) as e:
            main._saas_promo_publicar(self.cur, {"promo_id": promo_id})
        self.assertIn("precio publicado", str(e.exception))
        self.cur.execute("select id from kapps_db.saas_paquete_precios where paquete_version_id=%s and plan_version_id=(select id from kapps_db.saas_plan_versiones where codigo='PRO-v1')", [q])
        main._saas_precio_publicar(self.cur, {"precio_id": self.cur.fetchone()["id"]})
        main._saas_promo_publicar(self.cur, {"promo_id": promo_id})
        self.cur.execute("select estado from kapps_db.saas_promociones where id=%s", [promo_id])
        self.assertEqual(self.cur.fetchone()["estado"], "publicada")
        self.assertEqual(self.llamadas, [])  # paquete: sin ONVO

    def test_publicar_promocion_de_plan_crea_precio_promocional_en_onvo(self):
        v1 = self.pro_v1("publicada", 15000)
        main._saas_promo_guardar(self.cur, self.datos())
        promo_id = self.cur.lastrowid
        main._saas_promo_publicar(self.cur, {"promo_id": promo_id})
        creado = self.creaciones()
        self.assertEqual(len(creado), 1)
        self.assertEqual((creado[0][2]["unitAmount"], creado[0][2]["currency"]), (1200000, "CRC"))  # 15000 menos 20 %
        self.cur.execute("select estado, onvo_price_id_promo from kapps_db.saas_promociones where id=%s", [promo_id])
        f = self.cur.fetchone()
        self.assertEqual((f["estado"], f["onvo_price_id_promo"]), ("publicada", "price_zz%d" % len(self.llamadas)))
        with self.assertRaises(main.SaasError):  # publicada: no se edita ni se publica otra vez
            main._saas_promo_guardar(self.cur, self.datos(promo_id=promo_id, valor="30"))
        with self.assertRaises(main.SaasError):
            main._saas_promo_publicar(self.cur, {"promo_id": promo_id})
        main._saas_promo_retirar(self.cur, {"promo_id": promo_id})
        self.cur.execute("select estado from kapps_db.saas_promociones where id=%s", [promo_id])
        self.assertEqual(self.cur.fetchone()["estado"], "retirada")

    def test_publicar_promocion_falla_sin_cambios(self):
        self.pro_v1("borrador", 15000)
        main._saas_promo_guardar(self.cur, self.datos())
        promo_id = self.cur.lastrowid
        with self.assertRaises(main.SaasError) as e:  # la versión no está publicada: no se cobra el precio de un borrador
            main._saas_promo_publicar(self.cur, {"promo_id": promo_id})
        self.assertIn("publicada", str(e.exception))
        self.assertEqual(self.llamadas, [])
        self.pro_v1("publicada", 15000)
        self.falla = (("POST", "/prices"), saas_onvo.OnvoError(500, {}))
        with self.assertRaises(main.SaasError):
            main._saas_promo_publicar(self.cur, {"promo_id": promo_id})
        self.cur.execute("select estado, onvo_price_id_promo from kapps_db.saas_promociones where id=%s", [promo_id])
        self.assertEqual(self.cur.fetchone(), {"estado": "borrador", "onvo_price_id_promo": None})
        main._saas_promo_guardar(self.cur, self.datos(promo_id=promo_id, valor="100"))  # 100 % no se puede cobrar en ONVO
        with self.assertRaises(main.SaasError):
            main._saas_promo_publicar(self.cur, {"promo_id": promo_id})


class TestTerminos(Base):
    def estados(self):
        self.cur.execute("select version, estado from kapps_db.saas_terminos order by id")
        return [(f["version"], f["estado"]) for f in self.cur.fetchall()]

    def test_terminos_version_nueva(self):
        self.cur.execute("update kapps_db.saas_terminos set estado='retirada'")  # parte de un estado conocido
        self.cur.execute("select count(*) n from kapps_db.saas_terminos")
        previos = self.cur.fetchone()["n"]
        texto = "Texto de los términos y condiciones, versión nueva."
        with self.assertRaises(main.SaasError):
            main._saas_terminos_guardar(self.cur, {"texto": "corto"})
        main._saas_terminos_guardar(self.cur, {"texto": texto})
        nuevo = "v%d" % (previos + 1)
        self.assertEqual(self.estados()[-1], (nuevo, "borrador"))
        with self.assertRaises(main.SaasError):  # un solo borrador a la vez
            main._saas_terminos_guardar(self.cur, {"texto": texto})
        self.cur.execute("select id from kapps_db.saas_terminos where version=%s", [nuevo])
        t1 = self.cur.fetchone()["id"]
        main._saas_terminos_guardar(self.cur, {"terminos_id": t1, "texto": texto + " Editada."})
        main._saas_terminos_publicar(self.cur, {"terminos_id": t1})
        self.assertEqual(self.estados()[-1], (nuevo, "publicada"))
        with self.assertRaises(main.SaasError):  # publicada: no se edita
            main._saas_terminos_guardar(self.cur, {"terminos_id": t1, "texto": texto + " Otra."})
        # la versión siguiente retira a la publicada
        main._saas_terminos_guardar(self.cur, {"texto": texto + " Segunda."})
        self.cur.execute("select id from kapps_db.saas_terminos where estado='borrador'")
        main._saas_terminos_publicar(self.cur, {"terminos_id": self.cur.fetchone()["id"]})
        e = self.estados()
        self.assertEqual(e[-2:], [(nuevo, "retirada"), ("v%d" % (previos + 2), "publicada")])
        self.assertEqual(sum(1 for _, est in e if est == "publicada"), 1)


class TestVista(Base):
    def test_la_pagina_muestra_pestanas_nuevas_y_no_el_editor_viejo(self):
        html = TestPreciosDePaquetesConLaVersion.vista(self)
        for texto in ("Precios por plan", "Promociones", "Términos", "Paquetes", "PRO-v1", "WA100-v1", "Clientes (activos)", "precios de paquetes"):
            self.assertIn(texto, html)
        self.assertNotIn("panel-addons", html)
        self.assertNotIn("saas-form-limites", html)


class TestReembolsos(unittest.TestCase):
    """Pestaña «Reembolsos» (acciones 28 a 31): aprobar, rechazar, reembolsar por ONVO y marcar hecho. ONVO simulado; todo dentro de una transacción que
    se revierte (la KAPP, MyISAM, se borra a mano). Los correos quedan en g.saas_correos."""

    def setUp(self):
        self.con = main.DBConn()
        self.cur = self.con.cursor(dictionary=True)
        self.cur.execute("SET session time_zone = '-6:00'")
        self.ctx = main.kapps_admin.app_context()
        self.ctx.push()
        self.llamadas, self.respuestas, self.fallas = [], {}, {}
        self.clave = os.environ.get("ONVO_SECRET_KEY")
        os.environ["ONVO_SECRET_KEY"] = "onvo_test_secret_key_zz"
        self.api = mock.patch.object(saas_onvo, "_api", side_effect=self.falso)
        self.api.start()
        publicar_versiones(self.cur)
        self.kapp = random.randint(900000, 990000)
        self.cur.execute("insert into kapps_db.kapps (id, name, owner, created_date, state, licencias, correo_factura) values (%s,'zzreemb','zzreemb',now(),'ACTIVE',5,'cliente@test.zz')",
                         [self.kapp])
        self.cur.execute("""insert into kapps_db.accounts (username, email, name, lastname, kapp_id, nivel, estado, bloqueo, vigencia)
                            values (%s,'dueno@test.zz','Ana','Prueba',%s,1,1,0,1200)""", ["zzr%d" % self.kapp, self.kapp])
        self.cuenta = self.cur.lastrowid
        self.pro = self.version("PRO-v1")
        self.deluxe = self.version("DELUXE-v1")
        self.sus = saas_planes.aplicar_version(self.cur, self.kapp, self.pro["id"], "activa")

    def tearDown(self):
        self.api.stop()
        self.ctx.pop()
        if self.clave is None:
            os.environ.pop("ONVO_SECRET_KEY", None)
        else:
            os.environ["ONVO_SECRET_KEY"] = self.clave
        self.con.rollback()
        self.cur.execute("delete from kapps_db.accounts where kapp_id=%s", [self.kapp])
        self.cur.execute("delete from kapps_db.tx_params where kapp_id=%s", [self.kapp])
        self.cur.execute("delete from kapps_db.kapps where id=%s", [self.kapp])
        restaurar_versiones(self.con, self.cur)
        self.con.close()

    # ---------- montaje ----------
    def falso(self, metodo, ruta, datos=None, idempotencia=None):
        self.llamadas.append((metodo, ruta, datos, idempotencia))
        if (metodo, ruta) in self.fallas:
            raise self.fallas[(metodo, ruta)]
        for (m, r), resp in self.respuestas.items():
            if (m, ruta) == (m, r) and metodo == m:
                return resp(datos) if callable(resp) else resp
        raise AssertionError("llamada inesperada a ONVO: %s %s" % (metodo, ruta))

    def version(self, codigo):
        self.cur.execute("select * from kapps_db.saas_plan_versiones where codigo=%s", [codigo])
        return self.cur.fetchone()

    def llamadas_a(self, metodo, ruta):
        return [c for c in self.llamadas if c[0] == metodo and c[1] == ruta]

    def correos(self):
        return [c for c in main.g.get("saas_correos", [])]

    def lote(self, mensajes=100, usados=25, reservados=75, origen="paquete", compra=None):
        self.cur.execute("""insert into kapps_db.saas_wa_lotes (kapp_id, origen, compra_id, mensajes, usados, reservados, desde, vence)
                            values (%s,%s,%s,%s,%s,%s,date_sub(utc_timestamp(), interval 2 day),date_add(utc_timestamp(), interval 20 day))""",
                         [self.kapp, origen, compra, mensajes, usados, reservados])
        return self.cur.lastrowid

    def compra(self, intent="pi_zzcompra"):
        self.cur.execute("select id from kapps_db.saas_paquete_versiones order by id limit 1")
        pv = self.cur.fetchone()["id"]
        self.cur.execute("select id from kapps_db.saas_paquete_precios order by id limit 1")
        pr = self.cur.fetchone()["id"]
        self.cur.execute("""insert into kapps_db.saas_compras_paquete (kapp_id, account_id, paquete_version_id, precio_id, monto, iva, estado, onvo_payment_intent_id, pagado)
                            values (%s,%s,%s,%s,1200,138,'pagado',%s,date_sub(now(), interval 2 day))""", [self.kapp, self.cuenta, pv, pr, intent])
        return self.cur.lastrowid

    def reembolso(self, concepto, referencia, monto, lote=None, mensajes=None, estado="solicitado", dias=2):
        self.cur.execute("""insert into kapps_db.saas_reembolsos (kapp_id, concepto, referencia_id, monto, estado, cuenta_id, razon, lote_id, mensajes, version_codigo, pagado)
                            values (%s,%s,%s,%s,%s,%s,'no lo necesito',%s,%s,'PRO-v1',date_sub(now(), interval %s day))""",
                         [self.kapp, concepto, referencia, monto, estado, self.cuenta, lote, mensajes, dias])
        return self.cur.lastrowid

    def cobro(self, onvo_id, concepto="plan", monto=12000):
        self.cur.execute("""insert into kapps_db.saas_cobros (kapp_id, suscripcion_id, onvo_id, monto, moneda, fecha, tipo, concepto, version_codigo, alerta)
                            values (%s,%s,%s,%s,'CRC',now(),%s,%s,'PRO-v1',0)""", [self.kapp, self.sus, onvo_id, monto, "inicial" if concepto == "plan" else "diferencia", concepto])
        return self.cur.lastrowid

    def fila(self, tabla, id_):
        self.cur.execute("select * from kapps_db.%s where id=%%s" % tabla, [id_])
        return self.cur.fetchone()

    def sus_fila(self):
        self.cur.execute("select s.*, v.codigo version from kapps_db.saas_suscripciones s join kapps_db.saas_plan_versiones v on v.id=s.plan_version_id where s.id=%s", [self.sus])
        return self.cur.fetchone()

    def movimientos(self, tipo=None):
        self.cur.execute("select * from kapps_db.saas_wa_movimientos where kapp_id=%s order by id", [self.kapp])
        return [m for m in self.cur.fetchall() if tipo is None or m["tipo"] == tipo]

    def accion(self, funcion, **d):
        return main.SAAS_ACCIONES[funcion](self.cur, dict(d, _actor="tester"))

    # ---------- paquete ----------
    def test_aprobar_paquete_retira_los_mensajes_congelados(self):
        compra = self.compra()
        lote = self.lote()
        r = self.reembolso("paquete", compra, 900, lote, 75)
        self.assertEqual(self.accion("28", reembolso_id=r), "")
        f = self.fila("saas_reembolsos", r)
        self.assertEqual((f["estado"], f["resuelto_por"]), ("aprobado", "tester"))
        l = self.fila("saas_wa_lotes", lote)
        self.assertEqual((l["mensajes"], l["usados"], l["reservados"]), (25, 25, 0))
        (m,) = self.movimientos("reembolso")
        self.assertEqual((m["lote_id"], m["cantidad"]), (lote, 75))
        self.assertEqual(self.fila("saas_compras_paquete", compra)["estado"], "reembolsado")
        (correo,) = self.correos()
        self.assertEqual(correo[0], "cliente@test.zz")
        self.assertIn("₡900", correo[2])
        self.assertEqual(self.llamadas, [])  # aprobar no llama a ONVO: el dinero se devuelve en otro paso

    def test_aprobar_idempotente(self):
        compra, lote = self.compra(), self.lote()
        r = self.reembolso("paquete", compra, 900, lote, 75)
        self.accion("28", reembolso_id=r)
        aviso = self.accion("28", reembolso_id=r)
        self.assertIn("ya está aprobado", aviso)
        l = self.fila("saas_wa_lotes", lote)
        self.assertEqual((l["mensajes"], l["reservados"]), (25, 0))  # no se retiran dos veces
        self.assertEqual((len(self.movimientos("reembolso")), len(self.correos())), (1, 1))
        self.accion("29", reembolso_id=r, motivo="tarde")  # y una ya aprobada no se puede rechazar
        self.assertEqual(self.fila("saas_reembolsos", r)["estado"], "aprobado")
        self.assertEqual(self.movimientos("descongelacion"), [])

    def test_rechazar_exige_motivo_y_descongela(self):
        compra, lote = self.compra(), self.lote()
        r = self.reembolso("paquete", compra, 900, lote, 75)
        with self.assertRaises(main.SaasError) as e:
            self.accion("29", reembolso_id=r, motivo="   ")
        self.assertIn("motivo", str(e.exception))
        self.assertEqual(self.fila("saas_reembolsos", r)["estado"], "solicitado")
        self.assertEqual(self.fila("saas_wa_lotes", lote)["reservados"], 75)
        self.accion("29", reembolso_id=r, motivo="Ya usó el paquete")
        f = self.fila("saas_reembolsos", r)
        self.assertEqual((f["estado"], f["motivo"]), ("rechazado", "Ya usó el paquete"))
        l = self.fila("saas_wa_lotes", lote)
        self.assertEqual((l["mensajes"], l["reservados"]), (100, 0))  # vuelven a estar disponibles
        (m,) = self.movimientos("descongelacion")
        self.assertEqual(m["cantidad"], 75)
        self.assertIn("Ya usó el paquete", self.correos()[0][2])
        self.assertIn("Si cree que es un error, responda a este correo.", self.correos()[0][2])
        self.assertNotIn("lo revisamos", self.correos()[0][2])
        self.assertEqual(self.fila("saas_compras_paquete", compra)["estado"], "pagado")

    def test_rechazar_idempotente(self):
        compra, lote = self.compra(), self.lote()
        r = self.reembolso("paquete", compra, 900, lote, 75)
        self.accion("29", reembolso_id=r, motivo="No procede")
        self.assertIn("ya está rechazado", self.accion("29", reembolso_id=r, motivo="otra vez"))
        self.assertEqual((len(self.movimientos("descongelacion")), self.fila("saas_wa_lotes", lote)["reservados"]), (1, 0))
        self.assertEqual(self.fila("saas_reembolsos", r)["motivo"], "No procede")
        self.assertIn("ya está rechazado", self.accion("28", reembolso_id=r))  # y tampoco se aprueba después
        self.assertEqual(self.fila("saas_reembolsos", r)["estado"], "rechazado")

    # ---------- plan y prepago ----------
    def test_plan_reembolso_completo_y_free(self):
        self.cur.execute("update kapps_db.saas_suscripciones set onvo_subscription_id='sub_zz', onvo_schedule_id='sch_zz', periodo_fin=date_add(now(), interval 20 day) where id=%s", [self.sus])
        incluido = self.lote(mensajes=200, usados=30, reservados=0, origen="incluido")
        cobro = self.cobro("inv_zz1")
        r = self.reembolso("plan", cobro, 12000)
        self.respuestas.update({("GET", "/subscriptions/sub_zz"): {"status": "active"}, ("DELETE", "/subscriptions/sub_zz"): {"status": "canceled"},
                                ("POST", "/subscription-schedules/sch_zz/release"): {}})
        self.accion("28", reembolso_id=r)
        s = self.sus_fila()
        self.assertEqual((s["version"], s["estado"], s["onvo_subscription_id"], s["onvo_schedule_id"], s["periodo_fin"]), ("FREE-v1", "activa", None, None, None))
        self.assertEqual(len(self.llamadas_a("DELETE", "/subscriptions/sub_zz")), 1)
        self.assertEqual(len(self.llamadas_a("POST", "/subscription-schedules/sch_zz/release")), 1)
        self.assertLessEqual(self.fila("saas_wa_lotes", incluido)["vence"].replace(tzinfo=None), self.cur_utc())  # el lote incluido se cierra
        (m,) = self.movimientos("vencimiento")
        self.assertEqual(m["cantidad"], 170)
        self.assertEqual(self.fila("saas_reembolsos", r)["estado"], "aprobado")
        self.cur.execute("select count(*) n from kapps_db.accounts where kapp_id=%s", [self.kapp])
        self.assertEqual(self.cur.fetchone()["n"], 1)  # nada se borra

    def cur_utc(self):
        self.cur.execute("select utc_timestamp() ahora")
        return self.cur.fetchone()["ahora"]

    def test_plan_si_onvo_falla_no_cambia_nada(self):
        self.cur.execute("update kapps_db.saas_suscripciones set onvo_subscription_id='sub_zz' where id=%s", [self.sus])
        r = self.reembolso("plan", self.cobro("inv_zz2"), 12000)
        self.respuestas[("GET", "/subscriptions/sub_zz")] = {"status": "active"}
        self.fallas[("DELETE", "/subscriptions/sub_zz")] = saas_onvo.OnvoError(500, {})
        with self.assertRaises(main.SaasError) as e:
            self.accion("28", reembolso_id=r)
        self.assertIn("No se cambió nada", str(e.exception))
        self.assertEqual((self.sus_fila()["version"], self.sus_fila()["onvo_subscription_id"]), ("PRO-v1", "sub_zz"))
        self.assertEqual(self.fila("saas_reembolsos", r)["estado"], "solicitado")
        self.assertEqual(self.correos(), [])

    def test_plan_cancelacion_tolera_suscripcion_ya_cancelada(self):
        self.cur.execute("update kapps_db.saas_suscripciones set onvo_subscription_id='sub_zz' where id=%s", [self.sus])
        r = self.reembolso("plan", self.cobro("inv_zz3"), 12000)
        self.respuestas[("GET", "/subscriptions/sub_zz")] = {"status": "canceled"}
        self.accion("28", reembolso_id=r)
        self.assertEqual(self.llamadas_a("DELETE", "/subscriptions/sub_zz"), [])
        self.assertEqual(self.sus_fila()["version"], "FREE-v1")

    def test_prepago_pasa_a_free_sin_llamar_a_onvo(self):
        self.cur.execute("update kapps_db.saas_suscripciones set periodo_fin=date_add(now(), interval 25 day) where id=%s", [self.sus])
        self.cur.execute("""insert into kapps_db.saas_pagos_prepago (kapp_id, suscripcion_id, plan_id, metodo, meses, monto, estado, plan_version_id)
                            values (%s,%s,%s,'sinpe_directo',1,12000,'pagado',%s)""", [self.kapp, self.sus, self.pro["plan_id"], self.pro["id"]])
        pago = self.cur.lastrowid
        r = self.reembolso("prepago", pago, 12000)
        self.accion("28", reembolso_id=r)
        s = self.sus_fila()
        self.assertEqual((s["version"], s["periodo_fin"]), ("FREE-v1", None))
        self.assertEqual(self.llamadas, [])
        self.assertEqual(self.fila("saas_pagos_prepago", pago)["estado"], "pagado")  # el pago queda en el historial

    def pago_prepago(self, meses, monto=None, resuelto="now()"):
        self.cur.execute("""insert into kapps_db.saas_pagos_prepago (kapp_id, suscripcion_id, plan_id, metodo, meses, monto, estado, plan_version_id, resuelto)
                            values (%s,%s,%s,'sinpe_directo',%s,%s,'pagado',%s,""" + resuelto + ")",
                         [self.kapp, self.sus, self.pro["plan_id"], meses, monto or 12000 * meses, self.pro["id"]])
        return self.cur.lastrowid

    def test_prepago_extension_acorta_periodo_fin_y_no_pasa_a_free(self):
        """Spec §6.4 (I-2): cada pago prepago tiene su plazo. Retractar la extensión reembolsa SOLO ese pago y le quita sus meses a periodo_fin."""
        self.cur.execute("update kapps_db.saas_suscripciones set periodo_fin=date_add(now(), interval 4 month) where id=%s", [self.sus])
        self.cur.execute("select date_add(now(), interval 1 month) esperado")
        esperado = self.cur.fetchone()["esperado"]
        self.pago_prepago(1, resuelto="date_sub(now(), interval 20 day)")
        extension = self.pago_prepago(3)
        r = self.reembolso("prepago", extension, 36000)
        self.assertEqual(self.accion("28", reembolso_id=r), "")
        s = self.sus_fila()
        self.assertEqual(s["version"], "PRO-v1")  # sigue en Pro: queda el mes que ya pagó antes
        self.assertLess(abs((s["periodo_fin"] - esperado).total_seconds()), 5)
        self.assertEqual((self.fila("saas_reembolsos", r)["estado"], self.llamadas), ("aprobado", []))
        self.assertEqual(self.fila("saas_pagos_prepago", extension)["estado"], "pagado")
        self.assertEqual(self.movimientos("vencimiento"), [])  # los incluidos del plan no se tocan
        (correo,) = self.correos()
        self.assertIn("queda pagado hasta el %s" % esperado.strftime("%d/%m/%Y"), correo[2])
        self.assertNotIn("volvió a Free", correo[2])

    def test_prepago_ultimo_pago_sin_nada_mas_pagado_pasa_a_free(self):
        """Un pago nuevo después de que lo anterior venció: quitarle sus meses no deja nada pagado, igual que un primer pago."""
        self.cur.execute("update kapps_db.saas_suscripciones set periodo_fin=date_add(now(), interval 1 month) where id=%s", [self.sus])
        self.pago_prepago(1, resuelto="date_sub(now(), interval 3 month)")  # venció hace tiempo
        nuevo = self.pago_prepago(1)
        r = self.reembolso("prepago", nuevo, 12000)
        self.accion("28", reembolso_id=r)
        s = self.sus_fila()
        self.assertEqual((s["version"], s["periodo_fin"]), ("FREE-v1", None))
        (correo,) = self.correos()
        self.assertIn("volvió a Free", correo[2])

    def test_plan_sin_free_publicado_no_aprueba(self):
        self.cur.execute("update kapps_db.saas_plan_versiones set estado='borrador' where codigo='FREE-v1'")
        r = self.reembolso("plan", self.cobro("inv_zz4"), 12000)
        with self.assertRaises(main.SaasError) as e:
            self.accion("28", reembolso_id=r)
        self.assertIn("Free", str(e.exception))
        self.assertEqual(self.fila("saas_reembolsos", r)["estado"], "solicitado")

    # ---------- diferencia ----------
    def test_diferencia_vuelve_a_la_version_anterior_y_deja_la_programacion_a_tx(self):
        saas_planes.aplicar_version(self.cur, self.kapp, self.deluxe["id"], "activa")
        self.cur.execute("update kapps_db.saas_suscripciones set onvo_subscription_id='sub_zz', onvo_schedule_id='sch_zz' where id=%s", [self.sus])
        self.cur.execute("""insert into kapps_db.saas_cambios_plan (kapp_id, tipo, desde_version_id, a_version_id, monto, estado, onvo_payment_intent_id, onvo_programar)
                            values (%s,'subida',%s,%s,3000,'aplicado','pi_zzdif',0)""", [self.kapp, self.pro["id"], self.deluxe["id"]])
        cambio = self.cur.lastrowid
        cobro = self.cobro("pi_zzdif", "diferencia", 3000)
        for clave in ("prog-c%d" % cambio, "prog-c%d" % (cambio + 1000), "prog-b77"):  # solo la alerta de ESTE cambio se borra
            self.cur.execute("""insert into kapps_db.saas_cobros (kapp_id, suscripcion_id, onvo_id, monto, moneda, fecha, tipo, concepto, alerta)
                                values (%s,%s,%s,0,'CRC',now(),'diferencia','diferencia',1)""", [self.kapp, self.sus, clave])
        r = self.reembolso("diferencia", cobro, 3000)
        self.accion("28", reembolso_id=r)
        s = self.sus_fila()
        self.assertEqual((s["version"], s["onvo_subscription_id"], s["onvo_schedule_id"]), ("PRO-v1", "sub_zz", "sch_zz"))
        self.assertEqual(self.llamadas, [])  # admin no hace trabajo de programaciones en ONVO
        c = self.fila("saas_cambios_plan", cambio)
        self.assertEqual((c["estado"], c["onvo_programar"]), ("anulado", 1))  # marcado para el reintento de tx
        self.cur.execute("select onvo_id from kapps_db.saas_cobros where kapp_id=%s and alerta=1 order by onvo_id", [self.kapp])
        self.assertEqual([f["onvo_id"] for f in self.cur.fetchall()], ["prog-b77", "prog-c%d" % (cambio + 1000)])

    def test_diferencia_si_ya_cambio_de_version_solo_queda_el_dinero(self):
        self.cur.execute("""insert into kapps_db.saas_cambios_plan (kapp_id, tipo, desde_version_id, a_version_id, monto, estado, onvo_payment_intent_id)
                            values (%s,'subida',%s,%s,3000,'aplicado','pi_zzdif2')""", [self.kapp, self.pro["id"], self.deluxe["id"]])
        r = self.reembolso("diferencia", self.cobro("pi_zzdif2", "diferencia", 3000), 3000)
        self.assertIn("no se revirtió el plan", self.accion("28", reembolso_id=r))  # sigue en PRO-v1, no en la versión a la que subió
        self.assertEqual(self.sus_fila()["version"], "PRO-v1")
        self.assertEqual(self.fila("saas_reembolsos", r)["estado"], "aprobado")

    # ---------- el dinero ----------
    def aprobada(self, concepto, referencia, monto=900, **kw):
        return self.reembolso(concepto, referencia, monto, estado="aprobado", **kw)

    def test_reembolsar_por_onvo_paquete_succeeded_deja_hecho(self):
        r = self.aprobada("paquete", self.compra("pi_zzpaq"))
        self.respuestas[("POST", "/refunds")] = {"id": "re_zz1", "status": "succeeded"}
        self.assertEqual(self.accion("31", reembolso_id=r), "")
        (_, _, datos, llave) = self.llamadas_a("POST", "/refunds")[0]
        self.assertEqual((datos["paymentIntentId"], datos["amount"], llave), ("pi_zzpaq", 90000, "kapps-reembolso-%d" % r))
        f = self.fila("saas_reembolsos", r)
        self.assertEqual((f["estado"], f["onvo_refund_id"]), ("hecho", "re_zz1"))
        self.assertIn("Le reembolsamos", self.correos()[0][1])
        self.assertIn("ya estaba marcada", self.accion("31", reembolso_id=r))  # idempotente
        self.assertEqual(len(self.llamadas_a("POST", "/refunds")), 1)

    def test_reembolso_pendiente_se_consulta_despues(self):
        r = self.aprobada("paquete", self.compra("pi_zzpaq2"))
        self.respuestas[("POST", "/refunds")] = {"id": "re_zz2", "status": "pending"}
        self.assertIn("procesando", self.accion("31", reembolso_id=r))
        f = self.fila("saas_reembolsos", r)
        self.assertEqual((f["estado"], f["onvo_refund_id"]), ("aprobado", "re_zz2"))
        self.respuestas[("GET", "/refunds/re_zz2")] = {"id": "re_zz2", "status": "succeeded"}
        self.accion("31", reembolso_id=r)
        self.assertEqual(self.fila("saas_reembolsos", r)["estado"], "hecho")
        self.assertEqual(len(self.llamadas_a("POST", "/refunds")), 1)  # no se crea otro

    def test_reembolso_fallido_queda_en_el_historial_y_permite_reintentar_con_otra_llave(self):
        r = self.aprobada("paquete", self.compra("pi_zzpaq3"))
        self.respuestas[("POST", "/refunds")] = {"id": "re_zz3", "status": "failed", "failureReason": "declined"}
        self.assertIn("Marcar hecho", self.accion("31", reembolso_id=r))
        f = self.fila("saas_reembolsos", r)
        self.assertEqual((f["estado"], f["onvo_refund_id"], f["onvo_refunds_fallidos"]), ("aprobado", None, "re_zz3"))
        html = self.vista()
        fila = html[html.index('data-reembolso-id="%d"' % r):]
        fila = fila[:fila.index("</tr>")]
        self.assertIn("re_zz3", fila)
        self.assertIn('data-fallido="1"', fila)  # el botón pide verificar que no se haya devuelto a mano
        self.respuestas[("POST", "/refunds")] = {"id": "re_zz3b", "status": "succeeded"}
        self.accion("31", reembolso_id=r)  # segundo intento: llave nueva (la primera ya quedó asociada al fallo)
        self.assertEqual([x[3] for x in self.llamadas_a("POST", "/refunds")], ["kapps-reembolso-%d" % r, "kapps-reembolso-%d-1" % r])
        f = self.fila("saas_reembolsos", r)
        self.assertEqual((f["estado"], f["onvo_refund_id"], f["onvo_refunds_fallidos"]), ("hecho", "re_zz3b", "re_zz3"))

    def test_incierto_se_puede_cerrar_con_referencia_y_confirmacion(self):
        r = self.aprobada("paquete", self.compra("pi_zzinc2"))
        self.fallas[("POST", "/refunds")] = saas_onvo.OnvoError(504, {})
        self.accion("31", reembolso_id=r)
        self.fallas[("POST", "/refunds")] = saas_onvo.OnvoError(409, {})  # 4xx en el reintento: revisar el panel, sigue incierto
        with self.assertRaises(main.SaasError) as e:
            self.accion("31", reembolso_id=r)
        self.assertIn("panel de ONVO", str(e.exception))
        self.assertEqual(self.fila("saas_reembolsos", r)["onvo_incierto"], 1)
        self.accion("30", reembolso_id=r, referencia="re_panel_1", confirmo_panel="1")
        f = self.fila("saas_reembolsos", r)
        self.assertEqual((f["estado"], f["onvo_refund_id"], f["onvo_incierto"], f["resuelto_por"]), ("hecho", "re_panel_1", 0, "tester"))
        self.assertIn("Le reembolsamos", self.correos()[0][1])

    def test_408_y_429_son_transitorios(self):
        for codigo in (408, 429):
            r = self.aprobada("paquete", self.compra("pi_zzt%d" % codigo))
            self.fallas[("POST", "/refunds")] = saas_onvo.OnvoError(codigo, {})
            self.assertIn("Reintentar", self.accion("31", reembolso_id=r))
            self.assertEqual(self.fila("saas_reembolsos", r)["onvo_incierto"], 1)

    def test_contador_de_intentos_y_ids_fallidos_largos(self):
        r = self.aprobada("paquete", self.compra("pi_zzcnt"))
        for i in range(1, 4):
            self.respuestas[("POST", "/refunds")] = {"id": "re_zz_%s_%d" % ("x" * 80, i), "status": "failed"}
            self.accion("31", reembolso_id=r)
        f = self.fila("saas_reembolsos", r)
        self.assertEqual(f["onvo_intentos"], 3)
        self.assertEqual(len(f["onvo_refunds_fallidos"].split(",")), 3)  # sin truncar
        self.assertEqual([x[3] for x in self.llamadas_a("POST", "/refunds")],
                         ["kapps-reembolso-%d" % r, "kapps-reembolso-%d-1" % r, "kapps-reembolso-%d-2" % r])

    def test_error_definitivo_de_onvo_no_cambia_nada(self):
        self.fallas[("POST", "/refunds")] = saas_onvo.OnvoError(400, {})
        otra = self.aprobada("paquete", self.compra("pi_zzpaq4"))
        with self.assertRaises(main.SaasError) as e:
            self.accion("31", reembolso_id=otra)
        self.assertIn("código 400", str(e.exception))
        self.assertEqual(self.fila("saas_reembolsos", otra)["estado"], "aprobado")

    def test_resultado_incierto_se_reintenta_con_la_misma_llave(self):
        r = self.aprobada("paquete", self.compra("pi_zzinc"))
        self.fallas[("POST", "/refunds")] = saas_onvo.OnvoError(504, {})
        self.assertIn("Reintentar", self.accion("31", reembolso_id=r))
        self.assertEqual(self.fila("saas_reembolsos", r)["onvo_incierto"], 1)
        with self.assertRaises(main.SaasError) as e:
            self.accion("30", reembolso_id=r)  # sin referencia ni confirmación no se marca
        self.assertIn("Reintentar", str(e.exception))
        with self.assertRaises(main.SaasError):
            self.accion("30", reembolso_id=r, referencia="re_x")  # falta la confirmación del panel
        self.assertEqual(self.fila("saas_reembolsos", r)["estado"], "aprobado")
        html = self.vista()
        fila = html[html.index('data-reembolso-id="%d"' % r):]
        fila = fila[:fila.index("</tr>")]
        self.assertIn("Reintentar", fila)
        self.assertIn('data-incierto="1"', fila)
        del self.fallas[("POST", "/refunds")]
        self.respuestas[("POST", "/refunds")] = {"id": "re_zzinc", "status": "succeeded"}
        self.accion("31", reembolso_id=r)
        llaves = [x[3] for x in self.llamadas_a("POST", "/refunds")]
        self.assertEqual(llaves, ["kapps-reembolso-%d" % r] * 2)
        f = self.fila("saas_reembolsos", r)
        self.assertEqual((f["estado"], f["onvo_refund_id"], f["onvo_incierto"]), ("hecho", "re_zzinc", 0))

    def test_reembolso_de_plan_usa_el_intent_de_la_factura(self):
        r = self.aprobada("plan", self.cobro("inv_zz9"), 12000)
        self.respuestas[("GET", "/invoices/inv_zz9")] = {"id": "inv_zz9", "paymentIntentId": "pi_zzfact"}
        self.respuestas[("POST", "/refunds")] = {"id": "re_zz4", "status": "succeeded"}
        self.accion("31", reembolso_id=r)
        self.assertEqual(self.llamadas_a("POST", "/refunds")[0][2]["paymentIntentId"], "pi_zzfact")
        self.assertEqual(self.llamadas_a("POST", "/refunds")[0][2]["amount"], 1200000)

    def test_sinpe_directo_o_cobro_provisional_se_devuelve_a_mano(self):
        r = self.aprobada("plan", self.cobro("inicial-sub_zz"), 12000)
        with self.assertRaises(main.SaasError) as e:
            self.accion("31", reembolso_id=r)
        self.assertIn("a mano", str(e.exception))
        self.assertEqual(self.llamadas, [])
        self.accion("30", reembolso_id=r, referencia="  SINPE 123  ")
        f = self.fila("saas_reembolsos", r)
        self.assertEqual((f["estado"], f["onvo_refund_id"]), ("hecho", "SINPE 123"))
        self.assertIn("Le reembolsamos", self.correos()[0][1])

    def test_marcar_hecho_idempotente_y_solo_si_esta_aprobado(self):
        compra, lote = self.compra(), self.lote()
        r = self.reembolso("paquete", compra, 900, lote, 75)
        with self.assertRaises(main.SaasError):
            self.accion("30", reembolso_id=r)  # todavía solicitada
        self.accion("28", reembolso_id=r)
        self.accion("30", reembolso_id=r)
        self.assertIn("ya estaba marcada", self.accion("30", reembolso_id=r))
        self.assertEqual(len([c for c in self.correos() if "Le reembolsamos" in c[1]]), 1)
        with self.assertRaises(main.SaasError):
            self.accion("28", reembolso_id=999999999)  # inexistente

    # ---------- fix round 1 ----------
    def test_marcar_hecho_no_paga_dos_veces_un_reembolso_de_onvo(self):
        r = self.aprobada("paquete", self.compra("pi_zzdoble"))
        self.respuestas[("POST", "/refunds")] = {"id": "re_zz7", "status": "pending"}
        self.accion("31", reembolso_id=r)
        for estado in ("pending", "succeeded"):
            self.respuestas[("GET", "/refunds/re_zz7")] = {"id": "re_zz7", "status": estado}
            with self.assertRaises(main.SaasError) as e:
                self.accion("30", reembolso_id=r)
            self.assertIn("Consultar", str(e.exception))
        self.assertEqual(self.fila("saas_reembolsos", r)["estado"], "aprobado")
        html = self.vista()
        fila = html[html.index('data-reembolso-id="%d"' % r):]
        fila = fila[:fila.index("</tr>")]
        self.assertIn("Reembolso en ONVO: pendiente", fila)
        self.assertIn("Consultar", fila)
        self.assertNotIn("saas-reembolso-hecho", fila)
        self.respuestas[("GET", "/refunds/re_zz7")] = {"id": "re_zz7", "status": "failed"}  # solo si ONVO dice que falló se permite a mano
        self.accion("30", reembolso_id=r)
        self.assertEqual(self.fila("saas_reembolsos", r)["estado"], "hecho")

    def test_marcar_hecho_si_onvo_no_responde_no_se_arriesga(self):
        r = self.aprobada("paquete", self.compra("pi_zzdoble2"))
        self.cur.execute("update kapps_db.saas_reembolsos set onvo_refund_id='re_zz8' where id=%s", [r])
        self.fallas[("GET", "/refunds/re_zz8")] = saas_onvo.OnvoError(500, {})
        with self.assertRaises(main.SaasError):
            self.accion("30", reembolso_id=r)
        self.assertEqual(self.fila("saas_reembolsos", r)["estado"], "aprobado")

    def test_plan_con_pagos_posteriores_no_se_aprueba(self):
        self.cur.execute("update kapps_db.saas_suscripciones set periodo_fin=date_add(now(), interval 25 day) where id=%s", [self.sus])
        cobro = self.cobro("inv_zzpost")
        self.cur.execute("""insert into kapps_db.saas_pagos_prepago (kapp_id, suscripcion_id, plan_id, metodo, meses, monto, estado, plan_version_id, resuelto)
                            values (%s,%s,%s,'sinpe_directo',3,36000,'pagado',%s,date_add(now(), interval 1 hour))""", [self.kapp, self.sus, self.pro["plan_id"], self.pro["id"]])
        r = self.reembolso("plan", cobro, 12000)
        with self.assertRaises(main.SaasError) as e:
            self.accion("28", reembolso_id=r)
        self.assertIn("pagos posteriores", str(e.exception))
        self.assertEqual((self.fila("saas_reembolsos", r)["estado"], self.sus_fila()["version"]), ("solicitado", "PRO-v1"))
        self.assertIsNotNone(self.sus_fila()["periodo_fin"])

    def test_prepago_con_pago_posterior_no_se_aprueba(self):
        columnas = "(kapp_id, suscripcion_id, plan_id, metodo, meses, monto, estado, plan_version_id)"
        for _ in range(2):
            self.cur.execute("insert into kapps_db.saas_pagos_prepago " + columnas + " values (%s,%s,%s,'sinpe_directo',1,12000,'pagado',%s)",
                             [self.kapp, self.sus, self.pro["plan_id"], self.pro["id"]])
            primero = primero if _ else self.cur.lastrowid
        r = self.reembolso("prepago", primero, 12000)
        with self.assertRaises(main.SaasError) as e:
            self.accion("28", reembolso_id=r)
        self.assertIn("pagos posteriores", str(e.exception))
        self.assertEqual(self.fila("saas_reembolsos", r)["estado"], "solicitado")

    def lotes_acumulados(self, previo_dias=3, nuevo_dias=30):
        """Lote A (compra anterior) extendido por la compra B: A.vence = B.vence y su movimiento guarda el vencimiento anterior."""
        self.cur.execute("select date_add(utc_timestamp(), interval %s day) v", [previo_dias])
        previo = self.cur.fetchone()["v"]
        self.cur.execute("select date_add(utc_timestamp(), interval %s day) v", [nuevo_dias])
        nuevo = self.cur.fetchone()["v"]
        compra = self.compra("pi_zzacum")
        b = self.lote(mensajes=100, usados=0, reservados=100, compra=compra)
        a = self.lote(mensajes=100, usados=40, reservados=0)
        self.cur.execute("update kapps_db.saas_wa_lotes set vence=%s where id=%s", [nuevo, b])
        self.cur.execute("update kapps_db.saas_wa_lotes set vence=%s where id=%s", [nuevo, a])
        self.cur.execute("""insert into kapps_db.saas_wa_movimientos (lote_id, kapp_id, tipo, cantidad, fecha, vence_previo, lote_origen_id)
                            values (%s,%s,'acumulacion',60,utc_timestamp(),%s,%s)""", [a, self.kapp, previo, b])
        return compra, a, b, previo, nuevo

    def test_aprobar_paquete_restituye_el_vencimiento_de_lo_que_extendio(self):
        compra, a, b, previo, nuevo = self.lotes_acumulados()
        r = self.reembolso("paquete", compra, 1200, b, 100)
        self.accion("28", reembolso_id=r)
        self.assertEqual(self.fila("saas_wa_lotes", a)["vence"], previo)  # vuelve a vencer cuando le tocaba
        self.assertEqual(self.fila("saas_wa_lotes", b)["mensajes"], 0)

    def test_si_otra_compra_lo_extendio_despues_se_conserva_la_fecha_nueva(self):
        """La compra C extiende también a B (la reembolsada) y a A, aunque termine venciendo igual que B: A conserva la fecha de C."""
        compra, a, b, previo, nuevo = self.lotes_acumulados()
        c = self.lote(mensajes=100, usados=0, reservados=0)
        self.cur.execute("select date_add(utc_timestamp(), interval 45 day) v")
        posterior = self.cur.fetchone()["v"]
        for lote in (a, b, c):
            self.cur.execute("update kapps_db.saas_wa_lotes set vence=%s where id=%s", [posterior, lote])
        for lote, prev in ((a, nuevo), (b, nuevo)):
            self.cur.execute("""insert into kapps_db.saas_wa_movimientos (lote_id, kapp_id, tipo, cantidad, fecha, vence_previo, lote_origen_id)
                                values (%s,%s,'acumulacion',10,utc_timestamp(),%s,%s)""", [lote, self.kapp, prev, c])
        r = self.reembolso("paquete", compra, 1200, b, 100)
        self.accion("28", reembolso_id=r)
        self.assertEqual(self.fila("saas_wa_lotes", a)["vence"], posterior)

    def test_si_vencian_igual_pero_nadie_mas_lo_extendio_se_restituye(self):
        compra, a, b, previo, nuevo = self.lotes_acumulados()
        self.cur.execute("update kapps_db.saas_wa_lotes set vence=%s where id=%s", [nuevo, b])
        r = self.reembolso("paquete", compra, 1200, b, 100)
        self.accion("28", reembolso_id=r)
        self.assertEqual(self.fila("saas_wa_lotes", a)["vence"], previo)

    def test_rechazar_no_toca_los_vencimientos(self):
        compra, a, b, previo, nuevo = self.lotes_acumulados()
        r = self.reembolso("paquete", compra, 1200, b, 100)
        self.accion("29", reembolso_id=r, motivo="No procede")
        self.assertEqual(self.fila("saas_wa_lotes", a)["vence"], nuevo)

    # ---------- la pestaña ----------
    def vista(self):
        con = self.con

        class Proxy:
            def cursor(self, **k):
                return con.cursor(**k)

            def close(self):
                pass
        with mock.patch.dict(main.saas.__globals__, {"DBConn": lambda: Proxy()}), main.kapps_admin.test_request_context("/saas"):
            return main.saas()

    def test_pendientes_primero_con_los_datos_de_cada_fila(self):
        compra = self.compra()
        hecha = self.reembolso("paquete", self.compra("pi_zzh"), 100, estado="hecho")
        pendiente = self.reembolso("paquete", compra, 900, self.lote(), 75, dias=3)
        aprobada = self.aprobada("plan", self.cobro("inv_zzl"), 12000)
        self.cur.execute("update kapps_db.saas_reembolsos set solicitado=date_add(solicitado, interval 1 hour) where id=%s", [aprobada])
        lista = [f for f in main._saas_reembolsos_lista(self.cur) if f["kapp_id"] == self.kapp]
        self.assertEqual([f["id"] for f in lista], [pendiente, aprobada, hecha])
        f = lista[0]
        self.assertEqual((f["negocio"], f["concepto"], f["version_codigo"], f["monto"], f["dias"], f["solicitante"], f["razon"]),
                         ("zzreemb", "paquete", "PRO-v1", Decimal("900"), 3, "Ana Prueba", "no lo necesito"))
        html = self.vista()
        for texto in ("Reembolsos", "panel-reembolsos", "saas-reembolso-aprobar", "saas-reembolso-rechazar", "saas-reembolso-onvo", "saas-reembolso-hecho",
                      "75 mensajes sin usar", "Días desde la compra", "no lo necesito", "₡12.000"):
            self.assertIn(texto, html)
        self.assertLess(html.index('data-reembolso-id="%d"' % pendiente), html.index('data-reembolso-id="%d"' % hecha))

    def test_el_rechazo_requiere_motivo_tambien_por_la_accion_registrada(self):
        for accion in ("28", "29", "30", "31"):
            self.assertIn(accion, main.SAAS_ACCIONES)
        r = self.reembolso("paquete", self.compra(), 900, self.lote(), 75)
        with self.assertRaises(main.SaasError):
            main.SAAS_ACCIONES["29"](self.cur, {"reembolso_id": r, "_actor": "tester"})


if __name__ == "__main__":
    unittest.main()
