/* Runtime della dashboard: implementa le funzioni dash.* usate dalla pagina, con i dati letti dal server e i parametri nell'URL. */
(function () {
  'use strict';
  const store = {inventory: [], hosts: [], clients: [], technicians: [], me: null};
  // Le funzioni di amministrazione (Abilita admin, clienti, token, colleghi, modifiche) compaiono solo aprendo /director.
  // Altrove l'interfaccia è in sola lettura, anche se nel browser c'è una sessione admin. Non sostituisce la password:
  // il server controlla comunque ogni modifica.
  const DIRECTOR = /\/director\/?$/.test(location.pathname);
  let resolveReady;
  const ready = new Promise((r) => { resolveReady = r; });
  const state = {params: {}, calcs: {}, cache: {}, draws: {}, onData: [], pending: false, ready: false};

  const api = async (method, url, body) => {
    const opt = {method, headers: {}, credentials: 'same-origin'};
    if (body !== undefined) { opt.headers['Content-Type'] = 'application/json'; opt.body = JSON.stringify(body); }
    if (method !== 'GET') {
      const m = document.cookie.match(/(?:^|;\s*)csrf=([^;]+)/);
      opt.headers['X-CSRF-Token'] = m ? decodeURIComponent(m[1]) : '';
    }
    // percorso relativo alla pagina: funziona sia alla radice sia dietro un prefisso (es. /inventoryone/)
    const r = await fetch(url.replace(/^\//, ''), opt);
    // 401: la modalità admin non c'è (o è scaduta): si torna alla sola lettura e l'errore arriva a chi ha chiamato
    if (r.status === 401 && store.me && store.me.isAdmin) { store.me = {isAdmin: false, canEdit: false}; schedule(); }
    if (!r.ok) {
      let msg = r.statusText;
      try { const j = await r.json(); msg = typeof j.detail === 'string' ? j.detail : JSON.stringify(j.detail); } catch (e) { /* senza corpo */ }
      throw Object.assign(new Error(msg), {status: r.status, code: r.status === 403 || r.status === 401 ? 'invalid_argument' : 'failed'});
    }
    if (r.status === 204) return null;
    const ct = r.headers.get('content-type') || '';
    return ct.includes('json') ? r.json() : r.text();
  };

  const colsOf = (a) => Object.keys(a[0] || {});
  const ds = (id) => {
    if (id === 'inventory') return {status: 'ok', data: store.inventory, columns: colsOf(store.inventory), message: '', refreshing: false, meta: []};
    if (id === 'hosts') return {status: 'ok', data: store.hosts, columns: colsOf(store.hosts), message: '', refreshing: false, meta: []};
    const c = state.calcs[id];
    if (c) {
      if (!(id in state.cache)) state.cache[id] = c.fn(...c.inputs.map((i) => ds(i).data));
      const d = state.cache[id];
      return {status: 'ok', data: d, columns: colsOf(d), message: '', refreshing: false, meta: []};
    }
    return {status: 'missing', data: [], columns: [], message: 'sorgente sconosciuta', refreshing: false, meta: []};
  };

  const runDraw = (name) => {
    const fn = state.draws[name];
    if (!fn) return;
    document.querySelectorAll('[data-draw="' + name + '"]').forEach((el) => {
      if (el.closest('[hidden]')) return; // sotto "hidden" non si disegna
      try { fn(el); } catch (e) { console.error('draw ' + name, e); }
    });
  };
  const refresh = () => {
    state.onData.forEach((f) => { try { f(); } catch (e) { console.error('onData', e); } });
    Object.keys(state.draws).forEach(runDraw);
  };
  const schedule = () => {
    if (state.pending || !state.ready) return;
    state.pending = true;
    queueMicrotask(() => { state.pending = false; refresh(); });
  };

  // parametri nell'URL (?page=clienti&client=...)
  const readUrl = () => {
    const p = {};
    new URLSearchParams(location.search).forEach((v, k) => { if (v !== '') p[k] = v; });
    return p;
  };
  const writeUrl = (push) => {
    const qs = new URLSearchParams(state.params).toString();
    const url = location.pathname + (qs ? '?' + qs : '');
    if (url === location.pathname + location.search) return;
    try { push ? history.pushState(null, '', url) : history.replaceState(null, '', url); } catch (e) { /* ignora */ }
  };
  window.addEventListener('popstate', () => { state.params = readUrl(); schedule(); });

  window.dash = {
    data: ds,
    calc: (id, def) => { state.calcs[id] = def; },
    draw: (name, fn) => {
      if (fn) { state.draws[name] = typeof fn === 'function' ? fn : fn.mount; schedule(); }
      else runDraw(name);
    },
    onData: (fn) => { state.onData.push(fn); try { fn(); } catch (e) { console.error('onData', e); } },
    params: () => Object.assign({}, state.params),
    setParams: (o) => {
      let changed = false;
      for (const k of Object.keys(o)) {
        const v = o[k];
        if (v === null || v === undefined || v === '') { if (k in state.params) { delete state.params[k]; changed = true; } }
        else if (state.params[k] !== String(v)) { state.params[k] = String(v); changed = true; }
      }
      if (changed) writeUrl(true);
      schedule();
    },
    resetParams: () => { state.params = {}; writeUrl(true); schedule(); },
    refresh: () => schedule(),
    setLink: () => {},
    colors: ['#4f7cff', '#f59e0b', '#10b981', '#ef4444', '#8b5cf6', '#06b6d4', '#ec4899', '#84cc16'],
  };

  // ---- caricamento dati dal server ----
  const listeners = new Set(); // funzioni che riemettono gli aggiornamenti ai "listener" della pagina
  const loadAll = async () => {
    const [inv, hosts, clients, techs] = await Promise.all([api('GET', '/api/datasets/inventory'), api('GET', '/api/datasets/hosts'), api('GET', '/api/clients'), api('GET', '/api/technicians')]);
    store.inventory = inv; store.hosts = hosts; store.clients = clients; store.technicians = techs;
    state.cache = {};
  };
  const reload = async () => {
    await loadAll();
    listeners.forEach((f) => { try { f(); } catch (e) { console.error('snapshot', e); } });
    refresh();
  };

  window.__inv = {api, store, reload, listeners, ready, params: () => state.params, director: DIRECTOR};

  const boot = async () => {
    state.params = readUrl();
    try {
      store.me = await api('GET', '/api/auth/me');
      if (!DIRECTOR) store.me = {isAdmin: false, canEdit: false};
      await loadAll();
    } catch (e) {
      // testo, non HTML: il messaggio può arrivare dal server
      const p = document.createElement('p');
      p.style.cssText = 'padding:1rem;color:#b00';
      p.textContent = 'Impossibile caricare i dati: ' + (e.message || e);
      document.body.prepend(p);
      return;
    }
    state.ready = true;
    resolveReady();
    refresh();
    let lastW = document.body.clientWidth;
    // il ridisegno parte al fotogramma successivo: farlo dentro l'osservatore genera l'avviso «ResizeObserver loop» (Firefox, Safari)
    new ResizeObserver(() => { requestAnimationFrame(() => { const w = document.body.clientWidth; if (Math.abs(w - lastW) > 1) { lastW = w; schedule(); } }); }).observe(document.body);
  };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot); else boot();
})();
