// Synthetische native bron: iedere mutatie verhoogt dezelfde partitionrevision atomair.
(() => {
  const V = 'proof-vault-pages-v1', canary = 'ALLEEN-LOKAAL-PAGINA-GEHEIM', encoder = new TextEncoder();
  const canonical = value => JSON.stringify(value, function(key, item) { return item && typeof item === 'object' && !Array.isArray(item)
    ? Object.fromEntries(Object.keys(item).sort().map(k => [k, item[k]])) : item; });
  const digest = async bytes => [...new Uint8Array(await crypto.subtle.digest('SHA-256', bytes))].map(v => v.toString(16).padStart(2, '0')).join('');
  const hash = value => digest(encoder.encode(canonical(value)));
  const meta = (s, kind, index, binding) => ({ kind: kind === 'record' ? 'blob' : 'manifest', id: 'pages-' + s.collection + '-' + kind + (kind === 'root' ? '' : '-' + index), revision: s.generation, index: 0, total: 1, binding });
  async function seal(session, value, metadata) {
    const bytes = encoder.encode(canonical(value)); try { return { envelope: await session.encrypt(metadata, bytes), size: bytes.length, sha256: await digest(bytes) }; } finally { bytes.fill(0); }
  }
  // Eén IDB-bronlifecycle bindt de selectiesleutel en alle bronfuncties aan dezelfde database.
  async function open(selection) {
    const s = structuredClone(selection), prefix = [canonical(s.scope), s.collection, s.generation];
    const range = IDBKeyRange.bound(prefix, [...prefix, []]);
    const db = await new Promise((resolve, reject) => {
      const r = indexedDB.open('offline-pages-proof-v1', 1); r.onupgradeneeded = () => { r.result.createObjectStore('rows'); r.result.createObjectStore('revisions'); };
      r.onsuccess = () => resolve(r.result); r.onerror = () => reject(r.error);
    });
    const transaction = (mode, body) => new Promise((resolve, reject) => {
      const tx = db.transaction(['rows', 'revisions'], mode, { durability: 'strict' }); let result;
      try { body(tx, value => { result = value; }); } catch (e) { tx.abort(); reject(e); }
      tx.oncomplete = () => resolve(result); tx.onabort = () => reject(tx.error || new Error('Brontransactie afgebroken'));
    });
    const count = () => transaction('readonly', (tx, done) => {
      const revision = tx.objectStore('revisions').get(prefix), count = tx.objectStore('rows').count(range);
      count.onsuccess = () => done({ revision: revision.result || 0, count: count.result });
    });
    const get = (kind, index, expectedRevision) => transaction('readonly', (tx, done) => {
      const revision = tx.objectStore('revisions').get(prefix), row = tx.objectStore('rows').get([...prefix, kind, index]);
      row.onsuccess = () => { if (revision.result !== expectedRevision) tx.abort(); else done(row.result ?? null); };
    });
    const put = (kind, index, value) => transaction('readwrite', (tx, done) => {
      if (typeof kind !== 'string' || !Number.isSafeInteger(index) || index < 0) throw new Error('Ongeldige bronkey');
      const revisions = tx.objectStore('revisions'), r = revisions.get(prefix);
      r.onsuccess = () => {
        const revision = r.result || 0; if (!Number.isSafeInteger(revision) || revision < 0 || revision >= Number.MAX_SAFE_INTEGER) return tx.abort();
        const rows = tx.objectStore('rows'), key = [...prefix, kind, index];
        if (value === null) rows.delete(key); else rows.put(value, key);
        revisions.put(revision + 1, prefix); done(revision + 1);
      };
    });
    const append = (kind, index, value, expectedRevision, selected) => transaction('readwrite', (tx, done) => {
      if (canonical(selected) !== canonical(s) || !['root', 'leaf', 'record'].includes(kind) || !Number.isSafeInteger(index) || index < 0
        || index > (kind === 'root' ? 0 : kind === 'leaf' ? 255 : 65535) || !Number.isSafeInteger(expectedRevision)
        || expectedRevision < 0 || expectedRevision >= Number.MAX_SAFE_INTEGER) throw new Error('Ongeldige append');
      const revisions = tx.objectStore('revisions'), r = revisions.get(prefix);
      r.onsuccess = () => {
        if ((r.result ?? 0) !== expectedRevision) return tx.abort();
        tx.objectStore('rows').add(value, [...prefix, kind, index]); revisions.put(expectedRevision + 1, prefix); done(expectedRevision + 1);
      };
    });
    const audit = () => transaction('readonly', (tx, done) => {
      const r = tx.objectStore('rows').openCursor(range); let rows = 0, hits = 0;
      r.onsuccess = () => { const cursor = r.result; if (!cursor) return done({ rows, hits }); rows++; if (JSON.stringify(cursor.value).includes(canary)) hits++; cursor.continue(); };
    });
    return Object.freeze({ source: Object.freeze({ count, get }), append, put, audit, close: () => db.close() });
  }
  async function create(selection, phrase) {
    const store = await open(selection), made = await VaultCrypto.create(selection.scope, phrase), leaves = []; let root;
    const binding = await hash([V, ...['tenant', 'actor', 'workspace'].map(k => selection.scope[k]), selection.collection, selection.generation]);
    try {
      if ((await store.source.count()).count) throw new Error('Proefbron is niet leeg');
      for (let first = 0; first < 257; first += 256) {
        const records = [], index = first / 256;
        for (let ordinal = first; ordinal < Math.min(first + 256, 257); ordinal++) {
          const bytes = new Uint8Array(40960).fill(ordinal % 251 + 1); bytes.set(encoder.encode(canary + ':' + ordinal));
          try {
            const envelope = await made.session.encrypt(meta(selection, 'record', ordinal, null), bytes);
            records.push({ ordinal, size: bytes.length, sha256: await digest(bytes), envelopeHash: await hash(envelope) });
            await store.put('record', ordinal, { envelope });
          } finally { bytes.fill(0); }
        }
        const leaf = { version: V, collection: selection.collection, generation: selection.generation, index, first, records };
        const sealed = await seal(made.session, leaf, meta(selection, 'leaf', index, binding)); await store.put('leaf', index, { envelope: sealed.envelope });
        leaves.push({ index, first, count: records.length, byteCount: records.length * 40960, size: sealed.size, sha256: sealed.sha256, envelopeHash: await hash(sealed.envelope) });
      }
      const headerHash = await hash(made.header), value = { version: V, collection: selection.collection, generation: selection.generation, headerHash, recordCount: 257, byteCount: 10526720, leaves };
      root = { header: made.header, envelope: (await seal(made.session, value, meta(selection, 'root', 0, headerHash))).envelope };
      await store.put('root', 0, root); return { credential: { recovery: made.recovery }, rootHash: await hash(root) };
    } finally { made.session.lock(); store.close(); }
  }
  // Vaste fouten op de eigen fixture; elke undo schrijft ciphertext terug met een nieuwe revision.
  async function fault(store, selection, credential, mode) {
    const saved = [], read = async (kind, index) => store.source.get(kind, index, (await store.source.count()).revision);
    const write = async (kind, index, value) => { saved.push([kind, index, await read(kind, index)]); await store.put(kind, index, value); };
    if (mode === 'missing-record') await write('record', 256, null);
    else if (mode === 'missing-leaf-balanced') { await write('leaf', 1, null); await write('unknown', 0, { envelope: (await read('record', 0)).envelope }); }
    else if (mode === 'extra') await write('unknown', 0, { envelope: (await read('record', 0)).envelope });
    else if (mode === 'corrupt') {
      const row = await read('record', 256); row.envelope.ciphertext = (row.envelope.ciphertext[0] === '0' ? '1' : '0') + row.envelope.ciphertext.slice(1); await write('record', 256, row);
    } else if (mode === 'swapped') await write('record', 256, await read('record', 0));
    else if (mode === 'header-binding') {
      const root = await read('root', 0); root.header.salt = (root.header.salt[0] === '0' ? '1' : '0') + root.header.salt.slice(1);
      root.envelope.meta.binding = await hash(root.header); await write('root', 0, root);
    } else {
      const root = await read('root', 0), session = await VaultCrypto.unwrap(root.header, selection.scope, credential);
      const decode = async envelope => { const bytes = await session.decrypt(envelope, envelope.meta); try { return JSON.parse(new TextDecoder().decode(bytes)); } finally { bytes.fill(0); } };
      try {
        const value = await decode(root.envelope);
        if (['ordinal', 'size', 'digest'].includes(mode)) {
          const row = await read('leaf', 1), leaf = await decode(row.envelope), record = leaf.records[0];
          if (mode === 'ordinal') record.ordinal++; else if (mode === 'size') { record.size++; value.leaves[1].byteCount++; value.byteCount++; } else record.sha256 = '0'.repeat(64);
          const sealed = await seal(session, leaf, row.envelope.meta); await write('leaf', 1, { envelope: sealed.envelope });
          Object.assign(value.leaves[1], { size: sealed.size, sha256: sealed.sha256, envelopeHash: await hash(sealed.envelope) });
        } else if (mode === 'total') value.byteCount++;
        else if (!['noncanonical', 'bom', 'duplicate-key'].includes(mode)) throw new Error('Onbekende vaste fout');
        let text = canonical(value);
        if (mode === 'noncanonical') text = ' ' + text;
        if (mode === 'bom') text = '\uFEFF' + text;
        if (mode === 'duplicate-key') text = '{"byteCount":0,' + text.slice(1);
        const bytes = encoder.encode(text);
        try { await write('root', 0, { header: root.header, envelope: await session.encrypt(root.envelope.meta, bytes) }); } finally { bytes.fill(0); }
      } finally { session.lock(); }
    }
    return async () => { for (const [kind, index, row] of saved.reverse()) await store.put(kind, index, row); };
  }
  globalThis.PagesFixture = Object.freeze({ open, create, fault, canary });
})();
