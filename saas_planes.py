"""Motor de planes SaaS: límites efectivos por KAPP y sincronización con los parámetros existentes.

Este archivo no importa nada del proyecto (se copia byte a byte a admin/saas_planes.py).
Todas las funciones reciben un cursor dictionary=True. Una KAPP sin fila en saas_suscripciones es Legado:
límites None y todo permitido, es decir, el comportamiento de siempre."""
import json
from datetime import datetime, time, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal
from zoneinfo import ZoneInfo

SIN_LIMITE = 999  # valor que se escribe en los parámetros existentes cuando el límite del plan es ilimitado
TABLA_INEXISTENTE = 1146  # errno de MySQL/MariaDB «Table doesn't exist»
COLUMNA_INEXISTENTE = 1054  # errno «Unknown column»: el SQL del SaaS quedó a medias


def tabla_inexistente(error):
    """El error es de una tabla que no existe (el SQL del SaaS todavía no se corrió en este ambiente)."""
    return getattr(error, "errno", None) == TABLA_INEXISTENTE


def esquema_sin_actualizar(error):
    """La tabla o la columna del SaaS no existe todavía (el código se desplegó antes que el SQL o este quedó a medias)."""
    return getattr(error, "errno", None) in (TABLA_INEXISTENTE, COLUMNA_INEXISTENTE)


def _modulo_barberia(cur):
    cur.execute("select id from kapps_db.kapps_modules_cat where code='brb'")
    fila = cur.fetchone()
    return fila["id"] if fila else None


def _cat_param(cur, categoria):
    """Id de la fila de tx_params_cat de BARBERIA para la categoría, o None si aún no existe."""
    modulo = _modulo_barberia(cur)
    if modulo is None:
        return None
    cur.execute("select id from kapps_db.tx_params_cat where module_id=%s and category=%s order by id limit 1", [modulo, categoria])
    fila = cur.fetchone()
    return fila["id"] if fila else None


def _leer_param(cur, kapp_id, categoria):
    cat = _cat_param(cur, categoria)
    if cat is None:
        return None
    cur.execute("select valor from kapps_db.tx_params where kapp_id=%s and tx_params_cat_id=%s order by id desc limit 1", [kapp_id, str(cat)])
    fila = cur.fetchone()
    return fila["valor"] if fila else None


def _escribir_param(cur, kapp_id, categoria, valor):
    """Upsert por kapp_id + tx_params_cat_id (la tabla no tiene llave única: actualiza y, si no hay fila, inserta).
    valor None borra la fila. Si la categoría no existe en el catálogo no hace nada."""
    cat = _cat_param(cur, categoria)
    if cat is None:
        return
    if valor is None:
        cur.execute("delete from kapps_db.tx_params where kapp_id=%s and tx_params_cat_id=%s", [kapp_id, str(cat)])
        return
    cur.execute("update kapps_db.tx_params set valor=%s where kapp_id=%s and tx_params_cat_id=%s", [str(valor), kapp_id, str(cat)])
    if cur.rowcount == 0:
        cur.execute("select 1 from kapps_db.tx_params where kapp_id=%s and tx_params_cat_id=%s", [kapp_id, str(cat)])
        if not cur.fetchone():  # rowcount 0 también ocurre cuando el valor ya era el mismo
            cur.execute("insert into kapps_db.tx_params (kapp_id, tx_params_cat_id, valor) values (%s,%s,%s)", [kapp_id, str(cat), str(valor)])


_COLUMNAS_VERSION = """v.id, v.plan_id, v.numero, v.codigo, v.precio_mensual, v.wa_incluidos, v.estado, v.onvo_price_id,
                       p.codigo plan_codigo, p.nombre, p.descripcion, p.moneda, p.precio_incluye_iva, p.visible, p.orden"""


def version_por_id(cur, version_id):
    """Fila de una versión de plan (cualquier estado) con los datos de su plan, o None."""
    if not version_id:
        return None
    cur.execute("select " + _COLUMNAS_VERSION + """ from kapps_db.saas_plan_versiones v
                     join kapps_db.saas_planes p on p.id = v.plan_id where v.id=%s""", [version_id])
    return cur.fetchone()


def version_publicada(cur, plan_codigo):
    """Versión publicada más reciente del plan (por su código: 'free', 'pro'...) o None si no hay (o si las tablas del SaaS no existen).
    Es la que se vende a los contratos nuevos; las suscripciones existentes siguen con la suya."""
    try:
        cur.execute("select " + _COLUMNAS_VERSION + """ from kapps_db.saas_plan_versiones v
                         join kapps_db.saas_planes p on p.id = v.plan_id
                        where p.codigo=%s and p.activo=1 and v.estado='publicada' order by v.numero desc limit 1""", [plan_codigo])
    except Exception as e:
        if esquema_sin_actualizar(e):
            return None
        raise
    return cur.fetchone()


def version_de_contrato(cur, version_id, plan_codigo):
    """Versión con la que se cierra un contrato nuevo: la que quedó fijada al iniciar el pago (version_id, aunque ya no esté publicada)
    o, si no hay, la publicada del plan."""
    return version_por_id(cur, version_id) or version_publicada(cur, plan_codigo)


def _limites_de_version(cur, version_id):
    cur.execute("select clave, valor from kapps_db.saas_plan_version_limites where version_id=%s", [version_id])
    return {f["clave"]: f["valor"] for f in cur.fetchall()}


def plan_de(cur, kapp_id):
    """Suscripción de la KAPP con los datos de su plan y de su versión (version_id, version_codigo, wa_incluidos), o None si es Legado.
    La versión es la propia de la suscripción (plan_version_id), aunque ya esté retirada; si no tiene o no es de su plan, la publicada del plan.
    Si las tablas o columnas del SaaS no existen (el código se desplegó antes que el SQL, o este quedó a medias) también devuelve None: todas las KAPPs se comportan como
    Legado en vez de fallar. Es la puerta de todo el motor (limites, plan_limite, plan_permite, barberos_excedentes, sincronizar_kapp)."""
    try:
        cur.execute("""select s.id suscripcion_id, s.plan_id, p.codigo, p.nombre, s.estado, s.periodo_fin, s.gracia_hasta, s.plan_version_id
                         from kapps_db.saas_suscripciones s join kapps_db.saas_planes p on p.id = s.plan_id
                        where s.kapp_id=%s""", [kapp_id])
        sus = cur.fetchone()
        if not sus:
            return None
        version = version_por_id(cur, sus.pop("plan_version_id"))
        if not version or version["plan_id"] != sus["plan_id"]:
            version = version_publicada(cur, sus["codigo"])
    except Exception as e:
        if esquema_sin_actualizar(e):
            return None
        raise
    sus["version_id"] = version["id"] if version else None
    sus["version_codigo"] = version["codigo"] if version else None
    sus["wa_incluidos"] = version["wa_incluidos"] if version else 0
    return sus


def limites(cur, kapp_id):
    """Límites del plan efectivo más los add-ons; None = Legado. Valor None = ilimitado. Salen de la versión de la suscripción
    (aunque esté retirada); si está degradada, de la versión publicada de Free. Sin versión se usan los límites del plan (saas_plan_limites)."""
    sus = plan_de(cur, kapp_id)
    if not sus:
        return None
    version_id = sus["version_id"]
    plan_id = sus["plan_id"]
    if sus["estado"] == "degradada":
        free = version_publicada(cur, "free")
        version_id = free["id"] if free else None
        if not free:
            cur.execute("select id from kapps_db.saas_planes where codigo='free'")
            plan_id = cur.fetchone()["id"]
    if version_id:
        resultado = _limites_de_version(cur, version_id)
    else:
        cur.execute("select clave, valor from kapps_db.saas_plan_limites where plan_id=%s", [plan_id])
        resultado = {f["clave"]: f["valor"] for f in cur.fetchall()}
    cur.execute("""select a.clave, sum(a.incremento * sa.cantidad) extra
                     from kapps_db.saas_suscripcion_addons sa join kapps_db.saas_addons a on a.id = sa.addon_id
                    where sa.suscripcion_id=%s group by a.clave""", [sus["suscripcion_id"]])
    for f in cur.fetchall():
        if f["clave"] in resultado and resultado[f["clave"]] is None:
            continue  # ilimitado sigue ilimitado
        resultado[f["clave"]] = int(resultado.get(f["clave"]) or 0) + int(f["extra"])
    return resultado


def catalogo_publicado(cur):
    """Versiones publicadas de planes visibles y activos, en orden de presentación, listas para mostrar: cada una con `limites` (dict),
    `paquetes` (paquetes publicados y a la venta que su matriz da a esa versión, por mensajes) y `promocion` (promoción de plan publicada y
    dentro de su ventana, o None). Los borradores no aparecen. Sin tablas del SaaS: lista vacía."""
    try:
        cur.execute("select " + _COLUMNAS_VERSION + """ from kapps_db.saas_plan_versiones v
                         join kapps_db.saas_planes p on p.id = v.plan_id
                        where v.estado='publicada' and p.visible=1 and p.activo=1
                          and v.numero = (select max(x.numero) from kapps_db.saas_plan_versiones x where x.plan_id=v.plan_id and x.estado='publicada')
                        order by p.orden, p.id""")
        versiones = cur.fetchall()
        for v in versiones:
            v["limites"] = _limites_de_version(cur, v["id"])
            cur.execute("""select q.id paquete_version_id, q.codigo, q.descriptor, q.mensajes, q.vigencia_dias, x.precio
                             from kapps_db.saas_paquete_precios x join kapps_db.saas_paquete_versiones q on q.id = x.paquete_version_id
                             join kapps_db.saas_paquetes pq on pq.id = q.paquete_id
                            where x.plan_version_id=%s and x.estado='publicada' and q.estado='publicada' and q.activo=1 and pq.activo=1
                              and (q.venta_desde is null or q.venta_desde <= now()) and (q.venta_hasta is null or q.venta_hasta >= now())
                            order by q.mensajes""", [v["id"]])
            v["paquetes"] = cur.fetchall()
            cur.execute("""select id, nombre, tipo, valor, meses, desde, hasta from kapps_db.saas_promociones
                            where plan_version_id=%s and aplica='plan' and estado='publicada' and desde <= now() and hasta >= now()
                            order by id desc limit 1""", [v["id"]])
            v["promocion"] = cur.fetchone()
    except Exception as e:
        if esquema_sin_actualizar(e):
            return []
        raise
    return versiones


def precio_con_iva(cur, total):
    """Desglosa un precio con IVA incluido: {"total", "base", "iva", "porcentaje"}. El porcentaje es saas_parametros.iva_porcentaje
    (13 si falta); base = total / (1 + porcentaje/100) redondeada al colón y iva = total - base (así siempre suman el total)."""
    cur.execute("select valor from kapps_db.saas_parametros where clave='iva_porcentaje'")
    fila = cur.fetchone()
    try:
        porcentaje = Decimal(str(fila["valor"]).strip()) if fila else Decimal(13)
    except ArithmeticError:
        porcentaje = Decimal(13)
    total = Decimal(str(total))
    base = (total / (1 + porcentaje / 100)).quantize(Decimal(1), rounding=ROUND_HALF_UP)
    return {"total": total, "base": base, "iva": total - base, "porcentaje": porcentaje}


def plan_limite(cur, kapp_id, clave):
    """Límite de la clave; None = ilimitado o Legado."""
    lim = limites(cur, kapp_id)
    return None if lim is None else lim.get(clave)


def plan_permite(cur, kapp_id, clave):
    """Si el plan incluye la función. Legado y sin límite -> True; 0 -> False."""
    valor = plan_limite(cur, kapp_id, clave)
    return True if valor is None else valor > 0


def sincronizar_kapp(cur, kapp_id):
    """Refleja los límites efectivos en kapps.licencias y en los parámetros LICENCIAS y CAJA de BARBERIA."""
    lim = limites(cur, kapp_id)
    if lim is None:
        return
    usuarios, sucursales = lim.get("usuarios"), lim.get("sucursales")
    cur.execute("update kapps_db.kapps set licencias=%s where id=%s", [SIN_LIMITE if usuarios is None else usuarios, kapp_id])
    _escribir_param(cur, kapp_id, "LICENCIAS", SIN_LIMITE if sucursales is None else sucursales)
    caja = lim.get("caja")
    _escribir_param(cur, kapp_id, "CAJA", "1" if (caja is None or caja > 0) else "0")
    _ajustar_usuarios(cur, kapp_id, usuarios)


def _ajustar_usuarios(cur, kapp_id, limite):
    """Usuarios activos (estado=1) dentro del límite. Si sobran, desactiva (estado=0) los más recientes, nunca el nivel 1, y guarda
    sus ids en valores_previos.usuarios_desactivados. Si el límite vuelve a permitirlo, reactiva esos ids en orden (los más antiguos
    primero) hasta llenar el límite. Nunca borra nada. limite None = ilimitado."""
    cur.execute("select id, valores_previos from kapps_db.saas_suscripciones where kapp_id=%s for update", [kapp_id])
    sus = cur.fetchone()
    if not sus:
        return
    try:
        previos = json.loads(sus["valores_previos"]) if sus["valores_previos"] else {}
    except ValueError:
        previos = {}
    guardados = [int(i) for i in previos.get("usuarios_desactivados", [])]
    cur.execute("select id, nivel from kapps_db.accounts where kapp_id=%s and estado=1 order by id", [kapp_id])
    activos = cur.fetchall()
    cambio = False
    if limite is not None and len(activos) > limite:
        for u in reversed(activos):  # los más recientes primero
            if len(activos) <= limite:
                break
            if int(u["nivel"]) == 1:
                continue
            cur.execute("update kapps_db.accounts set estado=0 where id=%s and kapp_id=%s", [u["id"], kapp_id])
            activos.remove(u)
            guardados.append(u["id"])
            cambio = True
    elif guardados:
        restantes = []
        for uid in sorted(set(guardados)):
            if limite is not None and len(activos) >= limite:
                restantes.append(uid)
                continue
            cur.execute("update kapps_db.accounts set estado=1 where id=%s and kapp_id=%s and estado=0", [uid, kapp_id])
            if cur.rowcount:
                activos.append({"id": uid})
        guardados = restantes
        cambio = True
    if cambio:
        previos["usuarios_desactivados"] = sorted(set(guardados))
        cur.execute("update kapps_db.saas_suscripciones set valores_previos=%s where id=%s", [json.dumps(previos), sus["id"]])


def barberos_excedentes(cur, kapp_id):
    """Ids de los barberos activos que no caben en el límite del plan (no reciben citas nuevas). Se conservan los más antiguos
    (menor id) y no se escribe nada en la BD. Legado o sin límite: conjunto vacío."""
    limite = plan_limite(cur, kapp_id, "barberos")
    if limite is None:
        return set()
    cur.execute("select id from brb_barberos where kapp_id=%s and activo=1 order by id", [kapp_id])
    return {f["id"] for f in cur.fetchall()[limite:]}


def aplicar_version(cur, kapp_id, version_id, estado="activa"):
    """Crea o actualiza la suscripción de la KAPP con esa versión de plan (publicada o retirada: una retirada la conservan quienes ya la
    tenían; un borrador nunca se aplica) y sincroniza. Devuelve el id de la suscripción."""
    version = version_por_id(cur, version_id)
    if not version:
        raise ValueError(f"Versión de plan inexistente: {version_id}")
    if version["estado"] == "borrador":
        raise ValueError(f"La versión {version['codigo']} está en borrador: no se puede asignar")
    cur.execute("""select s.id, s.estado, s.ciclo_ancla, p.codigo plan_previo from kapps_db.saas_suscripciones s
                     left join kapps_db.saas_planes p on p.id=s.plan_id where s.kapp_id=%s""", [kapp_id])
    existente = cur.fetchone()
    if existente:
        sid = existente["id"]
        cur.execute("update kapps_db.saas_suscripciones set plan_id=%s, plan_version_id=%s, estado=%s where id=%s",
                    [version["plan_id"], version["id"], estado, sid])
    else:
        cur.execute("select licencias from kapps_db.kapps where id=%s", [kapp_id])
        kapp = cur.fetchone()
        previos = json.dumps({"licencias": kapp["licencias"] if kapp else None,
                              "LICENCIAS": _leer_param(cur, kapp_id, "LICENCIAS"), "CAJA": _leer_param(cur, kapp_id, "CAJA")})
        cur.execute("insert into kapps_db.saas_suscripciones (kapp_id, plan_id, plan_version_id, estado, valores_previos) values (%s,%s,%s,%s,%s)",
                    [kapp_id, version["plan_id"], version["id"], estado, previos])
        sid = cur.lastrowid
    _ciclo_ancla(cur, sid, version, estado, existente)
    sincronizar_kapp(cur, kapp_id)
    return sid


def _ciclo_ancla(cur, sid, version, estado, previa):
    """Ancla del ciclo de los mensajes de WhatsApp incluidos (spec 4.2): el día (de Costa Rica; la conexión trabaja en -06:00) en que un plan de pago
    (cualquiera que no sea Free, aunque admin lo asigne a precio 0) pasó a regir, o en que admin lo asignó. Un plan de pago que sustituye a otro plan de pago
    vigente (activa, morosa o cancelada_fin_periodo, con ancla) conserva su ancla: el ciclo no se mueve por cambiar de versión ni por extender un prepago.
    Free la borra, para que la próxima contratación empiece una nueva. `previa` es la fila de la suscripción antes del cambio (None si es nueva)."""
    if version["plan_codigo"] == "free":
        cur.execute("update kapps_db.saas_suscripciones set ciclo_ancla=null where id=%s", [sid])
        return
    if estado != "activa":
        return
    sigue = (previa and previa["ciclo_ancla"] and previa["estado"] in ("activa", "morosa", "cancelada_fin_periodo")
             and previa["plan_previo"] not in (None, "free"))
    if not sigue:
        cur.execute("update kapps_db.saas_suscripciones set ciclo_ancla=curdate() where id=%s", [sid])


def aplicar_plan(cur, kapp_id, codigo, estado="activa"):
    """Como aplicar_version pero por código de plan: usa la versión publicada de ese plan. ValueError si no hay."""
    version = version_publicada(cur, codigo)
    if not version:
        raise ValueError(f"Plan inexistente o sin versión publicada: {codigo}")
    return aplicar_version(cur, kapp_id, version["id"], estado)


def pasar_a_legado(cur, kapp_id):
    """Restaura los valores previos al plan (y reactiva los usuarios que la degradación desactivó) y borra la suscripción y sus add-ons."""
    cur.execute("select id, valores_previos from kapps_db.saas_suscripciones where kapp_id=%s", [kapp_id])
    sus = cur.fetchone()
    if not sus:
        return
    previos = json.loads(sus["valores_previos"]) if sus["valores_previos"] else {}
    if previos:
        cur.execute("update kapps_db.kapps set licencias=%s where id=%s", [previos.get("licencias"), kapp_id])
        _escribir_param(cur, kapp_id, "LICENCIAS", previos.get("LICENCIAS"))
        _escribir_param(cur, kapp_id, "CAJA", previos.get("CAJA"))
    ids = [int(i) for i in previos.get("usuarios_desactivados") or []]
    if ids:  # los que la degradación dejó inactivos vuelven a estarlo solo si siguen inactivos (a los que el admin cambió no se les toca)
        cur.execute("update kapps_db.accounts set estado=1 where kapp_id=%s and estado=0 and id in (" + ",".join(["%s"] * len(ids)) + ")",
                    [kapp_id] + ids)
    cur.execute("delete from kapps_db.saas_suscripcion_addons where suscripcion_id=%s", [sus["id"]])
    cur.execute("delete from kapps_db.saas_suscripciones where id=%s", [sus["id"]])


def registrar_cobro_alerta(cur, pago, onvo_id, monto=None):
    """Dinero que ONVO (o admin) recibió y que no se pudo aplicar al plan: queda en saas_cobros con alerta=1 para reembolso manual
    (spec §8.1). Idempotente por onvo_id. `pago` es una fila de saas_pagos_prepago: el cobro es concepto 'prepago' y guarda el código
    de su versión (plan_version_id) si la tiene."""
    version = version_por_id(cur, pago.get("plan_version_id"))
    cur.execute("""insert into kapps_db.saas_cobros (kapp_id, suscripcion_id, onvo_id, monto, moneda, fecha, tipo, concepto, version_codigo, alerta)
                   values (%s,%s,%s,%s,%s,now(),'renovacion','prepago',%s,1)
                   on duplicate key update kapp_id=values(kapp_id), suscripcion_id=values(suscripcion_id), alerta=1""",
                [pago["kapp_id"], pago["suscripcion_id"], str(onvo_id)[:80], pago["monto"] if monto is None else monto, pago["moneda"],
                 version["codigo"] if version else None])


def confirmar_pago_prepago(cur, pago_id, actor):
    """Confirma un pago prepago pendiente (lo usan el webhook/verificación de ONVO y la aprobación manual de admin). Idempotente: solo actúa
    si el pago está `pendiente` (devuelve False si no). Con la suscripción y el pago bloqueados: aplica la versión del pago como `activa`,
    extiende periodo_fin `meses` desde max(ahora, periodo_fin) (hora de la BD, igual que el resto de periodo_fin), quita la gracia, registra
    el cobro en saas_cobros (onvo_id = id del intent o `sinpe-<pago_id>`; tipo inicial en el primero, renovacion después; concepto
    `prepago` y version_codigo de la versión pagada) y marca `pagado`.
    La suscripción queda como prepago: se borra el id de una suscripción con tarjeta ya terminada (si no, la tarea diaria no la vencería).
    Si hay una suscripción con tarjeta VIVA (activa, pendiente_pago o morosa) no se extiende nada (nunca se pagan los dos métodos en el mismo
    periodo): el pago pasa a `rechazado` y el cobro queda como alerta para reembolso manual; devuelve False.
    Lo mismo si la suscripción del pago ya no existe (admin pasó la KAPP a Legado, o le asignó después otro plan con otra suscripción) o el
    plan ya no existe: nunca lanza por eso, para que el webhook y la reconciliación no lo reintenten para siempre."""
    cur.execute("select * from kapps_db.saas_pagos_prepago where id=%s for update", [pago_id])
    pago = cur.fetchone()
    if not pago or pago["estado"] != "pendiente":
        return False
    cur.execute("select id, estado, onvo_subscription_id from kapps_db.saas_suscripciones where id=%s for update", [pago["suscripcion_id"]])
    sus = cur.fetchone()
    # la versión que el cliente pagó (aunque ya no esté publicada); un pago anterior a las versiones: la publicada de su plan
    plan = version_por_id(cur, pago.get("plan_version_id"))
    if not plan:
        cur.execute("select codigo from kapps_db.saas_planes where id=%s", [pago["plan_id"]])
        fila = cur.fetchone()
        plan = version_publicada(cur, fila["codigo"]) if fila else None
    cobro = pago["onvo_payment_intent_id"] or "sinpe-%d" % pago_id
    if not sus or not plan:
        motivo = "Pago recibido sin suscripción vigente (la KAPP cambió de plan o pasó a Legado): reembolso manual"
    elif sus["onvo_subscription_id"] and sus["estado"] in ("activa", "pendiente_pago", "morosa"):
        motivo = "Pago recibido con una suscripción con tarjeta viva: reembolso manual"
    else:
        motivo = None
    if motivo:
        registrar_cobro_alerta(cur, pago, cobro)
        cur.execute("""update kapps_db.saas_pagos_prepago set estado='rechazado', resuelto=now(), resuelto_por=%s,
                              motivo_rechazo=%s where id=%s""", [str(actor)[:80], motivo, pago_id])
        return False
    cur.execute("select count(*) n from kapps_db.saas_pagos_prepago where suscripcion_id=%s and estado='pagado'", [sus["id"]])
    tipo = "renovacion" if cur.fetchone()["n"] else "inicial"
    aplicar_version(cur, pago["kapp_id"], plan["id"], "activa")
    cur.execute("""update kapps_db.saas_suscripciones set gracia_hasta=null, onvo_subscription_id=null, pro_pendiente_desde=null,
                          periodo_fin=date_add(greatest(now(), coalesce(periodo_fin, now())), interval %s month) where id=%s""",
                [int(pago["meses"]), sus["id"]])
    cur.execute("""insert into kapps_db.saas_cobros (kapp_id, suscripcion_id, onvo_id, monto, moneda, fecha, tipo, concepto, version_codigo, alerta)
                   values (%s,%s,%s,%s,%s,now(),%s,'prepago',%s,0)
                   on duplicate key update kapp_id=values(kapp_id), suscripcion_id=values(suscripcion_id)""",
                [pago["kapp_id"], sus["id"], cobro[:80], pago["monto"], pago["moneda"], tipo, plan["codigo"]])
    cur.execute("update kapps_db.saas_pagos_prepago set estado='pagado', resuelto=now(), resuelto_por=%s where id=%s", [str(actor)[:80], pago_id])
    return True


def citas_del_dia(cur, kapp_id, fecha_local, tz, excluir_cita=0, bloquear=False):
    """Citas de la KAPP cuyo inicio (guardado en UTC) cae en fecha_local según la zona tz (texto IANA), sin contar las canceladas
    (solo cancelar libera cupo; ausente y completada siguen contando). excluir_cita: id de una cita a ignorar (al reprogramarla).
    bloquear=True hace una lectura con bloqueo (FOR UPDATE): lee lo último confirmado aunque la transacción ya tenga su instantánea
    (REPEATABLE READ); se usa al hacer cumplir el límite. Usa la tabla brb_citas del esquema del módulo."""
    zona = ZoneInfo(tz)
    ini = datetime.combine(fecha_local, time(), tzinfo=zona).astimezone(timezone.utc).replace(tzinfo=None)
    fin = datetime.combine(fecha_local + timedelta(days=1), time(), tzinfo=zona).astimezone(timezone.utc).replace(tzinfo=None)
    cur.execute("""select count(*) n from brb_citas where kapp_id=%s and inicio_utc>=%s and inicio_utc<%s
                      and estado<>'cancelada' and id<>%s""" + (" for update" if bloquear else ""),
                [kapp_id, ini, fin, excluir_cita or 0])
    return cur.fetchone()["n"]


def mensaje_limite(plan_nombre, n, cosa):
    return f"Su plan {plan_nombre} permite {n} {cosa}. Mejore su plan en «Mi plan» para tener más."
