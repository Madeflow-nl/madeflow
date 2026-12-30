// Alleen de gecombineerde C09h9c-proef: bases, documenten, werk, export en assetupdate in één profiel.
(() => {
  const BASE = '00000000-0000-4000-8000-000000000960', WORK = '00000000-0000-4000-8000-000000000962';
  const EXPORT = '00000000-0000-4000-8000-000000000963', MAGIC = 'proof-work-export-v1', encoder = new TextEncoder();
  const fail = () => { throw new Error('Ongeldige reserveproef'); };
  const canonical = v => JSON.stringify(v, function(k, value) { return value && typeof value === 'object' && !Array.isArray(value)
    ? Object.fromEntries(Object.keys(value).sort().map(key => [key, value[key]])) : value; });
  const hex = b => [...new Uint8Array(b)].map(v => v.toString(16).padStart(2, '0')).join('');
  const sha = async b => hex(await crypto.subtle.digest('SHA-256', b));
  const bytes = s => Uint8Array.from(atob(s), c => c.charCodeAt(0));
  const estimate = () => navigator.storage.estimate();
  const contextFor = tenant => { const l = tenant === 1 ? 'a' : 'b'; return { tenant, actor: 'writer_' + l, workspace: 'workspace-' + l, generation: 1 }; };
  const recordMeta = (s, index) => ({ kind: 'blob', id: 'pages-' + s.collection + '-record-' + index, revision: s.generation, index: 0, total: 1, binding: null });

  async function buildBase(scope, generation, header, credential) {
    const selected = { scope, collection: BASE, generation }, store = await PagesFixture.open(selected), plan = VolumeFixture.spec('M');
    const start = performance.now(), usageBefore = await estimate();
    try {
      const factory = () => VolumeFixture.rows('M', scope.tenant, generation);
      const batches = await DomainBatches.plan(selected, { rowCount: plan.baseRows, documentCount: plan.documentCount }, factory);
      const summary = await VaultPagesWriter.write({ source: store.source, append: store.append }, selected, header, credential,
        batches.inventory, DomainBatches.records(batches, factory));
      const item = { selected, summary, manifest: batches.manifest, inventory: await store.source.count(), usageBefore, usageAfter: await estimate(), elapsedMs: performance.now() - start };
      console.info('RESERVE BASE BUILD ' + JSON.stringify(item));
      item.documents = await EncryptedDocuments.build(selected, header, credential); return item;
    } finally { store.close(); }
  }
  async function restoreBase(item, credential) {
    const { selected } = item, store = await PagesFixture.open(selected); let session;
    try {
      const start = performance.now(), summary = await VaultPages.verify(store.source, selected, credential);
      session = await VaultCrypto.unwrap((await store.source.get('root', 0, summary.revision)).header, selected.scope, credential);
      const read = async index => session.decrypt((await store.source.get('record', index, summary.revision)).envelope, recordMeta(selected, index));
      let b = await read(summary.recordCount - 1), manifest, count = 0;
      try { manifest = DomainBatches.decode(b, selected, -1); } finally { b.fill(0); }
      for (let index = 0; index < manifest.batchCount; index++) {
        b = await read(index);
        try {
          const frame = DomainBatches.decode(b, selected, index, count);
          await globalThis.compareDomainBatch(selected.scope.tenant, selected.generation, count, frame.rows); count += frame.rows.length;
        } finally { b.fill(0); }
      }
      const inventory = await store.source.count();
      if (inventory.revision !== summary.revision || inventory.count !== item.inventory.count) fail();
      const result = { selected, summary, manifest, inventory, count, elapsedMs: performance.now() - start };
      console.info('RESERVE BASE COLD ' + JSON.stringify(result));
      result.documents = await EncryptedDocuments.restore(selected, credential); return result;
    } finally { session?.lock(); store.close(); }
  }
  // Werk: alle 30.000 items per tenant, of als export alleen de 10.000 wachtende.
  function items(tenant, pending) {
    return async function*() {
      for (let first = 0; first < 30000; first += 1000) {
        for (const r of await globalThis.workSlice(tenant, first, 1000)) {
          if (!pending || r.ack === null) yield { original: bytes(r.original), ack: r.ack === null ? null : bytes(r.ack) };
        }
      }
    };
  }
  async function buildWork(scope, tenant, pending, header, credential, trust) {
    const selected = { scope, collection: pending ? EXPORT : WORK, generation: 1 }, context = contextFor(tenant);
    const frames = await WorkFrames.create(trust, context), factory = items(tenant, pending), store = await PagesFixture.open(selected);
    const start = performance.now(), usageBefore = await estimate();
    try {
      const planned = await frames.plan(selected, pending ? { itemCount: 10000, ackCount: 0 } : { itemCount: 30000, ackCount: 20000 }, factory);
      const summary = await VaultPagesWriter.write({ source: store.source, append: store.append }, selected, header, credential, planned.inventory, frames.records(planned, factory));
      const item = { selected, context, pending, summary, manifest: planned.manifest, inventory: await store.source.count(), usageBefore, usageAfter: await estimate(), elapsedMs: performance.now() - start };
      console.info('RESERVE WORK BUILD ' + JSON.stringify(item)); return item;
    } finally { store.close(); }
  }
  async function readWork(item, credential, trust, label) {
    const { selected, context } = item, store = await PagesFixture.open(selected); let session;
    const b64 = b => { let s = ''; for (let i = 0; i < b.length; i += 8192) s += String.fromCharCode(...b.subarray(i, i + 8192)); return btoa(s); };
    try {
      const start = performance.now(), summary = await VaultPages.verify(store.source, selected, credential);
      session = await VaultCrypto.unwrap((await store.source.get('root', 0, summary.revision)).header, selected.scope, credential);
      const read = async index => session.decrypt((await store.source.get('record', index, summary.revision)).envelope, recordMeta(selected, index));
      const last = await read(summary.recordCount - 1), reader = await (await WorkFrames.create(trust, context)).reader(selected, last); last.fill(0);
      let count = 0;
      for (let index = 0; index < reader.manifest.batchCount; index++) {
        const b = await read(index), got = await reader.next(b); b.fill(0);
        await globalThis.compareWork(label, context.tenant, count, got.map(w => ({ original: b64(w.original), ack: w.ack && b64(w.ack) }))); count += got.length;
      }
      const finished = reader.finish(), inventory = await store.source.count();
      if (inventory.revision !== summary.revision || inventory.count !== item.inventory.count) fail();
      const result = { label, tenant: context.tenant, summary, manifest: reader.manifest, finished, inventory, elapsedMs: performance.now() - start };
      console.info('RESERVE WORK COLD ' + JSON.stringify(result)); return result;
    } finally { session?.lock(); store.close(); }
  }
  // Duurzame export: alle ciphertextrijen in exacte appendvolgorde als download; geen plaintext.
  async function download(item, name) {
    const { selected, summary } = item, store = await PagesFixture.open(selected);
    try {
      const { revision, count } = await store.source.count();
      if (revision !== count || count !== summary.recordCount + Math.ceil(summary.recordCount / 256) + 1) fail();
      const lines = [MAGIC, canonical({ ...selected, rowCount: count })];
      const add = async (kind, index) => { const value = await store.source.get(kind, index, revision); if (!value) fail(); lines.push(canonical({ index, kind, value })); };
      for (let i = 0; i < summary.recordCount; i++) { await add('record', i); if (i % 256 === 255 || i === summary.recordCount - 1) await add('leaf', i >> 8); }
      await add('root', 0);
      const file = encoder.encode(lines.map(l => l + '\n').join('')), result = { name, rows: count, bytes: file.length, sha256: await sha(file) };
      const url = URL.createObjectURL(new Blob([file], { type: 'application/octet-stream' })), link = document.createElement('a');
      file.fill(0); link.href = url; link.download = name; document.body.append(link); link.click(); link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 60000); return result;
    } finally { store.close(); }
  }
  // Herimport op een ander profiel: strikte regels, exacte volgorde, daarna volledige verify.
  async function importFile(selected, lineCount) {
    const store = await PagesFixture.open(selected), header = canonical({ ...selected, rowCount: lineCount - 2 });
    try {
      if ((await store.source.count()).count !== 0) fail();
      let revision = 0, records = 0, leaves = 0, root = false;
      for (let first = 0; first < lineCount; first += 500) {
        for (const [offset, line] of (await globalThis.exportLines(first, 500)).entries()) {
          const n = first + offset;
          if (n === 0) { if (line !== MAGIC) fail(); continue; }
          if (n === 1) { if (line !== header) fail(); continue; }
          const row = JSON.parse(line); if (canonical(row) !== line || Object.keys(row).length !== 3 || !Object.hasOwn(row, 'value') || root) fail();
          const expected = records > 0 && (records % 256 === 0 || n === lineCount - 2) && leaves < Math.ceil(records / 256) ? ['leaf', leaves] : n === lineCount - 1 ? ['root', 0] : ['record', records];
          if (row.kind !== expected[0] || row.index !== expected[1]) fail();
          revision = await store.append(row.kind, row.index, row.value, revision, structuredClone(selected));
          if (row.kind === 'record') records++; else if (row.kind === 'leaf') leaves++; else root = true;
        }
      }
      if (!root) fail(); return { revision, records, leaves };
    } finally { store.close(); }
  }
  async function verifyWith(selected, credential) {
    const store = await PagesFixture.open(selected);
    try { return await VaultPages.verify(store.source, selected, credential); } finally { store.close(); }
  }
  // Assetupdatepiek: vorige en nieuwe versie van de echte statics tegelijk in Cache Storage.
  async function cacheAssets(version, count) {
    const cache = await caches.open('reserve-assets-' + version), usageBefore = await estimate();
    for (let i = 0; i < count; i++) {
      const b = bytes(await globalThis.assetBytes(i));
      await cache.put(new Request('/reserve-assets/' + version + '/' + i), new Response(b, { headers: { 'Content-Type': 'application/octet-stream' } }));
    }
    return { version, count, usageBefore, usageAfter: await estimate() };
  }
  async function readAssets(version, count) {
    const cache = await caches.open('reserve-assets-' + version), keys = await cache.keys(); let size = 0;
    if (keys.length !== count) fail();
    for (let i = 0; i < count; i++) {
      const response = await cache.match('/reserve-assets/' + version + '/' + i); if (!response?.ok) fail();
      const b = await response.arrayBuffer(); size += b.byteLength; await globalThis.compareAsset(version, i, await sha(b));
    }
    return { version, count, bytes: size };
  }
  globalThis.ReserveProof = Object.freeze({ buildBase, restoreBase, buildWork, readWork, download, importFile, verifyWith, cacheAssets, readAssets, contextFor });
})();
