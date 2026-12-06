"""Envío de correos desde Admin con smtplib (librería estándar; sin dependencias nuevas).
Usa la cuenta configurada en Admin > Planes SaaS > Correo (BD, con la contraseña cifrada); si no hay, las variables MAIL_SERVER, MAIL_PORT,
MAIL_USERNAME, MAIL_PASSWORD y MAIL_SENDER del .env (ver saas_correo_config.py). Un error nunca interrumpe la acción: se registra y se devuelve False."""
import logging
import smtplib

import saas_correo_config

log = logging.getLogger(__name__)


def enviar(destinos, asunto, cuerpo):
    destinos = [d for d in (destinos or []) if d]
    cfg = saas_correo_config.configuracion()
    if not destinos or not cfg["servidor"]:
        return False
    try:
        saas_correo_config.enviar_mensaje(cfg, saas_correo_config.mensaje(cfg, destinos, asunto, cuerpo))
        return True
    except Exception as e:
        log.error("No se pudo enviar el correo «%s» (%s)", asunto, type(e).__name__)
        return False
