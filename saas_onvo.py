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
