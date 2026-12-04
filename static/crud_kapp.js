function hoy() {
    var today = new Date();
    var day = today.getDate();
    var month = today.getMonth() + 1;
    var year = today.getFullYear();
    if (day < 10)
        day = '0' + day; //agrega cero si el menor de 10
    if (month < 10)
        month = '0' + month //agrega cero si el menor de 10
    return `${year}-${month}-${day}`;
}

// Funcion para crear tabla de pagos
function tablaDePagos(kappIDX) {
    let myPromise = new Promise((resolve, reject) => {
        fetch($SCRIPT_ROOT + '/crud_kapp', {
            method: "POST",
            body: JSON.stringify(
                { accion: '3', kapp_id: kappIDX }
            ),
            headers: {
                "Content-type": "application/json; charset=UTF-8"
            }
        }).then(response => response.json())
            .then(json => {
                if (json.result == "success") {
                    const tblBody = document.getElementById("modal-kapp-pagos-tabla-body");
                    tblBody.innerHTML = '';
                    // creating all cells
                    json.data.pagos.forEach((pago) => {
                        const row = document.createElement("tr");
                        if (pago['estado'] == 'Desactivo')
                            row.classList.add('text-decoration-line-through')
                        for (const column of ['periodo', 'fecha_registro', 'monto', 'id']) {
                            const cell = document.createElement("td");
                            if (column == 'id' && pago['estado'] == 'Activo') {
                                var cellText = "<button id='btn-kapp-anular-pago' type='button' class='btnAnularPagos p-0 m-0' data-pago-id='" + pago[column] + "' data-bs-toggle='modal' data-bs-target='#modal-crud-pago'>-</button>"
                                cell.innerHTML = cellText
                            }
                            else if (column != 'id') {
                                var cellText = document.createTextNode(pago[column]);
                                cell.appendChild(cellText);
                            }
                            row.appendChild(cell);
                        }
                        tblBody.appendChild(row);
                    })

                    // Anular PAGOS
                    var btnsAnularPagos = document.getElementsByClassName('btnAnularPagos');
                    for (let btn of btnsAnularPagos) {
                        btn.onclick = function () {
                            document.getElementById('modal-crud-pago-pago-id').value = btn.getAttributeNode('data-pago-id').value;
                        }
                    }
                }
            });
    });
}

// Funcion para crear tabla de pagos
function tablaDeUsuarios(kappIDX) {
    let myPromise = new Promise((resolve, reject) => {
        fetch($SCRIPT_ROOT + '/crud_kapp', {
            method: "POST",
            body: JSON.stringify(
                { accion: '8', kapp_id: kappIDX }
            ),
            headers: {
                "Content-type": "application/json; charset=UTF-8"
            }
        }).then(response => response.json())
            .then(json => {
                if (json.result == "success") {
                    const tblBody = document.getElementById("modal-kapp-usuarios-tabla-body");
                    tblBody.innerHTML = '';
                    // creating all cells
                    document.getElementById('usr-form').hidden = true;
                    document.getElementById('usr-nuevo-form').hidden = true;
                    const niveles = { 1: 'Administrador', 2: 'Operador N1', 3: 'Operador N2' };
                    const estados = { 1: 'Activo', 0: 'Desactivo', 2: 'N/A' };
                    json.data.usuarios.forEach((usuario) => {
                        const row = document.createElement("tr");
                        const textos = {
                            id: usuario['id'],
                            username: usuario['username'],
                            nombre: usuario['name'] + ' ' + usuario['lastname'],
                            email: usuario['email'],
                            nivel: niveles[usuario['nivel']] || usuario['nivel'],
                            estado: (estados[usuario['estado']] || usuario['estado']) + (usuario['bloqueo'] == 1 ? ' · Bloqueado' : '')
                                + (usuario['estado'] == 1 && usuario['registro_completo'] != 1 ? ' · Registro pendiente' : ''),
                        };
                        for (const column of ['id', 'username', 'nombre', 'email', 'nivel', 'estado', 'ultimo_request', 'editar']) {
                            const cell = document.createElement("td");
                            if (column == 'ultimo_request') {
                                var cellText = "<button id='btn-kapp-anular-sesion' type='button' class='btnAnularSesion p-0 m-0' data-usuario-id='" + usuario['id'] + "'> - </button><br>" + usuario['ultimo_request']
                                cell.innerHTML = cellText
                            }
                            else if (column == 'editar') {
                                const btn = document.createElement("button");
                                btn.type = "button";
                                btn.className = "px-2";
                                btn.textContent = "Editar";
                                btn.onclick = function () { editarUsuario(kappIDX, usuario); };
                                cell.appendChild(btn);
                            }
                            else if (column == 'nombre') {
                                // foto en círculo (se amplía con tx_ui.js) o iniciales
                                const caja = document.createElement('div');
                                caja.className = 'd-flex align-items-center gap-2';
                                let av;
                                if (usuario['foto_v'] > 0) {
                                    const url = $SCRIPT_ROOT + '/foto/' + usuario['id'] + '?v=' + usuario['foto_v'];
                                    av = document.createElement('button');
                                    av.type = 'button';
                                    av.setAttribute('data-ampliar', url);
                                    av.setAttribute('data-nombre', textos.nombre);
                                    av.setAttribute('aria-label', 'Ver foto de ' + textos.nombre);
                                    const img = document.createElement('img');
                                    img.src = url; img.alt = ''; img.loading = 'lazy';
                                    av.appendChild(img);
                                } else {
                                    av = document.createElement('span');
                                    av.textContent = ((usuario['name'] || '?').charAt(0) + (usuario['lastname'] || '').charAt(0)).toUpperCase();
                                }
                                av.classList.add('tx-avatar');
                                caja.appendChild(av);
                                const n = document.createElement('span');
                                n.textContent = textos.nombre;
                                if (usuario['estado'] == 0) n.classList.add('text-decoration-line-through');
                                caja.appendChild(n);
                                cell.appendChild(caja);
                            }
                            else  {
                                var cellText = document.createTextNode(textos[column]);
                                cell.appendChild(cellText);
                                // solo el texto va tachado; los botones de la fila quedan normales
                                if (usuario['estado'] == 0) cell.classList.add('text-decoration-line-through');
                                if (column == 'estado') cell.classList.add(usuario['estado'] == 1 && usuario['bloqueo'] != 1 ? 'text-success' : 'text-danger', 'fw-bold');
                            }
                            row.appendChild(cell);
                        }
                        tblBody.appendChild(row);
                    })

                    var btnsVerUsuarioAnular = document.getElementsByClassName('btnAnularSesion');
                    for (let btn of btnsVerUsuarioAnular) {
                        btn.onclick = function () {
                        usuarioId = btn.getAttributeNode('data-usuario-id').value;
                        var pl = JSON.stringify({ accion: '9', usuarioId: usuarioId });
                        let myPromise = new Promise((resolve, reject) => {
                            fetch($SCRIPT_ROOT + '/crud_kapp', {
                                method: "POST",
                                body: pl,
                                headers: {
                                    "Content-type": "application/json; charset=UTF-8"
                                }
                            }).then(response => response.json())
                                .then(json => {
                                    tablaDeUsuarios(kappIDX)
                                });
                        })
                    };


                    }
                }
            });
    });
}

// EDITAR USUARIO: llena el formulario bajo la tabla de usuarios
const camposUsuario = ['name', 'lastname', 'email', 'phone1', 'phone2', 'nivel', 'estado', 'vigencia'];
function editarUsuario(kappIDX, usuario) {
    const form = document.getElementById('usr-form');
    document.getElementById('usr-titulo').textContent = 'Editar usuario ' + usuario['username'] + ' (ID ' + usuario['id'] + ', creado ' + usuario['fecha_creacion'] + ')';
    document.getElementById('usr-id').value = usuario['id'];
    for (const campo of camposUsuario) document.getElementById('usr-' + campo).value = usuario[campo];
    document.getElementById('usr-bloqueo').checked = usuario['bloqueo'] == 1;
    // permiso para entrar a TX con Google (además la KAPP debe tener encendido el parámetro 'Login con Google')
    document.getElementById('usr-google').checked = usuario['google_login'] != 0;
    document.getElementById('usr-google-estado').textContent = usuario['google_vinculado'] == 1 ? 'Cuenta vinculada' : 'Sin vincular';
    document.getElementById('usr-nacimiento').value = usuario['fecha_nacimiento'] || '';
    document.getElementById('usr-registro').textContent = usuario['registro_completo'] == 1
        ? 'Registro completo (edad y privacidad)' : 'Pendiente: la persona lo completa al entrar';
    document.getElementById('usr-msg').textContent = '';
    document.getElementById('usr-nuevo-form').hidden = true;
    form.hidden = false;
    form.scrollIntoView({ block: 'nearest' });
    document.getElementById('usr-name').focus();
    document.getElementById('usr-cancelar').onclick = function () { form.hidden = true; };
    form.onsubmit = function (e) {
        e.preventDefault();
        const pl = {
            accion: '11', kapp_id: kappIDX, usuarioId: usuario['id'],
            bloqueo: document.getElementById('usr-bloqueo').checked ? 1 : 0,
            google_login: document.getElementById('usr-google').checked ? 1 : 0,
            fecha_nacimiento: document.getElementById('usr-nacimiento').value
        };
        for (const campo of camposUsuario) pl[campo] = document.getElementById('usr-' + campo).value;
        fetch($SCRIPT_ROOT + '/crud_kapp', {
            method: "POST",
            body: JSON.stringify(pl),
            headers: { "Content-type": "application/json; charset=UTF-8" }
        }).then(response => response.json())
            .then(json => {
                if (json.result == "success") {
                    actualizarStatsUsuarios(json.data);
                    tablaDeUsuarios(kappIDX); // recarga la tabla y oculta el formulario
                }
                else document.getElementById('usr-msg').textContent = json.reason || 'No se pudo guardar';
            })
            .catch(() => { document.getElementById('usr-msg').textContent = 'No se pudo guardar'; });
    };
}

// Refleja en la pantalla principal los conteos que devuelve el servidor al cambiar o crear un usuario
function actualizarStatsUsuarios(datos) {
    const total = document.getElementById('stat-usuarios');
    if (total) total.textContent = datos.usuarios;
    const cuentas = document.getElementById('kapp-' + datos.kapp_id + '-cuentas');
    if (cuentas) cuentas.textContent = datos.cuentas_kapp;
}

// AGREGAR USUARIO A LA KAPP ABIERTA EN EL MODAL (kappId)
document.getElementById('usr-nuevo-btn').onclick = function () {
    const form = document.getElementById('usr-nuevo-form');
    form.reset();
    document.getElementById('usr-nuevo-msg').textContent = '';
    document.getElementById('usr-form').hidden = true;
    form.hidden = false;
    form.scrollIntoView({ block: 'nearest' });
    document.getElementById('usr-nuevo-name').focus();
};
document.getElementById('usr-nuevo-cancelar').onclick = function () { document.getElementById('usr-nuevo-form').hidden = true; };
document.getElementById('usr-nuevo-form').onsubmit = function (e) {
    e.preventDefault();
    const btn = document.getElementById('usr-nuevo-guardar'), msg = document.getElementById('usr-nuevo-msg');
    const pl = { accion: '12', kapp_id: kappId };
    for (const campo of ['name', 'lastname', 'email', 'nivel']) pl[campo] = document.getElementById('usr-nuevo-' + campo).value;
    pl['google_login'] = document.getElementById('usr-nuevo-google').checked ? 1 : 0;
    btn.disabled = true; // el envío del correo tarda unos segundos: evita crear el usuario dos veces
    msg.textContent = '';
    fetch($SCRIPT_ROOT + '/crud_kapp', {
        method: "POST",
        body: JSON.stringify(pl),
        headers: { "Content-type": "application/json; charset=UTF-8" }
    }).then(response => response.json())
        .then(json => {
            if (json.result == "success") {
                actualizarStatsUsuarios(json.data);
                document.getElementById('usr-aviso').textContent = 'Usuario ' + json.data.username + ' creado. Se envió el acceso a ' + json.data.email + '.';
                tablaDeUsuarios(kappId);
            }
            else msg.textContent = json.reason || 'No se pudo crear el usuario';
        })
        .catch(() => { msg.textContent = 'No se pudo crear el usuario'; })
        .finally(() => { btn.disabled = false; });
};

var kappId = -1;

// VER PAGOS
var btnsVerPagos = document.getElementsByClassName('btnVerPagos');
for (let btn of btnsVerPagos) {
    btn.onclick = function () {
        kappId = this.getAttributeNode('data-kapp-id').value;
        document.getElementById('modal-kapp-pago-btn-guardar').getAttributeNode('data-kapp-id').value = kappId;
        document.getElementById('modal-kapp-pago-periodo').value = "";
        document.getElementById('modal-kapp-pago-monto').value = "";
        var fecha = document.querySelector("#modal-kapp-pago-fecha");
        fecha.value = "";

        let myPromise = new Promise((resolve, reject) => {
            fetch($SCRIPT_ROOT + '/crud_kapp', {
                method: "POST",
                body: JSON.stringify(
                    { accion: '1', kapp_id: kappId }
                ),
                headers: {
                    "Content-type": "application/json; charset=UTF-8"
                }
            }).then(response => response.json())
                .then(json => {
                    if (json.result == "success") {
                        tablaDePagos(kappId)
                        document.getElementById("modal-kapp-pago-periodo").value = json.data.periodo_sugerido;
                        fecha.value = hoy();
                    }
                });
        })
    };
}

// VER USERS
var btnsVerUsuarios = document.getElementsByClassName('btnVerUsers');
for (let btn of btnsVerUsuarios) {
    btn.onclick = function () {
        kappId = this.getAttributeNode('data-kapp-id').value;
        document.getElementById('modal-kapp-pago-btn-guardar').getAttributeNode('data-kapp-id').value = kappId;
        document.getElementById('usr-aviso').textContent = '';
        tablaDeUsuarios(kappId)
    };
}

// BOTON EDITAR KAPP
var btnsEditarKapp = document.getElementsByClassName('btnEditarKapp');
for (let btn of btnsEditarKapp) {
    btn.onclick = function () {
        kappId = this.getAttributeNode('data-kapp-id').value;
        document.getElementById("kapp-" + kappId + "-nombre").disabled = false;
        document.getElementById("kapp-" + kappId + "-estado").disabled = false;
        document.getElementById("kapp-" + kappId + "-fecha-cobro").disabled = false;
        document.getElementById("kapp-" + kappId + "-licencias").disabled = false;
        document.getElementById("kapp-" + kappId + "-div-editar").hidden = true;
        document.getElementById("kapp-" + kappId + "-div-guardar").hidden = false;
        document.getElementById("kapp-" + kappId + "-vencimiento").disabled = false;
        //$("#kapp-" + kappId + "-estado").trigger("chosen:updated");
    }
};


// BOTON GUARDAR KAPP
var modalCrudKapp = new bootstrap.Modal(document.getElementById('modal-crud-kapp'));
var btnsGuardarKapp = document.getElementsByClassName('btnGuardarKapp');
for (let btn of btnsGuardarKapp) {
    btn.onclick = function () {
        kappId = this.getAttributeNode('data-kapp-id').value;

        document.getElementById("modal-crud-kapp-titulo").textContent = "Guardar KAPP";
        document.getElementById("modal-crud-kapp-btn").hidden = false;

        if (document.getElementById("kapp-" + kappId + "-nombre").value.length <= 5) {
            document.getElementById("modal-crud-kapp-btn").hidden = true;
            document.getElementById("modal-crud-kapp-body").innerHTML = 'El nombre de Cliente para la KAPP debe ser mayor a 5 Caracteres'
            modalCrudKapp.show()
        } else {
            var desactivacion = "", suspension = "";
            if (document.getElementById('kapp-' + kappId + '-estado').value == "INACTIVE") {
                desactivacion = "<br><br>La KAPP se desactivará. Ningún usuario tendrá acceso.<br><br>";
            }
            if (document.getElementById('kapp-' + kappId + '-estado').value == "BLOCKED") {
                suspension = "<br><br>La KAPP se suspenderá. Ningún usuario tendrá acceso.<br><br>";
            }
            var bloqueo = 0;
            var datos = JSON.stringify({
                accion: '0', kapp_id: kappId, nombre: document.getElementById('kapp-' + kappId + '-nombre').value
                , estado: document.getElementById('kapp-' + kappId + '-estado').value
                , fecha_cobro: document.getElementById('kapp-' + kappId + '-fecha-cobro').value
                , licencias: document.getElementById('kapp-' + kappId + '-licencias').value
                , vencimiento: document.getElementById('kapp-' + kappId + '-vencimiento').value
            });

            document.getElementById("modal-crud-kapp-accion").value = 0 // GUARDAR KAPP
            document.getElementById('modal-crud-kapp-datos').value = datos
            document.getElementById("modal-crud-kapp-body").innerHTML = "La KAPP <em>" + kappId + "</em> será modificada." + desactivacion + "<br><br>¿Desea continuar?<br><br>" + document.getElementById('modal-crud-kapp-datos').value;
            modalCrudKapp.show()
        };
    }
}

// BOTON CONFIRMAR MODAL-CRUD-USER
document.getElementById('modal-crud-kapp-btn').onclick = function () {
    var pl = document.getElementById('modal-crud-kapp-datos').value
    let myPromise = new Promise((resolve, reject) => {
        fetch($SCRIPT_ROOT + '/crud_kapp', {
            method: "POST",
            body: pl,
            headers: {
                "Content-type": "application/json; charset=UTF-8"
            }
        }).then(response => response.json())
            .then(json => {
                if (json.result == "success") {
                    location.reload();
                } else {  // antes no mostraba nada si el servidor rechazaba los datos
                    document.getElementById("modal-crud-kapp-body").textContent = json.reason || 'No se pudo guardar la KAPP.';
                    document.getElementById("modal-crud-kapp-btn").hidden = true;
                }
            });
    })
};


// BOTON REGISTRAR PAGO - GUARDAR
document.getElementById('modal-kapp-pago-btn-guardar').onclick = function () {
    this.disabled = true;
    kappId = this.getAttributeNode('data-kapp-id').value;
    this.textContent = "Espere..."
    var pl = JSON.stringify({ accion: '2', kapp_id: kappId, fecha: document.getElementById('modal-kapp-pago-fecha').value, periodo: document.getElementById('modal-kapp-pago-periodo').value, monto: document.getElementById('modal-kapp-pago-monto').value });
    let myPromise = new Promise((resolve, reject) => {
        fetch($SCRIPT_ROOT + '/crud_kapp', {
            method: "POST",
            body: pl,
            headers: {
                "Content-type": "application/json; charset=UTF-8"
            }
        }).then(response => response.json())
            .then(json => {
                document.getElementById('modal-kapp-pago-btn-guardar').disabled = false;
                if (json.result == "success") {
                    tablaDePagos(kappId)
                    location.reload();

                }
            });
    })
    this.textContent = "Registrar Pago"
};


// BOTON ANULAR PAGO - CONFIRMAR
document.getElementById('modal-crud-pago-confirmacion').onclick = function () {
    pagoId = document.getElementById('modal-crud-pago-pago-id').value
    var pl = JSON.stringify({ accion: '4', pagoId: pagoId });
    let myPromise = new Promise((resolve, reject) => {
        fetch($SCRIPT_ROOT + '/crud_kapp', {
            method: "POST",
            body: pl,
            headers: {
                "Content-type": "application/json; charset=UTF-8"
            }
        }).then(response => response.json())
            .then(json => {
                location.reload();
            });
    })
};


// BOTON CONFIGURACION KAPP
var modalCrudKappConfiguracion = new bootstrap.Modal(document.getElementById('modal-crud-conf'));
var btnsGuardarKapp = document.getElementsByClassName('btnEditarKappConfiguracion');
for (let btn of btnsGuardarKapp) {
    btn.onclick = function () {
        kappId = this.getAttributeNode('data-kapp-id').value;
        document.getElementById('modal-crud-conf-confirmacion').getAttributeNode('data-kapp-id').value = kappId;

        var pl = JSON.stringify({ accion: '5', kapp_id: kappId });
        let myPromise = new Promise((resolve, reject) => {
            fetch($SCRIPT_ROOT + '/crud_kapp', {
                method: "POST",
                body: pl,
                headers: {
                    "Content-type": "application/json; charset=UTF-8"
                }
            }).then(response => response.json())
                .then(json => {
                    const tblBody = document.getElementById("modal-kapp-conf-tabla-body");
                    tblBody.innerHTML = '';
                    json.data.configuracion.forEach((conf) => {
                        const row = document.createElement("tr");
                        for (const column of ['name', 'estado']) {
                            const cell = document.createElement("td");
                            if (column == 'estado') {
                                if (conf[column] == 0) {
                                    var cellText = "<input type='checkbox' class='modulocat' modulecatid=" + conf["id_modulo"] + " checked />"
                                }
                                else {
                                    var cellText = "<input type='checkbox' class='modulocat' modulecatid=" + conf["id_modulo"] + " />"

                                }
                                cell.innerHTML = cellText
                            } else {
                                var cellText = document.createTextNode(conf[column]);
                                cell.appendChild(cellText);
                            }
                            row.appendChild(cell);
                        }
                        tblBody.appendChild(row);
                    })
                });
        })
        modalCrudKappConfiguracion.show()
    };
}

// BOTON GUARDAR CONFIGURACION KAPP
document.getElementById('modal-crud-conf-confirmacion').onclick = function () {
    var configuracionKapp = document.getElementsByClassName('modulocat');
    var newconf = {}
    for (let conf of configuracionKapp) {
        newconf[conf.getAttributeNode('modulecatid').value] = conf.checked
    }
    kappId = this.getAttributeNode('data-kapp-id').value;

    var pl = JSON.stringify({ accion: '6', kappId: kappId, conf: JSON.stringify(newconf) });
    let myPromise = new Promise((resolve, reject) => {
        fetch($SCRIPT_ROOT + '/crud_kapp', {
            method: "POST",
            body: pl,
            headers: {
                "Content-type": "application/json; charset=UTF-8"
            }
        }).then(response => response.json())
            .then(json => {
                location.reload();
            });
    })
};

// BOTON CREAR KAPP: 1) crea la KAPP y su usuario administrador, 2) envía el correo con el acceso.
// Cada fase se muestra en el indicador de progreso; si el correo falla, la KAPP ya existe y se puede reintentar.
(function () {
    var modalEl = document.getElementById('modalNuevaKapp');
    var form = document.getElementById('nk-form'), progreso = document.getElementById('nk-progreso');
    var resultado = document.getElementById('nk-resultado');
    var btnCrear = document.getElementById('btn-modal-crear-kapp'), btnReintentar = document.getElementById('btn-nk-reintentar');
    var btnCerrar = document.getElementById('modal-kapp-pago-cerrar'), btnX = modalEl.querySelector('.btn-close');
    var flag = document.getElementById('modal-kapp-crud-footer-flag');
    var procesando = false, creada = false, acceso = null;

    // No se puede cerrar el diálogo mientras se procesa
    modalEl.addEventListener('hide.bs.modal', function (e) { if (procesando) e.preventDefault(); });
    modalEl.addEventListener('hidden.bs.modal', function () { acceso = null; if (creada) location.reload(); });
    modalEl.querySelector('form').addEventListener('submit', function (e) { e.preventDefault(); if (!procesando && !creada) btnCrear.click(); });

    function bloquear(on) {
        procesando = on;
        [btnCrear, btnReintentar, btnCerrar, btnX].forEach(function (b) { b.disabled = on; });
    }
    function paso(nombre, estado) {
        var li = progreso.querySelector('[data-paso="' + nombre + '"]');
        li.className = estado;
        li.querySelector('.nk-ico').innerHTML = estado === 'activo' ? '<span class="spinner-border spinner-border-sm" aria-hidden="true"></span>'
            : estado === 'listo' ? '&#10003;' : estado === 'error' ? '!' : '';
    }
    function barra(on) { progreso.querySelector('.nk-bar').hidden = !on; }
    function llamar(payload) {
        return fetch($SCRIPT_ROOT + '/crud_kapp', {
            method: 'POST', body: JSON.stringify(payload),
            headers: { 'Content-type': 'application/json; charset=UTF-8' }
        }).then(function (r) { return r.json(); });
    }
    function dato(etq, valor, copiable) {
        var d = document.createElement('div'); d.className = 'nk-dato';
        var l = document.createElement('span'); l.textContent = etq;
        var v = document.createElement('code'); v.textContent = valor;
        d.appendChild(l); d.appendChild(v);
        if (copiable && navigator.clipboard) {
            var c = document.createElement('button'); c.type = 'button'; c.className = 'btn btn-secondary btn-sm'; c.textContent = 'Copiar';
            c.addEventListener('click', function () { navigator.clipboard.writeText(valor).then(function () { c.textContent = 'Copiado'; }); });
            d.appendChild(c);
        }
        return d;
    }
    function terminar() { // deja solo "Cerrar" disponible
        bloquear(false); btnCrear.hidden = true; btnReintentar.hidden = true;
    }

    function enviarCorreo() {
        bloquear(true); barra(true); resultado.hidden = true; flag.textContent = '';
        paso('correo', 'activo');
        llamar({ accion: '10', kapp_id: acceso.kapp_id, username: acceso.username, password: acceso.password })
            .catch(function () { return { result: 'error' }; })
            .then(function (j) {
                resultado.innerHTML = ''; resultado.hidden = false; barra(false);
                if (j.result === 'success') {
                    paso('correo', 'listo');
                    resultado.className = 'nk-resultado nk-ok';
                    resultado.textContent = 'Listo. Enviamos el acceso a ' + acceso.email + '.';
                    if (acceso.google_login === 0) resultado.textContent += ' Ese correo ya entra con Google en otro usuario de KAPPS, así que este administrador ingresará con su usuario y contraseña.';
                    terminar();
                } else {
                    paso('correo', 'error');
                    resultado.className = 'nk-resultado nk-aviso';
                    var p = document.createElement('p');
                    p.textContent = 'La KAPP y el administrador ya están creados, pero no se pudo enviar el correo a ' + acceso.email +
                        '. Reintente el envío o entregue estos datos manualmente (no se volverán a mostrar):';
                    resultado.appendChild(p);
                    resultado.appendChild(dato('Clave de la KAPP', acceso.clave, false));
                    resultado.appendChild(dato('Usuario', acceso.username, true));
                    resultado.appendChild(dato('Contraseña temporal', acceso.password, true));
                    bloquear(false); btnCrear.hidden = true; btnReintentar.hidden = false;
                }
            });
    }

    btnReintentar.addEventListener('click', function () { if (acceso) enviarCorreo(); });

    btnCrear.onclick = function () {
        var campos = document.getElementsByClassName('crear-kapp'), conf = {}, completo = true;
        flag.textContent = '';
        for (let c of campos) { conf[c.id] = c.value.trim(); if (c.value.trim() === '') completo = false; }
        if (!completo) { flag.textContent = 'Información de KAPP incompleta'; return; }

        bloquear(true); form.hidden = true; progreso.hidden = false; resultado.hidden = true; barra(true);
        paso('crear', 'activo'); paso('correo', 'pendiente');
        llamar({ accion: '7', conf: JSON.stringify(conf) })
            .catch(function () { return { result: 'error', reason: 'Error de conexión. Revise la lista de KAPPs antes de reintentar.' }; })
            .then(function (j) {
                if (j.result !== 'success') {
                    paso('crear', 'error'); progreso.hidden = true; form.hidden = false; bloquear(false);
                    flag.textContent = j.reason || 'No se pudo crear la KAPP';
                    return;
                }
                creada = true; acceso = j.data; paso('crear', 'listo');
                enviarCorreo();
            });
    };
})();

// BOTON KAPP PARAMETROS
var modalCrudKappParametros = new bootstrap.Modal(document.getElementById('modal-crud-parametros'));
var btnsGuardarKappParametros = document.getElementsByClassName('btnEditarKappParametros');
for (let btn of btnsGuardarKappParametros) {
    btn.onclick = function () {
        kappId = this.getAttributeNode('data-kapp-id').value;
        document.getElementById('modal-crud-parametros-confirmacion').getAttributeNode('data-kapp-id').value = kappId;
        var pl = JSON.stringify({ accion: '5', kapp_id: kappId });
        let myPromise = new Promise((resolve, reject) => {
            fetch($SCRIPT_ROOT + '/crud_kapp', {
                method: "POST",
                body: pl,
                headers: {
                    "Content-type": "application/json; charset=UTF-8"
                }
            }).then(response => response.json())
                .then(json => {
                    const accBody = document.getElementById("modal-kapp-modules-accordionFlush");
                    accBody.innerHTML = '';
                    json.data.configuracion.forEach((conf) => {
                        if (conf['estado'] == 0) {
                            const accItem = document.createElement("div");
                            accItem.className = "accordion-item"
                            const headerItem = document.createElement("h2")
                            headerItem.className = "accordion-header"
                            headerItem.innerHTML = '<button class="accordion-button collapsed" type="button" data-bs-toggle="collapse" data-bs-target="#flush-collapseThree" aria-expanded="false" aria-controls="flush-collapseThree">' + conf['name'] + '</button>'
                            accItem.appendChild(headerItem)
                            accBody.appendChild(accItem);
                        }
                    })
                })
        })
        modalCrudKappParametros.show()
    }
}


// BOTON GUARDAR CAMPO
var btnsGuardarCampo = document.getElementsByClassName('btnGuardarCampo');
for (let btn of btnsGuardarCampo) {
    btn.onclick = function () {
        campoId = this.getAttributeNode('data-campo-id').value;
        info = this.getAttributeNode('info').value;
        if (document.getElementById("field_name-" + campoId).value.length <= 2) {
        } else {
            is_active = false
            if (document.getElementById('is_active-' + campoId).checked) is_active = true
            var pl = JSON.stringify({
                accion: '0'
                , info: info
                , field_name: document.getElementById('field_name-' + campoId).value
                , is_active: is_active

            });
            let myPromise = new Promise((resolve, reject) => {
                fetch($SCRIPT_ROOT + '/crud_campo', {
                    method: "POST",
                    body: pl,
                    headers: {
                        "Content-type": "application/json; charset=UTF-8"
                    }
                }).then(response => response.json())
                    .then(json => {
                        if (json.result == 'success') {
                            document.getElementById('div-campo-guardar-' + campoId).hidden = true;
                            document.getElementById("field_name-" + campoId).className = "input-campo";
                        }
                    })
            })
        };
    }
}

var fieldsCampo = document.getElementsByClassName('input-campo');
for (let fieldCampo of fieldsCampo) {
    fieldCampo.addEventListener("change", (event) => {
        campoId = fieldCampo.getAttributeNode('data-campo-id').value;
        document.getElementById('div-campo-guardar-' + campoId).hidden = false
    });
}


function loadFieldOptions(id_campo) {
    var pl = JSON.stringify({
        accion: '1',
        id_campo: id_campo
    });
    let myPromise = new Promise((resolve, reject) => {
        fetch($SCRIPT_ROOT + '/crud_campo', {
            method: "POST",
            body: pl,
            headers: {
                "Content-type": "application/json; charset=UTF-8"
            }
        }).then(response => response.json())
            .then(json => {
                document.getElementById('btn-add-opcion').getAttributeNode('data-campo-id').value = id_campo;
                const tblBody = document.getElementById("modal-agregar-opciones-tabla-body");
                tblBody.innerHTML = '';

                // let tabla = document.getElementById('modal-agregar-opciones-tabla');
                // while (tabla.rows.length > 0) {
                //     tabla.rows[0].remove();
                // }

                json.data.forEach((opt) => {
                    const row = document.createElement("tr");
                    for (const column of ['value', 'is_active', 'options']) {
                        const cell = document.createElement("td");
                        if (column == 'is_active') {
                            var cellText = "<input type='checkbox' id='is_active-" + opt["id"] + "' class='fieldOption' data-option-id=" + opt["id"]
                            if (opt[column] == 1) {
                                cellText += " checked />"
                            }
                            else {
                                cellText += " />"
                            }
                        } else if (column == 'options') {
                            var cellText = '<button id="btn-add-option-' + opt["id"] + '" type="button" class="btn btn-success p-0 m-0 btn-add-option" style = "width:2.2rem;height:2.2rem;" data-field-id="' + opt["id"] + '" hidden>'
                            cellText += '<img src="/static/icons_svg/save1.svg" alt="Agregar Campo" class="img inline p-0 m-0" style="width:1.9rem;height:1.5rem;" title="Agregar Campo"></button>'
                        } else {
                            var cellText = "<input type='text' id='value-" + opt["id"] + "' class='fieldOption' data-option-id=" + opt["id"] + " value='" + opt["value"] + "'/>"
                        }
                        cell.innerHTML = cellText

                        row.appendChild(cell);
                    }
                    tblBody.appendChild(row);
                })

                let fieldOptions = document.getElementsByClassName('fieldOption');
                for (let field of fieldOptions) {
                    field.addEventListener('change', function () {
                        document.getElementById('btn-add-option-' + field.getAttributeNode('data-option-id').value).hidden = false
                    });
                }

                let btnsAddOption = document.getElementsByClassName('btn-add-option');
                for (let btn of btnsAddOption) {
                    btn.addEventListener('click', function () {
                        id_campo = btn.getAttributeNode('data-field-id').value;
                        is_active = document.getElementById('is_active-' + id_campo).checked
                        option_new_value = document.getElementById('value-' + id_campo).value
                        var pl = JSON.stringify({
                            accion: '3',
                            id_campo: id_campo,
                            option_new_value: option_new_value,
                            is_active: is_active
                        });
                        let myPromise = new Promise((resolve, reject) => {
                            fetch($SCRIPT_ROOT + '/crud_campo', {
                                method: "POST",
                                body: pl,
                                headers: {
                                    "Content-type": "application/json; charset=UTF-8"
                                }
                            }).then(response => response.json())
                                .then(json => {
                                    if (json.result == 'success') {
                                        document.getElementById('btn-add-option-' + id_campo).hidden = true;
                                    }
                                })
                        })
                    })
                }
            });
    })
}


// BOTON GUARDAR CAMPO
var btnsAgregarOpcion = document.getElementsByClassName('btnAgregarOpcion');
for (let btn of btnsAgregarOpcion) {
    btn.onclick = function () {
        id_campo = this.getAttributeNode('data-campo-id').value;
        document.getElementById("modal-agregar-opcion").value = ""
        loadFieldOptions(id_campo);
    }
}



// BOTON AGREGAR OPCION A CAMPO
var btnAddOpcion = document.getElementById('btn-add-opcion'); // solo existe en la pantalla de detalle
if (btnAddOpcion) btnAddOpcion.onclick = function () {
    var new_option = document.getElementById("modal-agregar-opcion").value;
    var id_campo = this.getAttributeNode('data-campo-id').value;
    if (new_option.length > 0 && id_campo.length > 0) {
        var pl = JSON.stringify({ accion: '2', id_campo: id_campo, new_option: new_option });
        let myPromise = new Promise((resolve, reject) => {
            fetch($SCRIPT_ROOT + '/crud_campo', {
                method: "POST",
                body: pl,
                headers: {
                    "Content-type": "application/json; charset=UTF-8"
                }
            }).then(response => response.json())
                .then(json => {
                    if (json.result == "success") {
                        loadFieldOptions(id_campo);
                    }
                });
        })
    }
};



// BOTON GUARDAR PARAMETRO
var btnsGuardarParametro = document.getElementsByClassName('btnGuardarParametro');
for (let btn of btnsGuardarParametro) {
    btn.onclick = function () {
        parametroId = this.getAttributeNode('data-parametro-id').value;
        element = document.getElementById('parametro-' + parametroId)
        if (element.type == 'checkbox') {
            if (document.getElementById('parametro-' + parametroId).checked) {
                new_parameter_value = '1'
            } else {
                new_parameter_value = '0'
            }
        } else {
            new_parameter_value = element.value
        }

        var pl = JSON.stringify({
            accion: '0',
            id_parametro: parametroId,
            new_parameter_value: new_parameter_value
        });
        let myPromise = new Promise((resolve, reject) => {
            fetch($SCRIPT_ROOT + '/crud_parametro', {
                method: "POST",
                body: pl,
                headers: {
                    "Content-type": "application/json; charset=UTF-8"
                }
            }).then(response => response.json())
                .then(json => {
                    if (json.success) {
                        document.getElementById('div-parametro-guardar-' + parametroId).hidden = true;
                    }

                })
        })

    }
}

var fieldsParametro = document.getElementsByClassName('confparam');
for (let fieldParametro of fieldsParametro) {
    fieldParametro.addEventListener("change", (event) => {
        campoId = fieldParametro.getAttributeNode('data-parametro-id').value;
        document.getElementById('div-parametro-guardar-' + campoId).hidden = false
    });
}
