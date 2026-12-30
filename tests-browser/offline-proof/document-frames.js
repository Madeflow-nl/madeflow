// Synthetisch documentarchief; de caller verifieert eerst VaultPages en houdt dezelfde revision.
(() => {
  const V = 'proof-document-frames-v1', LIMIT = 1048576, MAX = 65535, enc = new TextEncoder();
  const dec = new TextDecoder('utf-8', { fatal: true, ignoreBOM: true });
  class DocumentError extends Error { constructor() { super('Documentarchief geweigerd'); this.name = 'DocumentError'; } }
  const fail = () => { throw new DocumentError(); };
  const integer = (v, lo, hi) => Number.isSafeInteger(v) && !Object.is(v, -0) && v >= lo && v <= hi;
  const full = (r, v) => typeof v === 'string' && r.exec(v)?.[0] === v;
  const canonical = v => JSON.stringify(v, (_, x) => x && typeof x === 'object' && !Array.isArray(x)
    ? Object.fromEntries(Object.keys(x).sort().map(k => [k, x[k]])) : x);
  function copy(v, depth = 0, budget = { nodes: 0, chars: 0 }) {
    if (depth > 5 || ++budget.nodes > 262144) fail();
    if (typeof v === 'string') { budget.chars += v.length; if (budget.chars > 8 * LIMIT) fail(); }
    if (v === null || typeof v === 'number' || typeof v === 'string' && v.length <= 256) return v;
    if (!v || typeof v !== 'object' || Object.getOwnPropertySymbols(v).length) fail();
    const d = Object.getOwnPropertyDescriptors(v), keys = Object.keys(d), a = Array.isArray(v);
    if (keys.some(k => !Object.hasOwn(d[k], 'value')) || (a ? v.length > 8192 || keys.length !== v.length + 1
      : ![Object.prototype, null].includes(Object.getPrototypeOf(v)) || keys.length > 16)) fail();
    if (a) return Array.from({ length: v.length }, (_, i) => { if (!Object.hasOwn(d, i)) fail(); return copy(d[i].value, depth + 1, budget); });
    return Object.fromEntries(keys.map(k => [k, copy(d[k].value, depth + 1, budget)]));
  }
  const exact = (v, keys) => v && !Array.isArray(v) && Object.keys(v).length === keys.length && keys.every(k => Object.hasOwn(v, k));
  const freeze = v => { if (v && typeof v === 'object') { Object.values(v).forEach(freeze); Object.freeze(v); } return v; };
  const hash = async bytes => [...new Uint8Array(await crypto.subtle.digest('SHA-256', bytes))].map(v => v.toString(16).padStart(2, '0')).join('');
  const digest = v => hash(enc.encode(canonical(v)));
  const hex = v => full(/^[a-f0-9]{64}$/, v);
  const identity = v => full(/^[a-z][a-z-]{0,79}-[0-9]{8}$/, v);
  const docId = i => 'document-' + String(i).padStart(8, '0');
  function selected(value) {
    const s = copy(value);
    if (!exact(s, ['scope', 'collection', 'generation']) || !exact(s.scope, ['tenant', 'actor', 'workspace'])
      || !Object.values(s.scope).every(v => full(/^[a-z0-9-]{1,80}$/, v)) || !integer(s.generation, 1, Number.MAX_SAFE_INTEGER)
      || !full(/^[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$/, s.collection)) fail();
    return s;
  }
  function document(value, index) {
    const d = copy(value);
    if (!exact(d, ['id', 'bytes', 'mime', 'owner', 'source', 'hash', 'parts']) || d.id !== docId(index)
      || !integer(d.bytes, 1, 256 * LIMIT) || !['image/png', 'application/pdf', 'application/octet-stream'].includes(d.mime)
      || !identity(d.owner) || !(d.source === null || full(/^document-[0-9]{8}$/, d.source) && Number(d.source.slice(-8)) < index)
      || !hex(d.hash) || !Array.isArray(d.parts) || d.parts.length !== Math.ceil(d.bytes / LIMIT) || !d.parts.every(hex)) fail();
    return freeze(d);
  }
  const frame = value => enc.encode(V + '\n' + canonical(value) + '\n');
  const descriptor = (s, d, index) => ({ format: V, section: 'document', ...s, index, document: d });
  const final = (s, count, rawBytes, chainHash) => ({ format: V, section: 'manifest', ...s, documentCount: count, rawBytes, chainHash });
  function bytes(value, max = LIMIT) {
    const proto = Object.getPrototypeOf(Uint8Array.prototype), get = k => Object.getOwnPropertyDescriptor(proto, k).get.call(value);
    if (get(Symbol.toStringTag) !== 'Uint8Array') fail();
    const buffer = get('buffer'), length = get('byteLength');
    if (!(buffer instanceof ArrayBuffer) || !integer(length, 1, max)) fail();
    return new Uint8Array(new Uint8Array(buffer, get('byteOffset'), length));
  }
  function parse(value) {
    let own;
    try {
      own = bytes(value, 32768); const text = dec.decode(own);
      if (!text.startsWith(V + '\n') || !text.endsWith('\n')) fail();
      const parsed = copy(JSON.parse(text.slice(V.length + 1, -1)));
      if (text !== V + '\n' + canonical(parsed) + '\n') fail(); return parsed;
    } finally { own?.fill(0); }
  }
  async function plan(supplied, suppliedDocuments) {
    try {
      const s = selected(supplied), inputs = copy(suppliedDocuments); if (!Array.isArray(inputs)) fail();
      let chain = await digest([V, s]), rawBytes = 0, byteCount = 0, recordCount = 1;
      const documents = inputs.map(document);
      for (const [i, d] of documents.entries()) {
        const header = descriptor(s, d, i), b = frame(header);
        try { chain = await digest([chain, header]); byteCount += b.length + d.bytes; } finally { b.fill(0); }
        rawBytes += d.bytes; recordCount += 1 + d.parts.length; if (recordCount > MAX + 1) fail();
      }
      const manifest = final(s, documents.length, rawBytes, chain), b = frame(manifest);
      try { return freeze({ selection: s, documents, manifest, inventory: { recordCount, byteCount: byteCount + b.length } }); }
      finally { b.fill(0); }
    } catch { fail(); }
  }
  // Hoogstens één volledig document voor de bestaande whole-file SHA-256, nooit alle bestanden.
  async function content(d, read, owned = false) {
    const whole = new Uint8Array(d.bytes);
    try {
      for (let i = 0; i < d.parts.length; i++) {
        const b = owned ? await read(i) : bytes(await read(i));
        try {
          if (b.length !== Math.min(LIMIT, d.bytes - i * LIMIT) || await hash(b) !== d.parts[i]) fail();
          whole.set(b, i * LIMIT);
        } finally { b.fill(0); }
      }
      if (await hash(whole) !== d.hash) fail(); return whole;
    } catch (e) { whole.fill(0); throw e; }
  }
  function records(supplied, readChunk) {
    const p = copy(supplied); if (typeof readChunk !== 'function') fail();
    return (async function*() {
      try {
        const checked = await plan(p.selection, p.documents); if (canonical(checked) !== canonical(p)) fail();
        for (const [i, d] of checked.documents.entries()) {
          let header = frame(descriptor(checked.selection, d, i)); try { yield header; } finally { header.fill(0); }
          // Een document wordt volledig gevalideerd voordat zijn chunks naar de schrijver gaan.
          const whole = await content(d, index => readChunk(d, index));
          try { for (let offset = 0; offset < whole.length; offset += LIMIT) yield whole.subarray(offset, offset + LIMIT); }
          finally { whole.fill(0); }
        }
        const b = frame(checked.manifest); try { yield b; } finally { b.fill(0); }
      } catch { fail(); }
    })();
  }
  async function inspect(supplied, inventory, readRecord, visit) {
    try {
      const s = selected(supplied), expected = copy(inventory);
      if (!exact(expected, ['recordCount', 'byteCount']) || !integer(expected.recordCount, 1, MAX + 1)
        || !integer(expected.byteCount, expected.recordCount, expected.recordCount * LIMIT) || typeof readRecord !== 'function' || typeof visit !== 'function') fail();
      let index = 0, total = 0, count = 0, rawBytes = 0, chain = await digest([V, s]);
      const read = async () => { if (index >= expected.recordCount) fail(); const b = bytes(await readRecord(index++)); total += b.length; return b; };
      while (index < expected.recordCount - 1) {
        if (count >= 8192) fail();
        let b = await read(), header;
        try { header = parse(b); } finally { b.fill(0); }
        const d = document(header.document, count);
        if (canonical(header) !== canonical(descriptor(s, d, count)) || index + d.parts.length >= expected.recordCount) fail();
        const whole = await content(d, read, true);
        try { await visit(d, whole); } finally { whole.fill(0); }
        chain = await digest([chain, header]); count++; rawBytes += d.bytes;
      }
      const b = await read(); let manifest;
      try { manifest = parse(b); } finally { b.fill(0); }
      if (canonical(manifest) !== canonical(final(s, count, rawBytes, chain)) || total !== expected.byteCount) fail();
      return freeze(manifest);
    } catch { fail(); }
  }
  globalThis.DocumentFrames = Object.freeze({ plan, records, inspect, DocumentError });
})();
