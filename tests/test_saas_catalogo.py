"""Catálogo por versiones en admin (acciones 12 a 27 de /crud_saas): borrador, Publicar e inmutabilidad. ONVO parcheado, sin red.

    MSYS_NO_PATHCONV=1 docker exec -w /app/codigo tx-admin-1 python3 -m unittest tests.test_saas_catalogo -v

Usa la base de desarrollo dentro de una transacción que se revierte. El bloqueo y la foto del catálogo del módulo son los de
test_saas_pagos (mismo bloqueo `kapps_tests_catalogo`: una sola suite a la vez toca el catálogo)."""
import os
import unittest
from unittest import mock

from tests.test_saas_pagos import main, saas_onvo, setUpModule, tearDownModule  # noqa: F401  (los dos últimos los ejecuta unittest)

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


if __name__ == "__main__":
    unittest.main()
