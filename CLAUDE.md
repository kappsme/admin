# CLAUDE.md

Admin de Kapps (Flask + MySQL), app hermana de `../tx`. Código, comentarios e interfaz en español. La guía completa del proyecto está en `../tx/CLAUDE.md`.

## Planes SaaS
- **Antes de desplegar este código (TX y Admin) hay que correr el SQL del SaaS** (`../kappsdb/SQL_DDL_DML_UPDATES.sql`, bloques 2026-12-04, con un usuario con CREATE/ALTER) en `kapps_db`, `kapps_db_pre`, `tx` y `tx_pre`. Ver «Pasar el SaaS a producción» en `../tx/CLAUDE.md`.
- `saas_planes.py` es una **copia idéntica** (byte a byte) de `../tx/saas/planes.py`. No se edita aquí: se cambia en TX y se vuelve a copiar después de **cada** cambio. Comprobar con `cmp ../tx/saas/planes.py saas_planes.py` (sin salida = idénticos).
- `saas_onvo.py` es el cliente ONVO mínimo de admin (crear producto y precio, y cancelar la suscripción con tarjeta en las acciones 5 y 6); duplica a propósito a `../tx/saas/onvo.py` y lee `ONVO_SECRET_KEY` al llamar.
- Pantalla: `GET /saas` (`templates/saas.html` + `static/saas.js`); acciones por `POST /crud_saas` con `saas_accion` 1 a 11 (`SAAS_ACCIONES` en `main.py`); comprobantes de SINPE en `/saas/comprobante/<pago_id>`.
- Pruebas (dentro del contenedor): `docker exec -w /app/codigo tx-admin-1 python3 -m unittest tests.test_saas_precios tests.test_saas_pagos`.

### Checklist de producción (cuenta, paquetes de WhatsApp y tarea diaria)
En este orden (el mismo que en `../tx/CLAUDE.md`):

1. **Respaldar la base de datos** (todos los esquemas: `kapps_db`, `tx` y sus `_pre`).
2. **Correr `kappsdb/SQL_DDL_DML_UPDATES.sql` antes de desplegar el código** (con un usuario con CREATE/ALTER; nunca la contraseña root en scripts ni en la app). Agrega, entre otras, `saas_avisos_enviados` y las columnas `intento_programar` y `revisado`. Para el sandbox (`kapps_db_pre`, `tx_pre`) generar la variante con `./sql_ambiente.sh kapps_db_pre` y correrla también.
3. **Desplegar TX y Admin**, reconstruyendo la imagen de Admin: ahora necesita `cryptography`.
4. **Fijar `CONFIG_LLAVE`**, idéntica en los `.env` de TX y Admin y **sin cambiarla después** (si cambia hay que guardar de nuevo las contraseñas de correo). Generarla con `python3 -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`.
5. **Admin › Correo**: guardar la cuenta de correo de la plataforma y enviar la prueba.
6. **ONVO**: (a) crear el webhook `https://<dominio>/webhooks/onvo` y copiar su secreto a `ONVO_WEBHOOK_SECRET`; (b) poner las llaves **live**; (c) en la primera corrida real confirmar el nombre del campo dueño de las programaciones de suscripción (`subscription-schedules`) y los campos de sus respuestas; (d) confirmar que los reembolsos funcionan (`POST /v1/refunds`).
7. **Cron diario** de la tarea (una vez al día): `curl -X POST -H "X-Tarea-Token: <SAAS_CRON_TOKEN>" https://<dominio>/saas/tareas/diaria`. La tarea vence lotes, avisa una sola vez (por vencer, 100 %, renovación), reinicia ciclos, barre reservas colgadas (>30 min), vence pagos pendientes de más de 24 h tras consultarlos en ONVO y aplica las bajadas pendientes.
8. **Publicar el catálogo** en Admin › Planes SaaS: planes, paquetes, matriz de precios y términos (todo nace en borrador). **Un abogado debe revisar los términos y los textos legales** antes de publicar.
9. **Rotar la contraseña de correo por defecto** que aparece en los volcados semilla (`DB.sql` y similares).
10. **Límites conocidos**: el prorrateo usa el precio de lista, no el promocional; pasar de tarjeta a SINPE pierde los meses de promoción que queden; un segundo intento de pago pasados 10 minutos puede terminar en doble pago (queda como alerta y reembolso manual); si la renovación con tarjeta cae entre la aprobación de un reembolso y el reintento diario, un periodo puede cobrarse al precio anterior; las credenciales de correo propias de cada KAPP se envían al servidor SMTP de la plataforma.
