// Streaming kandidaatbouw met expliciete totalen; geen activatie, overwrite of impliciet hervatten.
(() => {
  const V = 'proof-vault-pages-v1', LIMIT = 1048576, PAGE = 131072, encoder = new TextEncoder();
  class PagesWriterError extends Error { constructor() { super('Schrijven van cryptopaginas geweigerd'); this.name = 'PagesWriterError'; } }
  const fail = () => { throw new PagesWriterError(); };
  const full = (regex, value) => typeof value === 'string' && regex.exec(value)?.[0] === value;
  const exact = (value, keys) => value && typeof value === 'object' && !Array.isArray(value)
    && Object.getOwnPropertyNames(value).length === keys.length && !Object.getOwnPropertySymbols(value).length
    && keys.every(k => Object.hasOwn(Object.getOwnPropertyDescriptor(value, k) || {}, 'value'));
  function copy(value, depth = 0, budget = { nodes: 0, chars: 0 }) {
    if (++budget.nodes > 4096 || depth > 10) fail();
    if (value === null || typeof value === 'boolean' || typeof value === 'number' && Number.isFinite(value)) return value;
    if (typeof value === 'string') { budget.chars += value.length; if (budget.chars > 16384) fail(); return value; }
    if (!value || typeof value !== 'object' || Object.getOwnPropertySymbols(value).length) fail();
    const descriptors = Object.getOwnPropertyDescriptors(value), keys = Object.keys(descriptors);
    if (![Object.prototype, null].includes(Object.getPrototypeOf(value)) || keys.length > 16 || keys.some(k => !Object.hasOwn(descriptors[k], 'value'))) fail();
    return Object.fromEntries(keys.map(k => [k, copy(descriptors[k].value, depth + 1, budget)]));
  }
  const typed = Object.getPrototypeOf(Uint8Array.prototype), getter = key => Object.getOwnPropertyDescriptor(typed, key).get;
  const tag = getter(Symbol.toStringTag), buffer = getter('buffer'), offset = getter('byteOffset'), length = getter('byteLength');
  function recordCopy(value) {
    if (tag.call(value) !== 'Uint8Array') fail();
    const storage = buffer.call(value), size = length.call(value);
    if (!(storage instanceof ArrayBuffer) || size < 1 || size > LIMIT) fail();
    return new Uint8Array(new Uint8Array(storage, offset.call(value), size));
  }
  const canonical = value => JSON.stringify(value, function(key, item) { return item && typeof item === 'object' && !Array.isArray(item)
    ? Object.fromEntries(Object.keys(item).sort().map(k => [k, item[k]])) : item; });
  const digest = async bytes => [...new Uint8Array(await crypto.subtle.digest('SHA-256', bytes))].map(v => v.toString(16).padStart(2, '0')).join('');
  const hash = value => digest(encoder.encode(canonical(value)));
  const meta = (s, kind, index, binding) => ({ kind: kind === 'record' ? 'blob' : 'manifest', id: 'pages-' + s.collection + '-' + kind + (kind === 'root' ? '' : '-' + index), revision: s.generation, index: 0, total: 1, binding });
  function validate(selection, inventory) {
    if (!exact(selection, ['scope', 'collection', 'generation']) || !exact(selection.scope, ['tenant', 'actor', 'workspace'])
      || !Object.values(selection.scope).every(v => full(/^[a-z0-9-]{1,80}$/, v))
      || !full(/^[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$/, selection.collection)
      || !Number.isSafeInteger(selection.generation) || selection.generation < 1 || !exact(inventory, ['recordCount', 'byteCount'])
      || !Number.isSafeInteger(inventory.recordCount) || inventory.recordCount < 1 || inventory.recordCount > 65536
      || !Number.isSafeInteger(inventory.byteCount) || inventory.byteCount < inventory.recordCount || inventory.byteCount > inventory.recordCount * LIMIT) fail();
  }
  function waitNext(next, signal) {
    if (!signal) return next();
    return new Promise((resolve, reject) => {
      let settled = false;
      const finish = (done, value) => { if (settled) return; settled = true; signal.removeEventListener('abort', stop); done(value); };
      const stop = () => finish(reject, new PagesWriterError());
      signal.addEventListener('abort', stop, { once: true }); if (signal.aborted) return stop();
      Promise.resolve().then(next).then(value => finish(resolve, value), error => finish(reject, error));
    });
  }
  // Eén lifecycle bindt iterator, huidige buffer, CAS-revision, root-last en volledige eindscan.
  async function write(suppliedSink, suppliedSelection, suppliedHeader, suppliedCredential, suppliedInventory, records, signal) {
    let session, finish, ended = false;
    const active = () => { if (signal?.aborted) fail(); };
    try {
      const selection = copy(suppliedSelection), header = copy(suppliedHeader), credential = copy(suppliedCredential), inventory = copy(suppliedInventory);
      validate(selection, inventory); if (signal != null && !(signal instanceof AbortSignal)) fail(); active();
      if (!exact(suppliedSink, ['source', 'append']) || !exact(suppliedSink.source, ['count', 'get'])) fail();
      const source = { count: suppliedSink.source.count, get: suppliedSink.source.get }, append = suppliedSink.append;
      const factory = records?.[Symbol.asyncIterator];
      if (![source.count, source.get, append, factory].every(v => typeof v === 'function')) fail();
      const iterator = factory.call(records), next = iterator.next.bind(iterator); finish = iterator.return?.bind(iterator);
      const initial = copy(await source.count()); active();
      if (!exact(initial, ['revision', 'count']) || initial.count !== 0 || !Number.isSafeInteger(initial.revision) || initial.revision < 0
        || initial.revision > Number.MAX_SAFE_INTEGER - inventory.recordCount - Math.ceil(inventory.recordCount / 256) - 1) fail();
      let revision = initial.revision, recordCount = 0, byteCount = 0, pending = []; const leaves = [];
      session = await VaultCrypto.unwrap(header, selection.scope, credential); active();
      const headerHash = await hash(header); active();
      const binding = await hash([V, ...['tenant', 'actor', 'workspace'].map(k => selection.scope[k]), selection.collection, selection.generation]); active();
      const emit = async (kind, index, row) => {
        active(); const updated = await append(kind, index, row, revision, copy(selection)); active();
        if (!Number.isSafeInteger(updated) || updated !== revision + 1) fail(); revision = updated;
      };
      const seal = async (value, metadata) => {
        const bytes = encoder.encode(canonical(value));
        try {
          if (bytes.length > PAGE) fail(); const envelope = await session.encrypt(metadata, bytes); active();
          const sha256 = await digest(bytes); active(); return { envelope, sha256, size: bytes.length };
        } finally { bytes.fill(0); }
      };
      const flush = async () => {
        const index = leaves.length, first = recordCount - pending.length;
        const leaf = { version: V, collection: selection.collection, generation: selection.generation, index, first, records: pending };
        const sealed = await seal(leaf, meta(selection, 'leaf', index, binding)); active();
        const envelopeHash = await hash(sealed.envelope); active(); await emit('leaf', index, { envelope: sealed.envelope });
        leaves.push({ index, first, count: pending.length, byteCount: pending.reduce((n, r) => n + r.size, 0), size: sealed.size, sha256: sealed.sha256, envelopeHash }); pending = [];
      };
      for (;;) {
        active(); const item = await waitNext(next, signal); active();
        if (!exact(item, ['done', 'value']) || typeof item.done !== 'boolean') fail();
        if (item.done) { ended = true; break; }
        const bytes = recordCopy(item.value);
        try {
          if (recordCount >= inventory.recordCount || byteCount + bytes.length > inventory.byteCount) fail();
          const envelope = await session.encrypt(meta(selection, 'record', recordCount, null), bytes); active();
          const sha256 = await digest(bytes); active(); const envelopeHash = await hash(envelope); active();
          await emit('record', recordCount, { envelope });
          pending.push({ ordinal: recordCount, size: bytes.length, sha256, envelopeHash }); recordCount++; byteCount += bytes.length;
        } finally { bytes.fill(0); }
        if (pending.length === 256) await flush();
      }
      if (recordCount !== inventory.recordCount || byteCount !== inventory.byteCount) fail();
      if (pending.length) await flush(); active();
      const root = { version: V, collection: selection.collection, generation: selection.generation, headerHash, recordCount, byteCount, leaves };
      const row = { header, envelope: (await seal(root, meta(selection, 'root', 0, headerHash))).envelope }; active();
      const rootHash = await hash(row); active(); await emit('root', 0, row);
      session.lock(); session = null;
      const verified = await VaultPages.verify(source, selection, credential, signal); active();
      if (verified.revision !== revision || verified.rootHash !== rootHash) fail(); return verified;
    } catch { return fail(); } finally {
      session?.lock();
      // De producent mag zijn eigen cleanup afmaken; een hangende return houdt onze sleutel niet vast.
      if (!ended && finish) try { Promise.resolve(finish()).catch(() => {}); } catch { /* Geen gereedmelding bij fout. */ }
    }
  }
  globalThis.VaultPagesWriter = Object.freeze({ write, PagesWriterError });
})();
