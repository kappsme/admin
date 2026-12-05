"""SINPE directo en admin (acciones 10 y 11 de /crud_saas y GET /saas/comprobante/<id>). Sin correos reales ni red.

    docker exec -w /app/codigo tx-admin-1 python3 -m unittest tests.test_saas_pagos -v

Usa la base de desarrollo dentro de una transacción que se revierte; kapps es MyISAM, así que la KAPP de prueba se borra a mano."""
import os
import random
import sys
import unittest
from unittest import mock

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(RAIZ)
sys.path.insert(0, RAIZ)
import runpy  # noqa: E402

import flask  # noqa: E402

sys.argv = ["main.py"]
flask.Flask.run = lambda *a, **k: None
main = type("M", (), runpy.run_path(os.path.join(RAIZ, "main.py"), run_name="__main__"))
import saas_planes  # noqa: E402

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


class TestPagosDirectos(unittest.TestCase):
    def setUp(self):
        self.con = main.DBConn()
        self.cur = self.con.cursor(dictionary=True)
        self.ctx = main.kapps_admin.app_context()
        self.ctx.push()
        self.kapp = random.randint(900000, 990000)
        self.cur.execute("insert into kapps_db.kapps (id, name, owner, created_date, state, licencias, correo_factura) values (%s,'zzpagos','zzpagos',now(),'ACTIVE',1,'cliente@test.zz')", [self.kapp])
        self.sus = saas_planes.aplicar_plan(self.cur, self.kapp, "free")
        self.cur.execute("select id, precio_mensual from kapps_db.saas_planes where codigo='pro'")
        self.pro = self.cur.fetchone()

    def tearDown(self):
        self.ctx.pop()
        self.con.rollback()
        self.cur.execute("delete from kapps_db.kapps where id=%s", [self.kapp])
        self.con.commit()
        self.con.close()

    def pago(self, meses=3, mime="image/png"):
        self.cur.execute("""insert into kapps_db.saas_pagos_prepago (kapp_id, suscripcion_id, plan_id, metodo, meses, monto, referencia)
                            values (%s,%s,%s,'sinpe_directo',%s,%s,'KAPPS-ZZ-1 | BAC1')""", [self.kapp, self.sus, self.pro["id"], meses, 15000 * meses])
        pid = self.cur.lastrowid
        self.cur.execute("insert into kapps_db.saas_comprobantes (pago_id, mime, nombre, contenido) values (%s,%s,'c.png',%s)", [pid, mime, PNG])
        return pid

    def fin(self):
        self.cur.execute("select periodo_fin, estado, plan_id from kapps_db.saas_suscripciones where id=%s", [self.sus])
        return self.cur.fetchone()

    def estado(self, pid):
        self.cur.execute("select * from kapps_db.saas_pagos_prepago where id=%s", [pid])
        return self.cur.fetchone()

    def test_aprobar_extiende_y_es_idempotente(self):
        pid = self.pago(3)
        main._saas_aprobar_pago(self.cur, {"pago_id": pid, "_actor": "tester"})
        p = self.estado(pid)
        self.assertEqual((p["estado"], p["resuelto_por"]), ("pagado", "tester"))
        self.cur.execute("select (periodo_fin > date_add(now(), interval 80 day) and periodo_fin < date_add(now(), interval 100 day)) ok from kapps_db.saas_suscripciones where id=%s", [self.sus])
        self.assertTrue(self.cur.fetchone()["ok"])
        antes = self.fin()
        self.assertEqual((antes["estado"], antes["plan_id"]), ("activa", self.pro["id"]))
        with self.assertRaises(main.SaasError):  # segundo clic: no extiende otra vez
            main._saas_aprobar_pago(self.cur, {"pago_id": pid})
        self.assertEqual(self.fin()["periodo_fin"], antes["periodo_fin"])
        self.cur.execute("select count(*) n from kapps_db.saas_cobros where kapp_id=%s", [self.kapp])
        self.assertEqual(self.cur.fetchone()["n"], 1)
        self.assertEqual([c[0] for c in flask.g.saas_correos], ["cliente@test.zz"])  # un solo correo de confirmación, a la KAPP
        self.cur.execute("delete from kapps_db.saas_cobros where kapp_id=%s", [self.kapp])

    def test_aprobar_con_tarjeta_viva_deja_alerta_y_rechazo_confirmados(self):
        pid = self.pago(2)
        self.cur.execute("update kapps_db.saas_suscripciones set estado='activa', onvo_subscription_id='sub_zzviva' where id=%s", [self.sus])
        antes = self.fin()
        with self.assertRaises(main.SaasError) as e:
            main._saas_aprobar_pago(self.cur, {"pago_id": pid, "_actor": "tester"})
        self.assertIn("tarjeta", str(e.exception))
        self.assertTrue(e.exception.confirmar)  # crud_saas hace commit en vez de rollback para conservar el rechazo y la alerta
        p = self.estado(pid)
        self.assertEqual(p["estado"], "rechazado")
        self.cur.execute("select count(*) n from kapps_db.saas_cobros where kapp_id=%s and alerta=1", [self.kapp])
        self.assertEqual(self.cur.fetchone()["n"], 1)
        self.assertEqual(self.fin()["periodo_fin"], antes["periodo_fin"])
        self.cur.execute("delete from kapps_db.saas_cobros where kapp_id=%s", [self.kapp])

    def test_rechazar_no_extiende(self):
        pid = self.pago(1)
        antes = self.fin()
        with self.assertRaises(main.SaasError):
            main._saas_rechazar_pago(self.cur, {"pago_id": pid, "motivo": "  "})  # el motivo es obligatorio
        main._saas_rechazar_pago(self.cur, {"pago_id": pid, "motivo": "El monto no coincide", "_actor": "tester"})
        p = self.estado(pid)
        self.assertEqual((p["estado"], p["motivo_rechazo"], p["resuelto_por"]), ("rechazado", "El monto no coincide", "tester"))
        self.assertEqual(self.fin(), antes)
        with self.assertRaises(main.SaasError):  # un pago resuelto no se aprueba después
            main._saas_aprobar_pago(self.cur, {"pago_id": pid})
        self.assertEqual(self.fin(), antes)

    def test_acciones_registradas_y_solo_directos(self):
        self.assertEqual((main.SAAS_ACCIONES["10"], main.SAAS_ACCIONES["11"]), (main._saas_aprobar_pago, main._saas_rechazar_pago))
        self.cur.execute("""insert into kapps_db.saas_pagos_prepago (kapp_id, suscripcion_id, plan_id, metodo, meses, monto)
                            values (%s,%s,%s,'sinpe_onvo',1,15000)""", [self.kapp, self.sus, self.pro["id"]])
        with self.assertRaises(main.SaasError):  # los pagos de ONVO se confirman solos
            main._saas_aprobar_pago(self.cur, {"pago_id": self.cur.lastrowid})

    def test_comprobante_solo_admin(self):
        pid = self.pago()
        r = main.kapps_admin.test_client().get("/saas/comprobante/%d" % pid)  # sin sesión: no se entrega el archivo
        self.assertNotIn(PNG, r.get_data())
        self.assertNotEqual(r.headers.get("Content-Type"), "image/png")
        with main.kapps_admin.test_request_context("/saas/comprobante/%d" % pid):  # con sesión: el archivo con sus cabeceras
            resp = main.saas_comprobante_respuesta(self.cur, pid)
        self.assertEqual(resp.data, PNG)
        self.assertEqual(resp.headers["Content-Type"], "image/png")
        self.assertEqual(resp.headers["Content-Disposition"], "inline")
        self.assertEqual(resp.headers["X-Content-Type-Options"], "nosniff")
        self.cur.execute("update kapps_db.saas_comprobantes set mime='text/html' where pago_id=%s", [pid])
        with main.kapps_admin.test_request_context("/"):  # un tipo que no sea de los tres permitidos nunca se sirve
            with self.assertRaises(Exception):
                main.saas_comprobante_respuesta(self.cur, pid)

    def test_parametros_sinpe(self):
        main._saas_guardar_gracia(self.cur, {"dias_gracia_pago": "7", "sinpe_numero": " 8888 0000 ", "sinpe_titular": "KAPPS SA"})
        self.cur.execute("select clave, valor from kapps_db.saas_parametros where clave in ('sinpe_numero','sinpe_titular')")
        self.assertEqual({f["clave"]: f["valor"] for f in self.cur.fetchall()}, {"sinpe_numero": "8888 0000", "sinpe_titular": "KAPPS SA"})
        with self.assertRaises(main.SaasError):
            main._saas_guardar_gracia(self.cur, {"dias_gracia_pago": "7", "sinpe_numero": "9" * 81})


if __name__ == "__main__":
    unittest.main()
