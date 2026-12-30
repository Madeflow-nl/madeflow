// Synthetische originoverdracht: ticket/bevestiging native verifiëren, versleutelde bundel, staging en activatie.
(() => {
  const MAGIC = 'proof-transfer-bundle-v1', encoder = new TextEncoder();
  const TICKET = ['kind', 'ticket_id', 'tenant', 'actor', 'source_origin', 'source_workspace', 'target_origin',
    'target_installation', 'manifest_sha256', 'generation', 'issued_at', 'expires_at'];
  const CONSUMED = ['kind', 'ticket_id', 'tenant', 'actor', 'source_origin', 'generation', 'target_installation',
    'target_origin', 'import_id', 'manifest_sha256', 'consumed_at'];
  class TransferError extends Error { constructor() { super('Overdracht geweigerd'); this.name = 'TransferError'; } }
  const fail = () => { throw new TransferError(); }, must = c => { if (!c) fail(); };
  const canonical = v => JSON.stringify(v, function(k, value) { return value && typeof value === 'object' && !Array.isArray(value)
    ? Object.fromEntries(Object.keys(value).sort().map(key => [key, value[key]])) : value; });
  const exact = (v, keys) => v && typeof v === 'object' && !Array.isArray(v) && Object.keys(v).length === keys.length && keys.every(k => Object.hasOwn(v, k));
  const unhex = s => Uint8Array.from(s.match(/../g), b => parseInt(b, 16));
  const sha = async b => [...new Uint8Array(await crypto.subtle.digest('SHA-256', b))].map(v => v.toString(16).padStart(2, '0')).join('');
  const guard = async body => { try { return await body(); } catch { fail(); } };

  async function signed(trust, text, kind, fields) {
    must(exact(trust, ['issuer', 'kid', 'spki']) && /^[a-f0-9]{182}$/.test(trust.spki) && typeof text === 'string' && text.length <= 4096);
    const envelope = JSON.parse(text);
    must(exact(envelope, ['alg', 'kid', 'payload', 'signature']) && canonical(envelope) === text && envelope.alg === 'ES256'
      && envelope.kid === trust.kid && /^[a-f0-9]{128}$/.test(envelope.signature));
    const key = await crypto.subtle.importKey('spki', unhex(trust.spki), { name: 'ECDSA', namedCurve: 'P-256' }, false, ['verify']);
    must(await crypto.subtle.verify({ name: 'ECDSA', hash: 'SHA-256' }, key, unhex(envelope.signature), encoder.encode(envelope.payload)));
    const value = JSON.parse(envelope.payload); must(exact(value, fields) && canonical(value) === envelope.payload && value.kind === kind);
    return Object.freeze(value);
  }
  // Doel controleert zelf: eigen origin, andere bron, verwachte tenant/actor/installatie/manifest/generatie.
  const ticket = (trust, text, expected, now) => guard(async () => {
    const t = await signed(trust, text, 'transfer-ticket', TICKET);
    must(t.target_origin === location.origin && t.source_origin !== location.origin
      && ['tenant', 'actor', 'target_installation', 'manifest_sha256', 'generation'].every(k => t[k] === expected[k]));
    must(now === null || (Number.isSafeInteger(now) && t.issued_at <= now && now < t.expires_at)); return t;
  });
  const confirmation = (trust, text, t, importId) => guard(async () => {
    const c = await signed(trust, text, 'transfer-consumed', CONSUMED);
    must(c.import_id === importId && c.target_origin === location.origin
      && ['ticket_id', 'tenant', 'actor', 'source_origin', 'generation', 'target_installation', 'manifest_sha256'].every(k => c[k] === t[k]));
    return c;
  });
  const records = count => { for (let r = 1; r <= 65536; r++) if (r + Math.ceil(r / 256) + 1 === count) return r; fail(); };
  // Bron: alle ciphertextrijen per collectie in exacte appendvolgorde; de hash van de bundel is het manifest.
  const exportBundle = (sourceWorkspace, selections) => guard(async () => {
    const lines = [MAGIC, canonical({ source_origin: location.origin, source_workspace: sourceWorkspace, collections: selections.map(s => ({ ...s })) })];
    for (const s of selections) {
      const store = await PagesFixture.open(s);
      try {
        const { revision, count } = await store.source.count(), n = records(count); must(revision === count);
        lines.push(canonical({ selection: s, rowCount: count }));
        const add = async (kind, index) => { const value = await store.source.get(kind, index, revision); must(value); lines.push(canonical({ index, kind, value })); };
        for (let i = 0; i < n; i++) { await add('record', i); if (i % 256 === 255 || i === n - 1) await add('leaf', i >> 8); }
        await add('root', 0);
      } finally { store.close(); }
    }
    const bytes = encoder.encode(lines.map(l => l + '\n').join('')); return { bytes, sha256: await sha(bytes) };
  });
  // Doel: alleen in lege selecties, strikte volgorde; nooit bestaande data overschrijven of wissen.
  const stage = (text, manifest, sourceWorkspace) => guard(async () => {
    must(await sha(encoder.encode(text)) === manifest && text.endsWith('\n'));
    const lines = text.slice(0, -1).split('\n'); must(lines.shift() === MAGIC);
    const header = JSON.parse(lines.shift());
    must(exact(header, ['source_origin', 'source_workspace', 'collections']) && header.source_origin !== location.origin
      && header.source_workspace === sourceWorkspace && Array.isArray(header.collections) && header.collections.length > 0);
    for (const s of header.collections) {
      const intro = JSON.parse(lines.shift()); must(exact(intro, ['selection', 'rowCount']) && canonical(intro.selection) === canonical(s));
      const n = records(intro.rowCount), store = await PagesFixture.open(s);
      try {
        must((await store.source.count()).count === 0);
        let revision = 0, record = 0, leaf = 0;
        for (let i = 0; i < intro.rowCount; i++) {
          const line = lines.shift(), row = JSON.parse(line ?? 'null');
          must(row && canonical(row) === line && exact(row, ['index', 'kind', 'value']));
          const expected = i === intro.rowCount - 1 ? ['root', 0] : record > 0 && (record % 256 === 0 || record === n) && leaf < Math.ceil(record / 256) ? ['leaf', leaf] : ['record', record];
          must(row.kind === expected[0] && row.index === expected[1]);
          revision = await store.append(row.kind, row.index, row.value, revision, structuredClone(s));
          if (row.kind === 'record') record++; else if (row.kind === 'leaf') leaf++;
        }
        must(record === n);
      } finally { store.close(); }
    }
    must(lines.length === 0); return header;
  });
  // Atomaire activatie: één IDB-transactie, add; dezelfde import is een no-op, een andere import faalt.
  const db = () => new Promise((resolve, reject) => {
    const r = indexedDB.open('offline-transfer-proof-v1', 1); r.onupgradeneeded = () => r.result.createObjectStore('activation');
    r.onsuccess = () => resolve(r.result); r.onerror = () => reject(r.error);
  });
  const activation = (key, write) => guard(async () => {
    const d = await db();
    try {
      return await new Promise((resolve, reject) => {
        const tx = d.transaction('activation', write ? 'readwrite' : 'readonly', { durability: 'strict' }), store = tx.objectStore('activation');
        let result; const r = store.get(key);
        r.onsuccess = () => {
          if (!write) { result = r.result ?? null; return; }
          if (r.result) { if (canonical(r.result) !== canonical(write)) tx.abort(); else result = 'existing'; return; }
          store.add(write, key); result = 'activated';
        };
        tx.oncomplete = () => resolve(result); tx.onabort = () => reject(tx.error || new TransferError());
      });
    } finally { d.close(); }
  });
  const activate = (t, c, confirmationText) => activation(t.tenant + '/' + t.actor,
    { ticket_id: t.ticket_id, import_id: c.import_id, manifest_sha256: t.manifest_sha256, confirmation: confirmationText });
  // Activatie vraagt naast de serverbevestiging een geldige doellease van dezelfde tenant/actor.
  const activateWithLease = (access, lease, now, t, c, text) => guard(async () => {
    const l = await access.verify(lease, now); must(l.tenant === t.tenant && l.actor === t.actor && l.installation === t.target_installation);
    return activate(t, c, text);
  });
  const active = (tenant, actor) => activation(tenant + '/' + actor, null);
  globalThis.TransferProof = Object.freeze({ ticket, confirmation, exportBundle, stage, activate, activateWithLease, active, TransferError });
})();
