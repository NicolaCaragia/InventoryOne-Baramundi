/* Adattatore: espone alla pagina la stessa interfaccia "claude.use('db' | 'user')" ma i dati stanno nel server (API REST + PostgreSQL). */
(function () {
  'use strict';
  const I = () => window.__inv;

  // ---- «documenti» ricavati dallo stato del server, con la forma che la pagina si aspetta ----
  const synth = {
    clients() {
      const withRows = new Set(I().store.inventory.map((r) => r.client));
      return I().store.clients.filter((c) => !withRows.has(c.client)).map((c) => ({id: c.code, data: {client: c.client, code: c.code, name: c.name, collega: c.collega}}));
    },
    client_status() { return I().store.clients.filter((c) => c.status === 'dismesso').map((c) => ({id: c.code, data: {code: c.code, status: 'dismessa'}})); },
    install_status() { return I().store.inventory.filter((r) => r.dismessa).map((r) => ({id: r.id, data: {itemId: r.id, status: 'dismessa'}})); },
    host_status() { return I().store.hosts.filter((h) => h.dismessa).map((h) => ({id: h.id, data: {itemId: h.id, status: 'dismessa'}})); },
    installs() { return []; },
    install_edit() { return []; },
    host_add() { return []; },
    host_edit() { return []; },
  };

  const mkSnap = (docs) => ({docs: docs.map((d) => ({id: d.id, data: () => d.data})), size: docs.length, empty: !docs.length});

  const query = (name, filters, lim) => ({
    where: (f, op, v) => query(name, filters.concat([[f, op, v]]), lim),
    limit: (n) => query(name, filters, n),
    onSnapshot(next, err) {
      let alive = true;
      const emit = async () => {
        try {
          let docs;
          if (name === 'activities') {
            const f = filters.find((x) => x[0] === 'client');
            const rows = f ? await I().api('GET', '/api/activities?client=' + encodeURIComponent(f[2])) : [];
            docs = rows.map((a) => ({id: a.id, data: a}));
          } else if (synth[name]) {
            docs = synth[name]();
          } else { docs = []; }
          if (lim) docs = docs.slice(0, lim);
          if (alive) next(mkSnap(docs));
        } catch (e) { if (alive && err) err(e); }
      };
      I().listeners.add(emit);
      setTimeout(emit, 0);
      return () => { alive = false; I().listeners.delete(emit); };
    },
  });

  const after = async () => { await I().reload(); };
  const ignore404 = async (fn) => { try { await fn(); } catch (e) { if (e.status !== 404) throw e; } };

  const ops = {
    async add(name, d) {
      const api = I().api;
      // un cliente nuovo: la risposta contiene il token del satellite (mostrato una sola volta) e l'URL del webhook
      if (name === 'clients') { const r = await api('POST', '/api/clients', {code: d.code, name: d.name, technician: d.collega}); await after(); return r || {}; }
      else if (name === 'installs') await api('POST', '/api/installations', {client: d.client, vendor: d.vendor, product: d.product, version: d.version, server: d.server, tipo: d.tipo, host: d.host || '', runs_on: d.runs_on || '', cluster: d.cluster || ''});
      else if (name === 'host_add') await api('POST', '/api/hosts', {client: d.client, host: d.host, ilo: d.ilo});
      else if (name === 'activities') await api('POST', '/api/activities', {client: d.client, first: d.first, last: d.last, desc: d.desc, date: d.date, link: d.link || ''});
      else throw Object.assign(new Error('Raccolta non supportata: ' + name), {code: 'failed'});
      await after();
      return {};
    },
    async set(name, id, d) {
      const api = I().api;
      if (name === 'install_edit') await api('PATCH', '/api/installations/' + id, {server: d.server, tipo: d.tipo, product: d.product, version: d.version});
      else if (name === 'host_edit') await api('PATCH', '/api/hosts/' + id, {host: d.host, ilo: d.ilo});
      else if (name === 'install_status' || name === 'host_status' || name === 'client_status') {
        const base = name === 'install_status' ? '/api/installations/' : name === 'host_status' ? '/api/hosts/' : '/api/clients/';
        if (d.status === 'dismessa') await api('POST', base + id + '/dismiss');
        else if (d.status === 'cancellata') await api('DELETE', base + id);
      } else throw Object.assign(new Error('Raccolta non supportata: ' + name), {code: 'failed'});
      await after();
    },
    async del(name, id) {
      const api = I().api;
      if (name === 'install_status') await ignore404(() => api('POST', '/api/installations/' + id + '/restore'));
      else if (name === 'host_status') await ignore404(() => api('POST', '/api/hosts/' + id + '/restore'));
      else if (name === 'client_status') await ignore404(() => api('POST', '/api/clients/' + id + '/restore'));
      else if (name === 'clients') await api('DELETE', '/api/clients/' + id);
      else if (name === 'installs' || name === 'host_add') { /* le voci aggiunte sono già nel server: nulla da fare */ }
      else throw Object.assign(new Error('Raccolta non supportata: ' + name), {code: 'failed'});
      await after();
    },
  };

  const DB = {
    collection: (name) => Object.assign(query(name, [], 0), {
      doc: (id) => ({set: (d) => ops.set(name, id, d), delete: () => ops.del(name, id)}),
      add: (d) => ops.add(name, d),
    }),
  };

  window.claude = {
    use: async (what) => {
      await I().ready; // i dati e l'utente sono già stati caricati
      if (what === 'db') return DB;
      if (what === 'user') {
        const me = () => I().store.me || {};
        return {me: async () => ({id: me().id, name: me().name}), canEdit: async () => !!me().canEdit};
      }
      return null; // 'downloads' e altro: la pagina ha il suo scarico di riserva
    },
  };
})();
