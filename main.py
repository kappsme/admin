from flask import Flask, render_template, request, session, g, redirect, url_for, make_response, abort
from datetime import datetime, timedelta, timezone
import os
import re
import secrets
from urllib.parse import urlsplit
import klogin
import nuevo_admin
import soporte_admin
from dotenv import load_dotenv
import mysql.connector
import esquemas
import json
from decimal import Decimal, InvalidOperation
import saas_planes
import saas_onvo
import saas_reembolsos
import correo
import saas_correo_config

# ENV Variables
load_dotenv()


kapps_admin = Flask(__name__)
kapps_admin.config["PDF_FOLDER"] = "templates/pdfs/"
kapps_admin.config["JSON_SORT_KEYS"] = False

kapps_admin.config["application_id"] ='0'

# SEGURIDAD: cookie de sesión
kapps_admin.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    # En producción (HTTPS) definir SESSION_COOKIE_SECURE=1 en .env
    SESSION_COOKIE_SECURE=os.getenv("SESSION_COOKIE_SECURE", "0") == "1",
    MAX_CONTENT_LENGTH=2 * 1024 * 1024,
)

# CONEXION A BASE DE DATOS
def DBConn():
    # esquemas.conectar traduce kapps_db. al esquema del ambiente (MYSQL_DB_KAPPS); copia de tx/esquemas.py
    Conn = esquemas.conectar(
        user= os.getenv('MYSQL_USER'),
        password= os.getenv('MYSQL_PASSWORD'),
        host= os.getenv('MYSQL_HOST'),
        database= os.getenv('MYSQL_DB'),
        raise_on_warnings = False
    )
    return Conn


# Change this to your secret key (can be anything, it's for extra protection)
kapps_admin.secret_key = os.getenv('APP_SECRET_KEY')

# LOGINS

@kapps_admin.route("/login", methods=["GET", "POST"])
@kapps_admin.route("/", methods=["GET", "POST"])
def login():
    return klogin.klogin(kapps_admin.config["application_id"])


# ---------------------------------------------------------------------------------------------------------------
# EDAD Y PRIVACIDAD (igual que TX, ver tx/perfil.py). POLITICA_VERSION debe ser la MISMA de tx/perfil.py:
# la política se publica en TX (/privacidad) y la aceptación vale para las dos apps.
# ---------------------------------------------------------------------------------------------------------------
POLITICA_VERSION = "2026-11-19"
EDAD_MINIMA = 18
TX_PRIVACIDAD_URL = (os.getenv("TX_BASE_URL") or "https://kapps.me/tx").rstrip("/") + "/privacidad"
TEMAS = ("bosque", "arrecife", "manglar", "volcan", "paramo", "menta", "rosado", "malva", "durazno", "negro", "grafito", "medianoche", "burdeos", "whisky")


def _hoy():
    return datetime.now(timezone(timedelta(hours=-6))).date()  # Costa Rica, sin horario de verano


def _edad(nacimiento):
    hoy = _hoy()
    return hoy.year - nacimiento.year - ((hoy.month, hoy.day) < (nacimiento.month, nacimiento.day))


def _leer_fecha(texto):
    try:
        f = datetime.strptime((texto or "").strip(), "%Y-%m-%d").date()
    except ValueError:
        return None
    return f if 1900 <= f.year and f <= _hoy() else None


def _correo_google_en_uso(cursor, email, excluir_id=0):
    """Clave de la KAPP donde OTRO usuario ya tiene ese correo con 'Puede entrar con Google', o None.
    Un correo de Google pertenece a un solo usuario de KAPPS (igual que tx/klogin.correo_google_en_uso)."""
    cursor.execute(
        """select k.clave from kapps_db.accounts a left join kapps_db.kapps k on k.id=a.kapp_id
            where lower(a.email)=lower(%s) and a.google_login=1 and a.kapp_id<>0 and a.id<>%s limit 1""",
        [(email or "").strip(), int(excluir_id or 0)],
    )
    fila = cursor.fetchone()
    return (fila["clave"] or "?") if fila else None


def _cargar_perfil(id_cuenta):
    conn = DBConn()
    cursor = conn.cursor(dictionary=True)
    cursor.execute("select tema, fecha_nacimiento, politica_version from kapps_db.accounts where id=%s", [id_cuenta])
    fila = cursor.fetchone() or {}
    cursor.close()
    conn.close()
    nacimiento = fila.get("fecha_nacimiento")
    session["tema"] = fila.get("tema") if fila.get("tema") in TEMAS else "bosque"
    session["pendiente_legal"] = (nacimiento is None or _edad(nacimiento) < EDAD_MINIMA
                                  or fila.get("politica_version") != POLITICA_VERSION)


@kapps_admin.route("/bienvenida", methods=["GET", "POST"])
def bienvenida():
    conn = DBConn()
    cursor = conn.cursor(dictionary=True)
    cursor.execute("select name, fecha_nacimiento, politica_version from kapps_db.accounts where id=%s", [session["id"]])
    cuenta = cursor.fetchone() or {}
    error = ""
    if request.method == "POST":
        nacimiento = cuenta.get("fecha_nacimiento") or _leer_fecha(request.form.get("fecha_nacimiento"))
        if nacimiento is None:
            error = "Escriba una fecha de nacimiento válida."
        elif _edad(nacimiento) < EDAD_MINIMA:
            cursor.close()
            conn.close()
            return klogin.klogout(msg="<b>No es posible ingresar.</b><br>KAPPS solo puede usarse por personas mayores de 18 años.")
        elif request.form.get("acepto") != "1":
            error = "Para continuar debe aceptar la política de privacidad."
        else:
            cursor.execute(
                "update kapps_db.accounts set fecha_nacimiento=%s, politica_version=%s, politica_fecha=%s where id=%s",
                [nacimiento, POLITICA_VERSION, datetime.now(timezone(timedelta(hours=-6))).replace(tzinfo=None), session["id"]],
            )
            conn.commit()
            cursor.close()
            conn.close()
            session["pendiente_legal"] = False
            return redirect(url_for("home"))
    cursor.close()
    conn.close()
    return render_template(
        "bienvenida.html", nombre=cuenta.get("name") or "", nacimiento=cuenta.get("fecha_nacimiento"),
        politica_anterior=cuenta.get("politica_version"), version=POLITICA_VERSION, error=error,
        fecha_maxima=_hoy().isoformat(), privacidad_url=TX_PRIVACIDAD_URL,
    )


@kapps_admin.route("/foto/<int:id_cuenta>")
def foto_usuario(id_cuenta):
    """Foto de perfil de cualquier usuario (la app Admin ve todas las KAPPS)."""
    conn = DBConn()
    cursor = conn.cursor(dictionary=True)
    cursor.execute("select mime, datos from kapps_db.accounts_foto where id_account=%s", [id_cuenta])
    fila = cursor.fetchone()
    cursor.close()
    conn.close()
    if not fila:
        abort(404)
    resp = make_response(bytes(fila["datos"]))
    resp.headers["Content-Type"] = fila["mime"]
    resp.headers["Cache-Control"] = "private, max-age=2592000"
    return resp

def datos_kapp(id_kapp=None):
    mysql=DBConn()
    cursor = mysql.cursor(dictionary=True)
    cursor.execute('SET lc_time_names = "es_ES"')
    sql =  """select k.id "ID KAPP", k.clave "CLAVE", k.name "NOMBRE", state "ESTADO", date(k.fecha_cobro) "FECHA COBRO"
                , ifnull(datediff(now(),DATE_ADD(date_format(concat(ifnull(max(periodo), CAST(date_format(fecha_cobro,"%Y%m") AS CHAR CHARACTER SET utf8))
                        ,CAST(date_format(fecha_cobro,"%d") AS CHAR CHARACTER SET utf8)),"%Y%m%d"),INTERVAL 1 MONTH)),0) "DIAS ATRASO" 
                , licencias "LICENCIAS"
                , dias_vencimiento "DIAS VENCIMIENTO"
                , count(distinct ka.username) "CUENTAS ACTIVAS" 
                , monthname(concat(SUBSTRING(max(periodo), 1, 4),"-",SUBSTRING(max(periodo), 5, 2),"-01")) ULTIMOPAGO_MES
                , SUBSTRING(max(periodo), 1, 4) ULTIMOPAGO_YEAR
                , IFNULL(GROUP_CONCAT(DISTINCT KMC.name SEPARATOR ' -\n') ,'') AS CONF
            from kapps_db.kapps k left join kapps_db.pagos kp on kp.kapp_id=k.id and kp.estado=1
            left join kapps_db.accounts ka on ka.kapp_id=k.id and ka.estado=1
            LEFT JOIN kapps_db.kapps_modules KM ON KM.kapp_id = k.id
            LEFT JOIN kapps_db.kapps_modules_cat KMC ON KMC.id = KM.module_id """
    params = []
    if id_kapp:
       sql+="where k.id=%s "
       params.append(id_kapp)
    sql+=" group by k.id, k.clave, k.name, k.fecha_cobro, state, licencias, dias_vencimiento order by state asc"
    cursor.execute(sql, params)
    kapps_info, columnas  = cursor.fetchall(), cursor.column_names
    cursor.close()
    return kapps_info, columnas

def stats_usuarios(cursor, kapp_id=None):
    """Usuarios activos de las KAPPs activas (listón) y, con kapp_id, las cuentas activas de esa KAPP (su fila)."""
    cursor.execute("""select count(*) n from kapps_db.accounts a
                        join kapps_db.kapps k on k.id=a.kapp_id and k.state='ACTIVE' where a.estado=1""")
    datos = {"usuarios": cursor.fetchone()["n"]}
    if kapp_id is not None:
        cursor.execute("select count(*) n from kapps_db.accounts where estado=1 and kapp_id=%s", [kapp_id])
        datos.update(kapp_id=kapp_id, cuentas_kapp=cursor.fetchone()["n"])
    return datos


def licencias_libres(cursor, kapp_id):
    """Licencias de la KAPP menos sus usuarios activos (0 si la KAPP no existe)."""
    cursor.execute("""select ifnull(licencias,0) - (select count(*) from kapps_db.accounts where kapp_id=k.id and estado=1) libres
                        from kapps_db.kapps k where k.id=%s""", [kapp_id])
    fila = cursor.fetchone()
    return fila["libres"] if fila else 0


@kapps_admin.route("/home/", methods=["GET", "POST"])
def home():
    if "token" in session:
        mysqlConn = DBConn()
        cursor = mysqlConn.cursor(dictionary=True)
        cursor.execute('SET lc_time_names = "es_ES"')
        kapps_info, columnas = datos_kapp() 
        kapps_morosas = len(['x' for kapp in kapps_info if kapp['DIAS ATRASO']>=0])


        # ESTADÍSTICAS (listón de la lista de KAPPs)
        usuarios_activos = stats_usuarios(cursor)["usuarios"]
        stats = {
            "total": len(kapps_info),
            "activas": sum(1 for k in kapps_info if k["ESTADO"] == "ACTIVE"),
            "suspendidas": sum(1 for k in kapps_info if k["ESTADO"] == "BLOCKED"),
            "vencidas": sum(1 for k in kapps_info if k["ESTADO"] != "INACTIVE" and k["DIAS ATRASO"] >= 1),
            "usuarios": usuarios_activos,
        }

        # KAPP INFO
        cursor.execute(
            """select a.name name, a.username 
            from kapps_db.accounts a where a.id = %s""",
            [session["id"]],
        )
        account = cursor.fetchone()
        session["ambiente"] = "PRODUCCION"
        session["clave"] = 'ADMIN' # CODIGO DISTINGUE LA KAPP
        session["username"] = account["username"]
        
        # TICKETS DE SOPORTE: lo primero que se ve al entrar (los abiertos, los más antiguos primero)
        try:
            tickets = soporte_admin.lista(cursor, "abiertos", limite=50)
            tickets_resumen = soporte_admin.resumen(cursor)
        except mysql.connector.Error:  # falta correr el SQL de soporte: Admin sigue funcionando
            tickets, tickets_resumen = None, None

        return render_template(
            "home.html"
            , kapps_info=kapps_info
            , kapps_morosas=kapps_morosas
            , columnas = columnas
            , stats = stats
            , tickets = tickets
            , tickets_resumen = tickets_resumen
            , estados_ticket = soporte_admin.ESTADOS
        )
    else:
        return klogin.klogout(msg="Sesión Caducada!")

@kapps_admin.route("/kappconf", methods=["GET", "POST"])
def kappconf():
    id_kapp = request.form.get("kapp_id")
    kapps_info, columnas = datos_kapp(id_kapp)
    
    mysqlConn = DBConn()
    cursor = mysqlConn.cursor(dictionary=True)
    cursor.execute('SET lc_time_names = "es_ES"')
    cursor.execute("SET session time_zone = '-6:00'")
    
    cursor.execute(
            """SELECT ROUND(@rownum:=@rownum+1,0) numreg, kmc.id id_modulo, name, isnull(kapp_id) estado, description 
            FROM kapps_db.kapps_modules_cat kmc 
            left join kapps_db.kapps_modules km on km.module_id=kmc.id and km.kapp_id=%s
            , (SELECT @rownum:=-1) r
            where type='MAIN' and active=1
            order by kmc.id asc""",
            (
                id_kapp,
            ),
        )
    kapps_modules = cursor.fetchall()
    
    cursor.execute("""SELECT txpc.id catalog_id, txp.id param_id, km.kapp_id, txpc.category, txpc.module_id id_modulo, txpc.nombre, txpc.descripcion, txpc.html_type, txpc.html_additional
	, IFNULL(txp.valor,txpc.default_value) valor
                    FROM kapps_db.kapps_modules_cat kmc 
                        inner join kapps_db.kapps_modules km on km.module_id=kmc.id and km.kapp_id=%s
                        left join kapps_db.tx_params_cat txpc on txpc.module_id= km.module_id
                        left join kapps_db.tx_params txp on txp.tx_params_cat_id=txpc.id and txp.kapp_id=%s
                    where type='MAIN' and active=1 and txpc.estado
                    order by txpc.id asc""",
            (
                id_kapp, id_kapp,
            ),
        )
    kapps_parameters = cursor.fetchall()
    kapps_parameters_cats = []
    [kapps_parameters_cats.append({"id_modulo":parametro['id_modulo'],"category":parametro['category']}) for parametro in kapps_parameters if {"id_modulo":parametro['id_modulo'],"category":parametro['category']} not in kapps_parameters_cats]
    
    cursor.execute("""
                select * from 
                   (SELECT ctz.id id, ctz_base.field_name system_field_name
                        , ctz.field_name field_name
                        , screen_name
                        , ctz.id_module_screen
                        , case when id_ctz_base is not null then ctz_ft2.tag else ctz_ft.tag end tag
                        , case when id_ctz_base is not null then ctz_ft2.id else ctz_ft.id end html_type_id
                        , name module_name
                        , 1 is_customizable
                        , ctz.is_active
                        , ifnull(ctz_base.id,Null) id_ctz_base
                        from ctz left join ctz_base 
                                        on ctz.id_ctz_base=ctz_base.id
                                    left join ctz_module_screens on ctz.id_module_screen=ctz_module_screens.id
                                    left join ctz_ft on ctz.id_field_type = ctz_ft.id 
                                    left join ctz_ft ctz_ft2 on ctz_base.id_field_type = ctz_ft2.id
                                    left join kapps_db.kapps_modules km on km.kapp_id = id_kapp and km.module_id = ctz_module_screens.id_module_cat
                                    left join kapps_db.kapps_modules_cat kmc on  km.module_id=kmc.id
                        where ctz.id_kapp=%s
                    union all
                    SELECT 0 id, ctz.field_name system_field_name
                        , ctz.field_name
                        , screen_name
                        , ctz.id_module_screen
                        , ctz_ft.tag 
                        , ctz_ft.id
                        , name module_name
                        , is_customizable
                        , ctz.is_active
                        , ctz.id id_ctz_base 
                        from ctz_base ctz
                                    left join ctz_module_screens on ctz.id_module_screen=ctz_module_screens.id
                                    left join ctz_ft on ctz.id_field_type = ctz_ft.id
                                    left join kapps_db.kapps_modules km on km.kapp_id=%s and km.module_id = ctz_module_screens.id_module_cat
                                    left join kapps_db.kapps_modules_cat kmc on  km.module_id=kmc.id
                        where ctz.id not in (select id_ctz_base from ctz where id_kapp=%s and id_ctz_base is not null)
                        ) t
                        order by screen_name, is_active desc, -id_ctz_base desc, id asc, system_field_name asc
                   """,
            (
                id_kapp, id_kapp,id_kapp
            ),
        )
    kapps_modules_fields = cursor.fetchall()
    kapps_modules_screens = []
    [kapps_modules_screens.append({"module_name":parametro['module_name'], "screen_name":parametro['screen_name'],"id_module_screen":parametro['id_module_screen']}) for parametro in kapps_modules_fields if {"module_name":parametro['module_name'], "screen_name":parametro['screen_name'], "id_module_screen":parametro['id_module_screen']} not in kapps_modules_screens]
    
    cursor.execute("""select id, html_type from ctz_ft where state=1""")
    html_types = cursor.fetchall()


    return render_template(
        "home.html"
        , kapps_info=kapps_info
        , columnas = columnas
        , kapps_morosas = 0
        , detalle = True
        , kapps_modules = kapps_modules
        , kapps_parameters = kapps_parameters
        , kapps_parameters_cats = kapps_parameters_cats
        , kapps_modules_fields = kapps_modules_fields
        , kapps_modules_screens = kapps_modules_screens
        , html_types=html_types
        )


@kapps_admin.route("/crud_kapp", methods=["POST","GET"])
def crud_kapp():
    result, reason, data = 'failed','No Action Specified', None
    mysqlConn = DBConn()
    cursor = mysqlConn.cursor(dictionary=True)
    cursor.execute('SET lc_time_names = "es_ES"')
    cursor.execute("SET session time_zone = '-6:00'")
      
    accion = request.json["accion"]

    if accion  == "0":  # ACTUALIZA KAPP
        cursor.execute(
            "update kapps_db.kapps set name=%s, state=%s, licencias=%s, fecha_cobro=%s, dias_vencimiento=%s where id=%s",
            (
                request.json["nombre"],
                request.json["estado"],
                request.json["licencias"],
                request.json["fecha_cobro"],
                request.json["vencimiento"],
                request.json["kapp_id"],
            ),
        )
        result, reason = 'success', None
    elif accion == "1":  # DATOS ULTIMO PAGO
        cursor.execute(
            """select date_format(date_add(date_format(concat(max(periodo),'01'),'%Y%m%d'),INTERVAL 1 MONTH),'%Y%m') periodo_sugerido
                from kapps_db.pagos where kapp_id=%s and estado=1;""",
            (
               request.json["kapp_id"],
            ),
        )
        response_periodo_sugerido = cursor.fetchone()
        result, reason, data = 'success', None, {'periodo_sugerido' : response_periodo_sugerido['periodo_sugerido']}
    elif accion == "2":  # REGISTRAR PAGO
        cursor.execute(
            """ insert into kapps_db.pagos (kapp_id, monto, periodo, fecha_registro, estado, userid) values (%s,%s,%s,%s,1,%s) """,
            (
                request.json["kapp_id"], request.json["monto"] , request.json["periodo"], request.json["fecha"],session["id"],
            ),
        )
        result, reason, data = 'success', None, None
    elif accion == "3":  # DATOS PAGOS
        cursor.execute(
            """select p.id, p.kapp_id, periodo, monto, date_format(fecha_registro,'%Y %M %d') fecha_registro, case when p.estado=0 then 'Desactivo' else 'Activo' end estado
                , userid, ka.username, ka2.username username_elimina, fecha_elimina 
                from kapps_db.pagos p left join kapps_db.accounts ka on ka.id=p.userid
                left join kapps_db.accounts ka2 on ka2.id=p.userid_elimina
                where p.kapp_id=%s order by periodo desc limit 12;""",
            (
                request.json["kapp_id"],
            ),
        )
        response_pagos = cursor.fetchall()
        result, reason, data = 'success', None, {'pagos':response_pagos}
    elif accion == "4":  # ANULAR PAGOS
        cursor.execute(
            """update kapps_db.pagos set estado=0, fecha_elimina=sysdate(), userid_elimina=%s
            where id=%s""",
            (
                session["id"],
                request.json["pagoId"]
            ),
        )
        result, reason, data = 'success', None, None
    elif accion == "5":  # Configuracion LOAD
        cursor.execute(
            """SELECT kmc.id id_modulo, name, isnull(kapp_id) estado, description FROM kapps_db.kapps_modules_cat kmc 
            left join kapps_db.kapps_modules km on km.module_id=kmc.id and km.kapp_id=%s
            where type='MAIN' and active=1 and kmc.id <> 0
            order by kmc.id asc""",
            (
                request.json["kapp_id"],
            ),
        )
        response_configuracion = cursor.fetchall()
        result, reason, data = 'success', None, {'configuracion':response_configuracion}
    elif accion == "6":  # Configuracion POST
        confJson = json.loads(request.json["conf"])
        for confcat in confJson:
            cursor.execute("delete from kapps_db.kapps_modules where kapp_id=%s and module_id=%s",
            (request.json["kappId"], confcat))
            if confJson[confcat]:
                cursor.execute("insert into kapps_db.kapps_modules (kapp_id, module_id) values (%s,%s)",
                (request.json["kappId"], confcat))
    elif accion == "7":  # Agregar KAPP + usuario administrador (el correo se envía aparte: accion 10)
        datos_alta, error = nuevo_admin.validar_alta(json.loads(request.json["conf"]))
        if error:
            result, reason, data = 'error', error, None
        else:
            cursor.execute("select 1 from kapps_db.kapps where clave=%s", [datos_alta["clave"]])
            if cursor.fetchone():
                result, reason, data = 'error', 'Código de Clave ya existe', None
            else:
                try:
                    # el correo del administrador entra con Google solo si ningún otro usuario ya lo tiene así (ver _correo_google_en_uso)
                    google_ok = _correo_google_en_uso(cursor, datos_alta["usuario_email"]) is None
                    data = nuevo_admin.crear_kapp(cursor, datos_alta, os.getenv('MYSQL_PASSWORD_ENCRYPT_CHAIN'), google_ok)
                    mysqlConn.commit()
                    result, reason = 'success', None
                except Exception as e:
                    mysqlConn.rollback()
                    try:  # kapps puede ser MyISAM (no se revierte): se borra a mano lo que haya quedado
                        cursor.execute("select id from kapps_db.kapps where clave=%s", [datos_alta["clave"]])
                        for fila in cursor.fetchall():
                            nuevo_admin.deshacer_kapp(cursor, fila["id"])
                        mysqlConn.commit()
                    except mysql.connector.Error:
                        kapps_admin.logger.exception("No se pudo deshacer la KAPP incompleta")
                    kapps_admin.logger.exception("Error creando KAPP")
                    result, data = 'error', None
                    reason = str(e) if isinstance(e, RuntimeError) else 'No se pudo crear la KAPP. Intente de nuevo.'
    elif accion == "10":  # ENVIAR CORREO CON ACCESO AL ADMINISTRADOR DE LA KAPP NUEVA
        # El destinatario sale de la base (no del navegador) y solo se envía si usuario y contraseña temporal coinciden.
        cursor.execute(
            """select a.name, a.email, k.name kapp_nombre, k.clave
               from kapps_db.accounts a join kapps_db.kapps k on k.id=a.kapp_id
               where a.kapp_id=%s and a.username=%s and a.password_reset=1
                 and aes_decrypt(a.password2,UNHEX(SHA2(%s,512)))=%s""",
            (request.json.get("kapp_id"), request.json.get("username"), os.getenv('MYSQL_PASSWORD_ENCRYPT_CHAIN'),
             request.json.get("password")))
        admin = cursor.fetchone()
        if not admin:
            result, reason, data = 'error', 'No se encontró el usuario administrador de la KAPP', None
        else:
            try:
                nuevo_admin.enviar_correo_acceso(admin["email"], admin["name"].title(), admin["kapp_nombre"], admin["clave"],
                                                 request.json["username"], request.json["password"])
                result, reason, data = 'success', None, {'email': admin["email"]}
            except Exception:
                kapps_admin.logger.exception("Error enviando correo de acceso")
                result, reason, data = 'error', 'No se pudo enviar el correo', {'email': admin["email"]}
    elif accion == "8":  # DATOS USUARIOS
        cursor.execute(
            """SELECT a.id, username, name, lastname, email, ifnull(phone1,'') phone1, ifnull(phone2,'') phone2
                    , nivel, estado, bloqueo, round(vigencia/60) vigencia, date_format(fecha_creacion,'%Y-%m-%d') fecha_creacion
                    , ifnull(al.ultimo_request,'') ultimo_request
                    , google_login, google_sub is not null google_vinculado
                    , ifnull(date_format(fecha_nacimiento,'%Y-%m-%d'),'') fecha_nacimiento
                    , (fecha_nacimiento is not null and ifnull(politica_version,'')=%s) registro_completo
                    , ifnull(unix_timestamp(f.actualizado),0) foto_v
                FROM kapps_db.accounts a
                    LEFT JOIN kapps_db.accounts_log al on al.id_account=a.id
                    LEFT JOIN kapps_db.accounts_foto f on f.id_account=a.id
                where kapp_id =%s
                order by (estado=1) desc, estado desc, username""",
            (
                POLITICA_VERSION,
                request.json["kapp_id"],
            ),
        )
        response_usuarios = cursor.fetchall()
        result, reason, data = 'success', None, {'usuarios':response_usuarios}
    elif accion == "9":  # ANULAR SESION DE USUARIO
        cursor.execute("delete from kapps_db.accounts_log where id_account=%s", [request.json["usuarioId"]])
        result, reason, data = 'success', None, None
    elif accion == "11":  # ACTUALIZA USUARIO (usuario y contraseña no se editan aquí)
        u = request.json
        limites = {"name": 30, "lastname": 30, "email": 100, "phone1": 17, "phone2": 17}  # largo de cada columna
        textos = {c: str(u.get(c) or "").strip() for c in limites}
        try:
            nivel, estado, bloqueo, vigencia = int(u["nivel"]), int(u["estado"]), int(u["bloqueo"]), int(u["vigencia"])
            google_login = 0 if str(u.get("google_login", 1)) == "0" else 1  # puede ingresar a TX con Google
        except (KeyError, TypeError, ValueError):
            nivel = None
        cursor.execute("select estado from kapps_db.accounts where id=%s and kapp_id=%s", (u.get("usuarioId"), u.get("kapp_id")))
        actual = cursor.fetchone()
        # fecha de nacimiento: la registra el usuario; aquí solo se corrige. Vacía = se le volverá a pedir al entrar.
        texto_nac = str(u.get("fecha_nacimiento") or "").strip()
        nacimiento = _leer_fecha(texto_nac) if texto_nac else None
        if not actual:
            result, reason = 'error', 'Usuario no encontrado en esta KAPP'
        elif texto_nac and (nacimiento is None or _edad(nacimiento) < EDAD_MINIMA):
            result, reason = 'error', 'Fecha de nacimiento inválida: debe ser de una persona mayor de 18 años.'
        elif nivel is not None and google_login and _correo_google_en_uso(cursor, textos["email"], u.get("usuarioId")):
            result, reason = 'error', ('El correo ya entra con Google en otro usuario (KAPP %s). Un correo de Google solo puede '
                                       'pertenecer a un usuario: desmarque «Ingreso con Google» o use otro correo.'
                                       % _correo_google_en_uso(cursor, textos["email"], u.get("usuarioId")))
        elif (nivel not in (1, 2, 3) or estado not in (0, 1, 2) or bloqueo not in (0, 1) or not 1 <= vigencia <= 100000
                or not textos["name"] or not textos["lastname"] or "@" not in textos["email"]
                or any(len(textos[c]) > limites[c] for c in limites)):
            result, reason = 'error', 'Datos de usuario inválidos'
        elif estado == 1 and actual["estado"] != 1 and licencias_libres(cursor, u.get("kapp_id")) < 1:
            # solo al pasar a Activo: editar a quien ya estaba activo no se bloquea aunque la KAPP esté al tope
            result, reason = 'error', 'La KAPP ya usa todas sus licencias. Desactive otro usuario o aumente las licencias.'
        else:
            # al cambiar el correo o quitar el permiso se borra la cuenta de Google vinculada
            cursor.execute(
                """update kapps_db.accounts set google_sub=NULL
                    where id=%s and kapp_id=%s and (lower(email)<>lower(%s) or %s=0)""",
                (u.get("usuarioId"), u.get("kapp_id"), textos["email"], google_login),
            )
            cursor.execute("update kapps_db.accounts set apple_sub=NULL where id=%s and kapp_id=%s and lower(email)<>lower(%s)",
                           (u.get("usuarioId"), u.get("kapp_id"), textos["email"]))
            cursor.execute(
                """update kapps_db.accounts set name=%s, lastname=%s, email=%s, phone1=%s, phone2=%s
                        , nivel=%s, estado=%s, bloqueo=%s, vigencia=%s, google_login=%s
                    where id=%s and kapp_id=%s""",
                (textos["name"], textos["lastname"], textos["email"], textos["phone1"] or None, textos["phone2"] or None,
                 nivel, estado, bloqueo, vigencia * 60, google_login, u.get("usuarioId"), u.get("kapp_id")),
            )
            if "fecha_nacimiento" in u:
                cursor.execute("update kapps_db.accounts set fecha_nacimiento=%s where id=%s and kapp_id=%s",
                               (nacimiento, u.get("usuarioId"), u.get("kapp_id")))
            result, reason, data = 'success', None, stats_usuarios(cursor, u.get("kapp_id"))
    elif accion == "12":  # AGREGAR USUARIO A UNA KAPP + correo de bienvenida con su acceso
        nuevo, error = nuevo_admin.validar_usuario(request.json)
        cursor.execute("select name, clave from kapps_db.kapps where id=%s", [request.json.get("kapp_id")])
        kapp = cursor.fetchone()
        if error or not kapp:
            result, reason = 'error', error or 'KAPP no encontrada'
        elif licencias_libres(cursor, request.json["kapp_id"]) < 1:
            result, reason = 'error', 'La KAPP ya usa todas sus licencias. Desactive otro usuario o aumente las licencias.'
        elif str(request.json.get("google_login", 1)) != "0" and _correo_google_en_uso(cursor, nuevo["email"]):
            result, reason = 'error', ('El correo ya entra con Google en otro usuario (KAPP %s). Desmarque «Puede entrar con Google» '
                                       'o use otro correo.' % _correo_google_en_uso(cursor, nuevo["email"]))
        else:
            username = nuevo_admin.generar_username(cursor, nuevo["name"], nuevo["lastname"])
            password = nuevo_admin.generar_password()
            # mismo cifrado que usa TX; password_reset=1 marca la contraseña como temporal
            cursor.execute(
                """insert into kapps_db.accounts (username, email, name, lastname, kapp_id, nivel, estado, bloqueo, vigencia, password_reset, google_login, password2)
                   values (%s,%s,%s,%s,%s,%s,1,0,1200,1,%s,aes_encrypt(%s,UNHEX(SHA2(%s,512))))""",
                (username, nuevo["email"], nuevo["name"].lower(), nuevo["lastname"].lower(), request.json["kapp_id"],
                 nuevo["nivel"], 0 if str(request.json.get("google_login", 1)) == "0" else 1, password, os.getenv('MYSQL_PASSWORD_ENCRYPT_CHAIN')))
            try:
                nuevo_admin.enviar_correo_acceso(nuevo["email"], nuevo["name"].title(), kapp["name"], kapp["clave"],
                                                 username, password, es_admin=False)
                result, reason = 'success', None
                data = dict(stats_usuarios(cursor, request.json["kapp_id"]), username=username, email=nuevo["email"])
            except Exception:
                mysqlConn.rollback()  # sin correo nadie conoce la contraseña: no se deja el usuario creado
                kapps_admin.logger.exception("Error enviando correo de bienvenida")
                result, reason = 'error', 'No se pudo enviar el correo; el usuario no fue creado. Intente de nuevo.'

    mysqlConn.commit()
    cursor.close()
    return {'result' : result, 'reason' : reason, 'data' : data}


@kapps_admin.route("/crud_campo", methods=["POST","GET"])
def crud_campo():
    result, reason, data = 'failed','No Action Specified', None
    mysqlConn = DBConn()
    cursor = mysqlConn.cursor(dictionary=True)
    cursor.execute('SET lc_time_names = "es_ES"')
    cursor.execute("SET session time_zone = '-6:00'")
      
    accion = request.json["accion"]
    if accion  == "0":  # ACTUALIZA CAMPO
        ids = request.json["info"].split("-")  # id 0 = ctz_id, 1 = ctz_base, 2 = id_module_screen, 3 = id_kapp
        nombre, activo = request.json["field_name"], request.json["is_active"]
        sql = None
        if ids[0] == "0" and ids[1] != "0":
            sql = ("insert into ctz (id_kapp, id_module_screen, field_name, id_ctz_base, is_active) values (%s,%s,%s,%s,%s)",
                   (ids[3], ids[2], nombre, ids[1], activo))
        if ids[0] != "0":
            sql = ("update ctz set field_name=%s, is_active=%s where id=%s", (nombre, activo, ids[0]))
        if ids[0] == "0" and ids[1] == "0":  # campo nuevo
            sql = ("insert into ctz (id_kapp, id_module_screen, field_name, is_active, id_field_type) values (%s,%s,%s,%s,%s)",
                   (ids[3], ids[2], nombre, activo, request.json["selected_html_type"]))
        cursor.execute(*sql)
        result, reason = 'success', None
    elif accion == "1":  # LOAD OPCION A CAMPO 
        id_campo = request.json["id_campo"]
        cursor.execute("select * from ctz_fto where id_ctz=%s", [id_campo])
        opciones = cursor.fetchall()
        result, reason, data = 'success', None, opciones
    elif accion == "2":  # ADD OPCION A CAMPO 
        id_campo = request.json["id_campo"]
        new_option = request.json["new_option"]
        cursor.execute(
            "insert into ctz_fto (id_ctz, value, is_active) values (%s,%s,%s)",
            [id_campo, new_option, 1],
        )
        result, reason, data = 'success', None, None
    elif accion == "3":  # UPDATE OPCION A CAMPO 
        id_campo = request.json["id_campo"]
        option_new_value = request.json["option_new_value"]
        is_active = request.json["is_active"]
        cursor.execute(
            "update ctz_fto set value=%s, is_active=%s where id=%s",
            [option_new_value, is_active, id_campo],
        )
        result, reason, data = 'success', None, None
    mysqlConn.commit()
    cursor.close()
    return {'result' : result, 'reason' : reason, 'data' : data}



@kapps_admin.route("/crud_parametro", methods=["POST","GET"])
def crud_parameter():
    result, reason, data = 'failed','No Action Specified', None
    success = False
    mysql = DBConn()
    cursor = mysql.cursor(dictionary=True)
    cursor.execute('SET lc_time_names = "es_ES"')
    cursor.execute("SET session time_zone = '-6:00'")
    accion = request.json["accion"]
    if accion  == "0":  # ACTUALIZA PARAMETRO
        ids = request.json["id_parametro"].split("-")  # id 0 = id_kapp, id 1 = id_parametro
        id_kapp = ids[0]
        id_parametro = ids[1]
        new_parameter_value = request.json["new_parameter_value"]
        cursor.execute("select nombre from kapps_db.tx_params_cat where id=%s", [id_parametro])
        categoria = cursor.fetchone() or {}
        if categoria.get("nombre") == "correo_contacto_password" and new_parameter_value:
            try:  # la contraseña de correo de la KAPP se guarda cifrada (TX acepta también las antiguas en texto plano)
                new_parameter_value = saas_correo_config.proteger(new_parameter_value)
            except saas_correo_config.SinLlave as e:
                cursor.close()
                return {'success': False, 'reason': 'No se guardó la contraseña: %s' % e, 'data': None}
        cursor.execute("select 1 from kapps_db.tx_params where kapp_id=%s and tx_params_cat_id=%s", (id_kapp, id_parametro))
        if cursor.fetchone():
            cursor.execute("update kapps_db.tx_params set valor=%s where kapp_id=%s and tx_params_cat_id=%s",
                           (new_parameter_value, id_kapp, id_parametro))
        else:
            cursor.execute("insert into kapps_db.tx_params (kapp_id, tx_params_cat_id, valor) values (%s,%s,%s)",
                           (id_kapp, id_parametro, new_parameter_value))
        success, reason, data = True, 'Parametero Actualizado', None
    mysql.commit()
    cursor.close()
    return {'success' : success, 'reason' : reason, 'data' : data}



# ---------------------------------------------------------------------------------------------------------------
# TICKETS DE SOPORTE (soporte_admin.py): los crean los usuarios en TX; aquí se responden y se les cambia el estado.
# ---------------------------------------------------------------------------------------------------------------
@kapps_admin.context_processor
def tickets_por_recibir():
    """Globito del botón Tickets de la barra: los que nadie ha abierto todavía."""
    if "token" not in session or "id" not in session:
        return {"tickets_nuevos": 0}
    try:
        conn = DBConn()
        cur = conn.cursor()
        cur.execute("select count(*) from kapps_db.soporte_tickets where estado='enviado'")
        n = cur.fetchone()[0]
        cur.close()
        conn.close()
    except mysql.connector.Error:
        n = 0
    return {"tickets_nuevos": int(n or 0)}


@kapps_admin.route("/tickets")
def tickets():
    if "token" not in session:
        return klogin.klogout(msg="Sesión Caducada!")
    estado = request.args.get("estado", "abiertos")
    estado = estado if estado in soporte_admin.ESTADOS or estado in ("abiertos", "todos") else "abiertos"
    kapp_id = request.args.get("kapp", type=int)
    modulo_id = request.args.get("modulo", type=int)
    conn = DBConn()
    cur = conn.cursor(dictionary=True)
    lista = soporte_admin.lista(cur, estado, kapp_id=kapp_id, modulo_id=modulo_id)
    resumen = soporte_admin.resumen(cur)
    cur.execute("select distinct k.id, k.name, k.clave from kapps_db.kapps k join kapps_db.soporte_tickets t on t.kapp_id=k.id order by k.name")
    kapps = cur.fetchall()
    cur.close()
    conn.close()
    return render_template("tickets.html", tickets=lista, resumen=resumen, estados=soporte_admin.ESTADOS, f_estado=estado,
                           f_kapp=kapp_id, f_modulo=modulo_id, kapps=kapps, modulos=soporte_admin.NOMBRES_MODULO)


@kapps_admin.route("/tickets/<int:tid>", methods=["GET", "POST"])
def ticket(tid):
    if "token" not in session:
        return klogin.klogout(msg="Sesión Caducada!")
    conn = DBConn()
    cur = conn.cursor(dictionary=True)
    try:
        t = soporte_admin.ticket(cur, tid)
        if not t:
            return render_template("no_dato.html", mensaje="Ticket no encontrado"), 404
        error, aviso = "", ""
        if request.method == "POST":
            try:
                visible, mensaje = soporte_admin.atender(cur, t, session["id"], request.form.get("estado", t["estado"]),
                                                         request.form.get("texto"), bool(request.form.get("interno")))
                conn.commit()
            except ValueError as e:
                conn.rollback()
                error = str(e)
            else:
                if visible:
                    soporte_admin.avisar_usuario(t, request.form.get("estado", t["estado"]), mensaje)
                return redirect(url_for("ticket", tid=tid, ok=1))
        elif soporte_admin.marcar_recibido(cur, t, session["id"]):
            conn.commit()
            soporte_admin.avisar_usuario(t, "recibido", "")
            t = soporte_admin.ticket(cur, tid)
            aviso = "Ticket marcado como recibido: se le avisó al usuario."
        return render_template("ticket.html", t=t, estados=soporte_admin.ESTADOS, error=error,
                               aviso=aviso or ("Guardado." if request.args.get("ok") else ""))
    finally:
        cur.close()
        conn.close()


@kapps_admin.route("/tickets/<int:tid>/captura")
def ticket_captura(tid):
    if "token" not in session:
        abort(401)
    conn = DBConn()
    cur = conn.cursor(dictionary=True)
    fila = soporte_admin.captura(cur, tid)
    cur.close()
    conn.close()
    if not fila:
        abort(404)
    resp = make_response(fila[1])
    resp.headers["Content-Type"] = fila[0]
    resp.headers["Cache-Control"] = "private, max-age=86400"
    return resp


@kapps_admin.route("/logout")
def logout():
    return klogin.klogout(msg="")


# SEGURIDAD: rechaza POST originados en otro sitio (CSRF)
@kapps_admin.before_request
def check_origin():
    if request.method == "POST":
        origin = request.headers.get("Origin")
        if origin and urlsplit(origin).netloc != request.host:
            return "Origen no permitido", 403


@kapps_admin.before_request
def csp_nonce():
    g.csp_nonce = secrets.token_urlsafe(16)


@kapps_admin.context_processor
def inject_csp_nonce():
    return {"csp_nonce": getattr(g, "csp_nonce", "")}


@kapps_admin.context_processor
def tx_ambiente_actual():
    """Ambiente para la banda de aviso (_banda_ambiente.html, igual que en TX): pruebas si los esquemas no son tx y kapps_db."""
    return {"tx_es_produccion": esquemas.ES_PRODUCCION, "tx_ambiente": esquemas.AMBIENTE,
            "tx_esquema": esquemas.ESQUEMA_DATOS + " · " + esquemas.KAPPS_DB}


@kapps_admin.after_request
def security_headers(resp):
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("X-Frame-Options", "DENY")
    resp.headers.setdefault("Referrer-Policy", "same-origin")
    resp.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    if request.endpoint != "static":
        resp.headers["Cache-Control"] = "no-store"
        # Scripts inline solo con nonce; estilos inline permitidos (atributos style en las plantillas)
        resp.headers["Content-Security-Policy"] = (
            "default-src 'self'; "
            f"script-src 'self' 'nonce-{getattr(g, 'csp_nonce', '')}'; "
            "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
            "font-src 'self' https://fonts.gstatic.com; "
            "img-src 'self' data:; connect-src 'self'; object-src 'none'; "
            "base-uri 'self'; form-action 'self'; frame-ancestors 'none'"
        )
    return resp


# CADA VEZ QUE SE LLAME A ALGUNA DEF
@kapps_admin.before_request
def before_request_func():
    #print(":::::-BEFORE REQUEST FUNC-:::::")
    #print("app_tx Kapp ID: '"+kapps_admin.config["application_id"] + "'")
    #print("root: " + request.path.lstrip("/"))
    #print(session,request,request.endpoint)
    #print(request.form)
    if "token" in session:
        #print("con token")
        if request.endpoint != "logout" and request.endpoint != "login":
            mysqlConn=DBConn()
            cursor = mysqlConn.cursor()
            cursor.execute("SET session time_zone = '-6:00'")
            cursor.execute(
                "select timestampdiff(second,ultimo_request,sysdate()) duracion_session, ac.vigencia, token \
                from kapps_db.accounts_log log left join kapps_db.accounts ac on ac.id=log.id_account \
                where id_account=%s and ac.bloqueo=0",
                [session["id"]],
            )
            resultado=cursor.fetchone()
            resultado = dict(zip(cursor.column_names, resultado)) if cursor.rowcount >= 0 else None
            if resultado is not None:
                if (
                    session["token"] == resultado["token"]
                    and resultado["duracion_session"] <= resultado["vigencia"]
                ):
                    # print("SESION Y TOKEN OK")
                    cursor.execute(
                        "update kapps_db.accounts_log set ultimo_request=sysdate() where id_account=%s",
                        [session["id"]],
                    )
                    mysqlConn.commit()
                    cursor.close()
                    # EDAD Y PRIVACIDAD: sin fecha de nacimiento (18+) o sin aceptar la política vigente, solo /bienvenida
                    if "pendiente_legal" not in session:
                        _cargar_perfil(session["id"])
                    if session.get("pendiente_legal") and request.endpoint not in ("bienvenida", "static", "logout"):
                        return redirect(url_for("bienvenida"))
                elif (
                    session["token"] == resultado["token"]
                    and resultado["duracion_session"] > resultado["vigencia"]
                ):
                    # print("SESION CADUCADA")
                    cursor.close()
                    return klogin.klogout(msg="Sesión Caducada!")
                elif (
                    session["token"] != resultado["token"]
                    and resultado["duracion_session"] <= resultado["vigencia"]
                ):
                    # print("Acceso Denegado. Solo es posible una sesión por Usuario.")
                    session.pop("id", None)
                    cursor.close()
                    return klogin.klogout(
                        msg="Acceso Denegado. Solo es posible una sesión por Usuario.",
                    )
                elif (
                    session["token"] != resultado["token"]
                    and resultado["duracion_session"] > resultado["vigencia"]
                ):
                    # print("SESION ANTERIOR INVALIDA. INGRESO AUTORIZADO CON NUEVO TOKEN")
                    cursor.execute(
                        "delete from kapps_db.accounts_log where id_account=%s",
                        [session["id"]],
                    )
                    cursor.execute(
                        "insert into kapps_db.accounts_log (token,id_account,ultimo_request) values (%s,%s,sysdate())",
                        (session["token"], session["id"]),
                    )
                    mysql.connection.commit()
                    cursor.close()
            else:  # USUARIO NO EN LA BASE DE LOGS
                # print("sin token 1")
                cursor.close()
                return klogin.klogout(msg="Sesión Inválida")
    else:
        #print("sin token 2****")
        # print(request.method)
        # print(request.environ)
        # print("**"+str(request.routing_exception)+"**")
        # print(request.headers)
        # print(request.full_path)
        # print(request.host_url)
        # print(request.path)
        #print(request.endpoint)
        #print(request.form)
        # Solo el login es público para POST; cualquier otro POST requiere sesión
        if request.method == "POST" and request.endpoint == "login":
            return None
        if (
            request.endpoint != "logout"
            and request.endpoint != "login"
            and request.endpoint != "static"
            and request.method != "GET"
        ):
            return render_template(
                "no_dato.html", mensaje="Sesión Caducada. Vuela a iniciar Sesión."
            )
        elif (
            str(request.routing_exception)
            == "405 Method Not Allowed: The method is not allowed for the requested URL."
        ):
            return render_template("login.html", msg="")
        elif request.endpoint == "static":
            return None
        else:
            kapps_admin.config["application_id"]="-"
            url_code = request.path.lstrip("/").upper()
            kapp_id = klogin.checkDomain(url_code)
            kapp_id = kapp_id if kapp_id else "-"
            return klogin.klogin(kapps_admin.config["application_id"], url_code=url_code, kapp_id=kapp_id)


# MAPEO DE PRODUCTOS PARLEVEL <-> KAPPS
# Los productos son elementos con id_module_cat = 3 (INVENTARIO); sus datos están en
# elementos_datos según ctz (pantalla 1 = PRODUCTO). El nombre es ctz.id_ctz_base = 1.
PARLEVEL_MODULO_INVENTARIO, PARLEVEL_PANTALLA_PRODUCTO, PARLEVEL_CAMPO_NOMBRE = 3, 1, 1

def _parlevel_productos(cursor, kapp_id):
    cursor.execute(
        """SELECT e.id,
                  MAX(IF(ctz.id_ctz_base=%s, ed.valor, NULL)) nombre,
                  GROUP_CONCAT(IF(ctz.id_ctz_base=%s, NULL,
                                  CONCAT(ctz.field_name, ': ', IF(ctz.id_field_type=6, fto.value, ed.valor)))
                               ORDER BY IFNULL(ctz.id_ctz_base,15000), ctz.id SEPARATOR ' | ') propiedades
           FROM elementos e
                JOIN elementos_datos ed ON ed.id_elemento=e.id
                JOIN ctz ON ctz.id=ed.id_ctz AND ctz.id_kapp=e.id_kapp
                            AND ctz.id_module_screen=%s AND ctz.is_active=1
                LEFT JOIN ctz_fto fto ON ctz.id_field_type=6 AND fto.id=ed.valor
           WHERE e.id_kapp=%s AND e.id_module_cat=%s
           GROUP BY e.id
           ORDER BY nombre""",
        [PARLEVEL_CAMPO_NOMBRE, PARLEVEL_CAMPO_NOMBRE, PARLEVEL_PANTALLA_PRODUCTO, kapp_id, PARLEVEL_MODULO_INVENTARIO],
    )
    return cursor.fetchall()


@kapps_admin.route("/parlevel", methods=["POST"])
def parlevel():
    try:
        kapp_id = int(request.form.get("kapp_id", ""))
    except ValueError:
        return render_template("no_dato.html", mensaje="KAPP no válida"), 400
    mysqlConn = DBConn()
    cursor = mysqlConn.cursor(dictionary=True)
    cursor.execute("select id, name, clave from kapps_db.kapps where id=%s", [kapp_id])
    kapp = cursor.fetchone()
    if not kapp:
        cursor.close(); mysqlConn.close()
        return render_template("no_dato.html", mensaje="KAPP no encontrada"), 404
    productos = _parlevel_productos(cursor, kapp_id)
    cursor.execute(
        "select id, producto_id, parlevel_nombre from parlevel_productos_map where kapp_id=%s and estado=1 order by parlevel_nombre",
        [kapp_id],
    )
    mapeos = {}
    for m in cursor.fetchall():
        mapeos.setdefault(m["producto_id"], []).append(m)
    cursor.close(); mysqlConn.close()
    return render_template("parlevel.html", kapp=kapp, productos=productos, mapeos=mapeos)


@kapps_admin.route("/crud_parlevel", methods=["POST"])
def crud_parlevel():
    datos = request.get_json(silent=True) or {}
    try:
        kapp_id = int(datos.get("kapp_id"))
        accion = datos.get("accion")
        mysqlConn = DBConn()
    except (TypeError, ValueError):
        return {"result": "error", "reason": "Datos inválidos"}, 400
    cursor = mysqlConn.cursor(dictionary=True)
    try:
        if accion == "add":
            producto_id = int(datos.get("producto_id"))
            nombre = str(datos.get("nombre", "")).strip()
            if not 1 <= len(nombre) <= 150:
                return {"result": "error", "reason": "El nombre debe tener entre 1 y 150 caracteres"}
            # el producto debe ser de esta KAPP y ser un producto (no un lote)
            cursor.execute(
                """select 1 from elementos e
                   where e.id=%s and e.id_kapp=%s and e.id_module_cat=%s
                     and exists (select 1 from elementos_datos ed join ctz on ctz.id=ed.id_ctz
                                 where ed.id_elemento=e.id and ctz.id_module_screen=%s)""",
                [producto_id, kapp_id, PARLEVEL_MODULO_INVENTARIO, PARLEVEL_PANTALLA_PRODUCTO],
            )
            if not cursor.fetchone():
                return {"result": "error", "reason": "El producto no pertenece a esta KAPP"}
            try:
                cursor.execute(
                    "insert into parlevel_productos_map (kapp_id, producto_id, parlevel_nombre, id_usuario) values (%s,%s,%s,%s)",
                    [kapp_id, producto_id, nombre, session.get("id")],
                )
            except mysql.connector.errors.IntegrityError:
                return {"result": "error", "reason": "Ese nombre de PARLEVEL ya está asignado a un producto de esta KAPP"}
            new_id = cursor.lastrowid
            mysqlConn.commit()
            return {"result": "success", "data": {"id": new_id, "producto_id": producto_id, "parlevel_nombre": nombre}}
        if accion == "delete":
            cursor.execute("delete from parlevel_productos_map where id=%s and kapp_id=%s", [int(datos.get("id")), kapp_id])
            mysqlConn.commit()
            return {"result": "success"}
        return {"result": "error", "reason": "Acción no válida"}, 400
    except (TypeError, ValueError):
        return {"result": "error", "reason": "Datos inválidos"}, 400
    finally:
        cursor.close()
        mysqlConn.close()


# PLANES SAAS: planes, límites, add-ons, suscripciones, cobros y parámetros (tablas saas_* de kapps_db)
SAAS_CLAVES_LIMITE = ("usuarios", "sucursales", "barberos", "citas_dia", "qr", "correo", "whatsapp", "caja")
SAAS_CLAVES_BOOLEANAS = ("qr", "correo", "whatsapp", "caja")
SAAS_ESTADOS = ("activa", "pendiente_pago", "morosa", "cancelada_fin_periodo", "degradada")


def _leer_parametros_correo():
    """Filas correo_* de saas_parametros para saas_correo_config (la contraseña sigue cifrada; ese módulo la descifra al armar el envío)."""
    con = DBConn()
    try:
        cur = con.cursor()
        cur.execute("select clave, valor from kapps_db.saas_parametros where clave like 'correo!_%' escape '!'")
        return {c: v for c, v in cur.fetchall()}
    finally:
        con.close()


saas_correo_config.registrar_lector(_leer_parametros_correo)


class SaasError(Exception):
    """Dato inválido en una acción de Planes SaaS: el mensaje se devuelve tal cual al navegador.
    confirmar=True: lo hecho antes del error se conserva (commit en vez de rollback), p. ej. el rechazo y la alerta de reembolso."""
    confirmar = False


def _saas_entero(valor, nombre, maximo=1000000):
    try:
        n = int(str(valor).strip())
    except (TypeError, ValueError):
        raise SaasError(f"{nombre} debe ser un número entero")
    if not 0 <= n <= maximo:
        raise SaasError(f"{nombre} debe estar entre 0 y {maximo}")
    return n


def _saas_decimal(valor, nombre):
    try:
        d = Decimal(str(valor).strip().replace(",", "."))
    except (InvalidOperation, AttributeError):
        raise SaasError(f"{nombre} debe ser un número")
    if not d.is_finite() or d < 0 or d > Decimal("99999999.99"):
        raise SaasError(f"{nombre} debe ser mayor o igual a 0")
    return d.quantize(Decimal("0.01"))


def _saas_bit(valor):
    return 1 if str(valor).strip().lower() in ("1", "true", "si", "sí", "on") else 0


def _saas_plan(cur, plan_id):
    cur.execute("select id, codigo, nombre from kapps_db.saas_planes where id=%s", [_saas_entero(plan_id, "Plan", 2**31 - 1)])
    plan = cur.fetchone()
    if not plan:
        raise SaasError("Plan inexistente")
    return plan


def _saas_kapp(cur, kapp_id):
    cur.execute("select id from kapps_db.kapps where id=%s", [_saas_entero(kapp_id, "KAPP", 2**31 - 1)])
    fila = cur.fetchone()
    if not fila:
        raise SaasError("KAPP inexistente")
    return fila["id"]


def _saas_suscripcion(cur, kapp_id):
    cur.execute("select id, gracia_hasta from kapps_db.saas_suscripciones where kapp_id=%s", [kapp_id])
    sus = cur.fetchone()
    if not sus:
        raise SaasError("La KAPP es Legado (no tiene plan); asígnele un plan primero")
    return sus


def _saas_resincronizar_plan(cur, plan):
    """Re-sincroniza las KAPPs cuya suscripción usa el plan (y las degradadas si el plan es Free)."""
    cur.execute("select kapp_id from kapps_db.saas_suscripciones where plan_id=%s or (estado='degradada' and %s='free')", [plan["id"], plan["codigo"]])
    for fila in cur.fetchall():
        saas_planes.sincronizar_kapp(cur, fila["kapp_id"])


def _saas_producto_onvo(cur, plan):
    """Producto de ONVO del plan: se crea una sola vez y su id queda en saas_parametros (onvo_product_<codigo>)."""
    clave = "onvo_product_" + plan["codigo"]
    cur.execute("select valor from kapps_db.saas_parametros where clave=%s", [clave])
    fila = cur.fetchone()
    if fila and fila["valor"]:
        return fila["valor"]
    producto = saas_onvo.crear_producto(plan["nombre"])
    cur.execute("insert into kapps_db.saas_parametros (clave, valor) values (%s,%s) on duplicate key update valor=values(valor)", [clave, producto])
    return producto


def _saas_guardar_plan(cur, d):  # 1
    """Guarda el plan. Si el precio es mayor que 0 y cambió (o aún no tiene precio en ONVO) y ONVO está configurado, crea el precio
    recurrente mensual en céntimos y guarda su id: los suscriptores actuales conservan el precio anterior en ONVO.
    Devuelve un aviso (texto) si no se pudo crear el precio, o None."""
    plan = _saas_plan(cur, d.get("plan_id"))
    nombre = str(d.get("nombre", "")).strip()
    descripcion = str(d.get("descripcion", "") or "").strip()
    if not 1 <= len(nombre) <= 60:
        raise SaasError("El nombre debe tener entre 1 y 60 caracteres")
    if len(descripcion) > 255:
        raise SaasError("La descripción admite hasta 255 caracteres")
    precio = _saas_decimal(d.get("precio_mensual"), "El precio")
    visible = _saas_bit(d.get("visible"))
    cur.execute("select precio_mensual, moneda, onvo_price_id from kapps_db.saas_planes where id=%s for update", [plan["id"]])
    actual = cur.fetchone()
    price_id, aviso = actual["onvo_price_id"], None
    if precio > 0 and (precio != actual["precio_mensual"] or not price_id):
        if os.getenv("ONVO_SECRET_KEY"):
            try:
                producto = _saas_producto_onvo(cur, {"codigo": plan["codigo"], "nombre": nombre})
                price_id = saas_onvo.crear_precio(producto, int((precio * 100).quantize(Decimal("1"))), actual["moneda"])
            except saas_onvo.OnvoError as e:
                raise SaasError("ONVO no aceptó crear el precio (código %s). No se guardó nada." % e.status)
        else:
            # sin ONVO no se puede crear el precio nuevo: se suelta el viejo (TX no vendería el plan a un precio y ONVO cobraría otro)
            # y el plan queda oculto hasta que se guarde de nuevo con ONVO configurado
            if price_id:
                price_id = None
                visible = 0
            aviso = ("Se guardó el precio, pero ONVO no está configurado (falta ONVO_SECRET_KEY): el plan quedó sin precio en ONVO"
                     " y oculto. Configure ONVO y guarde de nuevo para publicarlo.")
    if visible and precio > 0 and not price_id:
        raise SaasError("No se puede mostrar un plan de pago sin precio en ONVO. Configure ONVO_SECRET_KEY y guarde de nuevo.")
    cur.execute("update kapps_db.saas_planes set nombre=%s, descripcion=%s, precio_mensual=%s, onvo_price_id=%s, visible=%s, activo=%s, orden=%s where id=%s",
                [nombre, descripcion or None, precio, price_id, visible,
                 _saas_bit(d.get("activo")), _saas_entero(d.get("orden"), "El orden", 9999), plan["id"]])
    return aviso


def _saas_guardar_limites(cur, d):  # 2
    plan = _saas_plan(cur, d.get("plan_id"))
    recibidos = d.get("limites")
    if not isinstance(recibidos, dict) or set(recibidos) != set(SAAS_CLAVES_LIMITE):
        raise SaasError("Límites incompletos")
    nuevos = {}
    for clave in SAAS_CLAVES_LIMITE:
        crudo = recibidos[clave]
        if clave in SAAS_CLAVES_BOOLEANAS:
            nuevos[clave] = _saas_bit(crudo)
        elif crudo is None or str(crudo).strip() == "":
            nuevos[clave] = None  # vacío = ilimitado
        else:
            nuevos[clave] = _saas_entero(crudo, f"El límite «{clave}»")
    for clave, valor in nuevos.items():
        cur.execute("insert into kapps_db.saas_plan_limites (plan_id, clave, valor) values (%s,%s,%s) on duplicate key update valor=values(valor)",
                    [plan["id"], clave, valor])
    _saas_resincronizar_plan(cur, plan)


def _saas_guardar_addon(cur, d):  # 3
    addon_id = _saas_entero(d.get("addon_id"), "Add-on", 2**31 - 1)
    nombre = str(d.get("nombre", "")).strip()
    if not 1 <= len(nombre) <= 60:
        raise SaasError("El nombre debe tener entre 1 y 60 caracteres")
    cur.execute("update kapps_db.saas_addons set nombre=%s, precio_mensual=%s, incremento=%s, activo=%s where id=%s",
                [nombre, _saas_decimal(d.get("precio_mensual"), "El precio"), _saas_entero(d.get("incremento"), "El incremento", 1000), _saas_bit(d.get("activo")), addon_id])
    cur.execute("select 1 from kapps_db.saas_addons where id=%s", [addon_id])
    if not cur.fetchone():
        raise SaasError("Add-on inexistente")


def _saas_guardar_plan_addons(cur, d):  # 4
    plan = _saas_plan(cur, d.get("plan_id"))
    ids = d.get("addon_ids")
    if not isinstance(ids, list):
        raise SaasError("Lista de add-ons inválida")
    ids = sorted({_saas_entero(i, "Add-on", 2**31 - 1) for i in ids})
    if ids:
        cur.execute("select id from kapps_db.saas_addons where id in (%s)" % ",".join(["%s"] * len(ids)), ids)
        if len(cur.fetchall()) != len(ids):
            raise SaasError("Add-on inexistente")
    cur.execute("delete from kapps_db.saas_plan_addons where plan_id=%s", [plan["id"]])
    for i in ids:
        cur.execute("insert into kapps_db.saas_plan_addons (plan_id, addon_id) values (%s,%s)", [plan["id"], i])


SAAS_TARJETA_POR_CANCELAR = ("activa", "pendiente_pago", "morosa", "cancelada_fin_periodo")  # degradada: ONVO ya la canceló


def _saas_soltar_cobros(cur, kapp_id):
    """Antes de asignar un plan o pasar a Legado: nunca queda ONVO cobrando un plan que la KAPP ya no tiene (spec §8.1).
    Con la suscripción bloqueada (FOR UPDATE):
    - un pago prepago `pendiente` bloquea la acción (hay que aprobarlo/rechazarlo, o esperar a que el de ONVO se confirme o venza);
    - un pago con tarjeta que se está creando en este momento (pendiente_pago sin id, marca de menos de 10 min) también;
    - una suscripción con tarjeta todavía viva se cancela en ONVO (DELETE, 404 = ya cancelada) y se suelta su id. Si ONVO falla o no
      está configurado, SaasError y no se cambia nada (crud_saas revierte)."""
    cur.execute("""select id, estado, onvo_subscription_id, coalesce(pro_pendiente_desde > date_sub(now(), interval 10 minute), 0) en_curso
                     from kapps_db.saas_suscripciones where kapp_id=%s for update""", [kapp_id])
    sus = cur.fetchone()
    if not sus:
        return
    cur.execute("select metodo from kapps_db.saas_pagos_prepago where kapp_id=%s and estado='pendiente' order by id limit 1", [kapp_id])
    pendiente = cur.fetchone()
    if pendiente and pendiente["metodo"] == "sinpe_directo":
        raise SaasError("La KAPP tiene un pago por SINPE pendiente de aprobación. Apruébelo o recházelo en «Pagos por aprobar» antes de cambiar su plan")
    if pendiente:
        raise SaasError("La KAPP tiene un pago por SINPE en línea pendiente. Espere a que ONVO lo confirme o a que venza (48 horas) antes de cambiar su plan")
    if sus["estado"] == "pendiente_pago" and not sus["onvo_subscription_id"] and sus["en_curso"]:
        raise SaasError("La KAPP está contratando Pro con tarjeta en este momento. Intente de nuevo en unos minutos")
    if not sus["onvo_subscription_id"]:
        return
    if sus["estado"] not in SAAS_TARJETA_POR_CANCELAR:
        # degradada: ONVO ya la canceló. Solo se suelta el id viejo; si no, la reconciliación diaria la vería «cancelada» en ONVO y
        # bajaría a Free el plan que admin acaba de asignar
        cur.execute("update kapps_db.saas_suscripciones set onvo_subscription_id=null, pro_pendiente_desde=null where id=%s", [sus["id"]])
        return
    if not os.getenv("ONVO_SECRET_KEY"):
        raise SaasError("La KAPP paga con tarjeta y ONVO no está configurado (falta ONVO_SECRET_KEY): no se puede cancelar su suscripción. No se cambió nada")
    try:
        saas_onvo.cancelar_suscripcion(sus["onvo_subscription_id"])
    except saas_onvo.OnvoError as e:
        if e.status != 404:
            raise SaasError("ONVO no canceló la suscripción con tarjeta de la KAPP (código %s). No se cambió nada; intente de nuevo" % e.status)
    cur.execute("update kapps_db.saas_suscripciones set onvo_subscription_id=null, pro_pendiente_desde=null where id=%s", [sus["id"]])


def _saas_asignar_plan(cur, d):  # 5
    kapp_id = _saas_kapp(cur, d.get("kapp_id"))
    cur.execute("select codigo from kapps_db.saas_planes where codigo=%s", [str(d.get("codigo", ""))])
    if not cur.fetchone():
        raise SaasError("Plan inexistente")
    if not saas_planes.version_publicada(cur, str(d["codigo"])):  # antes de tocar ONVO: un plan sin versión publicada no se asigna
        raise SaasError("Ese plan no tiene una versión publicada: publíquela antes de asignarlo")
    _saas_soltar_cobros(cur, kapp_id)
    saas_planes.aplicar_plan(cur, kapp_id, str(d["codigo"]))


def _saas_pasar_legado(cur, d):  # 6
    kapp_id = _saas_kapp(cur, d.get("kapp_id"))
    _saas_suscripcion(cur, kapp_id)
    _saas_soltar_cobros(cur, kapp_id)
    saas_planes.pasar_a_legado(cur, kapp_id)


def _saas_addon_kapp(cur, d):  # 7
    kapp_id = _saas_kapp(cur, d.get("kapp_id"))
    sus = _saas_suscripcion(cur, kapp_id)
    addon_id = _saas_entero(d.get("addon_id"), "Add-on", 2**31 - 1)
    cur.execute("select id from kapps_db.saas_addons where id=%s", [addon_id])
    if not cur.fetchone():
        raise SaasError("Add-on inexistente")
    if d.get("operacion") == "asignar":
        cantidad = _saas_entero(d.get("cantidad", 1), "La cantidad", 1000)
        if cantidad < 1:
            raise SaasError("La cantidad debe ser al menos 1")
        cur.execute("""insert into kapps_db.saas_suscripcion_addons (suscripcion_id, addon_id, cantidad, origen) values (%s,%s,%s,'admin')
                       on duplicate key update cantidad=values(cantidad), origen='admin'""", [sus["id"], addon_id, cantidad])
    elif d.get("operacion") == "quitar":
        cur.execute("delete from kapps_db.saas_suscripcion_addons where suscripcion_id=%s and addon_id=%s and origen='admin'", [sus["id"], addon_id])
        if cur.rowcount == 0:
            raise SaasError("Ese add-on no está asignado desde admin")
    else:
        raise SaasError("Operación no válida")
    saas_planes.sincronizar_kapp(cur, kapp_id)


def _saas_extender_gracia(cur, d):  # 8
    kapp_id = _saas_kapp(cur, d.get("kapp_id"))
    sus = _saas_suscripcion(cur, kapp_id)
    dias = _saas_entero(d.get("dias"), "Los días", 365)
    if dias < 1:
        raise SaasError("Los días deben ser al menos 1")
    cur.execute("update kapps_db.saas_suscripciones set gracia_hasta = date_add(greatest(now(), coalesce(gracia_hasta, now())), interval %s day) where id=%s", [dias, sus["id"]])


def _saas_guardar_gracia(cur, d):  # 9
    dias = _saas_entero(d.get("dias_gracia_pago"), "Los días de gracia", 365)
    for clave in ("sinpe_numero", "sinpe_titular"):  # SINPE directo: vacíos = la opción no se ofrece en «Mi plan»
        if clave in d:
            valor = " ".join(str(d.get(clave) or "").split())
            if len(valor) > 80:
                raise SaasError("El número y el titular de SINPE admiten hasta 80 caracteres")
            cur.execute("insert into kapps_db.saas_parametros (clave, valor) values (%s,%s) on duplicate key update valor=values(valor)", [clave, valor])
    cur.execute("insert into kapps_db.saas_parametros (clave, valor) values ('dias_gracia_pago', %s) on duplicate key update valor=values(valor)", [str(dias)])


CORREO_CAMPOS = ("servidor", "puerto", "seguridad", "usuario", "remitente", "remitente_nombre", "avisos")
_CORREO_VALIDO = re.compile(r"^[^@\s,;<>]+@[^@\s,;<>]+\.[^@\s,;<>]+$")


def _saas_correo_filas(cur):
    cur.execute("select clave, valor from kapps_db.saas_parametros where clave like 'correo!_%' escape '!'")
    return {f["clave"]: f["valor"] for f in cur.fetchall()}


def _saas_correo_guardar(cur, d):  # 32 Correo saliente de la plataforma. Contraseña vacía = conservar la actual
    nuevo = {}
    for campo in CORREO_CAMPOS:
        nuevo["correo_" + campo] = " ".join(str(d.get(campo) or "").split())
    if len(nuevo["correo_servidor"]) > 200:
        raise SaasError("El servidor admite hasta 200 caracteres")
    if nuevo["correo_servidor"]:
        if not nuevo["correo_puerto"].isdigit() or not 1 <= int(nuevo["correo_puerto"]) <= 65535:
            raise SaasError("El puerto debe ser un número entre 1 y 65535")
        if nuevo["correo_seguridad"] not in saas_correo_config.SEGURIDADES:
            raise SaasError("Elija la seguridad: ninguna, STARTTLS o SSL")
    for campo, nombre in (("correo_usuario", "El usuario"), ("correo_remitente_nombre", "El nombre del remitente")):
        if len(nuevo[campo]) > 120:
            raise SaasError("%s admite hasta 120 caracteres" % nombre)
    if nuevo["correo_remitente"] and not _CORREO_VALIDO.match(nuevo["correo_remitente"]):
        raise SaasError("La dirección del remitente no es válida")
    avisos = [a.strip() for a in re.split(r"[,;\s]+", nuevo["correo_avisos"]) if a.strip()]
    if any(not _CORREO_VALIDO.match(a) for a in avisos):
        raise SaasError("Los correos para avisos de la plataforma no son válidos (sepárelos con coma)")
    nuevo["correo_avisos"] = ", ".join(avisos)
    if len(nuevo["correo_avisos"]) > 250:
        raise SaasError("Los correos para avisos admiten hasta 250 caracteres")
    clave = str(d.get("clave") or "")
    anterior = _saas_correo_filas(cur)
    cambios = [c[len("correo_"):] for c in nuevo if (anterior.get(c) or "") != nuevo[c]]
    if clave:
        if len(clave) > 100:
            raise SaasError("La contraseña admite hasta 100 caracteres")
        try:
            nuevo["correo_clave"] = saas_correo_config.proteger(clave)
        except saas_correo_config.SinLlave as e:
            raise SaasError("No se guardó la contraseña: %s" % e) from None
        cambios.append("clave")
    for c, v in nuevo.items():
        cur.execute("insert into kapps_db.saas_parametros (clave, valor) values (%s,%s) on duplicate key update valor=values(valor)", [c, v])
    if clave:
        cur.execute("insert into kapps_db.saas_parametros (clave, valor) values ('correo_clave_fecha', date_format(now(),'%%Y-%%m-%%d %%H:%%i')) "
                    "on duplicate key update valor=values(valor)")
    if cambios:  # quién y cuándo, nunca los valores
        cur.execute("insert into kapps_db.saas_correo_auditoria (actor, campos) values (%s,%s)", [str(d.get("_actor") or "admin")[:80], ", ".join(cambios)])


def _saas_correo_probar(cur, d):  # 33 Correo de prueba con lo que hay en el formulario (sin guardar). Falla con SaasError(error exacto, sin contraseña)
    vigente = saas_correo_config.configuracion(forzar=True)
    servidor = " ".join(str(d.get("servidor") or "").split())
    seguridad = str(d.get("seguridad") or "")
    if not servidor:
        raise SaasError("Escriba el servidor para probar")
    if seguridad not in saas_correo_config.SEGURIDADES:
        raise SaasError("Elija la seguridad: ninguna, STARTTLS o SSL")
    try:
        puerto = int(str(d.get("puerto") or "").strip())
    except ValueError:
        raise SaasError("El puerto debe ser un número") from None
    usuario = " ".join(str(d.get("usuario") or "").split())
    clave = str(d.get("clave") or "")
    if not clave:  # vacía = la guardada, pero solo si se prueba el mismo servidor y usuario (no se manda a otro lado)
        if vigente.get("error"):
            raise SaasError(vigente["error"])
        if vigente.get("servidor") == servidor and vigente.get("usuario") == usuario:
            clave = vigente["clave"]
    cfg = {"servidor": servidor, "puerto": puerto, "seguridad": seguridad, "usuario": usuario, "clave": clave, "error": None,
           "remitente": saas_correo_config._remitente(d.get("remitente") or usuario, d.get("remitente_nombre"))}
    destino = str(d.get("destino") or "").strip()
    if not destino:
        cur.execute("select email from kapps_db.accounts where id=%s", [session.get("id")])
        destino = (cur.fetchone() or {}).get("email") or ""
    ok, texto = saas_correo_config.probar(cfg, destino)
    if not ok:
        raise SaasError(texto)
    g.saas_aviso_ok = texto
    return None


def _saas_correo_kapp(cur, kapp_id, asunto, cuerpo):
    """Deja en g un correo para la KAPP (correo_factura o el de su cuenta de nivel 1 más antigua); crud_saas lo envía después del commit."""
    cur.execute("select correo_factura from kapps_db.kapps where id=%s", [kapp_id])
    k = cur.fetchone() or {}
    destino = (k.get("correo_factura") or "").strip()
    if "@" not in destino:
        cur.execute("select email from kapps_db.accounts where kapp_id=%s and nivel=1 and email like '%%@%%' order by estado desc, id limit 1", [kapp_id])
        c = cur.fetchone()
        destino = c["email"] if c else None
    if destino:
        g.setdefault("saas_correos", []).append((destino, asunto, cuerpo))


def _saas_pago_directo(cur, d):
    """Pago `sinpe_directo` pendiente, bloqueado (FOR UPDATE). SaasError si no existe o ya se resolvió."""
    pago_id = _saas_entero(d.get("pago_id"), "Pago", 2**31 - 1)
    cur.execute("select * from kapps_db.saas_pagos_prepago where id=%s and metodo='sinpe_directo' for update", [pago_id])
    pago = cur.fetchone()
    if not pago:
        raise SaasError("Pago inexistente")
    if pago["estado"] != "pendiente":
        raise SaasError(f"Ese pago ya está {pago['estado']}")
    return pago


def _saas_aprobar_pago(cur, d):  # 10
    pago = _saas_pago_directo(cur, d)
    if not saas_planes.confirmar_pago_prepago(cur, pago["id"], str(d.get("_actor") or "admin")):  # idempotente; con tarjeta viva no extiende
        cur.execute("select motivo_rechazo from kapps_db.saas_pagos_prepago where id=%s", [pago["id"]])
        motivo = (cur.fetchone() or {}).get("motivo_rechazo") or "no se pudo aplicar"
        error = SaasError("No se aprobó (%s). El pago quedó rechazado y registrado para reembolso manual" % motivo)
        error.confirmar = True  # crud_saas confirma el rechazo y la alerta de saas_cobros
        raise error
    cur.execute("select periodo_fin from kapps_db.saas_suscripciones where id=%s", [pago["suscripcion_id"]])
    fin = cur.fetchone()["periodo_fin"]
    d = saas_planes.precio_con_iva(cur, pago["monto"])
    cop = lambda v: "₡" + "{:,.0f}".format(v).replace(",", ".")
    pct = str(d["porcentaje"]).rstrip("0").rstrip(".") if "." in str(d["porcentaje"]) else str(d["porcentaje"])
    # recibo del pago (spec §6.3): monto con IVA desglosado, qué cubre, retracto y canal de reclamos
    _saas_correo_kapp(cur, pago["kapp_id"], "Recibo: su pago por SINPE fue aprobado",
                      "Hola.\n\nAprobamos su pago por SINPE de %d %s por %s con IVA incluido (base %s + IVA %s, %s %%). Su plan Pro queda pagado hasta el %s. "
                      "No se renueva solo ni se le cobra nada más automáticamente.\n\n"
                      "Derecho de retracto: puede retractarse dentro de 8 días naturales desde hoy; se le reembolsa solo este pago, previa aprobación del equipo de KAPPS. "
                      "Pídalo desde Cuenta (botón «Retractarme») o respondiendo a este correo. Esta compra se rige por la Ley N.º 7472 de Promoción de la Competencia "
                      "y Defensa Efectiva del Consumidor y su Reglamento, la Ley N.º 8968 y la Ley N.º 9635. Para cualquier reclamo, sin costo, responda a este correo.\n\n"
                      "Recibo de pago por adelantado N.º %d.\n\nKAPPS.me" % (
                          pago["meses"], "mes" if pago["meses"] == 1 else "meses", cop(d["total"]), cop(d["base"]), cop(d["iva"]), pct,
                          fin.strftime("%d/%m/%Y") if fin else "", pago["id"]))


def _saas_rechazar_pago(cur, d):  # 11
    pago = _saas_pago_directo(cur, d)
    motivo = " ".join(str(d.get("motivo") or "").split())
    if not motivo:
        raise SaasError("Escriba el motivo del rechazo")
    if len(motivo) > 255:
        raise SaasError("El motivo admite hasta 255 caracteres")
    cur.execute("""update kapps_db.saas_pagos_prepago set estado='rechazado', motivo_rechazo=%s, resuelto=now(), resuelto_por=%s
                    where id=%s and estado='pendiente'""", [motivo, str(d.get("_actor") or "admin")[:80], pago["id"]])
    _saas_correo_kapp(cur, pago["kapp_id"], "No pudimos aprobar su pago por SINPE",
                      "Hola.\n\nNo pudimos aprobar su pago por SINPE. Motivo: %s\n\nPuede enviar un nuevo comprobante desde «Mi plan».\n\nKAPPS.me" % motivo)


# ---------------------------------------------------------------------------------------------------------------------------------
# CATÁLOGO POR VERSIONES (acciones 12 a 27): todo nace borrador y solo «Publicar» lo hace regir; lo publicado no se edita (spec §3.0).
# Planes -> saas_plan_versiones; paquetes -> saas_paquete_versiones; matriz -> saas_paquete_precios; promociones; términos.
# ---------------------------------------------------------------------------------------------------------------------------------
SAAS_MSG_PUBLICADO = "Lo publicado no se edita: cree un borrador nuevo con «Editar»"


def _saas_editor_viejo(cur, d):  # 1 a 4
    raise SaasError("El editor anterior de planes ya no se usa: usar el catálogo por versiones (Planes, Paquetes, Precios por plan)")


def _saas_texto(valor, nombre, minimo, maximo):
    texto = str(valor if valor is not None else "").strip()
    if not minimo <= len(texto) <= maximo:
        raise SaasError(f"{nombre} debe tener entre {minimo} y {maximo} caracteres")
    return texto


def _saas_fecha(valor, nombre, obligatoria=True):
    """Fecha y hora de un campo de formulario (AAAA-MM-DD, con o sin hora). Vacía = None si no es obligatoria."""
    texto = str(valor if valor is not None else "").strip().replace("T", " ")
    if not texto:
        if obligatoria:
            raise SaasError(f"{nombre} es obligatoria")
        return None
    for formato in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(texto, formato)
        except ValueError:
            pass
    raise SaasError(f"{nombre} no es una fecha válida")


def _saas_fila(cur, sql, id_, mensaje, bloquear=True):
    cur.execute(sql + (" for update" if bloquear else ""), [id_])
    fila = cur.fetchone()
    if not fila:
        raise SaasError(mensaje)
    return fila


def _saas_borrador(fila, nombre):
    if fila["estado"] != "borrador":
        raise SaasError(f"{nombre} ya está {fila['estado']}. " + SAAS_MSG_PUBLICADO)


def _saas_version(cur, version_id):
    """Versión de plan bloqueada (FOR UPDATE), tras bloquear su plan para serializar publicaciones del mismo plan."""
    version_id = _saas_entero(version_id, "Versión", 2**31 - 1)
    cur.execute("select plan_id from kapps_db.saas_plan_versiones where id=%s", [version_id])
    base = cur.fetchone()
    if not base:
        raise SaasError("Versión inexistente")
    cur.execute("select id from kapps_db.saas_planes where id=%s for update", [base["plan_id"]])
    cur.fetchall()
    return _saas_fila(cur, """select v.*, p.codigo plan_codigo, p.nombre plan_nombre, p.moneda from kapps_db.saas_plan_versiones v
                                join kapps_db.saas_planes p on p.id=v.plan_id where v.id=%s""", version_id, "Versión inexistente")


def _saas_limites_version(d):
    recibidos = d.get("limites")
    if not isinstance(recibidos, dict) or set(recibidos) != set(SAAS_CLAVES_LIMITE):
        raise SaasError("Límites incompletos")
    nuevos = {}
    for clave in SAAS_CLAVES_LIMITE:
        crudo = recibidos[clave]
        if clave in SAAS_CLAVES_BOOLEANAS:
            nuevos[clave] = _saas_bit(crudo)
        elif crudo is None or str(crudo).strip() == "":
            nuevos[clave] = None  # vacío = ilimitado
        else:
            nuevos[clave] = _saas_entero(crudo, f"El límite «{clave}»")
    return nuevos


def _saas_version_nueva(cur, d):  # 12 «Editar»: borrador nuevo copiando una versión y sus límites
    plan = _saas_plan(cur, d.get("plan_id"))
    cur.execute("select id, codigo from kapps_db.saas_planes where id=%s for update", [plan["id"]])
    cur.fetchall()
    cur.execute("select id from kapps_db.saas_plan_versiones where plan_id=%s and estado='borrador'", [plan["id"]])
    if cur.fetchone():
        raise SaasError("El plan ya tiene un borrador: edítelo o publíquelo antes de crear otro")
    if d.get("version_id") not in (None, ""):
        origen = _saas_fila(cur, "select * from kapps_db.saas_plan_versiones where id=%s", _saas_entero(d["version_id"], "Versión", 2**31 - 1),
                            "Versión inexistente", bloquear=False)
        if origen["plan_id"] != plan["id"]:
            raise SaasError("La versión no es de ese plan")
    else:
        cur.execute("select * from kapps_db.saas_plan_versiones where plan_id=%s order by (estado='publicada') desc, numero desc limit 1", [plan["id"]])
        origen = cur.fetchone()
        if not origen:
            raise SaasError("El plan no tiene versiones que copiar")
    cur.execute("select max(numero) n from kapps_db.saas_plan_versiones where plan_id=%s", [plan["id"]])
    numero = (cur.fetchone()["n"] or 0) + 1
    codigo = f"{str(plan['codigo']).upper()}-v{numero}"
    # el precio de ONVO no se copia: cada versión tiene el suyo, que se decide al publicar
    cur.execute("insert into kapps_db.saas_plan_versiones (plan_id, numero, codigo, precio_mensual, wa_incluidos, estado) values (%s,%s,%s,%s,%s,'borrador')",
                [plan["id"], numero, codigo, origen["precio_mensual"], origen["wa_incluidos"]])
    nueva = cur.lastrowid
    cur.execute("insert into kapps_db.saas_plan_version_limites (version_id, clave, valor) select %s, clave, valor from kapps_db.saas_plan_version_limites where version_id=%s",
                [nueva, origen["id"]])
    # los precios de paquetes del plan pasan al borrador (la publicada de la versión origen, o su borrador): quien edita cambia lo mínimo
    cur.execute("""insert into kapps_db.saas_paquete_precios (paquete_version_id, plan_version_id, precio, estado)
                   select x.paquete_version_id, %s, x.precio, 'borrador' from kapps_db.saas_paquete_precios x
                     join kapps_db.saas_paquete_versiones q on q.id=x.paquete_version_id
                    where x.plan_version_id=%s and q.estado<>'retirada' and (x.estado='publicada' or (x.estado='borrador' and not exists
                          (select 1 from kapps_db.saas_paquete_precios y where y.plan_version_id=x.plan_version_id
                              and y.paquete_version_id=x.paquete_version_id and y.estado='publicada')))""", [nueva, origen["id"]])


def _saas_version_guardar(cur, d):  # 13 edita un borrador
    v = _saas_version(cur, d.get("version_id"))
    _saas_borrador(v, f"La versión {v['codigo']}")
    precio = _saas_decimal(d.get("precio_mensual"), "El precio")
    wa = _saas_entero(d.get("wa_incluidos"), "Los mensajes de WhatsApp incluidos", 10000000)
    nuevos = _saas_limites_version(d)
    cur.execute("update kapps_db.saas_plan_versiones set precio_mensual=%s, wa_incluidos=%s where id=%s", [precio, wa, v["id"]])
    for clave, valor in nuevos.items():
        cur.execute("insert into kapps_db.saas_plan_version_limites (version_id, clave, valor) values (%s,%s,%s) on duplicate key update valor=values(valor)",
                    [v["id"], clave, valor])


def _saas_precio_onvo_reutilizable(price_id, centimos, moneda):
    """Un precio copiado de saas_planes (v1) solo se reutiliza si ONVO confirma que su monto, moneda y recurrencia son los de la versión.
    Si no se puede verificar (error de ONVO) se trata como no reutilizable: se crea uno nuevo."""
    if not price_id:
        return False
    try:
        p = saas_onvo.obtener_precio(price_id)
        rec = p.get("recurring") or {}
        return (int(p.get("unitAmount")) == centimos and str(p.get("currency", "")).upper() == str(moneda).upper()
                and rec.get("interval") == "month" and int(rec.get("intervalCount") or 1) == 1)
    except (saas_onvo.OnvoError, AttributeError, TypeError, ValueError):
        return False


def _saas_crear_precio_onvo(cur, v, monto):
    """Precio recurrente mensual en céntimos para la versión (crea el producto del plan si falta). Sin ONVO configurado o si falla: SaasError."""
    if not os.getenv("ONVO_SECRET_KEY"):
        raise SaasError("ONVO no está configurado (falta ONVO_SECRET_KEY): no se puede crear el precio. No se publicó nada")
    try:
        producto = _saas_producto_onvo(cur, {"codigo": v["plan_codigo"], "nombre": v["plan_nombre"]})
        return saas_onvo.crear_precio(producto, int((monto * 100).quantize(Decimal("1"))), v["moneda"])
    except saas_onvo.OnvoError as e:
        raise SaasError("ONVO no aceptó crear el precio (código %s). No se publicó nada" % e.status)


def _saas_version_publicar(cur, d):  # 14
    v = _saas_version(cur, d.get("version_id"))
    _saas_borrador(v, f"La versión {v['codigo']}")
    precio, price_id = v["precio_mensual"], None
    if precio > 0:  # una versión gratuita no necesita precio en ONVO
        if not os.getenv("ONVO_SECRET_KEY"):
            raise SaasError("ONVO no está configurado (falta ONVO_SECRET_KEY): no se puede crear el precio. No se publicó nada")
        centimos = int((precio * 100).quantize(Decimal("1")))
        if _saas_precio_onvo_reutilizable(v["onvo_price_id"], centimos, v["moneda"]):
            price_id = v["onvo_price_id"]
        else:
            price_id = _saas_crear_precio_onvo(cur, v, precio)
    cur.execute("update kapps_db.saas_plan_versiones set estado='retirada' where plan_id=%s and estado='publicada'", [v["plan_id"]])
    cur.execute("update kapps_db.saas_plan_versiones set estado='publicada', onvo_price_id=%s, publicado=now(), publicado_por=%s where id=%s",
                [price_id, str(d.get("_actor") or "admin")[:80], v["id"]])
    # sus precios de paquetes en borrador se publican con ella (salvo los de paquetes retirados)
    cur.execute("""update kapps_db.saas_paquete_precios p join kapps_db.saas_paquete_precios x on x.plan_version_id=p.plan_version_id
                        and x.paquete_version_id=p.paquete_version_id and x.estado='borrador'
                      set p.estado='retirada' where p.plan_version_id=%s and p.estado='publicada'""", [v["id"]])  # como _saas_precio_publicar: una sola publicada por par
    cur.execute("""update kapps_db.saas_paquete_precios x join kapps_db.saas_paquete_versiones q on q.id=x.paquete_version_id
                      set x.estado='publicada', x.publicado=now() where x.plan_version_id=%s and x.estado='borrador' and q.estado<>'retirada'""", [v["id"]])


def _saas_plan_visibilidad(cur, d):  # 15 lo que aún gobierna el catálogo público: visible, activo y orden del plan
    plan = _saas_plan(cur, d.get("plan_id"))
    cur.execute("update kapps_db.saas_planes set visible=%s, activo=%s, orden=%s where id=%s",
                [_saas_bit(d.get("visible")), _saas_bit(d.get("activo")), _saas_entero(d.get("orden"), "El orden", 9999), plan["id"]])


# ---- Paquetes
def _saas_paquete_datos(d):
    return (_saas_texto(d.get("descriptor"), "El descriptor", 1, 255), _saas_entero(d.get("mensajes"), "Los mensajes", 10000000),
            _saas_entero(d.get("vigencia_dias"), "La vigencia en días", 3650))


def _saas_paquete_version(cur, version_id):
    version_id = _saas_entero(version_id, "Versión de paquete", 2**31 - 1)
    cur.execute("select paquete_id from kapps_db.saas_paquete_versiones where id=%s", [version_id])
    base = cur.fetchone()
    if not base:
        raise SaasError("Versión de paquete inexistente")
    cur.execute("select id from kapps_db.saas_paquetes where id=%s for update", [base["paquete_id"]])
    cur.fetchall()
    return _saas_fila(cur, "select * from kapps_db.saas_paquete_versiones where id=%s", version_id, "Versión de paquete inexistente")


def _saas_paquete_nuevo(cur, d):  # 16 paquete nuevo (con su v1 borrador) o, con paquete_id, versión nueva copiando otra
    if d.get("paquete_id") not in (None, ""):
        paquete_id = _saas_entero(d["paquete_id"], "Paquete", 2**31 - 1)
        paquete = _saas_fila(cur, "select id, codigo from kapps_db.saas_paquetes where id=%s", paquete_id, "Paquete inexistente")
        cur.execute("select id from kapps_db.saas_paquete_versiones where paquete_id=%s and estado='borrador'", [paquete_id])
        if cur.fetchone():
            raise SaasError("El paquete ya tiene un borrador: edítelo o publíquelo antes de crear otro")
        cur.execute("select * from kapps_db.saas_paquete_versiones where paquete_id=%s order by (estado='publicada') desc, numero desc limit 1", [paquete_id])
        origen = cur.fetchone()
        if not origen:
            raise SaasError("El paquete no tiene versiones que copiar")
        descriptor, mensajes, vigencia = origen["descriptor"], origen["mensajes"], origen["vigencia_dias"]
        cur.execute("select max(numero) n from kapps_db.saas_paquete_versiones where paquete_id=%s", [paquete_id])
        numero = (cur.fetchone()["n"] or 0) + 1
    else:
        codigo = str(d.get("codigo", "")).strip().upper()
        if not re.fullmatch(r"[A-Z0-9]{2,14}", codigo):
            raise SaasError("El código del paquete son de 2 a 14 letras o números, sin espacios (p. ej. WA600)")
        cur.execute("select 1 from kapps_db.saas_paquetes where codigo=%s", [codigo])
        if cur.fetchone():
            raise SaasError("Ya existe un paquete con ese código")
        descriptor, mensajes, vigencia = _saas_paquete_datos(d)
        cur.execute("insert into kapps_db.saas_paquetes (codigo, tipo, activo) values (%s,'whatsapp_mensajes',1)", [codigo])
        paquete_id, numero = cur.lastrowid, 1
        paquete = {"codigo": codigo}
    cur.execute("""insert into kapps_db.saas_paquete_versiones (paquete_id, numero, codigo, descriptor, mensajes, vigencia_dias, estado, activo)
                   values (%s,%s,%s,%s,%s,%s,'borrador',1)""", [paquete_id, numero, f"{paquete['codigo']}-v{numero}", descriptor, mensajes, vigencia])


def _saas_paquete_guardar(cur, d):  # 17 edita un borrador
    v = _saas_paquete_version(cur, d.get("version_id"))
    _saas_borrador(v, f"El paquete {v['codigo']}")
    descriptor, mensajes, vigencia = _saas_paquete_datos(d)
    desde, hasta = _saas_fecha(d.get("venta_desde"), "El inicio de venta", False), _saas_fecha(d.get("venta_hasta"), "El fin de venta", False)
    if desde and hasta and desde >= hasta:
        raise SaasError("El inicio de venta debe ser anterior al fin")
    cur.execute("update kapps_db.saas_paquete_versiones set descriptor=%s, mensajes=%s, vigencia_dias=%s, venta_desde=%s, venta_hasta=%s where id=%s",
                [descriptor, mensajes, vigencia, desde, hasta, v["id"]])


def _saas_paquete_publicar(cur, d):  # 18 sin ONVO: el paquete es de un solo pago
    v = _saas_paquete_version(cur, d.get("version_id"))
    _saas_borrador(v, f"El paquete {v['codigo']}")
    if v["mensajes"] < 1 or v["vigencia_dias"] < 1:
        raise SaasError("Un paquete necesita al menos 1 mensaje y 1 día de vigencia")
    cur.execute("update kapps_db.saas_paquete_versiones set estado='retirada' where paquete_id=%s and estado='publicada'", [v["paquete_id"]])
    cur.execute("update kapps_db.saas_paquete_versiones set estado='publicada', publicado=now() where id=%s", [v["id"]])


def _saas_paquete_venta(cur, d):  # 19 lo único que admite cambio tras publicar: activar/desactivar y fechas de venta
    v = _saas_paquete_version(cur, d.get("version_id"))
    desde, hasta = _saas_fecha(d.get("venta_desde"), "El inicio de venta", False), _saas_fecha(d.get("venta_hasta"), "El fin de venta", False)
    if desde and hasta and desde >= hasta:
        raise SaasError("El inicio de venta debe ser anterior al fin")
    cur.execute("update kapps_db.saas_paquete_versiones set activo=%s, venta_desde=%s, venta_hasta=%s where id=%s", [_saas_bit(d.get("activo")), desde, hasta, v["id"]])


# ---- Matriz plan × paquete
def _saas_precio_guardar(cur, d):  # 20
    pq = _saas_fila(cur, "select id, estado from kapps_db.saas_paquete_versiones where id=%s", _saas_entero(d.get("paquete_version_id"), "Paquete", 2**31 - 1),
                    "Versión de paquete inexistente", bloquear=False)
    pl = _saas_fila(cur, "select id, estado from kapps_db.saas_plan_versiones where id=%s", _saas_entero(d.get("plan_version_id"), "Plan", 2**31 - 1),
                    "Versión de plan inexistente", bloquear=False)
    if "retirada" in (pq["estado"], pl["estado"]):
        raise SaasError("No se define precio para una versión retirada")
    precio = _saas_decimal(d.get("precio"), "El precio")
    if precio <= 0:
        raise SaasError("El precio debe ser mayor que 0")
    if d.get("precio_id") not in (None, ""):  # editar una fila concreta: solo si es borrador
        fila = _saas_fila(cur, "select id, estado, paquete_version_id, plan_version_id from kapps_db.saas_paquete_precios where id=%s",
                          _saas_entero(d["precio_id"], "Precio", 2**31 - 1), "Precio inexistente")
        _saas_borrador(fila, "Ese precio")
        if (fila["paquete_version_id"], fila["plan_version_id"]) != (pq["id"], pl["id"]):
            raise SaasError("El precio no corresponde a ese plan y paquete")
    else:  # cambiar el precio de lo publicado = una fila nueva en borrador (la publicada no se toca)
        cur.execute("select id from kapps_db.saas_paquete_precios where paquete_version_id=%s and plan_version_id=%s and estado='borrador' for update",
                    [pq["id"], pl["id"]])
        fila = cur.fetchone()
    if fila:
        cur.execute("update kapps_db.saas_paquete_precios set precio=%s where id=%s", [precio, fila["id"]])
    else:
        cur.execute("insert into kapps_db.saas_paquete_precios (paquete_version_id, plan_version_id, precio, estado) values (%s,%s,%s,'borrador')",
                    [pq["id"], pl["id"], precio])


def _saas_precio_fila(cur, d):
    return _saas_fila(cur, """select x.*, pq.estado paquete_estado, pl.estado plan_estado from kapps_db.saas_paquete_precios x
                                join kapps_db.saas_paquete_versiones pq on pq.id=x.paquete_version_id
                                join kapps_db.saas_plan_versiones pl on pl.id=x.plan_version_id where x.id=%s""",
                      _saas_entero(d.get("precio_id"), "Precio", 2**31 - 1), "Precio inexistente")


def _saas_precio_publicar(cur, d):  # 21
    x = _saas_precio_fila(cur, d)
    _saas_borrador(x, "Ese precio")
    if "retirada" in (x["paquete_estado"], x["plan_estado"]):
        raise SaasError("No se publica el precio de una versión retirada")
    cur.execute("update kapps_db.saas_paquete_precios set estado='retirada' where paquete_version_id=%s and plan_version_id=%s and estado='publicada'",
                [x["paquete_version_id"], x["plan_version_id"]])
    cur.execute("update kapps_db.saas_paquete_precios set estado='publicada', publicado=now() where id=%s", [x["id"]])


def _saas_precio_quitar(cur, d):  # 22 borrador: se borra; publicado: se retira (el plan deja de poder comprar el paquete); lo vendido conserva su fila
    x = _saas_precio_fila(cur, d)
    if x["estado"] == "borrador":
        cur.execute("delete from kapps_db.saas_paquete_precios where id=%s", [x["id"]])
    elif x["estado"] == "publicada":
        cur.execute("update kapps_db.saas_paquete_precios set estado='retirada' where id=%s", [x["id"]])
    else:
        raise SaasError("Ese precio ya está retirado")


# ---- Promociones
def _saas_promo_precio_base(cur, aplica, plan_version_id, paquete_version_id, solo_publicada=False):
    if aplica == "plan":
        cur.execute("select precio_mensual p from kapps_db.saas_plan_versiones where id=%s", [plan_version_id])
        fila = cur.fetchone()
        return fila["p"] if fila else None
    cur.execute("""select precio p from kapps_db.saas_paquete_precios where paquete_version_id=%s and plan_version_id=%s and estado in ('publicada'""" + ("" if solo_publicada else ",'borrador'") + """)
                    order by (estado='publicada') desc, id desc limit 1""", [paquete_version_id, plan_version_id])
    fila = cur.fetchone()
    return fila["p"] if fila else None


def _saas_promo_descuento(tipo, valor, base):
    """Precio con descuento (colones, 2 decimales)."""
    resultado = base * (Decimal(100) - valor) / Decimal(100) if tipo == "porcentaje" else base - valor
    return resultado.quantize(Decimal("0.01"))


def _saas_promo_validar(cur, p, solo_publicada=False):
    """p: aplica, plan_version_id, paquete_version_id, tipo, valor, meses, desde, hasta. Devuelve el precio base."""
    if p["aplica"] not in ("plan", "paquete") or p["tipo"] not in ("porcentaje", "monto"):
        raise SaasError("Tipo de promoción inválido")
    if p["aplica"] == "paquete" and not p["paquete_version_id"]:
        raise SaasError("Elija el paquete de la promoción")
    if p["aplica"] == "plan":
        if p["meses"] is None or p["meses"] < 1:
            raise SaasError("Los meses con descuento deben ser al menos 1")
    if p["desde"] >= p["hasta"]:
        raise SaasError("La fecha de inicio debe ser anterior a la de fin")
    base = _saas_promo_precio_base(cur, p["aplica"], p["plan_version_id"], p["paquete_version_id"], solo_publicada)
    if base is None and solo_publicada:
        raise SaasError("Ese plan no tiene un precio publicado para el paquete: publique primero su precio en «Precios por plan»")
    if base is None:
        raise SaasError("Defina primero el precio al que se aplicará la promoción")
    if base <= 0:
        raise SaasError("No se puede aplicar una promoción a un precio de 0")
    if p["tipo"] == "porcentaje":
        if not Decimal(1) <= p["valor"] <= Decimal(100):
            raise SaasError("El porcentaje debe estar entre 1 y 100")
    elif not Decimal(0) < p["valor"] < base:
        raise SaasError("El monto del descuento debe ser mayor que 0 y menor que el precio (%s)" % base)
    return base


def _saas_promo_guardar(cur, d):  # 23
    aplica = str(d.get("aplica", "")).strip()
    plan_version = _saas_fila(cur, "select id from kapps_db.saas_plan_versiones where id=%s", _saas_entero(d.get("plan_version_id"), "Plan", 2**31 - 1),
                              "Versión de plan inexistente", bloquear=False)["id"]
    paquete_version = None
    if aplica == "paquete":
        paquete_version = _saas_fila(cur, "select id from kapps_db.saas_paquete_versiones where id=%s", _saas_entero(d.get("paquete_version_id"), "Paquete", 2**31 - 1),
                                     "Versión de paquete inexistente", bloquear=False)["id"]
    p = {"aplica": aplica, "plan_version_id": plan_version, "paquete_version_id": paquete_version, "tipo": str(d.get("tipo", "")).strip(),
         "valor": _saas_decimal(d.get("valor"), "El valor del descuento"),
         "meses": _saas_entero(d.get("meses"), "Los meses con descuento", 120) if aplica == "plan" else None,
         "desde": _saas_fecha(d.get("desde"), "El inicio"), "hasta": _saas_fecha(d.get("hasta"), "El fin")}
    nombre = _saas_texto(d.get("nombre"), "El nombre", 1, 80)
    _saas_promo_validar(cur, p)
    if d.get("promo_id") not in (None, ""):
        fila = _saas_fila(cur, "select id, estado from kapps_db.saas_promociones where id=%s", _saas_entero(d["promo_id"], "Promoción", 2**31 - 1), "Promoción inexistente")
        _saas_borrador(fila, "La promoción")
        cur.execute("""update kapps_db.saas_promociones set nombre=%s, aplica=%s, plan_version_id=%s, paquete_version_id=%s, tipo=%s, valor=%s, meses=%s, desde=%s, hasta=%s
                        where id=%s""", [nombre, p["aplica"], plan_version, paquete_version, p["tipo"], p["valor"], p["meses"], p["desde"], p["hasta"], fila["id"]])
    else:
        cur.execute("""insert into kapps_db.saas_promociones (nombre, aplica, plan_version_id, paquete_version_id, tipo, valor, meses, desde, hasta, estado)
                       values (%s,%s,%s,%s,%s,%s,%s,%s,%s,'borrador')""",
                    [nombre, p["aplica"], plan_version, paquete_version, p["tipo"], p["valor"], p["meses"], p["desde"], p["hasta"]])


def _saas_promo_publicar(cur, d):  # 24 la de plan crea en ONVO el precio mensual del monto con descuento
    promo = _saas_fila(cur, "select * from kapps_db.saas_promociones where id=%s", _saas_entero(d.get("promo_id"), "Promoción", 2**31 - 1), "Promoción inexistente")
    _saas_borrador(promo, "La promoción")
    base = _saas_promo_validar(cur, promo, solo_publicada=True)  # el precio pudo cambiar desde que se guardó
    cur.execute("select now() ahora")
    if promo["hasta"] <= cur.fetchone()["ahora"]:
        raise SaasError("La promoción ya terminó: ajuste las fechas antes de publicarla")
    price_id = None
    if promo["aplica"] == "plan":
        v = _saas_version(cur, promo["plan_version_id"])
        if v["estado"] != "publicada":
            raise SaasError("La promoción es de una versión de plan que no está publicada. Publique primero esa versión")
        con_descuento = _saas_promo_descuento(promo["tipo"], promo["valor"], base)
        if con_descuento <= 0:
            raise SaasError("Con ese descuento el plan costaría 0 y ONVO no puede cobrarlo: use un porcentaje menor que 100")
        price_id = _saas_crear_precio_onvo(cur, v, con_descuento)
    cur.execute("update kapps_db.saas_promociones set estado='publicada', onvo_price_id_promo=%s where id=%s", [price_id, promo["id"]])


def _saas_promo_retirar(cur, d):  # 25
    promo = _saas_fila(cur, "select id, estado from kapps_db.saas_promociones where id=%s", _saas_entero(d.get("promo_id"), "Promoción", 2**31 - 1), "Promoción inexistente")
    if promo["estado"] != "publicada":
        raise SaasError("Solo se retira una promoción publicada")
    cur.execute("update kapps_db.saas_promociones set estado='retirada' where id=%s", [promo["id"]])


# ---- Términos y condiciones
def _saas_terminos_guardar(cur, d):  # 26 versión nueva en borrador (sin terminos_id) o edición de un borrador
    texto = _saas_texto(d.get("texto"), "El texto de los términos", 20, 200000)
    if d.get("terminos_id") not in (None, ""):
        fila = _saas_fila(cur, "select id, estado from kapps_db.saas_terminos where id=%s", _saas_entero(d["terminos_id"], "Términos", 2**31 - 1), "Términos inexistentes")
        _saas_borrador(fila, "Esa versión de los términos")
        cur.execute("update kapps_db.saas_terminos set texto=%s where id=%s", [texto, fila["id"]])
        return
    cur.execute("select id from kapps_db.saas_terminos where estado='borrador' for update")
    if cur.fetchone():
        raise SaasError("Ya hay una versión de los términos en borrador: edítela o publíquela antes de crear otra")
    cur.execute("select version from kapps_db.saas_terminos")
    numeros = [int(m.group(1)) for f in cur.fetchall() for m in [re.fullmatch(r"v(\d+)", str(f["version"]))] if m]
    cur.execute("insert into kapps_db.saas_terminos (version, texto, estado) values (%s,%s,'borrador')", [f"v{max(numeros, default=0) + 1}", texto])


def _saas_terminos_publicar(cur, d):  # 27 una sola publicada: la anterior pasa a retirada
    fila = _saas_fila(cur, "select id, estado from kapps_db.saas_terminos where id=%s", _saas_entero(d.get("terminos_id"), "Términos", 2**31 - 1), "Términos inexistentes")
    _saas_borrador(fila, "Esa versión de los términos")
    cur.execute("update kapps_db.saas_terminos set estado='retirada' where estado='publicada'")
    cur.execute("update kapps_db.saas_terminos set estado='publicada', publicado=now() where id=%s", [fila["id"]])


SAAS_COMPROBANTES_MIME = ("image/jpeg", "image/png", "application/pdf")


def saas_comprobante_respuesta(cur, pago_id):
    """Respuesta con el archivo del comprobante: Content-Type del tipo validado al subirlo (solo los tres permitidos), inline y nosniff."""
    cur.execute("select mime, contenido from kapps_db.saas_comprobantes where pago_id=%s", [pago_id])
    f = cur.fetchone()
    if not f or f["mime"] not in SAAS_COMPROBANTES_MIME:
        abort(404)
    resp = make_response(bytes(f["contenido"]))
    resp.headers["Content-Type"] = f["mime"]
    resp.headers["Content-Disposition"] = "inline"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    return resp


@kapps_admin.route("/saas/comprobante/<int:pago_id>", methods=["GET"])
def saas_comprobante(pago_id):
    # solo con sesión de admin: before_request_func exige un token válido en toda ruta (sin sesión muestra el login)
    if "token" not in session:
        abort(403)
    mysqlConn = DBConn()
    cursor = mysqlConn.cursor(dictionary=True)
    try:
        return saas_comprobante_respuesta(cursor, pago_id)
    finally:
        cursor.close(); mysqlConn.close()


def _saas_reembolso(accion):
    """Acciones 28 a 31 (Reembolsos): la lógica vive en saas_reembolsos.py; sus errores se devuelven al navegador como los demás SaasError."""
    def ejecutar(cur, d):
        try:
            return accion(cur, d, _saas_correo_kapp)
        except saas_reembolsos.ReembolsoError as e:
            raise SaasError(str(e)) from None
    return ejecutar


SAAS_ACCIONES = {"1": _saas_editor_viejo, "2": _saas_editor_viejo, "3": _saas_editor_viejo, "4": _saas_editor_viejo,
                 "5": _saas_asignar_plan, "6": _saas_pasar_legado, "7": _saas_addon_kapp, "8": _saas_extender_gracia, "9": _saas_guardar_gracia,
                 "10": _saas_aprobar_pago, "11": _saas_rechazar_pago,
                 "12": _saas_version_nueva, "13": _saas_version_guardar, "14": _saas_version_publicar, "15": _saas_plan_visibilidad,
                 "16": _saas_paquete_nuevo, "17": _saas_paquete_guardar, "18": _saas_paquete_publicar, "19": _saas_paquete_venta,
                 "20": _saas_precio_guardar, "21": _saas_precio_publicar, "22": _saas_precio_quitar,
                 "23": _saas_promo_guardar, "24": _saas_promo_publicar, "25": _saas_promo_retirar,
                 "26": _saas_terminos_guardar, "27": _saas_terminos_publicar,
                 "28": _saas_reembolso(saas_reembolsos.aprobar), "29": _saas_reembolso(saas_reembolsos.rechazar),
                 "30": _saas_reembolso(saas_reembolsos.marcar_hecho), "31": _saas_reembolso(saas_reembolsos.reembolsar_onvo),
                 "32": _saas_correo_guardar, "33": _saas_correo_probar}


def _saas_catalogo(cursor):
    """Datos de las pestañas del catálogo: versiones de plan (con límites y clientes), paquetes, matriz de precios, promociones y términos."""
    cursor.execute("""select v.*, (select count(*) from kapps_db.saas_suscripciones s where s.plan_version_id=v.id and s.estado in ('activa','pendiente_pago','morosa')) clientes,
                             (select count(*) from kapps_db.saas_paquete_precios x join kapps_db.saas_paquete_versiones q on q.id=x.paquete_version_id
                               where x.plan_version_id=v.id and x.estado='borrador' and q.estado<>'retirada') precios_pendientes,
                             date_format(v.publicado,'%Y-%m-%d %H:%i') publicado_txt
                        from kapps_db.saas_plan_versiones v order by v.plan_id, v.numero desc""")
    versiones = cursor.fetchall()
    cursor.execute("select version_id, clave, valor from kapps_db.saas_plan_version_limites")
    limites = {}
    for f in cursor.fetchall():
        limites.setdefault(f["version_id"], {})[f["clave"]] = f["valor"]
    versiones_plan = {}
    for v in versiones:
        v["limites"] = limites.get(v["id"], {})
        versiones_plan.setdefault(v["plan_id"], []).append(v)
    cursor.execute("""select q.*, p.codigo paquete_codigo, p.activo paquete_activo, date_format(q.venta_desde,'%Y-%m-%dT%H:%i') desde_txt,
                             date_format(q.venta_hasta,'%Y-%m-%dT%H:%i') hasta_txt
                        from kapps_db.saas_paquete_versiones q join kapps_db.saas_paquetes p on p.id=q.paquete_id order by p.codigo, q.numero desc""")
    paquetes = cursor.fetchall()
    cursor.execute("select * from kapps_db.saas_paquete_precios where estado in ('borrador','publicada')")
    celdas = {}
    for f in cursor.fetchall():
        celdas.setdefault("%s_%s" % (f["paquete_version_id"], f["plan_version_id"]), {})[f["estado"]] = f
    cursor.execute("""select r.*, date_format(r.desde,'%Y-%m-%dT%H:%i') desde_txt, date_format(r.hasta,'%Y-%m-%dT%H:%i') hasta_txt,
                             v.codigo plan_version, q.codigo paquete_version
                        from kapps_db.saas_promociones r join kapps_db.saas_plan_versiones v on v.id=r.plan_version_id
                        left join kapps_db.saas_paquete_versiones q on q.id=r.paquete_version_id order by r.id desc""")
    promociones = cursor.fetchall()
    cursor.execute("select id, version, texto, estado, date_format(publicado,'%Y-%m-%d %H:%i') publicado_txt from kapps_db.saas_terminos order by id desc")
    terminos = cursor.fetchall()
    return {"versiones_plan": versiones_plan, "paquetes_version": paquetes, "celdas": celdas, "promociones": promociones, "terminos": terminos,
            "plan_versiones_vendibles": [v for v in versiones if v["estado"] != "retirada"],
            "paquetes_vendibles": [q for q in paquetes if q["estado"] != "retirada"],
            "claves_limite": SAAS_CLAVES_LIMITE, "claves_booleanas": SAAS_CLAVES_BOOLEANAS, "estados": SAAS_ESTADOS}


def _saas_reembolsos_lista(cursor):
    """Solicitudes de retracto: las que esperan decisión primero, luego las aprobadas por devolver, y después el resto (las más recientes de cada grupo arriba)."""
    cursor.execute("""select r.id, r.kapp_id, k.clave, k.name negocio, r.concepto, r.version_codigo, r.monto, r.estado, r.motivo, r.razon, r.mensajes, r.onvo_refund_id, r.onvo_incierto, r.onvo_refunds_fallidos, r.onvo_intentos,
                             date_format(r.solicitado,'%Y-%m-%d %H:%i') solicitado, date_format(r.pagado,'%Y-%m-%d') pagado_el,
                             date(r.pagado) pagado_d,
                             coalesce(nullif(trim(concat(coalesce(a.name,''),' ',coalesce(a.lastname,''))),''), a.username) solicitante, a.email correo
                        from kapps_db.saas_reembolsos r left join kapps_db.kapps k on k.id=r.kapp_id left join kapps_db.accounts a on a.id=r.cuenta_id
                       order by field(r.estado,'solicitado','aprobado','hecho','rechazado'), r.id desc limit 300""")
    lista = cursor.fetchall()
    hoy = datetime.now(timezone(timedelta(hours=-6))).date()  # hoy en Costa Rica (UTC-6 todo el año), sin depender de la zona de la conexión
    for f in lista:
        f["dias"] = (hoy - f["pagado_d"]).days if f["pagado_d"] else None
    return lista


@kapps_admin.route("/saas", methods=["GET"])
def saas():
    mysqlConn = DBConn()
    cursor = mysqlConn.cursor(dictionary=True)
    cursor.execute("SET session time_zone = '-6:00'")
    cursor.execute("select * from kapps_db.saas_planes order by orden, id")
    planes = cursor.fetchall()
    catalogo = _saas_catalogo(cursor)
    cursor.execute("select * from kapps_db.saas_addons order by id")
    addons = cursor.fetchall()
    cursor.execute("""select s.id, s.kapp_id, k.clave, k.name negocio, p.codigo plan_codigo, p.nombre plan, s.estado,
                             date_format(s.periodo_fin,'%Y-%m-%d') periodo_fin, date_format(s.gracia_hasta,'%Y-%m-%d') gracia_hasta
                        from kapps_db.saas_suscripciones s join kapps_db.kapps k on k.id=s.kapp_id
                        join kapps_db.saas_planes p on p.id=s.plan_id order by s.estado='morosa' desc, k.name""")
    suscripciones = cursor.fetchall()
    cursor.execute("""select sa.suscripcion_id, sa.addon_id, sa.cantidad, sa.origen, a.nombre from kapps_db.saas_suscripcion_addons sa
                        join kapps_db.saas_addons a on a.id=sa.addon_id""")
    addons_susc = {}
    for f in cursor.fetchall():
        addons_susc.setdefault(f["suscripcion_id"], []).append(f)
    cursor.execute("select id, clave, name from kapps_db.kapps where id not in (select kapp_id from kapps_db.saas_suscripciones) order by name")
    kapps_legado = cursor.fetchall()
    cursor.execute("""select c.id, k.clave, k.name negocio, k.correo_factura, c.onvo_id, c.monto, c.moneda, c.tipo, c.alerta,
                             date_format(c.fecha,'%Y-%m-%d %H:%i') fecha, date_format(c.fecha,'%Y-%m') mes
                        from kapps_db.saas_cobros c left join kapps_db.kapps k on k.id=c.kapp_id order by c.fecha desc limit 500""")
    cobros = cursor.fetchall()
    cursor.execute("select valor from kapps_db.saas_parametros where clave='dias_gracia_pago'")
    fila = cursor.fetchone()
    cursor.execute("select clave, valor from kapps_db.saas_parametros where clave in ('sinpe_numero','sinpe_titular')")
    sinpe = {f["clave"]: f["valor"] for f in cursor.fetchall()}
    cursor.execute("""select pp.id, pp.kapp_id, k.clave, k.name negocio, pp.meses, pp.monto, pp.moneda, pp.referencia,
                             date_format(pp.creado,'%Y-%m-%d %H:%i') creado, c.mime
                        from kapps_db.saas_pagos_prepago pp join kapps_db.kapps k on k.id=pp.kapp_id
                        left join kapps_db.saas_comprobantes c on c.pago_id=pp.id
                       where pp.metodo='sinpe_directo' and pp.estado='pendiente' order by pp.id""")
    pagos_pendientes = cursor.fetchall()
    reembolsos = _saas_reembolsos_lista(cursor)
    correo_filas = _saas_correo_filas(cursor)
    cursor.execute("select actor, campos, date_format(fecha,'%Y-%m-%d %H:%i') fecha from kapps_db.saas_correo_auditoria order by id desc limit 10")
    correo_auditoria = cursor.fetchall()
    cursor.close(); mysqlConn.close()
    return render_template("saas.html", planes=planes, addons=addons, suscripciones=suscripciones, **catalogo,
                           addons_susc=addons_susc, kapps_legado=kapps_legado, cobros=cobros, dias_gracia=fila["valor"] if fila else "7",
                           sinpe_numero=sinpe.get("sinpe_numero", ""), sinpe_titular=sinpe.get("sinpe_titular", ""), pagos_pendientes=pagos_pendientes, reembolsos=reembolsos,
                           correo=correo_filas, correo_auditoria=correo_auditoria, correo_llave=saas_correo_config.llave_disponible(), correo_error=saas_correo_config.configuracion(forzar=True)["error"],
                           correo_comando=saas_correo_config.COMANDO_LLAVE)


@kapps_admin.route("/crud_saas", methods=["POST"])
def crud_saas():
    datos = request.get_json(silent=True)
    if not isinstance(datos, dict):
        return {"result": "error", "reason": "Datos inválidos"}, 400
    accion = SAAS_ACCIONES.get(str(datos.get("saas_accion")))
    if accion is None:
        return {"result": "error", "reason": "Acción no válida"}, 400
    datos["_actor"] = str(session.get("username") or "admin")  # lo fija el servidor, nunca el navegador
    mysqlConn = DBConn()
    cursor = mysqlConn.cursor(dictionary=True)
    try:
        cursor.execute("SET session time_zone = '-6:00'")  # igual que saas(): las fechas se escriben en hora de Costa Rica
        aviso = accion(cursor, datos)
        mysqlConn.commit()
        saas_correo_config.invalidar()  # después del commit: una lectura concurrente no deja en caché las filas viejas
        for destino, asunto, cuerpo in g.pop("saas_correos", []):  # después del commit: un fallo del correo no deshace la acción
            correo.enviar([destino], asunto, cuerpo)
        return {"result": "success", "reason": aviso or "", "mensaje": g.pop("saas_aviso_ok", "")}
    except SaasError as e:
        mysqlConn.commit() if e.confirmar else mysqlConn.rollback()
        return {"result": "error", "reason": str(e)}
    except Exception:
        mysqlConn.rollback()
        kapps_admin.logger.exception("crud_saas falló")
        return {"result": "error", "reason": "No se pudo guardar; intente de nuevo"}, 500
    finally:
        cursor.close()
        mysqlConn.close()


# ERRORES
@kapps_admin.errorhandler(404)
def page_not_found(e):
    # note that we set the 404 status explicitly
    return render_template("no_dato.html", mensaje="Página no encontrada"), 404


if __name__ == "__main__":
    kapps_admin.run(host="0.0.0.0", port=os.getenv('SERVER_PORT'), debug=os.getenv("FLASK_DEBUG") == "1")
