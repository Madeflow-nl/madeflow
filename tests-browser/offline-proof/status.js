// Compacte synthetische status; bereikbaarheid is geen autorisatie of synchronisatiebewijs.
(() => {
  const DAY = 86400000, STALE = 24 * 3600000, when = new Intl.DateTimeFormat('nl-NL', { timeZone: 'Europe/Amsterdam', day: 'numeric', month: 'long', hour: '2-digit', minute: '2-digit' });
  function mount({ host, store, input, error, access = null, freshness = null }) {
    if (!(host instanceof HTMLElement) || !(input instanceof HTMLInputElement) || !(error instanceof HTMLElement)
      || !['edit', 'ready', 'pending'].every(k => typeof store?.[k] === 'function')
      || (access !== null && !(['lease', 'now'].every(k => typeof access?.[k] === 'function')
        && ['verify', 'status'].every(k => typeof access.verifier?.[k] === 'function')))
      || (freshness !== null && !(['statement', 'now'].every(k => typeof freshness?.[k] === 'function')
        && typeof freshness.verifier?.verify === 'function' && typeof store.head === 'function'))) throw new Error('Ongeldige statusbronnen');
    const root = document.createElement('div'); root.className = 'proof-status';
    const style = document.createElement('style'); style.textContent = `
.proof-status{position:relative;display:flex;justify-content:flex-end;gap:8px;font:14px/1.5 system-ui;color:#242424;box-sizing:border-box;width:100%}
.proof-status button{min-width:44px;min-height:44px;padding:8px 12px;border:1px solid #d4d4d4;border-radius:6px;background:#fff;color:#525252;font:inherit;cursor:pointer}
.proof-status button[data-network="offline"],.proof-status button[data-attention="true"]{color:#704100;background:#fff6df;border-color:#be8d3b}
.proof-status button:focus-visible,.proof-status section:focus{outline:2px solid #245ba5;outline-offset:2px}
.proof-status section{position:absolute;right:0;top:52px;width:min(320px,calc(100vw - 32px));max-height:70vh;overflow:auto;box-sizing:border-box;background:#fff;border:1px solid #d4d4d4;border-radius:10px;padding:16px;box-shadow:0 8px 24px #0002;z-index:900}
.proof-status h2{font-size:16px;margin:0 0 12px}.proof-status p{margin:8px 0}
.proof-status .proof-live{position:absolute;width:1px;height:1px;padding:0;margin:-1px;overflow:hidden;clip-path:inset(50%);white-space:nowrap}
`;
    const button = document.createElement('button'); button.type = 'button'; button.setAttribute('aria-expanded', 'false');
    const bell = document.createElement('button'); bell.type = 'button'; bell.setAttribute('aria-label', 'Meldingen');
    bell.innerHTML = '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9M10.3 21a1.94 1.94 0 0 0 3.4 0"/></svg>';
    const panel = document.createElement('section'); panel.hidden = true; panel.tabIndex = -1; panel.id = 'proof-status-' + crypto.randomUUID();
    panel.setAttribute('role', 'region'); panel.setAttribute('aria-label', 'Verbinding en lokaal werk'); button.setAttribute('aria-controls', panel.id);
    const title = document.createElement('h2'); title.textContent = 'Verbinding en lokaal werk'; panel.append(title);
    const fields = Object.fromEntries(['network', 'write', 'pending', 'conflicts', 'ready', 'age', 'access', 'sync'].map(k => { const p = document.createElement('p'); panel.append(p); return [k, p]; }));
    const live = document.createElement('span'); live.className = 'proof-live'; live.setAttribute('aria-live', 'polite'); live.setAttribute('aria-atomic', 'true');
    root.append(style, button, bell, panel, live); host.append(root);
    let destroyed = false, reads = 0, probes = 0, checks = 0, checking = false, controller = null, draft = 0, saving = false, dirty = false, announced = '';
    const state = { network: 'unknown', ready: null, pending: null, write: 'Bewaarstatus van deze invoer: onbekend', failure: '', access: null, age: null, conflicts: 0 };
    function render() {
      if (destroyed) return;
      const lease = state.access, attention = dirty || Boolean(state.failure) || state.ready === false || state.pending === null || state.conflicts !== 0
        || (freshness !== null && (state.age === null || state.age.age >= STALE))
        || (access !== null && lease?.ready !== true);
      button.dataset.network = state.network; button.dataset.attention = String(attention);
      button.textContent = (state.network === 'offline' ? '◌ Offline' : '◉') + (attention ? ' · !' : '');
      button.setAttribute('aria-label', 'Verbindingsstatus: ' + (state.network === 'offline' ? 'Offline' : state.network === 'reachable' ? 'server bereikbaar' : 'onbekend') + (attention ? ', aandacht nodig' : ''));
      fields.network.textContent = state.network === 'offline' ? 'Offline: verbinding niet beschikbaar' : state.network === 'reachable' ? 'Server bereikbaar' : 'Verbinding wordt gecontroleerd';
      fields.write.textContent = state.failure || state.write;
      fields.pending.textContent = state.pending === null ? 'Aantal wijzigingen: onbekend' : state.pending + (state.pending === 1 ? ' wijziging' : ' wijzigingen') + ' op dit apparaat';
      fields.conflicts.textContent = state.conflicts === null ? 'Conflicten: onbekend' : state.conflicts === 0 ? 'Geen conflicten'
        : state.conflicts + (state.conflicts === 1 ? ' conflict vraagt' : ' conflicten vragen') + ' een keuze; je lokale invoer blijft bewaard';
      fields.ready.textContent = state.ready === true ? 'Lokale voorbereiding bevestigd' : 'Voorbereiding niet bevestigd';
      const age = state.age, hours = age && Math.floor(age.age / 3600000);
      fields.age.textContent = !age ? 'Gegevensouderdom: onbekend' : 'Gegevens van ' + when.format(age.asOf) + ' ('
        + (hours < 1 ? 'minder dan een uur' : hours < 48 ? hours + ' uur' : Math.floor(hours / 24) + ' dagen') + ' oud)'
          + (age.age >= STALE ? '. Ga online om bij te werken.' : ''); fields.access.textContent = access === null ? 'Online toegang: onbekend'
        : lease === null ? 'Offline toegang wordt gecontroleerd' : lease === false ? 'Offline toegang niet geldig. Ga online en log opnieuw in.'
          : 'Offline toegang tot ' + when.format(lease.expiresAt) + ' (nog ' + Math.floor(lease.remaining / DAY) + ' dagen)'
            + (lease.remaining < 7 * DAY ? '. Ga online om te verlengen.' : ''); fields.sync.textContent = 'Volledige synchronisatie: niet bevestigd';
      const notice = fields.network.textContent + (state.failure ? '. ' + state.failure : '');
      if (notice !== announced) { live.textContent = notice; announced = notice; }
      error.textContent = state.failure;
    }
    function close(focus = false) { if (destroyed) return; panel.hidden = true; button.setAttribute('aria-expanded', 'false'); if (focus) button.focus(); }
    const toggle = () => { if (panel.hidden) { panel.hidden = false; button.setAttribute('aria-expanded', 'true'); panel.focus(); } else close(); };
    const outside = event => { if (!panel.contains(event.target) && !button.contains(event.target)) close(); };
    const escape = event => { if (event.key === 'Escape' && !panel.hidden) { event.preventDefault(); close(true); } };
    const editing = () => { draft++; dirty = true; state.write = 'Nieuwe invoer nog niet bewaard'; render(); };
    async function refresh() {
      if (destroyed) return; const sequence = ++reads;
      const [ready, pending, conflicts] = await Promise.allSettled([Promise.resolve().then(() => store.ready()), Promise.resolve().then(() => store.pending()),
        Promise.resolve().then(() => (typeof store.conflicts === 'function' ? store.conflicts() : []))]);
      if (destroyed || sequence !== reads) return;
      state.ready = ready.status === 'fulfilled' && ready.value === true;
      state.pending = pending.status === 'fulfilled' && Array.isArray(pending.value) ? pending.value.length : null;
      state.conflicts = conflicts.status === 'fulfilled' && Array.isArray(conflicts.value) ? conflicts.value.length : null; render(); await check();
    }
    // Toegang alleen uit een native geverifieerde lease; elke fout of verloop sluit gesloten en vraagt aandacht.
    async function check() {
      if (destroyed || (access === null && freshness === null)) return; const sequence = ++checks; checking = true; let result = false, age = null;
      try {
        if (access !== null) {
          try {
            const now = access.now(), lease = await access.verifier.verify(await access.lease(), now);
            const s = access.verifier.status(lease, now, state.ready === true); result = { expiresAt: s.expiresAt, remaining: s.remaining, ready: s.ready };
          } catch { result = false; }
        }
        // Versheid alleen voor exact de actieve generatie/cursor; elke afwijking blijft onbekend.
        if (freshness !== null) {
          try {
            const now = freshness.now(), head = await store.head(), f = await freshness.verifier.verify(await freshness.statement(), head, now);
            age = { asOf: f.asOf, age: f.age };
          } catch { age = null; }
        }
      } finally { if (sequence === checks) checking = false; }
      if (destroyed || sequence !== checks) return; state.access = result; state.age = age; render();
    }
    async function probe() {
      if (destroyed) return; const sequence = ++probes; controller?.abort(); controller = null;
      if (!navigator.onLine) { state.network = 'offline'; render(); return; }
      const own = new AbortController(); controller = own; const timer = setTimeout(() => own.abort(), 650); let reachable = false;
      try {
        const response = await fetch('/documents/status-probe', { headers: { Range: 'bytes=0-1' }, cache: 'no-store', redirect: 'error', signal: own.signal });
        if (response.status === 206 && response.headers.get('Content-Range') === 'bytes 0-1/2') {
          const bytes = new Uint8Array(await response.arrayBuffer()); reachable = bytes.length === 2 && bytes[0] === 79 && bytes[1] === 75;
        } else await response.body?.cancel();
      } catch { reachable = false; }
      finally { clearTimeout(timer); if (controller === own) controller = null; }
      if (destroyed || sequence !== probes) return; state.network = reachable ? 'reachable' : 'offline'; render();
    }
    // Alleen native edit-complete mag bewaren bevestigen; latere invoer behoudt zijn eigen status.
    async function save(objectId, head, revision, operationId) {
      if (destroyed || saving) return false;
      const value = input.value, version = draft;
      if (!/^(0|[1-9]\d{0,5})$/.test(value)) { state.failure = 'Voer een heel aantal van 0 tot 999999 in.'; render(); return false; }
      saving = true; dirty = true; state.failure = ''; state.write = 'Lokaal bewaren…'; render();
      try {
        await store.edit(objectId, head, revision, operationId, { quantity: Number(value) });
        if (!destroyed) { dirty = draft !== version; state.write = draft === version ? 'Lokaal bewaard' : 'Nieuwe invoer nog niet bewaard'; render(); await refresh(); }
        return true;
      } catch {
        if (!destroyed) { state.failure = 'Lokaal bewaren is niet gelukt. Je invoer staat er nog.'; render(); }
        return false;
      } finally { saving = false; }
    }
    const network = () => { void probe(); }, visible = () => { if (!document.hidden) void probe(); };
    button.addEventListener('click', toggle); document.addEventListener('click', outside); document.addEventListener('keydown', escape);
    input.addEventListener('input', editing); window.addEventListener('online', network); window.addEventListener('offline', network); document.addEventListener('visibilitychange', visible);
    const interval = setInterval(() => { if (!document.hidden && !controller) void probe(); if (!checking) void check(); }, 1000);
    render(); void refresh(); void probe();
    return Object.freeze({ refresh, probe, check, save, destroy() {
      if (destroyed) return; destroyed = true; reads++; probes++; checks++; controller?.abort(); clearInterval(interval);
      button.removeEventListener('click', toggle); document.removeEventListener('click', outside); document.removeEventListener('keydown', escape);
      input.removeEventListener('input', editing); window.removeEventListener('online', network); window.removeEventListener('offline', network); document.removeEventListener('visibilitychange', visible); root.remove();
    } });
  }
  globalThis.ProofStatus = Object.freeze({ mount });
})();
