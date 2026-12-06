"""SINPE directo en admin (acciones 10 y 11 de /crud_saas y GET /saas/comprobante/<id>). Sin correos reales ni red.

    docker exec -w /app/codigo tx-admin-1 python3 -m unittest tests.test_saas_pagos -v

Usa la base de desarrollo dentro de una transacción que se revierte; kapps es MyISAM, así que la KAPP de prueba se borra a mano."""
import json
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
import saas_onvo  # noqa: E402
import saas_planes  # noqa: E402

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


SNAPSHOT = os.path.join(RAIZ, "tests", ".snapshot_catalogo_admin.json")
CODIGOS = ("FREE-v1", "PRO-v1", "DELUXE-v1")


def _restaurar_desde(con, cur, filas):
    for f in filas:
        cur.execute("update kapps_db.saas_plan_versiones set estado=%s, publicado=%s, publicado_por=%s where id=%s",
                    [f["estado"], f["publicado"], f["publicado_por"], f["id"]])
    con.commit()


LOCK_CATALOGO = "kapps_tests_catalogo"  # compartido con las pruebas de tx: una sola suite a la vez toca el catálogo
_conexion_lock = None


def setUpModule():
    """Las pruebas publican las versiones v1 (que en desarrollo son borradores del usuario) dentro de su transacción. Primero se toma el
    bloqueo con nombre de la BD (conexión propia abierta todo el módulo; muere con el proceso) para no cruzarse con otra suite. Por si
    algo llegara a confirmarse, o el proceso muriera a medias, antes de empezar se guarda una foto en un archivo; si ya hay una, una
    corrida anterior murió: se restaura primero (nunca se toma un catálogo dañado como el original)."""
    global _conexion_lock
    _conexion_lock = main.DBConn()
    c = _conexion_lock.cursor()
    c.execute("select get_lock(%s, 600)", [LOCK_CATALOGO])
    if c.fetchone()[0] != 1:
        _conexion_lock.close()
        _conexion_lock = None
        raise RuntimeError("No se pudo tomar el bloqueo %s en 600 s: otra suite está usando el catálogo" % LOCK_CATALOGO)
    con = main.DBConn()
    cur = con.cursor(dictionary=True)
    try:
        if os.path.exists(SNAPSHOT):
            with open(SNAPSHOT, encoding="utf-8") as f:
                _restaurar_desde(con, cur, json.load(f))
        cur.execute("select id, estado, publicado, publicado_por from kapps_db.saas_plan_versiones where codigo in ('FREE-v1','PRO-v1','DELUXE-v1')")
        with open(SNAPSHOT, "w", encoding="utf-8") as f:
            json.dump(cur.fetchall(), f, default=str)
        con.commit()
    finally:
        con.close()


def tearDownModule():
    global _conexion_lock
    try:
        if os.path.exists(SNAPSHOT):
            con = main.DBConn()
            try:
                with open(SNAPSHOT, encoding="utf-8") as f:
                    _restaurar_desde(con, con.cursor(dictionary=True), json.load(f))
            finally:
                con.close()
            os.remove(SNAPSHOT)
    finally:
        if _conexion_lock is not None:
            c = _conexion_lock.cursor()
            c.execute("select release_lock(%s)", [LOCK_CATALOGO])
            c.fetchall()
            _conexion_lock.close()
            _conexion_lock = None


def publicar_versiones(cur):
    """Publica las v1 dentro de la transacción de la prueba (se revierte)."""
    cur.execute("update kapps_db.saas_plan_versiones set estado='publicada' where codigo in ('FREE-v1','PRO-v1','DELUXE-v1')")


def restaurar_versiones(con, cur):
    """Tras revertir, deja las v1 como en la foto del módulo (no como las capturó cada prueba)."""
    with open(SNAPSHOT, encoding="utf-8") as f:
        _restaurar_desde(con, cur, json.load(f))


class TestPagosDirectos(unittest.TestCase):
    def setUp(self):
        self.con = main.DBConn()
        self.cur = self.con.cursor(dictionary=True)
        self.ctx = main.kapps_admin.app_context()
        self.ctx.push()
        self.kapp = random.randint(900000, 990000)
        self.cur.execute("insert into kapps_db.kapps (id, name, owner, created_date, state, licencias, correo_factura) values (%s,'zzpagos','zzpagos',now(),'ACTIVE',1,'cliente@test.zz')", [self.kapp])
        publicar_versiones(self.cur)
        self.sus = saas_planes.aplicar_plan(self.cur, self.kapp, "free")
        self.cur.execute("select id, precio_mensual from kapps_db.saas_planes where codigo='pro'")
        self.pro = self.cur.fetchone()

    def tearDown(self):
        self.ctx.pop()
        self.con.rollback()
        self.cur.execute("delete from kapps_db.kapps where id=%s", [self.kapp])
        restaurar_versiones(self.con, self.cur)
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


    def test_aprobar_pago_sin_suscripcion_deja_alerta_y_rechazo(self):
        """El pago apunta a una suscripción que ya no existe (KAPP pasada a Legado): no hay 500, queda alerta para reembolso."""
        pid = self.pago(1)
        saas_planes.pasar_a_legado(self.cur, self.kapp)
        with self.assertRaises(main.SaasError) as e:
            main._saas_aprobar_pago(self.cur, {"pago_id": pid, "_actor": "tester"})
        self.assertIn("reembolso manual", str(e.exception))
        self.assertNotIn("tarjeta", str(e.exception))  # el motivo real, no el de la tarjeta viva
        self.assertTrue(e.exception.confirmar)
        self.assertEqual(self.estado(pid)["estado"], "rechazado")
        self.cur.execute("select alerta from kapps_db.saas_cobros where kapp_id=%s", [self.kapp])
        self.assertEqual([f["alerta"] for f in self.cur.fetchall()], [1])
        self.cur.execute("delete from kapps_db.saas_cobros where kapp_id=%s", [self.kapp])


class TestBloqueoCatalogo(unittest.TestCase):
    def test_el_modulo_tiene_el_bloqueo_del_catalogo(self):
        con = main.DBConn()
        try:
            c = con.cursor()
            c.execute("select get_lock(%s, 0)", [LOCK_CATALOGO])
            self.assertEqual(c.fetchone()[0], 0)
        finally:
            con.close()


class TestAccionesConCobroVivo(unittest.TestCase):
    """Acciones 5 (asignar plan) y 6 (pasar a Legado) con una suscripción con tarjeta viva o un pago prepago pendiente (I1):
    la tarjeta se cancela en ONVO antes de cambiar nada (si ONVO falla no se cambia nada) y un pago pendiente bloquea la acción."""
    def setUp(self):
        self.con = main.DBConn()
        self.cur = self.con.cursor(dictionary=True)
        self.kapp = random.randint(900000, 990000)
        self.cur.execute("insert into kapps_db.kapps (id, name, owner, created_date, state, licencias) values (%s,'zzacciones','zzacciones',now(),'ACTIVE',1)", [self.kapp])
        publicar_versiones(self.cur)
        self.sus = saas_planes.aplicar_plan(self.cur, self.kapp, "pro")
        self.llamadas, self.falla = [], None
        self.clave = os.environ.get("ONVO_SECRET_KEY")
        os.environ["ONVO_SECRET_KEY"] = "onvo_test_secret_key_zz"
        self.api = mock.patch.object(saas_onvo, "_api", side_effect=self.falso)
        self.api.start()

    def tearDown(self):
        self.api.stop()
        if self.clave is None:
            os.environ.pop("ONVO_SECRET_KEY", None)
        else:
            os.environ["ONVO_SECRET_KEY"] = self.clave
        self.con.rollback()
        self.cur.execute("delete from kapps_db.kapps where id=%s", [self.kapp])
        restaurar_versiones(self.con, self.cur)
        self.con.close()

    def falso(self, metodo, ruta, datos=None, idempotencia=None):
        self.llamadas.append((metodo, ruta))
        if self.falla:
            raise self.falla
        return {}

    def tarjeta(self, estado="activa"):
        self.cur.execute("update kapps_db.saas_suscripciones set estado=%s, onvo_subscription_id='sub_zzviva' where id=%s", [estado, self.sus])

    def fila(self):
        self.cur.execute("""select s.estado, s.onvo_subscription_id, p.codigo from kapps_db.saas_suscripciones s
                              join kapps_db.saas_planes p on p.id=s.plan_id where s.kapp_id=%s""", [self.kapp])
        return self.cur.fetchone()

    def asignar(self, codigo="free"):
        return main._saas_asignar_plan(self.cur, {"kapp_id": self.kapp, "codigo": codigo})

    def legado(self):
        return main._saas_pasar_legado(self.cur, {"kapp_id": self.kapp})

    def test_asignar_con_tarjeta_viva_la_cancela_en_onvo(self):
        for estado in ("activa", "pendiente_pago", "morosa", "cancelada_fin_periodo"):
            self.tarjeta(estado)
            self.llamadas.clear()
            self.asignar("free")
            self.assertEqual(self.llamadas, [("DELETE", "/subscriptions/sub_zzviva")], estado)
            f = self.fila()
            self.assertEqual((f["codigo"], f["estado"], f["onvo_subscription_id"]), ("free", "activa", None), estado)

    def ancla(self):
        self.cur.execute("select ciclo_ancla from kapps_db.saas_suscripciones where kapp_id=%s", [self.kapp])
        return self.cur.fetchone()["ciclo_ancla"]

    def test_asignar_un_plan_de_pago_escribe_el_ancla_del_ciclo_de_whatsapp(self):
        """M-1 (spec 4.2): el ciclo de los mensajes incluidos se ancla al día en que admin asignó el plan de pago; Free la borra."""
        self.cur.execute("select curdate() hoy")
        hoy = self.cur.fetchone()["hoy"]
        self.assertEqual(self.ancla(), hoy)  # aplicar_plan("pro") del montaje
        self.asignar("free")
        self.assertIsNone(self.ancla())
        self.cur.execute("update kapps_db.saas_suscripciones set ciclo_ancla='2026-01-15' where kapp_id=%s", [self.kapp])  # resto viejo
        self.asignar("pro")
        self.assertEqual(self.ancla(), hoy)

    def test_pasar_a_legado_con_tarjeta_viva_la_cancela_en_onvo(self):
        self.tarjeta("activa")
        self.legado()
        self.assertEqual(self.llamadas, [("DELETE", "/subscriptions/sub_zzviva")])
        self.assertIsNone(self.fila())

    def test_si_onvo_falla_no_cambia_nada(self):
        self.tarjeta("activa")
        self.falla = saas_onvo.OnvoError(500, {})
        for accion in (self.asignar, self.legado):
            with self.assertRaises(main.SaasError) as e:
                accion()
            self.assertIn("ONVO", str(e.exception))
            self.assertFalse(e.exception.confirmar)
            f = self.fila()
            self.assertEqual((f["codigo"], f["onvo_subscription_id"]), ("pro", "sub_zzviva"))

    def test_ya_cancelada_en_onvo_404_sigue(self):
        self.tarjeta("morosa")
        self.falla = saas_onvo.OnvoError(404, {})
        self.legado()
        self.assertIsNone(self.fila())

    def test_sin_llave_de_onvo_no_cambia_nada(self):
        self.tarjeta("activa")
        os.environ.pop("ONVO_SECRET_KEY", None)
        with self.assertRaises(main.SaasError) as e:
            self.asignar("free")
        self.assertIn("ONVO_SECRET_KEY", str(e.exception))
        self.assertEqual(self.llamadas, [])
        self.assertEqual(self.fila()["codigo"], "pro")

    def test_pago_prepago_pendiente_bloquea(self):
        self.cur.execute("select id from kapps_db.saas_planes where codigo='pro'")
        pro = self.cur.fetchone()["id"]
        for metodo, texto in (("sinpe_directo", "Pagos por aprobar"), ("sinpe_onvo", "48 horas")):
            self.cur.execute("""insert into kapps_db.saas_pagos_prepago (kapp_id, suscripcion_id, plan_id, metodo, meses, monto)
                                values (%s,%s,%s,%s,1,15000)""", [self.kapp, self.sus, pro, metodo])
            pid = self.cur.lastrowid
            for accion in (self.asignar, self.legado):
                with self.assertRaises(main.SaasError) as e:
                    accion()
                self.assertIn("pendiente", str(e.exception))
                self.assertIn(texto, str(e.exception))
                self.assertEqual(self.fila()["codigo"], "pro")
            self.cur.execute("delete from kapps_db.saas_pagos_prepago where id=%s", [pid])
        self.assertEqual(self.llamadas, [])

    def test_asignar_plan_sin_version_publicada_no_cambia_nada(self):
        self.tarjeta("activa")
        self.cur.execute("update kapps_db.saas_plan_versiones set estado='borrador' where codigo='FREE-v1'")
        with self.assertRaises(main.SaasError) as e:
            self.asignar("free")
        self.assertIn("versión publicada", str(e.exception))
        self.assertEqual(self.llamadas, [])  # ni siquiera se toca la tarjeta
        self.assertEqual(self.fila()["codigo"], "pro")

    def test_sin_tarjeta_no_llama_a_onvo(self):
        self.asignar("free")  # Pro de cortesía, sin tarjeta
        self.cur.execute("update kapps_db.saas_suscripciones set estado='degradada', onvo_subscription_id='sub_zzvieja' where id=%s", [self.sus])
        self.asignar("pro")  # degradada: ONVO ya la canceló al degradar; solo se suelta el id viejo
        self.assertEqual(self.fila()["onvo_subscription_id"], None)
        self.legado()
        self.assertEqual(self.llamadas, [])


if __name__ == "__main__":
    unittest.main()
