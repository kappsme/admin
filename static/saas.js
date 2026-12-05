// Pantalla «Planes SaaS»: cada formulario o botón envía su acción a /crud_saas (saas_accion 1 a 11).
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

  // 1: plan
  root.querySelectorAll('.saas-form-plan').forEach(function (form) {
    form.addEventListener('submit', function (e) {
      e.preventDefault();
      enviar({
        saas_accion: '1', plan_id: form.closest('.saas-plan').dataset.planId,
        nombre: valor(form, 'nombre'), descripcion: valor(form, 'descripcion'), precio_mensual: valor(form, 'precio_mensual'),
        orden: valor(form, 'orden'), visible: form.elements.visible.checked ? 1 : 0, activo: form.elements.activo.checked ? 1 : 0
      }, 'Plan guardado');
    });
  });

  // 2: límites (vacío = ilimitado; los interruptores van como 0/1)
  root.querySelectorAll('.saas-form-limites').forEach(function (form) {
    form.addEventListener('submit', function (e) {
      e.preventDefault();
      var limites = {};
      Array.prototype.forEach.call(form.elements, function (el) {
        if (!el.name) return;
        limites[el.name] = el.type === 'checkbox' ? (el.checked ? 1 : 0) : el.value;
      });
      enviar({ saas_accion: '2', plan_id: form.closest('.saas-plan').dataset.planId, limites: limites }, 'Límites guardados y KAPPs sincronizadas');
    });
  });

  // 3: add-on
  root.querySelectorAll('.saas-guardar-addon').forEach(function (btn) {
    btn.addEventListener('click', function () {
      var fila = btn.closest('tr');
      function campo(n) { return fila.querySelector('[name="' + n + '"]'); }
      enviar({
        saas_accion: '3', addon_id: fila.dataset.addonId, nombre: campo('nombre').value,
        precio_mensual: campo('precio_mensual').value, incremento: campo('incremento').value, activo: campo('activo').checked ? 1 : 0
      }, 'Add-on guardado');
    });
  });

  // 4: add-ons permitidos por plan
  root.querySelectorAll('.saas-form-plan-addons').forEach(function (form) {
    form.addEventListener('submit', function (e) {
      e.preventDefault();
      var ids = Array.prototype.filter.call(form.querySelectorAll('input[type=checkbox]'), function (c) { return c.checked; })
        .map(function (c) { return c.value; });
      enviar({ saas_accion: '4', plan_id: form.closest('.saas-plan').dataset.planId, addon_ids: ids }, 'Add-ons del plan guardados');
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
})();
