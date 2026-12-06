"""Cliente ONVO mínimo para admin (producto, precio y cancelar una suscripción). Duplica a propósito tx/saas/onvo.py: son apps separadas.

Ver el bloque de documentación confirmada en tx/saas/onvo.py. La llave se lee de ONVO_SECRET_KEY al llamar.
"""
import os

import requests

URL_BASE = "https://api.onvopay.com/v1"


class OnvoError(Exception):
    def __init__(self, status, cuerpo):
        super().__init__("ONVO respondió %s" % status)  # nunca incluye la llave
        self.status = status
        self.cuerpo = cuerpo


def _api(metodo, ruta, datos=None, idempotencia=None):
    cabeceras = {"Authorization": "Bearer %s" % os.getenv("ONVO_SECRET_KEY", ""), "Content-Type": "application/json"}
    if idempotencia:
        cabeceras["Idempotency-Key"] = idempotencia
    try:
        r = requests.request(metodo, URL_BASE + ruta, json=datos, headers=cabeceras, timeout=15)
    except requests.RequestException as e:  # solo el nombre de la clase: el mensaje podría traer datos de la petición
        raise OnvoError(0, {"error": type(e).__name__}) from None
    try:
        cuerpo = r.json()
    except ValueError:
        cuerpo = r.text
    if not 200 <= r.status_code < 300:
        raise OnvoError(r.status_code, cuerpo)
    return cuerpo


def cancelar_suscripcion(sub_id):
    """Cancelación inmediata (DELETE /subscriptions/{id}, igual que tx/saas/onvo.py): la usan las acciones 5 y 6 de Planes SaaS."""
    return _api("DELETE", "/subscriptions/%s" % sub_id)


VIVAS = ("active", "trialing", "past_due", "unpaid", "incomplete")  # estados de ONVO en que la suscripción todavía puede cobrar


def obtener_suscripcion(sub_id):
    return _api("GET", "/subscriptions/%s" % sub_id)


def cancelar_seguro(sub_id):
    """Cierra una suscripción de ONVO sin dejarla cobrando (igual que tx/saas/cambio_plan._cancelar_en_onvo): primero consulta y solo cancela si
    sigue viva; si cancelar falla con 400/404/409 vuelve a consultar y, si ya no cobra, no hay nada más que hacer. Sin estado informado lanza
    ValueError (no se sabe si cobra). Un error de ONVO distinto se propaga."""
    def estado():
        try:
            valor = (obtener_suscripcion(sub_id) or {}).get("status")
        except OnvoError as e:
            if e.status == 404:
                return "canceled"
            raise
        if not valor:
            raise ValueError("ONVO no informó el estado de la suscripción")
        return valor
    if estado() not in VIVAS:
        return
    try:
        cancelar_suscripcion(sub_id)
    except OnvoError as e:
        if e.status not in (400, 404, 409) or estado() in VIVAS:
            raise


def liberar_programacion(programacion_id):
    """La programación termina y el cargo recurrente sigue cobrando sus ítems actuales (el precio de hoy). 400/404/409 = ya no estaba activa."""
    try:
        return _api("POST", "/subscription-schedules/%s/release" % programacion_id, {})
    except OnvoError as e:
        if e.status not in (400, 404, 409):
            raise


def obtener_factura(factura_id):
    """GET /invoices/{id}: la renovación trae `paymentIntentId`, el pago que se reembolsa (documentado en el OpenAPI de ONVO)."""
    return _api("GET", "/invoices/%s" % factura_id)


def crear_reembolso(payment_intent_id, monto_centimos, idempotencia):
    """POST /refunds {paymentIntentId, amount, reason} (https://docs.onvopay.com/payments/refunds; OpenAPI: Refund). Estado: pending | succeeded | failed."""
    return _api("POST", "/refunds", {"paymentIntentId": payment_intent_id, "amount": int(monto_centimos), "reason": "requested_by_customer"},
                idempotencia=idempotencia)


def obtener_reembolso(refund_id):
    return _api("GET", "/refunds/%s" % refund_id)


def crear_producto(nombre):
    return _api("POST", "/products", {"name": nombre})["id"]


def crear_precio(product_id, monto_centimos, moneda):
    """Precio recurrente mensual. unitAmount va en la unidad menor de la moneda (céntimos)."""
    return _api("POST", "/prices", {
        "productId": product_id, "currency": moneda, "type": "recurring",
        "unitAmount": int(monto_centimos), "recurring": {"interval": "month", "intervalCount": 1},
    })["id"]


def obtener_precio(price_id):
    """GET /prices/{id}: lo usa Publicar para reutilizar un precio ya existente solo si su monto, moneda y recurrencia coinciden."""
    return _api("GET", "/prices/%s" % price_id)
