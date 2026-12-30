// Volledige gepagineerde cryptoscan; geeft alleen bewijs van gelezen inhoud, geen toegang of leeshandle.
(() => {
  const VERSION = 'proof-vault-pages-v1', LIMIT = 1048576, PAGE = 131072, MAX = 65536;
  const encoder = new TextEncoder(), decoder = new TextDecoder('utf-8', { fatal: true, ignoreBOM: true });
  class PagesError extends Error { constructor() { super('Cryptopaginas geweigerd'); this.name = 'PagesError'; } }
  const fail = () => { throw new PagesError(); };
  const full = (regex, value) => typeof value === 'string' && regex.exec(value)?.[0] === value;
  const positive = value => Number.isSafeInteger(value) && value > 0;
  const exact = (value, keys) => value && typeof value === 'object' && !Array.isArray(value)
    && Object.getOwnPropertyNames(value).length === keys.length && !Object.getOwnPropertySymbols(value).length
    && keys.every(key => Object.hasOwn(Object.getOwnPropertyDescriptors(value)[key] || {}, 'value'));
  const canonical = value => JSON.stringify(value, function(key, item) {
    return item && typeof item === 'object' && !Array.isArray(item)
      ? Object.fromEntries(Object.keys(item).sort().map(name => [name, item[name]])) : item;
  });
  function copy(value, depth = 0, budget = { nodes: 0, chars: 0 }) {
    if (depth > 10 || ++budget.nodes > 4096) fail();
    if (value === null || typeof value === 'boolean' || typeof value === 'number' && Number.isFinite(value)) return value;
    if (typeof value === 'string') { budget.chars += value.length; if (value.length > 2 * (LIMIT + 16) || budget.chars > 2 * (LIMIT + 16) + 8192) fail(); return value; }
    if (!value || typeof value !== 'object' || Object.getOwnPropertySymbols(value).length) fail();
    const array = Array.isArray(value), descriptors = Object.getOwnPropertyDescriptors(value), keys = Object.keys(descriptors);
    if (array ? value.length > 256 || keys.length !== value.length + 1 : ![Object.prototype, null].includes(Object.getPrototypeOf(value)) || keys.length > 16) fail();
    if (keys.some(k => !Object.hasOwn(descriptors[k], 'value'))) fail();
    if (array) return Array.from({ length: value.length }, (_, i) => { if (!Object.hasOwn(descriptors, i)) fail(); return copy(descriptors[i].value, depth + 1, budget); });
    return Object.fromEntries(keys.map(k => [k, copy(descriptors[k].value, depth + 1, budget)]));
  }
  const digest = async bytes => [...new Uint8Array(await crypto.subtle.digest('SHA-256', bytes))].map(v => v.toString(16).padStart(2, '0')).join('');
  const hashValue = value => digest(encoder.encode(canonical(value)));
  const hash = value => full(/^[a-f0-9]{64}$/, value);
  const meta = (expected, kind, index, binding) => ({ kind: kind === 'record' ? 'blob' : 'manifest',
    id: 'pages-' + expected.collection + '-' + kind + (kind === 'root' ? '' : '-' + index), revision: expected.generation, index: 0, total: 1, binding });
  function envelope(value, expected, limit) {
    if (!exact(value, ['meta', 'wrapped', 'iv', 'ciphertext']) || canonical(value.meta) !== canonical(expected)
      || !full(/^[a-f0-9]{80}$/, value.wrapped) || !full(/^[a-f0-9]{24}$/, value.iv)
      || typeof value.ciphertext !== 'string' || value.ciphertext.length < 34 || value.ciphertext.length > 2 * (limit + 16)
      || value.ciphertext.length % 2 || !full(/^[a-f0-9]+$/, value.ciphertext)) fail();
  }
  function manifest(bytes) {
    if (!bytes.length || bytes.length > PAGE || bytes[0] === 239 && bytes[1] === 187 && bytes[2] === 191) fail();
    const text = decoder.decode(bytes), value = copy(JSON.parse(text)), encoded = encoder.encode(canonical(value));
    if (encoded.length !== bytes.length || !encoded.every((v, i) => v === bytes[i])) fail();
    return value;
  }
  function rootValue(root, expected, headerHash) {
    if (!exact(root, ['version', 'collection', 'generation', 'headerHash', 'recordCount', 'byteCount', 'leaves'])
      || root.version !== VERSION || root.collection !== expected.collection || root.generation !== expected.generation
      || root.headerHash !== headerHash || !positive(root.recordCount) || root.recordCount > MAX
      || !positive(root.byteCount) || root.byteCount > MAX * LIMIT || !Array.isArray(root.leaves)
      || root.leaves.length !== Math.ceil(root.recordCount / 256)) fail();
    let total = 0;
    root.leaves.forEach((leaf, index) => {
      if (!exact(leaf, ['index', 'first', 'count', 'byteCount', 'size', 'sha256', 'envelopeHash'])
        || leaf.index !== index || leaf.first !== index * 256 || leaf.count !== Math.min(256, root.recordCount - leaf.first)
        || !positive(leaf.byteCount) || leaf.byteCount > leaf.count * LIMIT || !positive(leaf.size) || leaf.size > PAGE
        || !hash(leaf.sha256) || !hash(leaf.envelopeHash)) fail();
      total += leaf.byteCount;
    });
    if (total !== root.byteCount) fail();
  }
  function leafValue(leaf, expected, descriptor) {
    if (!exact(leaf, ['version', 'collection', 'generation', 'index', 'first', 'records']) || leaf.version !== VERSION
      || leaf.collection !== expected.collection || leaf.generation !== expected.generation || leaf.index !== descriptor.index
      || leaf.first !== descriptor.first || !Array.isArray(leaf.records) || leaf.records.length !== descriptor.count) fail();
    let total = 0;
    leaf.records.forEach((record, index) => {
      if (!exact(record, ['ordinal', 'size', 'sha256', 'envelopeHash']) || record.ordinal !== descriptor.first + index
        || !positive(record.size) || record.size > LIMIT || !hash(record.sha256) || !hash(record.envelopeHash)) fail();
      total += record.size;
    });
    if (total !== descriptor.byteCount) fail();
  }
  // Eén scanlifecycle houdt de sleutel en slechts de huidige plaintextbuffer vast tot de eindcontrole.
  async function verify(suppliedSource, suppliedExpected, suppliedCredential, signal) {
    let session;
    const active = () => { if (signal?.aborted) fail(); };
    try {
      const expected = copy(suppliedExpected), credential = copy(suppliedCredential); active();
      if (!exact(expected, ['scope', 'collection', 'generation']) || !exact(expected.scope, ['tenant', 'actor', 'workspace'])
        || !Object.values(expected.scope).every(v => full(/^[a-z0-9-]{1,80}$/, v))
        || !full(/^[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$/, expected.collection)
        || !positive(expected.generation) || !exact(suppliedSource, ['count', 'get'])) fail();
      const count = suppliedSource.count, get = suppliedSource.get;
      if (typeof count !== 'function' || typeof get !== 'function') fail();
      const before = copy(await count()); active();
      if (!exact(before, ['revision', 'count']) || !positive(before.revision) || !positive(before.count) || before.count > MAX + 257) fail();
      const row = copy(await get('root', 0, before.revision)); active();
      if (!exact(row, ['header', 'envelope'])) fail();
      session = await VaultCrypto.unwrap(row.header, expected.scope, credential); active();
      const headerHash = await hashValue(row.header); active(); const rootMeta = meta(expected, 'root', 0, headerHash);
      envelope(row.envelope, rootMeta, PAGE);
      const rootHash = await hashValue(row); active();
      const read = async (sealed, metadata, descriptor) => {
        let bytes;
        try {
          bytes = await session.decrypt(sealed, metadata); active();
          if (descriptor && (bytes.length !== descriptor.size || await digest(bytes) !== descriptor.sha256)) fail(); active();
          return manifest(bytes);
        } finally { bytes?.fill(0); }
      };
      const root = await read(row.envelope, rootMeta); active(); rootValue(root, expected, headerHash);
      if (before.count !== 1 + root.leaves.length + root.recordCount) fail();
      const binding = await hashValue([VERSION, ...['tenant', 'actor', 'workspace'].map(k => expected.scope[k]), expected.collection, expected.generation]); active();
      let records = 0, byteCount = 0;
      for (const descriptor of root.leaves) {
        const row = copy(await get('leaf', descriptor.index, before.revision)); active();
        if (!exact(row, ['envelope'])) fail(); const metadata = meta(expected, 'leaf', descriptor.index, binding);
        envelope(row.envelope, metadata, PAGE);
        if (await hashValue(row.envelope) !== descriptor.envelopeHash) fail(); active();
        const leaf = await read(row.envelope, metadata, descriptor); active(); leafValue(leaf, expected, descriptor);
        for (const record of leaf.records) {
          const row = copy(await get('record', record.ordinal, before.revision)); active();
          if (!exact(row, ['envelope'])) fail(); const metadata = meta(expected, 'record', record.ordinal, null);
          envelope(row.envelope, metadata, LIMIT);
          if (await hashValue(row.envelope) !== record.envelopeHash) fail(); active();
          let bytes;
          try {
            bytes = await session.decrypt(row.envelope, metadata); active();
            if (bytes.length !== record.size || await digest(bytes) !== record.sha256) fail(); active();
            records++; byteCount += bytes.length;
          } finally { bytes?.fill(0); }
        }
      }
      const after = copy(await count()); active();
      if (canonical(before) !== canonical(after) || records !== root.recordCount || byteCount !== root.byteCount) fail();
      return Object.freeze({ collection: expected.collection, generation: expected.generation, revision: before.revision, rootHash, recordCount: records, byteCount });
    } catch { return fail(); } finally { session?.lock(); }
  }
  globalThis.VaultPages = Object.freeze({ verify, PagesError });
})();
