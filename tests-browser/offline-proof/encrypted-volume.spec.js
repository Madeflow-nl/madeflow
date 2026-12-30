// Alleen expliciete zware selectie; volledige bases en documenten, geen werk-/reserveclaim.
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const { test, expect, prepare, closeProcess, SCOPE } = require('./harness');
const { rows, documents } = require('./volume-fixture');
const { png } = require('./document-fixture');
const { createHash } = require('node:crypto');
const assets = Object.fromEntries(['volume-fixture', 'vault-crypto', 'vault-pages', 'vault-pages-writer', 'pages-fixture', 'domain-batches', 'capacity', 'document-frames', 'encrypted-documents']
  .map(n => ['/' + n + '.js', readFileSync(join(__dirname, n + '.js'), 'utf8')]));
test.use({ assets });

const hash = b => createHash('sha256').update(b).digest('hex');
function documentAt(tenant, generation, id) {
  const found = [...documents('M', tenant, generation)].find(d => d.id === id); assert(found); return found;
}
function descriptor(d, b) { const { seed, ...meta } = d; return { ...meta, hash: hash(b), parts: [hash(b)] }; }

test('vier volledige encrypted M-bases en documenten blijven koud exact behouden', async ({ harness: h }, info) => {
  test.setTimeout(2700000);
  const warm = await h.open(), page = await prepare(warm, h.url);
  await page.exposeFunction('documentPlan', (tenant, generation) => [...documents('M', tenant, generation)].map(d => descriptor(d, png(d.bytes, d.seed))));
  await page.exposeFunction('documentPart', (tenant, generation, id, index) => {
    assert.equal(index, 0); const d = documentAt(tenant, generation, id); return png(d.bytes, d.seed).toString('base64');
  });
  const built = await page.evaluate(async () => {
    const before = await CapacityProof.inspect(), result = [], plan = VolumeFixture.spec('M');
    for (const letter of ['a', 'b']) {
      const scope = { tenant: 'tenant-' + letter, actor: 'actor-' + letter, workspace: 'workspace-' + letter };
      const made = await VaultCrypto.create(scope, 'Synthetische herstelzin voor vier volledige M-bases'), credential = { recovery: made.recovery }; made.session.lock();
      for (const generation of [1, 2]) {
        const selected = { scope, collection: '00000000-0000-4000-8000-000000000960', generation }, store = await PagesFixture.open(selected);
        const start = performance.now(), usageBefore = await navigator.storage.estimate();
        try {
          const factory = () => VolumeFixture.rows('M', scope.tenant, generation);
          const batches = await DomainBatches.plan(selected, { rowCount: plan.baseRows, documentCount: plan.documentCount }, factory);
          const summary = await VaultPagesWriter.write({ source: store.source, append: store.append }, selected, made.header, credential,
            batches.inventory, DomainBatches.records(batches, factory));
          const inventory = await store.source.count(), usageAfter = await navigator.storage.estimate();
          const item = { selected, credential, summary, manifest: batches.manifest, inventory, usageBefore, usageAfter, elapsedMs: performance.now() - start };
          console.info('ENCRYPTED M BUILD ' + JSON.stringify({ ...item, credential: undefined }));
          item.documents = await EncryptedDocuments.build(selected, made.header, credential); result.push(item);
        } finally { store.close(); }
      }
    }
    return { before, result, after: await CapacityProof.inspect() };
  });
  expect(built.result).toHaveLength(4);
  for (const b of built.result) {
    expect(b.summary.recordCount).toBe(2814); expect(b.summary.byteCount).toBe(121024173);
    expect(b.inventory).toEqual({ count: 2826, revision: 2826 });
    expect(b.documents.manifest).toMatchObject({ documentCount: 1024, rawBytes: 1073741824 });
    expect(b.documents.summary.recordCount).toBe(2049); expect(b.documents.inventory).toEqual({ count: 2059, revision: 2059 });
  }
  await closeProcess(warm); await h.stop(); const requests = h.requests.length;
  const context = await h.open('prepared', true), cold = await context.newPage(), iterators = new Map(), documentCounts = new Map();
  await cold.exposeFunction('compareDocument', (tenant, generation, index, actual, encoded) => {
    const key = tenant + ':' + generation; assert.equal(index, documentCounts.get(key) || 0);
    assert.equal(actual.id, 'document-' + String(index).padStart(8, '0'));
    const d = documentAt(tenant, generation, actual.id), b = png(d.bytes, d.seed);
    assert.deepEqual(actual, descriptor(d, b)); assert.deepEqual(Buffer.from(encoded, 'base64'), b); documentCounts.set(key, index + 1);
  });
  await cold.exposeFunction('compareDomainBatch', (tenant, generation, first, values) => {
    const key = tenant + ':' + generation;
    if (!iterators.has(key)) iterators.set(key, { source: rows('M', tenant, generation), count: 0 });
    const item = iterators.get(key); assert.equal(first, item.count); assert(values.length > 0 && values.length <= 256);
    for (const value of values) { assert.deepEqual(value, item.source.next().value); item.count++; }
  });
  await cold.goto(h.url + '/orders' + SCOPE);
  // Eén koude scanlifecycle per basis; alleen huidige framebytes en vergelijking verlaten de kluis.
  const restored = await cold.evaluate(async expected => {
    const result = [];
    for (const item of expected) {
      const { selected, credential } = item, store = await PagesFixture.open(selected); let session;
      try {
        const start = performance.now(), summary = await VaultPages.verify(store.source, selected, credential);
        const root = await store.source.get('root', 0, summary.revision);
        session = await VaultCrypto.unwrap(root.header, selected.scope, credential);
        let serializedBytes = new TextEncoder().encode(JSON.stringify(root)).length;
        for (let i = 0; i < Math.ceil(summary.recordCount / 256); i++) serializedBytes += new TextEncoder().encode(JSON.stringify(await store.source.get('leaf', i, summary.revision))).length;
        const read = async index => {
          const row = await store.source.get('record', index, summary.revision);
          serializedBytes += new TextEncoder().encode(JSON.stringify(row)).length;
          return session.decrypt(row.envelope, { kind: 'blob', id: 'pages-' + selected.collection + '-record-' + index,
            revision: selected.generation, index: 0, total: 1, binding: null });
        };
        let bytes = await read(summary.recordCount - 1), manifest;
        try { manifest = DomainBatches.decode(bytes, selected, -1); } finally { bytes.fill(0); }
        let count = 0;
        for (let index = 0; index < manifest.batchCount; index++) {
          bytes = await read(index);
          try {
            const frame = DomainBatches.decode(bytes, selected, index, count);
            await globalThis.compareDomainBatch(selected.scope.tenant, selected.generation, count, frame.rows); count += frame.rows.length;
          } finally { bytes.fill(0); }
        }
        const inventory = await store.source.count();
        if (inventory.revision !== summary.revision || inventory.count !== item.inventory.count) throw new Error('Basis gewijzigd tijdens koude lezing');
        result.push({ selected, summary, manifest, inventory, count, serializedBytes, elapsedMs: performance.now() - start });
        console.info('ENCRYPTED M COLD ' + JSON.stringify(result.at(-1)));
        result.at(-1).documents = await EncryptedDocuments.restore(selected, credential);
      } finally { session?.lock(); store.close(); }
    }
    return result;
  }, built.result);
  expect(iterators.size).toBe(4); expect(documentCounts.size).toBe(4);
  for (const count of documentCounts.values()) expect(count).toBe(1024);
  for (const item of iterators.values()) { expect(item.count).toBe(720032); expect(item.source.next().done).toBe(true); }
  for (const [i, actual] of restored.entries()) {
    expect(actual.summary).toEqual(built.result[i].summary); expect(actual.manifest).toEqual(built.result[i].manifest);
    expect(actual.count).toBe(720032); expect(actual.inventory).toEqual(built.result[i].inventory);
    expect(actual.serializedBytes).toBeGreaterThan(2 * actual.summary.byteCount);
    expect(actual.documents.summary).toEqual(built.result[i].documents.summary);
    expect(actual.documents.manifest).toEqual(built.result[i].documents.manifest);
    expect(actual.documents.inventory).toEqual(built.result[i].documents.inventory);
    expect(actual.documents).toMatchObject({ count: 1024, bytes: 1073741824 });
  }
  expect(h.requests).toHaveLength(requests);
  const evidence = { engine: info.project.name, before: built.before, after: built.after,
    builds: built.result.map(({ credential, ...item }) => item), restored, rows: 2880128,
    cryptoRows: 11304, writerBytes: 484096692, nativeEncrypted: true, cold: true, requests: 0,
    documentBytes: 4294967296, documentCount: 4096, documentCryptoRows: 8236, workRecords: 0, reserveBudgetComplete: false,
    sources: Object.fromEntries(['encrypted-volume.spec.js', 'volume-fixture.js', 'document-fixture.js'].map(n => [n, hash(readFileSync(join(__dirname, n)))])) };
  await info.attach('encrypted-m-bases.json', { body: JSON.stringify(evidence, null, 2), contentType: 'application/json' });
  console.info('ENCRYPTED M EVIDENCE ' + JSON.stringify(evidence));
});
