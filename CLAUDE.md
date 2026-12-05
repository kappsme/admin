# CLAUDE.md

Admin de Kapps (Flask + MySQL), app hermana de `../tx`. Código, comentarios e interfaz en español. La guía completa del proyecto está en `../tx/CLAUDE.md`.

## Planes SaaS
- **Antes de desplegar este código (TX y Admin) hay que correr el SQL del SaaS** (`../kappsdb/SQL_DDL_DML_UPDATES.sql`, bloques 2026-12-04, con un usuario con CREATE/ALTER) en `kapps_db`, `kapps_db_pre`, `tx` y `tx_pre`. Ver «Pasar el SaaS a producción» en `../tx/CLAUDE.md`.
- `saas_planes.py` es una **copia idéntica** (byte a byte) de `../tx/saas/planes.py`. No se edita aquí: se cambia en TX y se vuelve a copiar después de **cada** cambio. Comprobar con `cmp ../tx/saas/planes.py saas_planes.py` (sin salida = idénticos).
- `saas_onvo.py` es el cliente ONVO mínimo de admin (crear producto y precio, y cancelar la suscripción con tarjeta en las acciones 5 y 6); duplica a propósito a `../tx/saas/onvo.py` y lee `ONVO_SECRET_KEY` al llamar.
- Pantalla: `GET /saas` (`templates/saas.html` + `static/saas.js`); acciones por `POST /crud_saas` con `saas_accion` 1 a 11 (`SAAS_ACCIONES` en `main.py`); comprobantes de SINPE en `/saas/comprobante/<pago_id>`.
- Pruebas (dentro del contenedor): `docker exec -w /app/codigo tx-admin-1 python3 -m unittest tests.test_saas_precios tests.test_saas_pagos`.
