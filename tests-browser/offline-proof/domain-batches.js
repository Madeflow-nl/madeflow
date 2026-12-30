// Verliesloze synthetische basiscodec; geen toegang, activatie of documentbeschikbaarheid.
(() => {
  const V = 'proof-domain-base-v1', PREFIX = V + '\n', LIMIT = 1048576, MAX = 65535;
  const encoder = new TextEncoder(), decoder = new TextDecoder('utf-8', { fatal: true, ignoreBOM: true });
  class DomainError extends Error { constructor() { super('Basisgegevens geweigerd'); this.name = 'DomainError'; } }
  const fail = () => { throw new DomainError(); };
  const full = (r, s) => typeof s === 'string' && r.exec(s)?.[0] === s;
  const integer = (v, low = 0, high = Number.MAX_SAFE_INTEGER) => Number.isSafeInteger(v) && !Object.is(v, -0) && v >= low && v <= high;
  const exact = (v, names) => v && typeof v === 'object' && !Array.isArray(v) && Object.keys(v).length === names.length && names.every(k => Object.hasOwn(v, k));
  const canonical = v => JSON.stringify(v, function(k, value) { return value && typeof value === 'object' && !Array.isArray(value)
    ? Object.fromEntries(Object.keys(value).sort().map(key => [key, value[key]])) : value; });
  function copy(v, depth = 0, budget = { nodes: 0, chars: 0 }) {
    if (depth > 12 || ++budget.nodes > 4096) fail();
    if (v === null || typeof v === 'boolean') return v;
    if (typeof v === 'number') { if (!Number.isFinite(v) || Object.is(v, -0)) fail(); return v; }
    if (typeof v === 'string') { budget.chars += v.length; if (budget.chars > LIMIT) fail(); return v; }
    if (!v || typeof v !== 'object' || Object.getOwnPropertySymbols(v).length) fail();
    const array = Array.isArray(v), d = Object.getOwnPropertyDescriptors(v), keys = Object.keys(d);
    if (array ? v.length > 256 || keys.length !== v.length + 1 : ![Object.prototype, null].includes(Object.getPrototypeOf(v)) || keys.length > 64) fail();
    if (keys.some(k => !Object.hasOwn(d[k], 'value'))) fail();
    if (array) return Array.from({ length: v.length }, (_, i) => { if (!Object.hasOwn(d, i)) fail(); return copy(d[i].value, depth + 1, budget); });
    for (const key of keys) { budget.chars += key.length; if (key.length > 256 || budget.chars > LIMIT) fail(); }
    return Object.fromEntries(keys.map(k => [k, copy(d[k].value, depth + 1, budget)]));
  }
  const freeze = v => { if (v && typeof v === 'object') { Object.values(v).forEach(freeze); Object.freeze(v); } return v; };
  function selection(v) {
    const s = copy(v);
    if (!exact(s, ['scope', 'collection', 'generation']) || !exact(s.scope, ['tenant', 'actor', 'workspace'])
      || !Object.values(s.scope).every(v => full(/^[a-z0-9-]{1,80}$/, v)) || !integer(s.generation, 1)
      || !full(/^[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$/, s.collection)) fail();
    return s;
  }
  function inventory(v) {
    const value = copy(v);
    if (!exact(value, ['rowCount', 'documentCount']) || !integer(value.rowCount, 0, MAX * 256) || !integer(value.documentCount, 0, 100000000)) fail();
    return value;
  }
  function identity(id) {
    if (!full(/^[a-z][a-z-]{0,79}-[0-9]{8}$/, id)) fail();
    return [id.slice(0, -9), Number(id.slice(-8))];
  }
  function row(value, s, documentCount) {
    const r = copy(value);
    if (!exact(r, ['id', 'data']) || !r.data || typeof r.data !== 'object' || Array.isArray(r.data)) fail();
    const [kind] = identity(r.id);
    if (r.data.kind !== kind || r.data.tenant !== s.scope.tenant || r.data.revision !== s.generation || !Array.isArray(r.data.refs)) fail();
    r.data.refs.forEach(identity);
    if (Object.hasOwn(r.data, 'documentRefs')) {
      if (!Array.isArray(r.data.documentRefs)) fail();
      r.data.documentRefs.forEach(id => { const [kind, index] = identity(id); if (kind !== 'document' || index >= documentCount) fail(); });
    }
    return r;
  }
  const digest = async b => new Uint8Array(await crypto.subtle.digest('SHA-256', b));
  const hex = b => [...b].map(v => v.toString(16).padStart(2, '0')).join('');
  const active = signal => { if (signal?.aborted) fail(); };
  const framed = (header, rows = []) => encoder.encode(PREFIX + canonical(header) + '\n' + rows.map(r => r + '\n').join(''));
  const boundedMap = (map, key, value) => { map.set(key, value); if (map.size > 64) fail(); };
  // Eén passage houdt alleen huidige frame, kandidaatrow en begrensde inventarissen vast.
  async function* scan(s, expected, factory, state, signal) {
    active(signal); let chain = await digest(encoder.encode(canonical([V, s, expected]))), batch = [], size = 0;
    let count = 0, rowBytes = 0, frameBytes = 0, index = 0; const kinds = new Map(), refs = new Map();
    const flush = async () => {
      active(signal); if (index >= MAX) fail();
      const bytes = framed({ format: V, section: 'batch', ...s, index, first: count - batch.length, count: batch.length }, batch);
      if (bytes.length > LIMIT) { bytes.fill(0); fail(); }
      try {
        const link = new Uint8Array(68); link.set(chain); new DataView(link.buffer).setUint32(32, index); link.set(await digest(bytes), 36);
        chain = await digest(link); active(signal); frameBytes += bytes.length; index++; batch = []; size = 0; return bytes;
      } catch (e) { bytes.fill(0); throw e; }
    };
    for (const supplied of factory()) {
      active(signal); const r = row(supplied, s, expected.documentCount), [kind, ordinal] = identity(r.id);
      if (ordinal !== (kinds.get(kind) || 0) || count >= expected.rowCount) fail();
      boundedMap(kinds, kind, ordinal + 1);
      for (const ref of r.data.refs) { const [kind, ordinal] = identity(ref); boundedMap(refs, kind, Math.max(refs.get(kind) ?? -1, ordinal)); }
      const text = canonical(r), encoded = encoder.encode(text), length = encoded.length; encoded.fill(0);
      if (length > LIMIT - 1024) fail();
      if (batch.length && (batch.length === 256 || size + length + 1 > LIMIT - 1024)) {
        const bytes = await flush(); try { yield bytes; } finally { bytes.fill(0); }
      }
      batch.push(text); size += length + 1; rowBytes += length; count++;
    }
    if (count !== expected.rowCount || [...refs].some(([kind, max]) => max >= (kinds.get(kind) || 0))) fail();
    if (batch.length) { const bytes = await flush(); try { yield bytes; } finally { bytes.fill(0); } }
    active(signal); state.manifest = { format: V, section: 'manifest', ...s, ...expected, batchCount: index,
      rowBytes, frameBytes, chainHash: hex(chain), kinds: [...kinds].sort(([a], [b]) => a < b ? -1 : a > b ? 1 : 0).map(([kind, count]) => ({ kind, count })) };
  }
  function manifest(value, s) {
    if (!exact(value, ['format', 'section', 'scope', 'collection', 'generation', 'rowCount', 'documentCount', 'batchCount', 'rowBytes', 'frameBytes', 'chainHash', 'kinds'])
      || value.format !== V || value.section !== 'manifest' || canonical({ scope: value.scope, collection: value.collection, generation: value.generation }) !== canonical(s)) fail();
    inventory({ rowCount: value.rowCount, documentCount: value.documentCount });
    if (!integer(value.batchCount, 0, MAX) || value.batchCount < Math.ceil(value.rowCount / 256) || value.batchCount > value.rowCount
      || !integer(value.rowBytes, 0, value.frameBytes) || !integer(value.frameBytes, 0, value.batchCount * LIMIT)
      || (value.rowCount === 0 ? value.batchCount || value.rowBytes || value.frameBytes : !value.rowBytes)
      || !full(/^[a-f0-9]{64}$/, value.chainHash) || !Array.isArray(value.kinds) || value.kinds.length > 64) fail();
    let last = '', total = 0;
    for (const item of value.kinds) {
      if (!exact(item, ['kind', 'count']) || !full(/^[a-z][a-z-]{0,79}$/, item.kind) || !integer(item.count, 1, value.rowCount) || item.kind <= last) fail();
      last = item.kind; total += item.count;
    }
    if (total !== value.rowCount) fail();
    return value;
  }
  function planned(value) {
    const p = copy(value);
    if (!exact(p, ['selection', 'manifest', 'inventory'])) fail();
    const s = selection(p.selection); manifest(p.manifest, s);
    const bytes = framed(p.manifest); try {
      if (!exact(p.inventory, ['recordCount', 'byteCount']) || p.inventory.recordCount !== p.manifest.batchCount + 1 || p.inventory.byteCount !== p.manifest.frameBytes + bytes.length) fail();
    } finally { bytes.fill(0); }
    return p;
  }
  async function plan(supplied, expected, factory, signal) {
    try {
      const s = selection(supplied), counts = inventory(expected), state = {}; if (typeof factory !== 'function') fail();
      for await (const bytes of scan(s, counts, factory, state, signal)) bytes.fill(0);
      manifest(state.manifest, s); const bytes = framed(state.manifest);
      try { return freeze({ selection: s, manifest: state.manifest, inventory: { recordCount: state.manifest.batchCount + 1, byteCount: state.manifest.frameBytes + bytes.length } }); }
      finally { bytes.fill(0); }
    } catch { fail(); }
  }
  function records(supplied, factory, signal) {
    const p = planned(supplied); if (typeof factory !== 'function') fail();
    return (async function*() {
      try {
        const state = {}, counts = { rowCount: p.manifest.rowCount, documentCount: p.manifest.documentCount };
        yield* scan(p.selection, counts, factory, state, signal);
        if (canonical(state.manifest) !== canonical(p.manifest)) fail(); active(signal);
        const bytes = framed(p.manifest); try { yield bytes; active(signal); } finally { bytes.fill(0); }
      } catch { fail(); }
    })();
  }
  function inputBytes(value) {
    const proto = Object.getPrototypeOf(Uint8Array.prototype), get = key => Object.getOwnPropertyDescriptor(proto, key).get.call(value);
    if (get(Symbol.toStringTag) !== 'Uint8Array') fail();
    const buffer = get('buffer'), offset = get('byteOffset'), length = get('byteLength');
    if (!(buffer instanceof ArrayBuffer) || !length || length > LIMIT) fail();
    return new Uint8Array(new Uint8Array(buffer, offset, length));
  }
  function decode(supplied, selected, expectedIndex, expectedFirst = 0) {
    let bytes;
    try {
      const s = selection(selected);
      bytes = inputBytes(supplied);
      if (!integer(expectedIndex, -1, MAX - 1) || !integer(expectedFirst, 0, MAX * 256)) fail();
      const text = decoder.decode(bytes), parts = text.split('\n');
      if (!text.startsWith(PREFIX) || parts.pop() !== '' || parts.length > 258) fail();
      parts.shift(); const parse = text => { const v = copy(JSON.parse(text)); if (canonical(v) !== text) fail(); return v; };
      const header = parse(parts.shift());
      if (expectedIndex === -1) { if (parts.length || expectedFirst !== 0) fail(); return freeze(manifest(header, s)); }
      if (!exact(header, ['format', 'section', 'scope', 'collection', 'generation', 'index', 'first', 'count']) || header.format !== V || header.section !== 'batch'
        || canonical({ scope: header.scope, collection: header.collection, generation: header.generation }) !== canonical(s)
        || header.index !== expectedIndex || header.first !== expectedFirst || header.first < header.index || header.first > header.index * 256 || !integer(header.count, 1, 256) || parts.length !== header.count) fail();
      return { header, rows: parts.map(text => row(parse(text), s, 100000000)) };
    } catch { fail(); } finally { bytes?.fill(0); }
  }
  globalThis.DomainBatches = Object.freeze({ plan, records, decode, DomainError });
})();
