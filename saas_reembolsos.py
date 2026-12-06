"""Reembolsos por retracto (pestaña «Reembolsos» de Planes SaaS). El cliente pide el retracto en tx (tx/saas/retracto.py); aquí el equipo lo resuelve.

Estados de saas_reembolsos: solicitado -> aprobado -> hecho, o solicitado -> rechazado. Cada acción bloquea la fila (FOR UPDATE) y es idempotente: repetirla
sobre una solicitud ya resuelta no cambia nada y avisa cómo quedó.

APROBAR (efectos en la misma transacción; si ONVO falla al cancelar la suscripción no cambia nada y se puede reintentar):
  paquete ...... los mensajes congelados se retiran del lote (mensajes -= n, reservados -= n, movimiento `reembolso`) y la compra pasa a `reembolsado`.
  prepago ...... cada pago SINPE prepago abre su propio plazo (spec §6.4); solo se retracta el ÚLTIMO pago de la KAPP (los anteriores, con pagos posteriores, se
                  gestionan a mano). Se reembolsa ESE pago y periodo_fin se acorta los meses que compró (`_retractar_prepago`): si todavía queda tiempo pagado el plan
                  sigue como está (nada de Free, ni lotes, ni ONVO); si no queda nada pagado, se hace lo mismo que con un plan (siguiente línea).
  plan, prepago . (sin nada pagado que conservar) la suscripción de ONVO se cancela sin dejarla cobrando (saas_onvo.cancelar_seguro; antes se libera su programación) y la KAPP pasa a la versión
                  publicada de Free, sin borrar nada (planes.aplicar_version desactiva solo lo que excede los límites de Free, como una degradación); el lote de
                  mensajes incluidos se cierra al instante (movimiento `vencimiento`).
  diferencia ... la KAPP vuelve de inmediato a la versión anterior (si sigue en la que subió), se el cambio queda `anulado` con onvo_programar=1: admin NO toca
                  programaciones de ONVO; el reintento de tx (cambio_plan.reintentar_programaciones / programar_precio) libera la programación vieja y programa el precio
                  de la versión anterior (normal, o los meses de promoción que queden si su instantánea aún rige). El lote de incluidos lo
                  recompone tx (whatsapp_saldo.asegurar_ciclo al ver otra versión) en el siguiente envío o consulta de saldo.
RECHAZAR: exige un motivo; el paquete descongela sus mensajes (reservados -= n, movimiento `descongelacion`). El rechazo es definitivo.
EL DINERO: ONVO documenta la API de reembolsos (POST /v1/refunds {paymentIntentId, amount}; estados pending, succeeded y failed), así que `reembolsar_onvo`
la usa con un clic en una solicitud aprobada, con la llave de idempotencia `kapps-reembolso-<id>`. El pago a reembolsar es el intent del paquete, de la
diferencia o del prepago; para un plan con tarjeta se obtiene del `paymentIntentId` de la factura (GET /v1/invoices/{id}). Cuando no hay intent (SINPE directo con
comprobante, cobro provisional) o ONVO no lo acepta, el equipo devuelve el dinero a mano (panel de ONVO o transferencia) y usa «Marcar hecho». No se llama a ONVO
dentro de «Aprobar»: así aprobar no mueve dinero por sorpresa y el cierre sigue siendo una decisión explícita. Cuenta del cliente muestra «Reembolsado» y el
recibo solo con el estado `hecho`."""
import logging
import os
from datetime import datetime, timezone
from decimal import Decimal

import saas_onvo
import saas_planes

log = logging.getLogger(__name__)

PREFIJOS_SIN_INTENT = ("inicial-", "sinpe-", "prog-")


class ReembolsoError(Exception):
    """Mensaje para el administrador (main.py lo devuelve como SaasError)."""


def colones(valor):
    return "₡" + "{:,.0f}".format(Decimal(str(valor))).replace(",", ".")


def _entero(valor):
    try:
        n = int(str(valor).strip())
    except (TypeError, ValueError):
        raise ReembolsoError("Solicitud inválida")
    if not 0 < n < 2**31:
        raise ReembolsoError("Solicitud inválida")
    return n


def _bloquear(cur, d):
    cur.execute("select * from kapps_db.saas_reembolsos where id=%s for update", [_entero(d.get("reembolso_id"))])
    r = cur.fetchone()
    if not r:
        raise ReembolsoError("Solicitud inexistente")
    return r


def _titulo(r):
    return {"paquete": "su paquete de WhatsApp", "plan": "su plan", "diferencia": "su cambio de plan", "prepago": "su plan por adelantado"}.get(r["concepto"], "su compra")


# ---------- efectos de aprobar y rechazar ----------
def _lote(cur, r):
    if not r["lote_id"]:
        return None
    cur.execute("select * from kapps_db.saas_wa_lotes where id=%s for update", [r["lote_id"]])
    return cur.fetchone()


def _restituir_vencimientos(cur, r, lote):
    """Deshace la acumulación que esta compra hizo: los lotes cuyo vencimiento extendió vuelven al anterior, salvo que otra compra posterior los haya
    extendido otra vez (un movimiento `acumulacion` posterior en ese lote): entonces conservan la fecha más nueva."""
    cur.execute("""select id, lote_id, vence_previo from kapps_db.saas_wa_movimientos where kapp_id=%s and tipo='acumulacion' and lote_origen_id=%s
                      and vence_previo is not null order by id""", [r["kapp_id"], lote["id"]])
    for m in cur.fetchall():
        cur.execute("select id from kapps_db.saas_wa_lotes where id=%s for update", [m["lote_id"]])
        otro = cur.fetchone()
        cur.execute("select count(*) n from kapps_db.saas_wa_movimientos where lote_id=%s and tipo='acumulacion' and id>%s", [m["lote_id"], m["id"]])
        if otro and not cur.fetchone()["n"]:  # si una compra posterior extendió ese lote (aunque también haya extendido el de esta), su fecha es de ella
            cur.execute("update kapps_db.saas_wa_lotes set vence=%s where id=%s", [m["vence_previo"], otro["id"]])


def _retirar_mensajes(cur, r):
    lote, n = _lote(cur, r), int(r["mensajes"] or 0)
    if lote and n:
        cur.execute("update kapps_db.saas_wa_lotes set reservados=greatest(reservados-%s,0), mensajes=greatest(mensajes-%s,0) where id=%s", [n, n, lote["id"]])
        cur.execute("""insert into kapps_db.saas_wa_movimientos (lote_id, kapp_id, tipo, cantidad, fecha) values (%s,%s,'reembolso',%s,utc_timestamp())""",
                    [lote["id"], r["kapp_id"], n])
    if lote:
        _restituir_vencimientos(cur, r, lote)
    cur.execute("update kapps_db.saas_compras_paquete set estado='reembolsado' where id=%s and kapp_id=%s", [r["referencia_id"], r["kapp_id"]])


def _descongelar(cur, r):
    lote, n = _lote(cur, r), int(r["mensajes"] or 0)
    if lote and n:
        cur.execute("update kapps_db.saas_wa_lotes set reservados=greatest(reservados-%s,0) where id=%s", [n, lote["id"]])
        cur.execute("""insert into kapps_db.saas_wa_movimientos (lote_id, kapp_id, tipo, cantidad, fecha) values (%s,%s,'descongelacion',%s,utc_timestamp())""",
                    [lote["id"], r["kapp_id"], n])


def _cerrar_incluidos(cur, kapp_id):
    cur.execute("select * from kapps_db.saas_wa_lotes where kapp_id=%s and origen='incluido' and vence>utc_timestamp() for update", [kapp_id])
    for lote in cur.fetchall():
        cur.execute("update kapps_db.saas_wa_lotes set vence=utc_timestamp() where id=%s", [lote["id"]])
        cur.execute("""insert into kapps_db.saas_wa_movimientos (lote_id, kapp_id, tipo, cantidad, fecha) values (%s,%s,'vencimiento',%s,utc_timestamp())""",
                    [lote["id"], kapp_id, max(lote["mensajes"] - lote["usados"] - lote["reservados"], 0)])


def _soltar_onvo(cur, sus):
    """Libera la programación y cierra la suscripción de ONVO de la KAPP (si la tiene). ReembolsoError, sin cambios, si no se puede."""
    if not sus["onvo_subscription_id"] and not sus["onvo_schedule_id"]:
        return
    if not os.getenv("ONVO_SECRET_KEY"):
        raise ReembolsoError("La KAPP paga con tarjeta y ONVO no está configurado (falta ONVO_SECRET_KEY): no se puede cancelar su suscripción. No se cambió nada")
    try:
        if sus["onvo_schedule_id"]:
            saas_onvo.liberar_programacion(sus["onvo_schedule_id"])  # un cargo con programación no se cancela sin liberarla
        if sus["onvo_subscription_id"]:
            saas_onvo.cancelar_seguro(sus["onvo_subscription_id"])
    except saas_onvo.OnvoError as e:
        raise ReembolsoError("ONVO no canceló la suscripción con tarjeta de la KAPP (código %s). No se cambió nada; intente de nuevo" % e.status)
    except ValueError:
        raise ReembolsoError("ONVO no informó el estado de la suscripción de la KAPP. No se cambió nada; intente de nuevo")


def _suscripcion(cur, kapp_id):
    cur.execute("select * from kapps_db.saas_suscripciones where kapp_id=%s for update", [kapp_id])
    return cur.fetchone()


def _hay_pagos_posteriores(cur, r):
    """Mismo criterio que tx/saas/retracto.pagos_posteriores: otro pago de plan después de este (extensión prepago, renovación, otro método)."""
    if r["concepto"] == "plan":
        cur.execute("select id, fecha from kapps_db.saas_cobros where id=%s and kapp_id=%s", [r["referencia_id"], r["kapp_id"]])
        c = cur.fetchone()
        if not c:
            return False
        cur.execute("""select count(*) n from kapps_db.saas_cobros where kapp_id=%s and id>%s and concepto in ('plan','prepago','diferencia') and alerta=0 and monto>0""",
                    [r["kapp_id"], c["id"]])
        n = cur.fetchone()["n"]
        cur.execute("select count(*) n from kapps_db.saas_pagos_prepago where kapp_id=%s and estado='pagado' and coalesce(resuelto, creado)>%s", [r["kapp_id"], c["fecha"]])
        return bool(cur.fetchone()["n"] or n)
    cur.execute("select id, coalesce(resuelto, creado) fecha from kapps_db.saas_pagos_prepago where id=%s and kapp_id=%s", [r["referencia_id"], r["kapp_id"]])
    p = cur.fetchone()
    if not p:
        return False
    cur.execute("select count(*) n from kapps_db.saas_pagos_prepago where kapp_id=%s and estado='pagado' and id>%s", [r["kapp_id"], p["id"]])
    n = cur.fetchone()["n"]
    cur.execute("select count(*) n from kapps_db.saas_cobros where kapp_id=%s and concepto in ('plan','diferencia') and alerta=0 and monto>0 and fecha>%s", [r["kapp_id"], p["fecha"]])
    return bool(cur.fetchone()["n"] or n)


def _a_free(cur, r):
    if _hay_pagos_posteriores(cur, r):
        raise ReembolsoError("Este pago tiene pagos posteriores de la KAPP: pasarla a Free perdería lo que pagó después. Gestiónelo a mano "
                             "(rechace la solicitud o ajuste los pagos) y avise al cliente. No se cambió nada")
    sus = _suscripcion(cur, r["kapp_id"])
    if not sus:
        return "La KAPP ya no tiene suscripción (es Legado): solo falta devolver el dinero."
    free = saas_planes.version_publicada(cur, "free")
    if not free:
        raise ReembolsoError("No hay una versión publicada de Free: publíquela antes de aprobar. No se cambió nada")
    _soltar_onvo(cur, sus)
    saas_planes.aplicar_version(cur, r["kapp_id"], free["id"], "activa")
    cur.execute("""update kapps_db.saas_suscripciones set onvo_subscription_id=null, onvo_schedule_id=null, periodo_fin=null, gracia_hasta=null,
                          pro_pendiente_desde=null, cambio_version_id=null, bajada_version_id=null, promo_snapshot=null where id=%s""", [sus["id"]])
    cur.execute("update kapps_db.saas_cambios_plan set estado='anulado', resuelto=now() where kapp_id=%s and estado in ('pendiente','programado')", [r["kapp_id"]])
    _cerrar_incluidos(cur, r["kapp_id"])
    return ""


def _retractar_prepago(cur, r):
    """Aprobar el retracto del último pago prepago: quita de periodo_fin los meses de ESE pago. Si aún queda tiempo pagado (periodo_fin > ahora) la KAPP
    conserva su plan y solo cambia la fecha; si no queda nada, pasa a Free como un primer pago (`_a_free`). Devuelve (aviso, nuevo_fin|None)."""
    if _hay_pagos_posteriores(cur, r):  # mismo bloqueo que _a_free, antes de tocar nada
        raise ReembolsoError("Este pago tiene pagos posteriores de la KAPP: quitarle sus meses perdería lo que pagó después. Gestiónelo a mano "
                             "(rechace la solicitud o ajuste los pagos) y avise al cliente. No se cambió nada")
    cur.execute("select meses from kapps_db.saas_pagos_prepago where id=%s and kapp_id=%s", [r["referencia_id"], r["kapp_id"]])
    pago = cur.fetchone()
    sus = _suscripcion(cur, r["kapp_id"])
    if pago and sus and not sus["onvo_subscription_id"] and sus["periodo_fin"]:
        meses = int(pago["meses"])
        cur.execute("select date_sub(periodo_fin, interval %s month) nuevo, date_sub(periodo_fin, interval %s month) > now() resta from kapps_db.saas_suscripciones where id=%s",
                    [meses, meses, sus["id"]])
        f = cur.fetchone()
        if f["resta"]:
            cur.execute("update kapps_db.saas_suscripciones set periodo_fin=%s where id=%s", [f["nuevo"], sus["id"]])
            return "", f["nuevo"]
    return _a_free(cur, r), None


def _revertir_diferencia(cur, r):
    cur.execute("select onvo_id from kapps_db.saas_cobros where id=%s and kapp_id=%s", [r["referencia_id"], r["kapp_id"]])
    cobro = cur.fetchone()
    cur.execute("select * from kapps_db.saas_cambios_plan where kapp_id=%s and onvo_payment_intent_id=%s and tipo='subida'",
                [r["kapp_id"], cobro["onvo_id"] if cobro else ""])
    cambio = cur.fetchone()
    sus = _suscripcion(cur, r["kapp_id"])
    if not cambio or not sus or sus["plan_version_id"] != cambio["a_version_id"]:
        return "La KAPP ya no está en la versión a la que subió: no se revirtió el plan; solo falta devolver el dinero."
    anterior = saas_planes.version_por_id(cur, cambio["desde_version_id"])
    if not anterior or anterior["estado"] == "borrador":
        raise ReembolsoError("La versión anterior del plan ya no se puede aplicar. No se cambió nada")
    saas_planes.aplicar_version(cur, r["kapp_id"], anterior["id"], "activa")
    # la programación de ONVO la corrige tx: la subida queda `anulado` con onvo_programar=1 y su reintento programa el precio de la versión anterior
    cur.execute("update kapps_db.saas_cambios_plan set estado='anulado', onvo_programar=%s, resuelto=now() where id=%s",
                [1 if sus["onvo_subscription_id"] else 0, cambio["id"]])
    cur.execute("delete from kapps_db.saas_cobros where kapp_id=%s and onvo_id=%s and alerta=1", [r["kapp_id"], "prog-c%d" % cambio["id"]])
    return ""


# ---------- acciones ----------
def aprobar(cur, d, correo):
    """Acción «Aprobar». Devuelve un aviso (texto) o ''."""
    r = _bloquear(cur, d)
    if r["estado"] != "solicitado":
        return "Esa solicitud ya está %s: no se cambió nada" % r["estado"]
    aviso, nuevo_fin = "", None
    if r["concepto"] == "paquete":
        _retirar_mensajes(cur, r)
    elif r["concepto"] == "prepago":
        aviso, nuevo_fin = _retractar_prepago(cur, r)
    elif r["concepto"] == "plan":
        aviso = _a_free(cur, r)
    elif r["concepto"] == "diferencia":
        aviso = _revertir_diferencia(cur, r)
    cur.execute("update kapps_db.saas_reembolsos set estado='aprobado', resuelto=now(), resuelto_por=%s where id=%s", [str(d.get("_actor") or "admin")[:80], r["id"]])
    correo(cur, r["kapp_id"], "Aprobamos su retracto",
           "Hola.\n\nAprobamos su retracto de %s. Le reembolsaremos %s por el mismo medio de pago; puede tardar unos días en reflejarse.%s\n\nVerá el reembolso en Cuenta.\n\nKAPPS.me" % (
               _titulo(r), colones(r["monto"]),
               " Los mensajes sin usar ya salieron de su saldo." if r["concepto"] == "paquete" else
               " Le quitamos los meses de ese pago: su plan queda pagado hasta el %s; no se borró ningún dato." % nuevo_fin.strftime("%d/%m/%Y") if nuevo_fin else
               " Su plan volvió a Free; no se borró ningún dato." if r["concepto"] in ("plan", "prepago") else
               " Su plan volvió a la versión anterior; no se borró ningún dato."))
    return aviso


def rechazar(cur, d, correo):
    """Acción «Rechazar»: motivo obligatorio."""
    r = _bloquear(cur, d)
    if r["estado"] != "solicitado":
        return "Esa solicitud ya está %s: no se cambió nada" % r["estado"]
    motivo = " ".join(str(d.get("motivo") or "").split())
    if not motivo:
        raise ReembolsoError("Escriba el motivo del rechazo")
    if len(motivo) > 255:
        raise ReembolsoError("El motivo admite hasta 255 caracteres")
    if r["concepto"] == "paquete":
        _descongelar(cur, r)
    cur.execute("update kapps_db.saas_reembolsos set estado='rechazado', motivo=%s, resuelto=now(), resuelto_por=%s where id=%s",
                [motivo, str(d.get("_actor") or "admin")[:80], r["id"]])
    correo(cur, r["kapp_id"], "No pudimos aprobar su retracto",
           "Hola.\n\nNo pudimos aprobar su retracto de %s. Motivo: %s%s\n\nSi cree que es un error, responda a este correo.\n\nKAPPS.me" % (
               _titulo(r), motivo, ". Los mensajes sin usar volvieron a su saldo." if r["concepto"] == "paquete" else ""))
    return ""


def _hecho(cur, r, actor, refund_id, correo):
    cur.execute("""update kapps_db.saas_reembolsos set estado='hecho', resuelto=now(), resuelto_por=%s, onvo_refund_id=coalesce(%s, onvo_refund_id)
                    where id=%s and estado='aprobado'""", [actor[:80], (refund_id or "")[:80] or None, r["id"]])
    correo(cur, r["kapp_id"], "Le reembolsamos su pago",
           "Hola.\n\nYa le reembolsamos %s de %s por el mismo medio de pago; puede tardar unos días en reflejarse en su estado de cuenta.\n\nPuede ver el recibo del reembolso en Cuenta.\n\nKAPPS.me" % (
               colones(r["monto"]), _titulo(r)))


def marcar_hecho(cur, d, correo):
    """Acción «Marcar hecho»: el dinero ya se devolvió a mano. Solo una solicitud aprobada; `referencia` (opcional) guarda el id del reembolso."""
    r = _bloquear(cur, d)
    if r["estado"] == "hecho":
        return "Esa solicitud ya estaba marcada como hecha: no se cambió nada"
    if r["estado"] != "aprobado":
        raise ReembolsoError("Solo se marca como hecho un reembolso aprobado (esta está %s)" % r["estado"])
    referencia = " ".join(str(d.get("referencia") or "").split())
    if r["onvo_incierto"]:  # salida manual de la incertidumbre: exige la referencia y la confirmación de que se revisó el panel de ONVO
        if not referencia or str(d.get("confirmo_panel") or "") not in ("1", "true", "True"):
            raise ReembolsoError("No sabemos si ONVO creó el reembolso: pulse «Reintentar», o indique la referencia (la de ONVO o la de la transferencia a mano) "
                                 "y confirme que revisó el panel de ONVO")
        log.warning("Reembolso %s marcado hecho en resultado incierto por %s el %s, referencia %s", r["id"], d.get("_actor") or "admin",
                    datetime.now(timezone.utc).isoformat(timespec="seconds"), referencia)
    if r["onvo_refund_id"] and not r["onvo_incierto"]:  # ONVO ya tiene un reembolso: devolverlo a mano además lo pagaría dos veces, salvo que ONVO diga que falló
        try:
            estado = (saas_onvo.obtener_reembolso(r["onvo_refund_id"]) or {}).get("status") if os.getenv("ONVO_SECRET_KEY") else None
        except saas_onvo.OnvoError:
            estado = None
        if estado != "failed":
            raise ReembolsoError("ONVO ya tiene un reembolso para esta solicitud (%s) y no consta que haya fallado: use «Consultar» en vez de devolverlo a mano" % r["onvo_refund_id"])
    _hecho(cur, r, str(d.get("_actor") or "admin"), referencia, correo)
    cur.execute("update kapps_db.saas_reembolsos set onvo_incierto=0 where id=%s", [r["id"]])
    return ""


def intent_del_pago(cur, r):
    """Id del payment intent que se reembolsa, o None si no se puede por API (SINPE directo, cobro provisional, factura sin intent, ONVO sin responder)."""
    if r["concepto"] == "paquete":
        cur.execute("select onvo_payment_intent_id i from kapps_db.saas_compras_paquete where id=%s and kapp_id=%s", [r["referencia_id"], r["kapp_id"]])
    elif r["concepto"] == "prepago":
        cur.execute("select onvo_payment_intent_id i from kapps_db.saas_pagos_prepago where id=%s and kapp_id=%s", [r["referencia_id"], r["kapp_id"]])
    elif r["concepto"] in ("plan", "diferencia"):
        cur.execute("select onvo_id i from kapps_db.saas_cobros where id=%s and kapp_id=%s", [r["referencia_id"], r["kapp_id"]])
    else:
        return None
    f = cur.fetchone()
    i = (f or {}).get("i")
    if not i or str(i).startswith(PREFIJOS_SIN_INTENT):
        return None
    if r["concepto"] != "plan":
        return str(i)
    try:  # el cobro de un plan con tarjeta guarda la factura: su intent sale de la propia factura
        intent = (saas_onvo.obtener_factura(i) or {}).get("paymentIntentId")
    except saas_onvo.OnvoError:
        return None
    return str(intent) if intent else None


def reembolsar_onvo(cur, d, correo):
    """Acción «Reembolsar por ONVO»: crea el reembolso en ONVO de una solicitud aprobada (o consulta el que ya se creó). `succeeded` la deja `hecho`;
    `pending` la deja aprobada con el id guardado (volver a pulsar consulta el resultado); `failed` o cualquier error: aviso y se devuelve a mano."""
    r = _bloquear(cur, d)
    if r["estado"] == "hecho":
        return "Esa solicitud ya estaba marcada como hecha: no se cambió nada"
    if r["estado"] != "aprobado":
        raise ReembolsoError("Solo se reembolsa una solicitud aprobada (esta está %s)" % r["estado"])
    if not os.getenv("ONVO_SECRET_KEY"):
        raise ReembolsoError("ONVO no está configurado (falta ONVO_SECRET_KEY): devuelva el dinero a mano y use «Marcar hecho»")
    actor = str(d.get("_actor") or "admin")
    fallidos = [x for x in (r["onvo_refunds_fallidos"] or "").split(",") if x]
    intentos = int(r["onvo_intentos"] or 0)  # fallos definitivos previos: cada intento nuevo tras uno usa llave nueva
    llave = "kapps-reembolso-%d" % r["id"] + ("-%d" % intentos if intentos else "")  # cada intento nuevo tras un fallo definitivo usa llave nueva
    try:
        if r["onvo_refund_id"]:
            resp = saas_onvo.obtener_reembolso(r["onvo_refund_id"])
        else:
            intent = intent_del_pago(cur, r)
            if not intent:
                raise ReembolsoError("Este pago no se puede reembolsar por la API de ONVO (no tiene un intent de ONVO: SINPE con comprobante o cobro provisional). "
                                     "Devuelva el dinero a mano y use «Marcar hecho»")
            resp = saas_onvo.crear_reembolso(intent, int((Decimal(str(r["monto"])) * 100).to_integral_value()), llave)
            if not isinstance(resp, dict) or not resp.get("id"):
                raise ReembolsoError("ONVO no devolvió el id del reembolso: revise el panel de ONVO antes de reintentar")
            cur.execute("update kapps_db.saas_reembolsos set onvo_refund_id=%s, onvo_incierto=0 where id=%s", [str(resp["id"])[:80], r["id"]])
    except saas_onvo.OnvoError as e:
        if not r["onvo_refund_id"] and (e.status in (0, 408, 429) or e.status >= 500):  # transitorio: no sabemos si ONVO lo creó; se reintenta con la MISMA llave
            cur.execute("update kapps_db.saas_reembolsos set onvo_incierto=1 where id=%s", [r["id"]])
            return ("No sabemos si ONVO creó el reembolso (código %s). Pulse «Reintentar»: usa la misma llave y no se duplica. "
                    "No lo devuelva a mano todavía" % e.status)
        if r["onvo_incierto"]:
            raise ReembolsoError("ONVO rechazó el reintento (código %s). Revise el panel de ONVO: si el reembolso ya existe o lo devolvió a mano, "
                                 "use «Marcar hecho» con la referencia" % e.status)
        raise ReembolsoError("ONVO no aceptó el reembolso (código %s). Revise el pago en el panel de ONVO; si hay que devolverlo a mano use «Marcar hecho»" % e.status)
    estado = (resp or {}).get("status") if isinstance(resp, dict) else None
    refund_id = str(resp.get("id") or r["onvo_refund_id"] or "") if isinstance(resp, dict) else r["onvo_refund_id"]
    if estado == "succeeded":
        _hecho(cur, r, actor, refund_id, correo)
        return ""
    if estado == "failed":  # el id fallido se conserva en el historial de la fila, y se suelta el vigente: así «Marcar hecho» vuelve a ser posible
        cur.execute("update kapps_db.saas_reembolsos set onvo_refund_id=null, onvo_incierto=0, onvo_intentos=onvo_intentos+1, onvo_refunds_fallidos=%s where id=%s",
                    [",".join(fallidos + [refund_id]), r["id"]])
        return "ONVO reportó que el reembolso falló (%s). Devuelva el dinero a mano y use «Marcar hecho»; si prefiere reintentar por ONVO, verifique antes que no se haya devuelto a mano" % ((resp or {}).get("failureReason") or "sin detalle")
    return "ONVO recibió el reembolso y lo está procesando (%s). Pulse «Consultar» en unos minutos para ver el resultado" % (estado or "pendiente")
