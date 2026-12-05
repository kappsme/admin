"""Precios del plan Pro en ONVO desde admin (accion 1 de /crud_saas). Sin red: saas_onvo._api reemplazado.

    docker exec -w /app/codigo tx-admin-1 python3 -m unittest tests.test_saas_precios -v

Usa la base de desarrollo dentro de una transacción que siempre se revierte."""
import os
import sys
import unittest
from unittest import mock

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(RAIZ)
sys.path.insert(0, RAIZ)
import runpy  # noqa: E402

import flask  # noqa: E402

sys.argv = ["main.py"]
flask.Flask.run = lambda *a, **k: None  # main.py se carga como __main__ (imports circulares, ver CLAUDE.md de tx) sin levantar el servidor
main = type("M", (), runpy.run_path(os.path.join(RAIZ, "main.py"), run_name="__main__"))
import saas_onvo  # noqa: E402


class TestPrecios(unittest.TestCase):
    def setUp(self):
        self.con = main.DBConn()
        self.cur = self.con.cursor(dictionary=True)
        self.cur.execute("select * from kapps_db.saas_planes where codigo='pro'")
        self.pro = self.cur.fetchone()
        self.llamadas = []
        self.clave = os.environ.get("ONVO_SECRET_KEY")
        os.environ["ONVO_SECRET_KEY"] = "onvo_test_secret_key_zz"
        self.api = mock.patch.object(saas_onvo, "_api", side_effect=self.falso)
        self.api.start()

    def tearDown(self):
        self.api.stop()
        self.con.rollback()
        self.con.close()
        if self.clave is None:
            os.environ.pop("ONVO_SECRET_KEY", None)
        else:
            os.environ["ONVO_SECRET_KEY"] = self.clave

    def falso(self, metodo, ruta, datos=None, idempotencia=None):
        self.llamadas.append((metodo, ruta, datos))
        return {"id": "prod_zz" if ruta == "/products" else "price_zz%d" % len(self.llamadas)}

    def datos(self, **extra):
        d = {"plan_id": self.pro["id"], "nombre": self.pro["nombre"], "descripcion": "", "precio_mensual": "15000", "orden": 1, "visible": 0, "activo": 1}
        d.update(extra)
        return d

    def plan(self):
        self.cur.execute("select * from kapps_db.saas_planes where id=%s", [self.pro["id"]])
        return self.cur.fetchone()

    def test_precio_nuevo_crea_producto_y_precio_en_centimos(self):
        self.cur.execute("delete from kapps_db.saas_parametros where clave='onvo_product_pro'")
        self.assertIsNone(main._saas_guardar_plan(self.cur, self.datos(precio_mensual="15000.50")))
        self.assertEqual([c[1] for c in self.llamadas], ["/products", "/prices"])
        precio = self.llamadas[1][2]
        self.assertEqual((precio["unitAmount"], precio["currency"], precio["productId"]), (1500050, "CRC", "prod_zz"))
        self.assertEqual(precio["recurring"], {"interval": "month", "intervalCount": 1})
        self.assertEqual(self.plan()["onvo_price_id"], "price_zz2")
        self.cur.execute("select valor from kapps_db.saas_parametros where clave='onvo_product_pro'")
        self.assertEqual(self.cur.fetchone()["valor"], "prod_zz")

    def test_producto_se_crea_una_sola_vez(self):
        self.cur.execute("insert into kapps_db.saas_parametros (clave, valor) values ('onvo_product_pro','prod_previo') on duplicate key update valor='prod_previo'")
        main._saas_guardar_plan(self.cur, self.datos())
        self.assertEqual([c[1] for c in self.llamadas], ["/prices"])
        self.assertEqual(self.llamadas[0][2]["productId"], "prod_previo")

    def test_mismo_precio_con_precio_en_onvo_no_llama(self):
        main._saas_guardar_plan(self.cur, self.datos())
        self.llamadas.clear()
        main._saas_guardar_plan(self.cur, self.datos(nombre="Pro 2"))
        self.assertEqual(self.llamadas, [])
        main._saas_guardar_plan(self.cur, self.datos(precio_mensual="16000"))  # cambió: precio nuevo
        self.assertEqual([c[1] for c in self.llamadas], ["/prices"])

    def test_precio_cero_no_llama(self):
        main._saas_guardar_plan(self.cur, self.datos(precio_mensual="0"))
        self.assertEqual(self.llamadas, [])

    def test_sin_onvo_cambio_de_precio_suelta_price_id_oculta_y_avisa(self):
        os.environ.pop("ONVO_SECRET_KEY")
        self.cur.execute("update kapps_db.saas_planes set onvo_price_id='price_viejo', visible=1 where id=%s", [self.pro["id"]])
        aviso = main._saas_guardar_plan(self.cur, self.datos(precio_mensual="17000", visible=1))
        self.assertIn("ONVO no está configurado", aviso)
        self.assertIn("oculto", aviso)
        p = self.plan()
        self.assertEqual((float(p["precio_mensual"]), p["onvo_price_id"], p["visible"]), (17000.0, None, 0))
        self.assertEqual(self.llamadas, [])

    def test_no_visible_con_precio_y_sin_price_id(self):
        os.environ.pop("ONVO_SECRET_KEY")
        self.cur.execute("update kapps_db.saas_planes set onvo_price_id=null where id=%s", [self.pro["id"]])
        with self.assertRaises(main.SaasError):
            main._saas_guardar_plan(self.cur, self.datos(visible=1))
        main._saas_guardar_plan(self.cur, self.datos(visible=0))  # oculto sí se puede guardar

    def test_error_de_onvo_no_guarda(self):
        self.cur.execute("update kapps_db.saas_planes set onvo_price_id=null, precio_mensual=0 where id=%s", [self.pro["id"]])
        with mock.patch.object(saas_onvo, "_api", side_effect=saas_onvo.OnvoError(500, {})):
            with self.assertRaises(main.SaasError):
                main._saas_guardar_plan(self.cur, self.datos())
        self.assertIsNone(self.plan()["onvo_price_id"])


if __name__ == "__main__":
    unittest.main()
