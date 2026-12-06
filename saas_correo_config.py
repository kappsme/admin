"""Correo saliente de la plataforma: configuración editable desde Admin, contraseña cifrada y envío con credenciales propias por mensaje.

Este archivo no importa nada del proyecto (se copia byte a byte a admin/saas_correo_config.py; verificar con `cmp`).

DÓNDE VIVE LA CONFIGURACIÓN: kapps_db.saas_parametros (clave/valor). Solo Admin la escribe; TX y Admin la leen al enviar, con un caché de
CACHE_SEGUNDOS, así que un cambio rige sin reiniciar. Cada app registra con `registrar_lector` una función que devuelve {clave: valor} de esas
filas (este módulo no toca la base). Orden: BD, luego .env (MAIL_SERVER, MAIL_PORT, MAIL_USERNAME, MAIL_PASSWORD, MAIL_SENDER, SOPORTE_CORREO),
luego nada. Si la BD tiene servidor se usa su conjunto completo (nunca se mezcla un usuario de la BD con la contraseña del .env).

CONTRASEÑAS CIFRADAS: Fernet (paquete `cryptography`) con CONFIG_LLAVE del .env (una o varias llaves separadas por coma: la primera cifra, todas
descifran). Un valor cifrado empieza con PREFIJO («enc:v1:»); lo demás es texto plano heredado y se acepta tal cual hasta que se guarde de nuevo
(`proteger`). Generar la llave:  python3 -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"

CREDENCIALES POR MENSAJE: `configuracion()` y `con_credenciales()` devuelven diccionarios nuevos; el envío (`enviar_mensaje`, `kwargs_mailman`) usa solo
el diccionario que recibe. Nunca se escribe en un estado compartido (ni en app.config) para cambiar de cuenta, así que dos envíos simultáneos con
cuentas distintas no se cruzan. La contraseña nunca se registra: los errores pasan por `redactar`."""
import logging
import os
import re
import smtplib
import ssl
import time
from email.message import EmailMessage
from email.utils import formataddr

log = logging.getLogger("saas.correo_config")

PREFIJO = "enc:v1:"
CACHE_SEGUNDOS = 30
TIEMPO_ESPERA = 20
SEGURIDADES = ("ninguna", "starttls", "ssl")
CLAVES = ("correo_servidor", "correo_puerto", "correo_seguridad", "correo_usuario", "correo_remitente", "correo_remitente_nombre",
          "correo_clave", "correo_clave_fecha", "correo_avisos")
COMANDO_LLAVE = 'python3 -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"'
_CORREO = re.compile(r"^[^@\s,;<>]+@[^@\s,;<>]+\.[^@\s,;<>]+$")


class CorreoError(Exception):
    """Problema de configuración o de envío; el mensaje se puede mostrar al administrador (nunca contiene la contraseña)."""


class SinLlave(CorreoError):
    """Falta CONFIG_LLAVE (o no es válida) o no está instalado `cryptography`."""


# ---------- cifrado ----------
def _fernet():
    texto = (os.getenv("CONFIG_LLAVE") or "").strip().strip('"').strip("'")
    if not texto:
        raise SinLlave("Falta CONFIG_LLAVE en el .env. Cree una con: " + COMANDO_LLAVE)
    try:
        from cryptography.fernet import Fernet, MultiFernet
        return MultiFernet([Fernet(k.strip().encode()) for k in texto.split(",") if k.strip()])
    except ImportError:
        raise SinLlave("No está instalado el paquete «cryptography» en este servidor.") from None
    except Exception:
        raise SinLlave("CONFIG_LLAVE no es una llave válida. Cree una con: " + COMANDO_LLAVE) from None


def llave_disponible():
    try:
        _fernet()
        return True
    except SinLlave:
        return False


def es_cifrado(valor):
    return isinstance(valor, str) and valor.startswith(PREFIJO)


def cifrar(texto):
    """Texto plano -> «enc:v1:<token>». Un valor ya cifrado (que se descifra con la llave actual) se devuelve igual: guardar dos veces no lo
    cifra dos veces. Uno con el prefijo que NO se descifra es texto plano que casualmente empieza así: se cifra completo."""
    if es_cifrado(texto):
        try:
            descifrar(texto)
            return texto
        except SinLlave:
            raise
        except CorreoError:
            pass
    return PREFIJO + _fernet().encrypt(str(texto).encode("utf-8")).decode("ascii")


def descifrar(valor):
    """«enc:v1:…» -> texto plano. Sin el prefijo es un valor heredado en texto plano y se devuelve tal cual."""
    if not es_cifrado(valor):
        return valor
    try:
        return _fernet().decrypt(valor[len(PREFIJO):].encode("ascii")).decode("utf-8")
    except SinLlave:
        raise
    except Exception:
        raise CorreoError("No se pudo descifrar la contraseña de correo: CONFIG_LLAVE cambió o el valor está dañado. Guárdela de nuevo.") from None


def proteger(valor):
    """Para guardar: cifra si hay valor; vacío queda vacío. Sin llave lanza SinLlave (nunca se guarda en claro)."""
    return cifrar(valor) if valor else valor


# ---------- lectura de la configuración ----------
_lector = None
_cache = (0.0, None)


def registrar_lector(funcion):
    """funcion() -> {clave: valor} con las filas correo_* de saas_parametros."""
    global _lector
    _lector = funcion
    invalidar()


def invalidar():
    global _cache
    _cache = (0.0, None)


def _puerto(valor, defecto):
    try:
        n = int(str(valor).strip())
        return n if 1 <= n <= 65535 else defecto
    except (TypeError, ValueError):
        return defecto


def _vacio(valor):
    return not str(valor or "").strip()


def _remitente(direccion, nombre):
    direccion = str(direccion or "").strip()
    nombre = str(nombre or "").strip()
    return formataddr((nombre, direccion)) if nombre and direccion else direccion


def _de_entorno():
    puerto = _puerto(os.getenv("MAIL_PORT"), 587)
    usuario = os.getenv("MAIL_USERNAME") or ""
    return {"origen": "env", "servidor": os.getenv("MAIL_SERVER") or "", "puerto": puerto,
            "seguridad": "auto",  # como siempre: SSL en 465; en los demás, sin forzar nada
            "usuario": usuario, "clave": os.getenv("MAIL_PASSWORD") or "", "remitente": os.getenv("MAIL_SENDER") or usuario,
            "avisos": os.getenv("SOPORTE_CORREO") or "", "error": None}


def _de_filas(filas):
    clave, error = "", None
    try:
        clave = descifrar(filas.get("correo_clave") or "") or ""
    except CorreoError as e:
        error = str(e)
    seguridad = filas.get("correo_seguridad")
    usuario = (filas.get("correo_usuario") or "").strip()
    return {"origen": "bd", "servidor": filas.get("correo_servidor").strip(), "puerto": _puerto(filas.get("correo_puerto"), 587),
            "seguridad": seguridad if seguridad in SEGURIDADES else "starttls",
            "usuario": usuario, "clave": clave,
            "remitente": _remitente(filas.get("correo_remitente") or usuario, filas.get("correo_remitente_nombre")),
            "avisos": filas.get("correo_avisos") or "", "error": error}


def _leer_filas():
    if _lector is None:
        return {}
    try:
        return {k: v for k, v in (_lector() or {}).items() if k in CLAVES}
    except Exception as e:  # tabla inexistente o BD caída: se sigue con el .env
        log.error("No se pudo leer la configuración de correo de la BD (%s)", type(e).__name__)
        return {}


def configuracion(forzar=False):
    """Configuración efectiva (diccionario nuevo en cada llamada). 'servidor' vacío = sin correo configurado.
    'avisos' es el «Correo para avisos de la plataforma» (BD) o SOPORTE_CORREO (.env). Se cachean las filas de la BD
    (CACHE_SEGUNDOS); el .env se lee siempre en vivo."""
    global _cache
    ahora = time.monotonic()
    marca, filas = _cache
    if forzar or filas is None or ahora - marca > CACHE_SEGUNDOS:
        filas = _leer_filas()
        _cache = (ahora, filas)
    cfg = _de_filas(filas) if not _vacio(filas.get("correo_servidor")) else _de_entorno()
    if _vacio(filas.get("correo_avisos")):
        cfg["avisos"] = os.getenv("SOPORTE_CORREO") or ""
    else:
        cfg["avisos"] = filas["correo_avisos"]
    return cfg


def avisos():
    """Texto con el/los correos para avisos de la plataforma (separados por coma); el llamador lo valida."""
    return configuracion()["avisos"]


def con_credenciales(cfg, usuario, clave, remitente=None):
    """Copia de cfg con otra cuenta (la de una KAPP). `clave` puede venir cifrada («enc:v1:») o en texto plano heredado.
    Sin usuario devuelve cfg sin cambios. Lanza CorreoError si el valor cifrado no se puede descifrar."""
    nueva = dict(cfg)
    if _vacio(usuario):
        return nueva
    nueva.update(usuario=str(usuario).strip(), clave=descifrar(clave or "") or "", remitente=str(remitente or usuario).strip(), error=None)
    return nueva


# ---------- envío ----------
def redactar(texto, cfg=None):
    """Quita la contraseña (y su forma entre comillas) de un texto de error."""
    texto = str(texto)
    clave = (cfg or {}).get("clave")
    if clave:
        texto = texto.replace(clave, "***").replace(repr(clave), "***")
    return texto


def kwargs_mailman(cfg):
    """Argumentos del backend SMTP de Flask-Mailman (`mail.get_connection(**kwargs)`): una conexión propia por envío."""
    if cfg.get("error"):
        raise CorreoError(cfg["error"])
    seguridad = cfg.get("seguridad")
    con_ssl = seguridad == "ssl" or (seguridad == "auto" and cfg.get("puerto") == 465)
    datos = {"host": cfg.get("servidor") or None, "port": cfg.get("puerto"), "username": cfg.get("usuario") or "",
             "password": cfg.get("clave") or "", "use_ssl": con_ssl, "use_tls": seguridad == "starttls", "timeout": TIEMPO_ESPERA}
    return datos


def _abrir(cfg):
    if cfg.get("error"):
        raise CorreoError(cfg["error"])
    if not cfg.get("servidor"):
        raise CorreoError("El correo saliente no está configurado (falta el servidor).")
    seguridad, puerto = cfg.get("seguridad"), cfg.get("puerto") or 587
    verificar = seguridad in ("starttls", "ssl")  # configurado en la BD: se verifica el certificado del servidor; el respaldo «auto» queda como antes
    contexto = ssl.create_default_context() if verificar else None
    if seguridad == "ssl" or (seguridad == "auto" and puerto == 465):
        smtp = smtplib.SMTP_SSL(cfg["servidor"], puerto, timeout=TIEMPO_ESPERA, context=contexto)
    else:
        smtp = smtplib.SMTP(cfg["servidor"], puerto, timeout=TIEMPO_ESPERA)
    try:
        smtp.ehlo()
        if seguridad == "starttls" or (seguridad == "auto" and smtp.has_extn("starttls")):
            smtp.starttls(context=contexto)
            smtp.ehlo()
        if cfg.get("usuario"):
            smtp.login(cfg["usuario"], cfg.get("clave") or "")
    except Exception:
        try:
            smtp.close()
        except Exception:
            pass
        raise
    return smtp


def mensaje(cfg, destinos, asunto, texto, html=None):
    msg = EmailMessage()
    msg["Subject"] = asunto
    msg["From"] = cfg.get("remitente") or cfg.get("usuario") or ""
    msg["To"] = ", ".join(destinos)
    msg.set_content(texto)
    if html:
        msg.add_alternative(html, subtype="html")
    return msg


def enviar_mensaje(cfg, msg):
    """Envía un EmailMessage (stdlib) con la conexión y credenciales de cfg. Lanza la excepción de smtplib si falla (sin redactar:
    quien la muestre debe pasarla por `redactar`)."""
    with _abrir(cfg) as smtp:
        smtp.send_message(msg)


def probar(cfg, destino):
    """Envía un correo de prueba. -> (ok, texto). El texto de un fallo es el error exacto del servidor con la contraseña tapada."""
    destino = str(destino or "").strip()
    if not _CORREO.match(destino):
        return False, "Escriba un correo de destino válido."
    try:
        enviar_mensaje(cfg, mensaje(cfg, [destino], "Prueba de correo de KAPPS.me",
                                    "Este es un correo de prueba de la configuración de correo de KAPPS.me. Si lo recibió, el envío funciona."))
    except smtplib.SMTPResponseException as e:
        detalle = e.smtp_error.decode("utf-8", "replace") if isinstance(e.smtp_error, bytes) else str(e.smtp_error)
        return False, redactar("%s %s: %s" % (type(e).__name__, e.smtp_code, detalle), cfg)
    except CorreoError as e:
        return False, redactar(e, cfg)
    except Exception as e:
        return False, redactar("%s: %s" % (type(e).__name__, e), cfg)
    return True, "Correo de prueba enviado a %s." % destino
