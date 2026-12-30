// Oorspronkelijke opdrachtbytes en ACK-bytes als versleutelbare frames; iedere ACK native geverifieerd.
(() => {
  const V = 'proof-work-frames-v1', PREFIX = V + '\n', LIMIT = 1048576, MAX = 65535, PER = 256, ITEM = 16384;
  const COMMAND = 'command-json-ascii-v1\n', encoder = new TextEncoder(), decoder = new TextDecoder('utf-8', { fatal: true, ignoreBOM: true });
  class WorkFramesError extends Error { constructor() { super('Lokaal werk geweigerd'); this.name = 'WorkFramesError'; } }
  const fail = () => { throw new WorkFramesError(); };
  const full = (r, s) => typeof s === 'string' && r.exec(s)?.[0] === s;
  const integer = (v, low = 0, high = Number.MAX_SAFE_INTEGER) => Number.isSafeInteger(v) && !Object.is(v, -0) && v >= low && v <= high;
  const exact = (v, names) => v && typeof v === 'object' && !Array.isArray(v) && Object.keys(v).length === names.length && names.every(k => Object.hasOwn(v, k));
  const canonical = v => JSON.stringify(v, function(k, value) { return value && typeof value === 'object' && !Array.isArray(value)
    ? Object.fromEntries(Object.keys(value).sort().map(key => [key, value[key]])) : value; });
  const freeze = v => { if (v && typeof v === 'object') { Object.values(v).forEach(freeze); Object.freeze(v); } return v; };
  const digest = async b => new Uint8Array(await crypto.subtle.digest('SHA-256', b));
  const hex = b => [...b].map(v => v.toString(16).padStart(2, '0')).join('');
  const b64 = b => { let s = ''; for (let i = 0; i < b.length; i += 8192) s += String.fromCharCode(...b.subarray(i, i + 8192)); return btoa(s); };
  const unb64 = s => { if (!full(/^[A-Za-z0-9+/]+={0,2}$/, s)) fail(); const b = Uint8Array.from(atob(s), c => c.charCodeAt(0)); if (b64(b) !== s) fail(); return b; };
  function owned(value) {
    const proto = Object.getPrototypeOf(Uint8Array.prototype), get = key => Object.getOwnPropertyDescriptor(proto, key).get.call(value);
    if (get(Symbol.toStringTag) !== 'Uint8Array') fail();
    const buffer = get('buffer'), length = get('byteLength');
    if (!(buffer instanceof ArrayBuffer) || !integer(length, 1, ITEM)) fail();
    return new Uint8Array(new Uint8Array(buffer, get('byteOffset'), length));
  }
  function selection(v) {
    const s = structuredClone(v);
    if (!exact(s, ['scope', 'collection', 'generation']) || !exact(s.scope, ['tenant', 'actor', 'workspace'])
      || !Object.values(s.scope).every(x => full(/^[a-z0-9-]{1,80}$/, x)) || !integer(s.generation, 1)
      || !full(/^[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$/, s.collection)) fail();
    return s;
  }
  // Eén werkitem: canonieke oorspronkelijke opdracht plus optioneel een geldige ACK voor precies die opdracht.
  async function item(verifier, context, original, ack) {
    const text = decoder.decode(original); if (!text.startsWith(COMMAND)) fail();
    const command = JSON.parse(text.slice(COMMAND.length));
    if (CommandAck.preimage(command) !== text || Object.keys(context).some(k => command[k] !== context[k])) fail();
    if (ack) {
      const envelope = JSON.parse(decoder.decode(ack));
      if (canonical(envelope) !== decoder.decode(ack)) fail();
      const result = await verifier.verify(envelope, command); if (!verifier.binds(result, command)) fail();
    }
    return { operation: command.operation, acked: Boolean(ack) };
  }
  async function create(trust, suppliedContext) {
    const context = structuredClone(suppliedContext), verifier = await CommandAck.create(trust, context);
    async function* scan(s, expected, factory, state) {
      let chain = await digest(encoder.encode(canonical([V, s, expected]))), batch = [], size = 0;
      let count = 0, acks = 0, frameBytes = 0, index = 0; const operations = new Set();
      const flush = async () => {
        if (index >= MAX) fail();
        const bytes = encoder.encode(PREFIX + canonical({ format: V, section: 'batch', ...s, index, first: count - batch.length, count: batch.length })
          + '\n' + batch.map(line => line + '\n').join(''));
        if (bytes.length > LIMIT) { bytes.fill(0); fail(); }
        const link = new Uint8Array(68); link.set(chain); new DataView(link.buffer).setUint32(32, index); link.set(await digest(bytes), 36);
        chain = await digest(link); frameBytes += bytes.length; index++; batch = []; size = 0; return bytes;
      };
      for await (const supplied of factory()) {
        if (!exact(supplied, ['original', 'ack']) || count >= expected.itemCount) fail();
        const original = owned(supplied.original), ack = supplied.ack === null ? null : owned(supplied.ack);
        try {
          const checked = await item(verifier, context, original, ack);
          if (operations.has(checked.operation)) fail(); operations.add(checked.operation); if (checked.acked) acks++;
          const line = canonical({ ack: ack && b64(ack), original: b64(original) });
          if (batch.length === PER || size + line.length + 1 > LIMIT - 1024) { const bytes = await flush(); try { yield bytes; } finally { bytes.fill(0); } }
          batch.push(line); size += line.length + 1; count++;
        } finally { original.fill(0); ack?.fill(0); }
      }
      if (count !== expected.itemCount || acks !== expected.ackCount) fail();
      if (batch.length) { const bytes = await flush(); try { yield bytes; } finally { bytes.fill(0); } }
      state.manifest = { format: V, section: 'manifest', ...s, ...expected, batchCount: index, frameBytes, chainHash: hex(chain) };
    }
    const counts = v => { const c = structuredClone(v); if (!exact(c, ['itemCount', 'ackCount']) || !integer(c.itemCount, 1, MAX * PER) || !integer(c.ackCount, 0, c.itemCount)) fail(); return c; };
    const manifestBytes = m => encoder.encode(PREFIX + canonical(m) + '\n');
    return Object.freeze({
      async plan(supplied, expected, factory) {
        try {
          const s = selection(supplied), c = counts(expected), state = {};
          for await (const bytes of scan(s, c, factory, state)) bytes.fill(0);
          const m = manifestBytes(state.manifest);
          try { return freeze({ selection: s, manifest: state.manifest, inventory: { recordCount: state.manifest.batchCount + 1, byteCount: state.manifest.frameBytes + m.length } }); }
          finally { m.fill(0); }
        } catch { fail(); }
      },
      records(planned, factory) {
        const p = structuredClone(planned);
        return (async function*() {
          try {
            const s = selection(p.selection), state = {};
            yield* scan(s, { itemCount: p.manifest.itemCount, ackCount: p.manifest.ackCount }, factory, state);
            if (canonical(state.manifest) !== canonical(p.manifest)) fail();
            const m = manifestBytes(p.manifest); try { yield m; } finally { m.fill(0); }
          } catch { fail(); }
        })();
      },
      // Koude lezer: manifest eerst, dan frames op volgorde; keten, tellingen en iedere ACK opnieuw native.
      async reader(selected, manifestFrame) {
        const s = selection(selected), parse = t => { const v = JSON.parse(t); if (canonical(v) !== t) fail(); return v; };
        const split = supplied => {
          const bytes = new Uint8Array(supplied);
          try {
            if (!integer(bytes.length, 1, LIMIT)) fail();
            const text = decoder.decode(bytes), parts = text.split('\n');
            if (!text.startsWith(PREFIX) || parts.pop() !== '') fail(); parts.shift(); return { bytes: new Uint8Array(bytes), parts };
          } finally { bytes.fill(0); }
        };
        let m;
        try {
          const { bytes, parts } = split(manifestFrame); bytes.fill(0); m = parse(parts.shift());
          if (parts.length || !exact(m, ['format', 'section', 'scope', 'collection', 'generation', 'itemCount', 'ackCount', 'batchCount', 'frameBytes', 'chainHash'])
            || m.format !== V || m.section !== 'manifest' || canonical({ scope: m.scope, collection: m.collection, generation: m.generation }) !== canonical(s)
            || !integer(m.batchCount, 1, MAX) || !full(/^[a-f0-9]{64}$/, m.chainHash)) fail();
          counts({ itemCount: m.itemCount, ackCount: m.ackCount });
        } catch { fail(); }
        let chain = await digest(encoder.encode(canonical([V, s, { itemCount: m.itemCount, ackCount: m.ackCount }])));
        let index = 0, count = 0, acks = 0, frameBytes = 0; const operations = new Set();
        return Object.freeze({ manifest: freeze(m), async next(supplied) {
          let bytes;
          try {
            if (index >= m.batchCount) fail(); const split1 = split(supplied); bytes = split1.bytes; const parts = split1.parts, header = parse(parts.shift());
            if (!exact(header, ['format', 'section', 'scope', 'collection', 'generation', 'index', 'first', 'count']) || header.format !== V || header.section !== 'batch'
              || canonical({ scope: header.scope, collection: header.collection, generation: header.generation }) !== canonical(s)
              || header.index !== index || header.first !== count || !integer(header.count, 1, PER) || parts.length !== header.count) fail();
            const items = [];
            for (const line of parts) {
              const v = parse(line); if (!exact(v, ['ack', 'original'])) fail();
              const original = unb64(v.original), ack = v.ack === null ? null : unb64(v.ack), checked = await item(verifier, context, original, ack);
              if (operations.has(checked.operation)) fail(); operations.add(checked.operation); if (checked.acked) acks++;
              items.push({ original, ack });
            }
            const link = new Uint8Array(68); link.set(chain); new DataView(link.buffer).setUint32(32, index); link.set(await digest(bytes), 36);
            chain = await digest(link); frameBytes += bytes.length; index++; count += items.length; return items;
          } catch { fail(); } finally { bytes?.fill(0); }
        }, finish() {
          if (index !== m.batchCount || count !== m.itemCount || acks !== m.ackCount || frameBytes !== m.frameBytes || hex(chain) !== m.chainHash) fail();
          return freeze({ count, acks, frameBytes, chainHash: hex(chain) });
        } });
      },
    });
  }
  globalThis.WorkFrames = Object.freeze({ create, WorkFramesError });
})();
