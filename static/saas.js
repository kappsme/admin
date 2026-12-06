// Pantalla «Planes SaaS»: cada formulario o botón envía su acción a /crud_saas (saas_accion 5 a 11, el catálogo por versiones 12 a 27 y los reembolsos 28 a 31 y el correo 32 y 33; las acciones 1 a 4 del editor anterior ya no se usan).
(function () {
  var root = document.getElementById('saas-root');
  if (!root) return;

  function enviar(payload, exito) {
    return fetch($SCRIPT_ROOT + '/crud_saas', {
      method: 'POST',
      headers: { 'Content-type': 'application/json; charset=UTF-8' },
      body: JSON.stringify(payload)
    }).then(function (r) { return r.json(); }).then(function (json) {
      if (json.result === 'success') {
        // un aviso (p. ej. ONVO sin configurar) se muestra aunque el guardado haya salido bien
        ui.toast((exito || 'Guardado') + (json.reason ? '. ' + json.reason : ''), json.reason ? 'error' : 'ok');
        return true;
      }
      ui.toast(json.reason || 'No se pudo guardar', 'error');
      return false;
    }).catch(function () { ui.toast('Error de conexión', 'error'); return false; });
  }

  // Tras cambios que alteran las listas (suscripciones, add-ons asignados) se recarga la página recordando la pestaña
  function recargar() {
    var activa = root.querySelector('#saas-tabs .nav-link.active');
    if (activa) sessionStorage.setItem('saas_tab', activa.id);
    location.reload();
  }
  var recordada = sessionStorage.getItem('saas_tab');
  if (recordada && document.getElementById(recordada)) bootstrap.Tab.getOrCreateInstance(document.getElementById(recordada)).show();

  function valor(form, nombre) { return form.elements[nombre].value; }

  // Catálogo por versiones (12 a 27). Formularios: data-accion + campos con name (lim_* = límites, casillas = 0/1); se recarga al guardar.
  root.querySelectorAll('.saas-f').forEach(function (form) {
    form.addEventListener('submit', function (e) {
      e.preventDefault();
      var payload = { saas_accion: form.dataset.accion }, limites = {}, hayLimites = false;
      Array.prototype.forEach.call(form.elements, function (el) {
        if (!el.name) return;
        var v = el.type === 'checkbox' ? (el.checked ? 1 : 0) : el.value;
        if (el.name.indexOf('lim_') === 0) { limites[el.name.slice(4)] = v; hayLimites = true; } else payload[el.name] = v;
      });
      if (hayLimites) payload.limites = limites;
      enviar(payload, form.dataset.ok).then(function (ok) { if (ok) recargar(); });
    });
  });

  // Botones del catálogo: «Publicar» pide confirmación con el resumen; las demás acciones (Editar, Quitar, Retirar) van directo o con su aviso
  function accionBoton(btn, exito, antes) {
    var payload = JSON.parse(btn.dataset.campos);
    payload.saas_accion = btn.dataset.accion;
    function ir() { enviar(payload, exito).then(function (ok) { if (ok) recargar(); }); }
    if (antes) ui.confirm(antes.texto, { titulo: antes.titulo, ok: antes.ok }).then(function (si) { if (si) ir(); }); else ir();
  }
  root.querySelectorAll('.saas-publicar').forEach(function (btn) {
    btn.addEventListener('click', function () {
      accionBoton(btn, 'Publicado', { texto: btn.dataset.resumen, titulo: btn.dataset.titulo, ok: btn.dataset.ok || 'Publicar' });
    });
  });
  root.querySelectorAll('.saas-accion').forEach(function (btn) {
    btn.addEventListener('click', function () {
      var aviso = btn.dataset.confirmar;
      accionBoton(btn, btn.dataset.accion === '12' || btn.dataset.accion === '16' ? 'Borrador creado' : 'Listo',
        aviso ? { texto: aviso, titulo: btn.textContent.trim(), ok: btn.textContent.trim() } : null);
    });
  });

  // 5: asignar plan (cortesía)
  var asignar = document.getElementById('saas-form-asignar');
  if (asignar) asignar.addEventListener('submit', function (e) {
    e.preventDefault();
    var kapp = document.getElementById('as-kapp').value, plan = document.getElementById('as-plan');
    if (!kapp) return ui.toast('Seleccione una KAPP', 'error');
    ui.confirm('Se aplicarán los límites del plan ' + plan.options[plan.selectedIndex].text + ' a la KAPP seleccionada.', { titulo: 'Asignar plan', ok: 'Asignar' })
      .then(function (si) { if (si) enviar({ saas_accion: '5', kapp_id: kapp, codigo: plan.value }, 'Plan asignado').then(function (ok) { if (ok) recargar(); }); });
  });

  // 6: pasar a Legado, 7: add-ons, 8: extender gracia
  root.querySelectorAll('.saas-susc').forEach(function (fila) {
    var kapp = fila.dataset.kappId;
    fila.querySelector('.saas-legado').addEventListener('click', function () {
      ui.confirm('Se restauran los valores previos al plan y se elimina la suscripción. La KAPP vuelve a ser Legado.', { titulo: 'Pasar a Legado', ok: 'Pasar a Legado' })
        .then(function (si) { if (si) enviar({ saas_accion: '6', kapp_id: kapp }, 'KAPP en Legado').then(function (ok) { if (ok) recargar(); }); });
    });
    fila.querySelector('.saas-asignar-addon').addEventListener('click', function () {
      var addon = fila.querySelector('.saas-agregar-addon select').value;
      enviar({ saas_accion: '7', kapp_id: kapp, addon_id: addon, operacion: 'asignar', cantidad: 1 }, 'Add-on asignado').then(function (ok) { if (ok) recargar(); });
    });
    fila.querySelectorAll('.saas-quitar-addon').forEach(function (b) {
      b.addEventListener('click', function () {
        enviar({ saas_accion: '7', kapp_id: kapp, addon_id: b.dataset.addonId, operacion: 'quitar' }, 'Add-on quitado').then(function (ok) { if (ok) recargar(); });
      });
    });
    fila.querySelector('.saas-gracia').addEventListener('click', function () {
      var dias = window.prompt('¿Cuántos días se extiende la gracia?', '7');
      if (dias === null) return;
      enviar({ saas_accion: '8', kapp_id: kapp, dias: dias }, 'Gracia extendida').then(function (ok) { if (ok) recargar(); });
    });
  });

  // Filtro de suscripciones por estado
  var filtro = document.getElementById('sus-filtro');
  if (filtro) filtro.addEventListener('change', function () {
    root.querySelectorAll('.saas-susc').forEach(function (f) { f.hidden = !!filtro.value && f.dataset.estado !== filtro.value; });
  });

  // 9: días de gracia
  var gracia = document.getElementById('saas-form-gracia');
  if (gracia) gracia.addEventListener('submit', function (e) {
    e.preventDefault();
    enviar({ saas_accion: '9', dias_gracia_pago: document.getElementById('dias-gracia').value }, 'Parámetro guardado');
  });

  // 9 (parámetros de SINPE directo): se guarda junto con los días de gracia vigentes
  var sinpe = document.getElementById('saas-form-sinpe');
  if (sinpe) sinpe.addEventListener('submit', function (e) {
    e.preventDefault();
    enviar({ saas_accion: '9', dias_gracia_pago: document.getElementById('dias-gracia').value,
             sinpe_numero: document.getElementById('sinpe-numero').value, sinpe_titular: document.getElementById('sinpe-titular').value }, 'Parámetros guardados');
  });

  // 10 y 11: aprobar o rechazar un pago por SINPE directo
  root.querySelectorAll('.saas-pago').forEach(function (fila) {
    var pago = fila.dataset.pagoId;
    fila.querySelector('.saas-aprobar').addEventListener('click', function () {
      if (!window.confirm('¿Aprobar el pago #' + pago + '? Se extiende el plan y se avisa al cliente por correo.')) return;
      enviar({ saas_accion: '10', pago_id: pago }, 'Pago aprobado').then(function (ok) { if (ok) recargar(); });
    });
    fila.querySelector('.saas-rechazar').addEventListener('click', function () {
      var motivo = window.prompt('Motivo del rechazo (se envía al cliente por correo):', '');
      if (motivo === null) return;
      enviar({ saas_accion: '11', pago_id: pago, motivo: motivo }, 'Pago rechazado').then(function (ok) { if (ok) recargar(); });
    });
  });

  // 28 a 31: retractos. Aprobar y rechazar (con motivo), reembolsar por ONVO y marcar hecho (devuelto a mano)
  root.querySelectorAll('.saas-reembolso').forEach(function (fila) {
    var id = fila.dataset.reembolsoId;
    function accion(boton, payload, exito, confirmacion) {
      var b = fila.querySelector(boton);
      if (!b) return;
      b.addEventListener('click', function () {
        if (confirmacion && !window.confirm(confirmacion)) return;
        var datos = typeof payload === 'function' ? payload(b) : payload;
        if (datos === null) return;
        datos.reembolso_id = id;
        enviar(datos, exito).then(function (ok) { if (ok) recargar(); });
      });
    }
    accion('.saas-reembolso-aprobar', { saas_accion: '28' }, 'Retracto aprobado',
      '¿Aprobar el retracto #' + id + '? Se aplica el efecto (mensajes, plan) y se avisa al cliente por correo. Después falta devolver el dinero.');
    accion('.saas-reembolso-rechazar', function () {
      var motivo = window.prompt('Motivo del rechazo (se envía al cliente por correo):', '');
      return motivo === null ? null : { saas_accion: '29', motivo: motivo };
    }, 'Retracto rechazado');
    var bOnvo = fila.querySelector('.saas-reembolso-onvo');
    accion('.saas-reembolso-onvo', { saas_accion: '31' }, 'Reembolso enviado a ONVO',
      bOnvo && bOnvo.dataset.fallido ? 'Un reembolso anterior falló en ONVO. Verifique que no se haya devuelto a mano. ¿Crear otro reembolso en ONVO?'
        : '¿Enviar o consultar el reembolso en ONVO? El dinero se devuelve al cliente por el mismo medio de pago.');
    accion('.saas-reembolso-hecho', function (boton) {
      var incierto = boton && boton.dataset && boton.dataset.incierto;
      var ref = window.prompt(incierto ? 'Referencia obligatoria: id del reembolso en el panel de ONVO o referencia de la transferencia a mano:'
                                       : 'Ya devolví el dinero a mano. Referencia del reembolso (opcional):', '');
      if (ref === null) return null;
      if (!incierto) return { saas_accion: '30', referencia: ref };
      if (!ref.trim()) { window.alert('La referencia es obligatoria.'); return null; }
      if (!window.confirm('Confirmo que revisé el panel de ONVO y el reembolso está hecho o lo hice a mano')) return null;
      return { saas_accion: '30', referencia: ref, confirmo_panel: '1' };
    }, 'Reembolso marcado como hecho');
  });
  // 32 y 33: correo saliente de la plataforma (la contraseña solo viaja si se escribe; vacía conserva la guardada)
  var formCorreo = document.getElementById('saas-form-correo');
  if (formCorreo) {
    function datosCorreo(accion) {
      var p = { saas_accion: accion };
      Array.prototype.forEach.call(formCorreo.elements, function (el) { if (el.name) p[el.name] = el.value; });
      return p;
    }
    formCorreo.addEventListener('submit', function (e) {
      e.preventDefault();
      enviar(datosCorreo('32'), 'Correo guardado').then(function (ok) { if (ok) recargar(); });
    });
    document.getElementById('co-probar').addEventListener('click', function () {
      var salida = document.getElementById('co-resultado');
      salida.textContent = 'Enviando…';
      fetch($SCRIPT_ROOT + '/crud_saas', { method: 'POST', headers: { 'Content-type': 'application/json; charset=UTF-8' }, body: JSON.stringify(datosCorreo('33')) })
        .then(function (r) { return r.json(); })
        .then(function (json) {
          salida.textContent = json.result === 'success' ? json.mensaje : 'Falló: ' + json.reason;
          ui.toast(json.result === 'success' ? 'Correo de prueba enviado' : 'La prueba falló', json.result === 'success' ? 'ok' : 'error');
        }).catch(function () { salida.textContent = 'Error de conexión'; });
    });
  }
})();
