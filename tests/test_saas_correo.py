"""Correo de la plataforma en Admin (pestaña «Correo», acciones 32 y 33 de /crud_saas, saas_correo_config.py y la contraseña de correo por KAPP).
Sin red ni correos reales (smtplib se simula). Las filas se escriben dentro de una transacción que se revierte; la KAPP de la contraseña por
KAPP es ficticia (id 999999) y se borra al terminar.

    docker exec -w /app/codigo tx-admin-1 python3 -m unittest tests.test_saas_correo -v"""
import os
import runpy
import sys
import unittest
from unittest import mock

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(RAIZ)
sys.path.insert(0, RAIZ)
import flask  # noqa: E402

sys.argv = ["main.py"]
flask.Flask.run = lambda *a, **k: None
main = type("M", (), runpy.run_path(os.path.join(RAIZ, "main.py"), run_name="__main__"))
import smtplib  # noqa: E402

import saas_correo_config as cc  # noqa: E402
from cryptography.fernet import Fernet  # noqa: E402

ENV = ("CONFIG_LLAVE", "MAIL_SERVER", "MAIL_PORT", "MAIL_USERNAME", "MAIL_PASSWORD", "MAIL_SENDER", "SOPORTE_CORREO")
KAPP_FICTICIA = 999999
BASE = {"saas_accion": "32", "servidor": "smtp.prueba.zz", "puerto": "587", "seguridad": "starttls", "usuario": "u@prueba.zz",
        "remitente": "noreply@prueba.zz", "remitente_nombre": "KAPPS Prueba", "avisos": "avisos@prueba.zz", "clave": "", "_actor": "tester"}


class FakeSMTP:
    inicios = []
    falla = None

    def __init__(self, host, port, timeout=None):
        self.host = host

    def __enter__(self): return self
    def __exit__(self, *a): return False
    def ehlo(self): pass
    def has_extn(self, n): return False
    def starttls(self, context=None): pass
    def close(self): pass

    def login(self, u, c):
        if FakeSMTP.falla:
            raise FakeSMTP.falla(c)
        FakeSMTP.inicios.append((self.host, u, c))

    def send_message(self, msg):
        FakeSMTP.ultimo = msg


class TestCorreo(unittest.TestCase):
    def setUp(self):
        self.env_previo = {k: os.environ.get(k) for k in ENV}
        for k in ENV[1:]:
            os.environ.pop(k, None)
        os.environ["CONFIG_LLAVE"] = Fernet.generate_key().decode()
        self.con = main.DBConn()
        self.cur = self.con.cursor(dictionary=True)
        self.cur.execute("SET session time_zone = '-6:00'")
        self.lector_previo = cc._lector
        cc.registrar_lector(lambda: main._saas_correo_filas(self.cur))  # lee dentro de la transacción de la prueba
        self.ctx = main.kapps_admin.test_request_context("/")
        self.ctx.push()
        FakeSMTP.inicios, FakeSMTP.falla = [], None

    def tearDown(self):
        self.ctx.pop()
        self.con.rollback()
        self.cur.execute("delete from kapps_db.tx_params where kapp_id=%s", [KAPP_FICTICIA])
        self.con.commit()
        self.con.close()
        cc.registrar_lector(self.lector_previo)
        for k, v in self.env_previo.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def guardar(self, **cambios):
        main._saas_correo_guardar(self.cur, dict(BASE, **cambios))
        return main._saas_correo_filas(self.cur)

    def test_contrasena_cifrada_en_reposo_y_vuelve_igual(self):
        filas = self.guardar(clave="secreta-falsa-1")
        self.assertTrue(filas["correo_clave"].startswith("enc:v1:"))
        self.assertNotIn("secreta-falsa-1", filas["correo_clave"])
        self.assertTrue(filas["correo_clave_fecha"])
        cfg = cc.configuracion(forzar=True)
        self.assertEqual((cfg["origen"], cfg["clave"], cfg["servidor"], cfg["remitente"]), ("bd", "secreta-falsa-1", "smtp.prueba.zz", "KAPPS Prueba <noreply@prueba.zz>"))

    def test_clave_vacia_conserva_la_actual(self):
        antes = self.guardar(clave="secreta-falsa-1")["correo_clave"]
        despues = self.guardar(clave="", servidor="otro.prueba.zz")["correo_clave"]
        self.assertEqual(antes, despues)
        self.assertEqual(cc.configuracion(forzar=True)["clave"], "secreta-falsa-1")

    def test_sin_llave_no_guarda_la_contrasena(self):
        os.environ.pop("CONFIG_LLAVE")
        with self.assertRaises(main.SaasError) as e:
            self.guardar(clave="secreta-falsa-1")
        self.assertIn("CONFIG_LLAVE", str(e.exception))
        self.assertNotIn("secreta-falsa-1", str(e.exception))
        self.assertFalse(main._saas_correo_filas(self.cur).get("correo_clave"))

    def test_validaciones(self):
        for malo in ({"puerto": "0"}, {"puerto": "x"}, {"seguridad": "otra"}, {"remitente": "no-es-correo"}, {"avisos": "a@b.zz, malo"}):
            with self.assertRaises(main.SaasError, msg=malo):
                self.guardar(**malo)

    def test_respaldo_al_env_si_la_bd_no_tiene_servidor(self):
        os.environ.update(MAIL_SERVER="smtp.env.zz", MAIL_USERNAME="e@env.zz", MAIL_PASSWORD="env-falsa", SOPORTE_CORREO="s@env.zz")
        cfg = cc.configuracion(forzar=True)
        self.assertEqual((cfg["origen"], cfg["servidor"], cfg["clave"], cfg["avisos"]), ("env", "smtp.env.zz", "env-falsa", "s@env.zz"))
        self.guardar(avisos="")
        self.assertEqual(cc.configuracion(forzar=True)["avisos"], "s@env.zz")

    def test_auditoria_registra_quien_y_que_pero_no_el_valor(self):
        self.guardar(clave="secreta-falsa-1")
        self.cur.execute("select actor, campos from kapps_db.saas_correo_auditoria order by id desc limit 1")
        f = self.cur.fetchone()
        self.assertEqual(f["actor"], "tester")
        self.assertIn("clave", f["campos"])
        for valor in ("secreta-falsa-1", "smtp.prueba.zz", "avisos@prueba.zz"):
            self.assertNotIn(valor, f["campos"])

    def test_la_pagina_no_muestra_la_contrasena(self):
        filas = self.guardar(clave="secreta-falsa-1")
        with mock.patch.dict(main.saas.__globals__, {"_saas_correo_filas": lambda cur: filas}), main.kapps_admin.test_request_context("/saas"):
            flask.session.update(token="x", id=0, username="tester")
            html = main.saas()
        texto = html if isinstance(html, str) else html.get_data(as_text=True)
        self.assertIn("Configurada", texto)
        self.assertNotIn("secreta-falsa-1", texto)
        self.assertNotIn(filas["correo_clave"], texto)

    def test_la_pagina_avisa_si_la_contrasena_no_se_descifra(self):
        filas = self.guardar(clave="secreta-falsa-1")
        os.environ["CONFIG_LLAVE"] = Fernet.generate_key().decode()  # llave cambiada
        with mock.patch.dict(main.saas.__globals__, {"_saas_correo_filas": lambda cur: filas}), main.kapps_admin.test_request_context("/saas"):
            flask.session.update(token="x", id=0, username="tester")
            html = main.saas()
        texto = html if isinstance(html, str) else html.get_data(as_text=True)
        self.assertIn("no se puede usar", texto)
        self.assertNotIn("secreta-falsa-1", texto)

    def test_correo_de_prueba_exito(self):
        with mock.patch("smtplib.SMTP", FakeSMTP):
            main._saas_correo_probar(self.cur, dict(BASE, saas_accion="33", clave="formulario-falsa", destino="yo@prueba.zz"))
        self.assertEqual(FakeSMTP.inicios, [("smtp.prueba.zz", "u@prueba.zz", "formulario-falsa")])
        self.assertIn("yo@prueba.zz", main.g.pop("saas_aviso_ok"))

    def test_correo_de_prueba_con_la_guardada_si_el_campo_va_vacio(self):
        self.guardar(clave="guardada-falsa")
        with mock.patch("smtplib.SMTP", FakeSMTP):
            main._saas_correo_probar(self.cur, dict(BASE, saas_accion="33", destino="yo@prueba.zz"))
        self.assertEqual(FakeSMTP.inicios[-1][2], "guardada-falsa")

    def test_correo_de_prueba_con_error_exacto_sin_contrasena(self):
        FakeSMTP.falla = lambda c: smtplib.SMTPAuthenticationError(535, b"5.7.8 credenciales invalidas para " + c.encode())
        with mock.patch("smtplib.SMTP", FakeSMTP), self.assertRaises(main.SaasError) as e:
            main._saas_correo_probar(self.cur, dict(BASE, saas_accion="33", clave="formulario-falsa", destino="yo@prueba.zz"))
        self.assertIn("535", str(e.exception))
        self.assertIn("credenciales invalidas", str(e.exception))
        self.assertNotIn("formulario-falsa", str(e.exception))

    def test_correo_enviar_usa_la_configuracion_y_no_cruza(self):
        import correo
        self.guardar(clave="secreta-falsa-1")
        with mock.patch("smtplib.SMTP", FakeSMTP):
            self.assertTrue(correo.enviar(["a@prueba.zz"], "asunto", "cuerpo"))
        self.assertEqual(FakeSMTP.inicios, [("smtp.prueba.zz", "u@prueba.zz", "secreta-falsa-1")])

    def test_solo_un_administrador_con_sesion_puede(self):
        cliente = main.kapps_admin.test_client()
        r = cliente.post("/crud_saas", json=dict(BASE, servidor="intruso.zz"))
        self.assertNotIn(b'"success"', r.get_data())
        self.assertNotIn("intruso.zz", main._saas_correo_filas(self.cur).get("correo_servidor", ""))
        r = cliente.get("/saas")
        self.assertNotIn(b"panel-correo", r.get_data())

    def test_contrasena_de_correo_por_kapp_se_cifra_al_guardar(self):
        self.cur.execute("select id from kapps_db.tx_params_cat where nombre='correo_contacto_password' limit 1")
        cat = self.cur.fetchone()["id"]
        con = main.DBConn()
        try:
            with main.kapps_admin.test_request_context("/crud_parametro", method="POST",
                                                       json={"accion": "0", "id_parametro": "%d-%d" % (KAPP_FICTICIA, cat), "new_parameter_value": "kapp-falsa-9"}):
                r = main.crud_parameter()
            self.assertTrue(r["success"])
            cur = con.cursor(dictionary=True)
            cur.execute("select valor from kapps_db.tx_params where kapp_id=%s and tx_params_cat_id=%s", [KAPP_FICTICIA, cat])
            valor = cur.fetchone()["valor"]
            self.assertTrue(valor.startswith("enc:v1:"))
            self.assertEqual(cc.descifrar(valor), "kapp-falsa-9")
            os.environ.pop("CONFIG_LLAVE")  # sin llave se rechaza y no queda en claro
            with main.kapps_admin.test_request_context("/crud_parametro", method="POST",
                                                       json={"accion": "0", "id_parametro": "%d-%d" % (KAPP_FICTICIA, cat), "new_parameter_value": "otra-falsa"}):
                r = main.crud_parameter()
            self.assertFalse(r["success"])
            self.assertNotIn("otra-falsa", r["reason"])
        finally:
            con.close()


if __name__ == "__main__":
    unittest.main()
