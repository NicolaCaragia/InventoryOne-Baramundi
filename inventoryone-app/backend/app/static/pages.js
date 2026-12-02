/* Parti aggiunte per il servizio: barra «Abilita admin», pagina Utenti, dati del cliente. */
(function () {
  'use strict';
  const I = window.__inv;
  const root = document.querySelector('.inv');
  if (!root) return;

  // ---------- utilità ----------
  const h = (tag, props, ...kids) => {
    const e = document.createElement(tag);
    for (const [k, v] of Object.entries(props || {})) {
      if (v === false || v == null) continue;
      if (k === 'class') e.className = v;
      else if (k === 'text') e.textContent = v;
      else if (k.startsWith('on')) e.addEventListener(k.slice(2), v);
      else if (v === true) e.setAttribute(k, '');
      else e.setAttribute(k, v);
    }
    kids.flat().forEach((c) => { if (c != null && c !== false) e.append(c.nodeType ? c : document.createTextNode(String(c))); });
    return e;
  };
  const me = () => I.store.me || {};
  const canEdit = () => !!me().canEdit;
  const isAdmin = () => !!me().isAdmin;
  const D = (o) => Object.assign(DE, o);
  const fmtD = (iso) => (iso ? new Date(iso.length > 10 ? iso : iso + 'T00:00:00').toLocaleDateString(locale()) : '');
  const fmtDT = (iso) => (iso ? new Date(iso).toLocaleString(locale()) : '');
  const msg = (e) => (e && e.message) || String(e);

  D({
    'Chiudi': 'Schließen', 'Annulla': 'Abbrechen', 'Utenti': 'Benutzer', 'Nuovo utente': 'Neuer Benutzer', 'Email': 'E-Mail', 'Nome': 'Name', 'Ruolo': 'Rolle', 'Password': 'Passwort', 'Attivo': 'Aktiv',
    'Ultimo accesso': 'Letzter Zugriff', 'Reimposta password': 'Passwort zurücksetzen', 'Amministratore': 'Administrator', 'Tecnico': 'Techniker', 'Sola lettura': 'Nur Lesen',
    'Crea utente': 'Benutzer anlegen', 'Registro delle modifiche': 'Änderungsprotokoll', 'Quando': 'Wann', 'Utente': 'Benutzer', 'Azione': 'Aktion', 'Elemento': 'Element', 'Dettaglio': 'Detail',
    'Tecnici': 'Techniker', 'Aggiungi tecnico': 'Techniker hinzufügen', 'Esci': 'Abmelden', 'Cambia password': 'Passwort ändern', 'Password attuale': 'Aktuelles Passwort', 'Nuova password': 'Neues Passwort',
    'Salva': 'Speichern', 'Abilita admin': 'Admin aktivieren', 'Disabilita admin': 'Admin deaktivieren', 'Modalità admin': 'Admin-Modus',
    'Password non corretta.': 'Falsches Passwort.', 'Scrivi la password.': 'Passwort eingeben.',
    '(solo amministratori)': '(nur Administratoren)',
  });
  const ROLE = {tecnico: 'Tecnico', admin: 'Amministratore'};

  const css = document.createElement('style');
  css.textContent = `
  .inv .as-badge { display: inline-block; border: 1px solid var(--color-border-line); border-radius: 999px; padding: 0 var(--cds-pad-sm); font-size: var(--cds-font-size-caption); white-space: nowrap; }
  .inv .inv-btn.as-primary, .inv .inv-btn.as-primary:hover:not(:disabled) { background: var(--color-fg); color: var(--color-bg); border-color: var(--color-fg); }
  .inv .inv-muted { color: var(--color-fg-muted); }
  .inv dialog .as-form label > span { display: block; color: var(--color-fg-muted); font-size: var(--cds-font-size-caption); margin-bottom: 2px; }
  .inv dialog .as-form input, .inv dialog .as-form select, .inv dialog .as-form textarea, .inv .us-form input, .inv .us-form select {
    font: inherit; font-size: var(--cds-font-size-body); color: var(--color-fg); background: var(--color-bg); border: 1px solid var(--color-border-line); border-radius: var(--cds-radius); padding: var(--cds-pad-xs) var(--cds-pad-sm); min-width: 0; width: 100%; box-sizing: border-box; }
  .inv dialog.as-dlg { width: min(720px, 94vw); }
  .inv dialog .as-form { display: grid; grid-template-columns: repeat(auto-fit, minmax(12rem, 1fr)); gap: var(--cds-gap-sm); }
  .inv dialog .as-form .wide { grid-column: 1 / -1; }
  .inv .us-form { display: grid; grid-template-columns: repeat(auto-fit, minmax(11rem, 1fr)); gap: var(--cds-gap-sm); align-items: end; }
  .inv .us-err { color: var(--color-bad); font-size: var(--cds-font-size-caption); margin: 4px 0 0; } .inv .us-err:empty { display: none; }
  .inv .us-ok { color: var(--color-ok); font-size: var(--cds-font-size-caption); margin: 4px 0 0; } .inv .us-ok:empty { display: none; }
  `;
  document.head.append(css);

  const api = (m, u, b) => I.api(m, u, b);
  const bi = (it, de) => h('span', null, h('span', {class: 't-it', text: it}), h('span', {class: 't-de', text: de}));

  // ---------- finestre di dialogo ----------
  const modal = (title, body, wide) => {
    const dlg = h('dialog', {class: 'inv-modal' + (wide ? ' as-dlg' : ''), 'aria-label': title});
    const box = h('div', {class: 'inv-actform inv-modal-box'}, h('p', {class: 'if-title', text: title}), body);
    dlg.append(box);
    dlg.addEventListener('close', () => dlg.remove());
    dlg.addEventListener('click', (ev) => { if (ev.target === dlg) dlg.close(); });
    root.append(dlg);
    dlg.showModal();
    return dlg;
  };

  // ---------- barra utente ----------
  const changePassword = (targetId) => {
    const cur = h('input', {type: 'password', autocomplete: 'current-password'});
    const nw = h('input', {type: 'password', autocomplete: 'new-password'});
    const err = h('p', {class: 'us-err', role: 'alert'});
    const body = h('div', {class: 'as-form'},
      !targetId ? h('label', {class: 'wide'}, h('span', {text: T('Password attuale')}), cur) : null,
      h('label', {class: 'wide'}, h('span', {text: T('Nuova password')}), nw), err);
    const dlg = modal(targetId ? T('Reimposta password') : T('Cambia password'), body);
    const save = h('button', {type: 'button', class: 'inv-btn', text: T('Salva'), onclick: async () => {
      err.textContent = '';
      try {
        if (targetId) await api('PATCH', '/api/users/' + targetId, {password: nw.value});
        else await api('POST', '/api/auth/password', {current: cur.value, new: nw.value});
        dlg.close();
      } catch (e) { err.textContent = msg(e); }
    }});
    dlg.querySelector('.inv-modal-box').append(h('div', {class: 'af-btns'}, save, h('button', {type: 'button', class: 'inv-btn', text: T('Annulla'), onclick: () => dlg.close()})));
  };
  // niente login: si legge sempre; per modificare «Abilita admin» con la password di un amministratore
  const enableAdmin = () => {
    const pw = h('input', {type: 'password', autocomplete: 'current-password'});
    const err = h('p', {class: 'us-err', role: 'alert'});
    const dlg = modal(T('Abilita admin'), h('div', {class: 'as-form'}, h('label', {class: 'wide'}, h('span', {text: T('Password')}), pw), err));
    const go = async () => {
      err.textContent = '';
      if (!pw.value) { err.textContent = T('Scrivi la password.'); return; }
      ok.disabled = true;
      try { await api('POST', '/api/auth/admin', {password: pw.value}); location.reload(); }
      catch (e) { err.textContent = e.status === 401 ? T('Password non corretta.') : msg(e); ok.disabled = false; pw.select(); }
    };
    const ok = h('button', {type: 'button', class: 'inv-btn as-primary', text: T('Abilita admin'), onclick: go});
    pw.addEventListener('keydown', (ev) => { if (ev.key === 'Enter') go(); });
    dlg.querySelector('.inv-modal-box').append(h('div', {class: 'af-btns'}, ok, h('button', {type: 'button', class: 'inv-btn', text: T('Annulla'), onclick: () => dlg.close()})));
    pw.focus();
  };
  dash.draw('userbar', (el) => {
    if (!isAdmin()) {
      // il pulsante «Abilita admin» c'è solo su /director: sulla pagina normale non si vede
      el.replaceChildren(h('span', {text: T('Sola lettura')}),
        ...(I.director ? [h('button', {type: 'button', class: 'inv-btn as-admin', text: T('Abilita admin'), onclick: enableAdmin})] : []));
      return;
    }
    el.replaceChildren(
      h('span', {class: 'as-badge', text: T('Modalità admin')}),
      h('button', {type: 'button', class: 'inv-btn', text: T('Cambia password'), onclick: () => changePassword(null)}),
      h('button', {type: 'button', class: 'inv-btn', text: T('Disabilita admin'), onclick: async () => { try { await api('POST', '/api/auth/logout'); } catch (e) { /* esce comunque */ } location.reload(); }}));
  });

  // ===================================================================
  //  PAGINA UTENTI (solo in modalità admin): i tecnici da assegnare ai clienti e gli amministratori (la loro password abilita admin)
  //  Un utente è un tecnico (un nome) oppure un amministratore (con password): non esiste un elenco di tecnici a parte.
  // ===================================================================
  D({'Clienti': 'Kunden', 'Stato': 'Status', 'Disattivato': 'Deaktiviert', 'Senza accesso': 'Ohne Zugang', 'Modifica': 'Bearbeiten', 'Elimina': 'Löschen', 'Conferma eliminazione': 'Löschen bestätigen',
    'Modifica utente': 'Benutzer bearbeiten', 'Nuova password (lascia vuoto per non cambiarla)': 'Neues Passwort (leer lassen, um es nicht zu ändern)', 'Può accedere': 'Kann sich anmelden',
    'Nome e cognome': 'Vor- und Nachname', 'Mai': 'Nie'});
  const us = {users: [], audit: [], init: false, lang: null, pending: null};
  const pageUs = document.getElementById('pagina-utenti');
  const roleSelect = (value) => { const el = h('select', null, ...Object.keys(ROLE).map((r) => h('option', {value: r, text: T(ROLE[r])}))); el.value = value; return el; };
  const loadUsers = async () => {
    try { us.users = await api('GET', '/api/users'); } catch (e) { us.users = []; }
    dash.draw('us_rows');
  };
  // dopo una modifica agli utenti cambiano anche i nomi mostrati sui clienti e gli elenchi dei tecnici
  const usersChanged = async () => { await loadUsers(); await I.reload(); };
  const editUser = (u) => {
    const name = h('input', {maxlength: 120, value: u.name, autocomplete: 'off'}), email = h('input', {type: 'email', maxlength: 200, value: u.email, autocomplete: 'off'});
    const role = roleSelect(u.role), active = h('input', {type: 'checkbox', checked: u.active, style: 'width:18px;height:18px'});
    const pw = h('input', {type: 'password', autocomplete: 'new-password'});
    const err = h('p', {class: 'us-err', role: 'alert'});
    const lab = (t, el, wide) => h('label', {class: wide ? 'wide' : ''}, h('span', {text: t}), el);
    const body = h('div', null, h('div', {class: 'as-form'}, lab(T('Nome e cognome') + ' *', name), lab(T('Email') + ' *', email), lab(T('Ruolo'), role),
      h('label', {style: 'display:flex;align-items:center;gap:8px;align-self:end;min-height:34px'}, active, h('span', {style: 'display:inline;margin:0;color:var(--color-fg);font-size:var(--cds-font-size-body)', text: T('Può accedere')})),
      lab(T('Nuova password (lascia vuoto per non cambiarla)'), pw, true)), err);
    const dlg = modal(T('Modifica utente') + ' · ' + u.name, body, true);
    const save = h('button', {type: 'button', class: 'inv-btn as-primary', text: T('Salva'), onclick: async () => {
      err.textContent = ''; save.disabled = true;
      const data = {name: name.value, email: email.value, role: role.value, active: active.checked};
      if (pw.value) data.password = pw.value;
      try { await api('PATCH', '/api/users/' + u.id, data); dlg.close(); await usersChanged(); } catch (e) { err.textContent = msg(e); save.disabled = false; }
    }});
    dlg.querySelector('.inv-modal-box').append(h('div', {class: 'af-btns'}, save, h('button', {type: 'button', class: 'inv-btn', text: T('Annulla'), onclick: () => dlg.close()})));
    name.focus();
  };
  const buildUsersPage = () => {
    const email = h('input', {type: 'email', autocomplete: 'off'}), name = h('input', {autocomplete: 'off', maxlength: 120}), pw = h('input', {type: 'password', autocomplete: 'new-password'});
    const role = roleSelect('tecnico');
    const err = h('p', {class: 'us-err', role: 'alert'});
    const lab = (t, el) => h('label', null, h('span', {class: 'inv-muted', style: 'display:block;font-size:var(--cds-font-size-caption)', text: t}), el);
    const create = h('section', {class: 'inv-card'}, h('h2', null, bi('Nuovo utente', 'Neuer Benutzer')),
      h('p', {class: 'inv-note'}, bi('Un tecnico è un nome da assegnare ai clienti: non accede e non modifica. La password di un amministratore è quella che abilita la modalità admin.', 'Ein Techniker ist ein Name, der Kunden zugewiesen wird: Er meldet sich nicht an und bearbeitet nichts. Das Passwort eines Administrators aktiviert den Admin-Modus.')),
      h('div', {class: 'us-form'}, lab(T('Nome e cognome') + ' *', name), lab(T('Email') + ' *', email), lab(T('Ruolo'), role), lab(T('Password') + ' ' + T('(solo amministratori)'), pw),
        h('button', {type: 'button', class: 'inv-btn as-primary', text: T('Crea utente'), onclick: async () => {
          err.textContent = '';
          try { await api('POST', '/api/users', {email: email.value, name: name.value, role: role.value, password: pw.value}); email.value = name.value = pw.value = ''; await usersChanged(); }
          catch (e) { err.textContent = msg(e); }
        }})), err);
    const th = (t) => h('th', {text: t});
    const users = h('section', {class: 'inv-card inv-list'}, h('div', {class: 'inv-head'}, h('h2', null, bi('Utenti', 'Benutzer'))),
      h('p', {class: 'us-err', 'data-draw': 'us_err', role: 'alert'}),
      h('div', {class: 'inv-scroll', style: 'max-height:none'}, h('table', {class: 'us-table'}, h('thead', null, h('tr', null, th(T('Nome')), th(T('Email')), th(T('Ruolo')), th(T('Clienti')), th(T('Stato')), th(T('Ultimo accesso')), th(''))), h('tbody', {'data-draw': 'us_rows'}))));
    pageUs.replaceChildren(h('div', {class: 'inv-top'}, h('h1', null, bi('Utenti', 'Benutzer'))), users, create);   // registro delle modifiche: per ora spento
    us.lang = lang();
    ['us_rows', 'us_err'].forEach((n) => dash.draw(n));
  };
  dash.draw('us_err', (el) => { el.textContent = us.err || ''; });
  dash.draw('us_rows', (tb) => {
    tb.replaceChildren(...us.users.map((u) => {
      const state = !u.active ? T('Disattivato') : (u.hasPassword ? T('Attivo') : T('Senza accesso'));
      const armed = us.pending === u.id;
      const del = h('button', {type: 'button', class: 'inv-rowbtn' + (armed ? ' danger confirm' : ' danger'), text: armed ? T('Conferma eliminazione') : T('Elimina'), onclick: async () => {
        us.err = '';
        if (us.pending !== u.id) { us.pending = u.id; dash.draw('us_rows'); setTimeout(() => { if (us.pending === u.id) { us.pending = null; dash.draw('us_rows'); } }, 4000); return; }
        us.pending = null;
        try { await api('DELETE', '/api/users/' + u.id); await usersChanged(); } catch (e) { us.err = u.name + ': ' + msg(e); dash.draw('us_rows'); }
        dash.draw('us_err');
      }});
      const isMe = u.id === me().id;
      return h('tr', {'data-user': u.email}, h('td', {text: u.name}), h('td', {class: 'inv-muted', text: u.email}), h('td', {text: T(ROLE[u.role] || u.role)}), h('td', {class: 'inv-num', text: fmtInt(u.clients)}),
        h('td', {class: u.active && u.hasPassword ? '' : 'inv-muted', text: state}), h('td', {class: 'inv-muted', text: u.lastLogin ? fmtDT(u.lastLogin) : T('Mai')}),
        h('td', {class: 'col-act', style: 'white-space:nowrap'}, h('button', {type: 'button', class: 'inv-rowbtn', text: T('Modifica'), onclick: () => editUser(u)}), isMe ? null : ' ', isMe ? null : del));
    }));
  });

  // ===================================================================
  //  DATI DEL CLIENTE (nome, tecnico, collegamenti): si modificano dal dettaglio, in modalità modifica
  // ===================================================================
  D({'Modifica dati cliente': 'Kundendaten bearbeiten', 'Nome cliente': 'Kundenname', 'Tecnico assegnato': 'Zugewiesener Techniker', 'Collegamento al monitoraggio': 'Link zum Monitoring',
    'Collegamento a SharePoint': 'Link zu SharePoint', 'Collegamento alle password': 'Link zu den Passwörtern', 'Lascia vuoto se non c\'è. Deve iniziare con https://': 'Leer lassen, wenn nicht vorhanden. Muss mit https:// beginnen',
    'Il codice cliente non si può cambiare.': 'Der Kundencode kann nicht geändert werden.', 'Il nome è obbligatorio.': 'Der Name ist ein Pflichtfeld.'});
  const editClient = () => {
    if (!canEdit()) return;
    const c = I.store.clients.find((x) => x.client === dash.params().client);
    if (!c) return;
    const name = h('input', {maxlength: 60, value: c.name, autocomplete: 'off'});
    const names = [...new Set(I.store.technicians.map((t) => t.name).concat(c.collega ? [c.collega] : []))].sort((a, b) => a.localeCompare(b));
    const tech = h('select', null, ...names.map((n) => h('option', {value: n, text: n})));
    tech.value = c.collega;
    tech.disabled = !isAdmin();   // solo l'amministratore assegna il cliente a un altro tecnico
    const mk = (v) => h('input', {type: 'url', inputmode: 'url', maxlength: 300, value: v || '', placeholder: 'https://', autocomplete: 'off'});
    const mon = mk(c.link_mon), sp = mk(c.link_sp), pw = mk(c.link_pw);
    const err = h('p', {class: 'us-err', role: 'alert'});
    const lab = (t, el, wide) => h('label', {class: wide ? 'wide' : ''}, h('span', {text: t}), el);
    const body = h('div', null, h('div', {class: 'as-form'}, lab(T('Nome cliente') + ' *', name), lab(T('Tecnico assegnato') + ' *', tech), lab(T('Collegamento al monitoraggio'), mon, true), lab(T('Collegamento a SharePoint'), sp, true),
      lab(T('Collegamento alle password'), pw, true)), h('p', {class: 'inv-note', style: 'margin:8px 0 0', text: T('Lascia vuoto se non c\'è. Deve iniziare con https://') + ' · ' + T('Il codice cliente non si può cambiare.')}), err);
    const dlg = modal(T('Modifica dati cliente') + ' · ' + c.code, body, true);
    const save = h('button', {type: 'button', class: 'inv-btn as-primary', text: T('Salva'), onclick: async () => {
      err.textContent = '';
      if (!name.value.trim()) { err.textContent = T('Il nome è obbligatorio.'); return; }
      save.disabled = true;
      try {
        const r = await api('PATCH', '/api/clients/' + encodeURIComponent(c.code), Object.assign({name: name.value, link_mon: mon.value.trim(), link_sp: sp.value.trim(), link_pw: pw.value.trim()}, isAdmin() ? {technician: tech.value} : {}));
        dlg.close();
        if (r.client !== c.client) dash.setParams({client: r.client});   // il nome fa parte dell'indirizzo della pagina
        await I.reload();
      } catch (e) { err.textContent = msg(e); save.disabled = false; }
    }});
    dlg.querySelector('.inv-modal-box').append(h('div', {class: 'af-btns'}, save, h('button', {type: 'button', class: 'inv-btn', text: T('Annulla'), onclick: () => dlg.close()})));
    name.focus();
  };
  const editClientBtn = root.querySelector('.inv-editclient');
  if (editClientBtn) editClientBtn.addEventListener('click', editClient);

  // ---------- collegamento al router della pagina ----------
  dash.onData(() => {
    const nav = document.getElementById('nav-admin');
    if (nav) nav.hidden = !isAdmin();
    const p = dash.params();
    if (!I.store.me) return;
    if (p.page === 'utenti') {
      if (!isAdmin()) { dash.setParams({page: null}); return; }
      if (!us.init) { us.init = true; buildUsersPage(); loadUsers(); }
      else if (us.lang !== lang()) buildUsersPage();
    }
  });
})();
