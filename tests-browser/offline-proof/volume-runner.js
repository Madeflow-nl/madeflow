const { createHash } = require('node:crypto');
const { expect, prepare, closeProcess, SCOPE } = require('./harness');
const { spec, rows, documents, id } = require('./volume-fixture');
const { png } = require('./document-fixture');
const MIB = 1048576;
const sha = bytes => createHash('sha256').update(bytes).digest('hex');
const scoped = (name, tenant) => ({ tenant, actor: 'actor-a', workspace: `volume-${name.toLowerCase()}` });
function* batches(iterable, size = 500) {
  let batch = [];
  for (const item of iterable) { batch.push(item); if (batch.length === size) { yield batch; batch = []; } }
  if (batch.length) yield batch;
}
function manifestFor(name, tenant, generation) {
  return [...documents(name, tenant, generation)].map(doc => {
    const bytes = png(doc.bytes, doc.seed), parts = [];
    for (let offset = 0; offset < bytes.length; offset += MIB) parts.push(sha(bytes.subarray(offset, offset + MIB)));
    return { ...doc, hash: sha(bytes), parts };
  });
}
async function build(page, name, tenant, generation, metrics) {
  const plan = spec(name), stage = `base-${generation}`, started = Date.now();
  const manifest = manifestFor(name, tenant, generation);
  await page.evaluate(async ({ scope, stage, generation, plan, manifest }) => {
    globalThis.volumeStore = await ProofStore.open(scope);
    await volumeStore.begin(stage, generation, plan.baseRows, manifest);
  }, { scope: scoped(name, tenant), stage, generation, plan, manifest });
  let recordBytes = 0;
  for (const batch of batches(rows(name, tenant, generation))) {
    recordBytes += Buffer.byteLength(JSON.stringify(batch));
    await page.evaluate(({ stage, batch }) => volumeStore.append(stage, batch), { stage, batch });
  }
  for (const doc of manifest) {
    const bytes = png(doc.bytes, doc.seed); // Hoogstens één document in Node, nooit een volledige datasetbuffer.
    for (let index = 0; index < doc.parts.length; index++) {
      await page.evaluate(async ({ stage, documentId, index, encoded }) => {
        const bytes = Uint8Array.from(atob(encoded), char => char.charCodeAt(0));
        await volumeStore.writeChunk(stage, documentId, index, bytes);
      }, { stage, documentId: doc.id, index, encoded: bytes.subarray(index * MIB, (index + 1) * MIB).toString('base64') });
    }
  }
  await page.evaluate(async ({ stage, generation }) => {
    await volumeStore.seal(stage);
    await volumeStore.activate(stage, generation === 1 ? null : 'base-1');
  }, { stage, generation });
  if (generation === 1) {
    await page.evaluate(async plan => {
      for (let index = 0; index < plan.pending; index++) {
        const objectId = `order-${String(index % plan.orders).padStart(8, '0')}`;
        const before = await volumeStore.read(objectId);
        await volumeStore.edit(objectId, 'base-1', before.localRevision, `operation-${String(index).padStart(8, '0')}`,
          { ...before.value, localSequence: index });
      }
    }, plan);
    for (const batch of batches(Array.from({ length: plan.acks }, (_, index) => ({ operationId: id('ack', index),
      payloadHash: sha(JSON.stringify({ tenant, index })), outcome: 'fixture-accepted', serverGeneration: 'synthetic-1' })))) {
      await page.evaluate(({ scope, batch }) => VolumeProof.putReceipts(scope, batch), { scope: scoped(name, tenant), batch });
    }
  }
  await page.evaluate(() => volumeStore.close());
  metrics.push({ tenant, generation, rows: plan.baseRows, recordJSONBytes: recordBytes,
    documentBytes: plan.documentBytes, elapsedMs: Date.now() - started,
    estimate: await page.evaluate(() => navigator.storage.estimate()) });
  console.info('VOLUME BASIS', JSON.stringify(metrics.at(-1)));
}
async function inspect(page, name) {
  const plan = spec(name), result = {};
  for (const tenant of ['tenant-a', 'tenant-b']) {
    const scope = scoped(name, tenant);
    result[tenant] = await page.evaluate(async ({ scope, plan, lastDocument }) => {
      const store = await ProofStore.open(scope);
      try {
        const samples = [];
        for (const documentId of ['document-00000000', lastDocument]) {
          const blob = await store.readDocument(documentId), bitmap = await createImageBitmap(blob);
          samples.push({ bytes: blob.size, width: bitmap.width, height: bitmap.height }); bitmap.close();
        }
        return { audit: await VolumeProof.audit(scope), ready: await store.ready(), samples,
          first: await store.read('order-00000000'), pending: await store.pending(), receipts: await VolumeProof.receipts(scope) };
      } finally { store.close(); }
    }, { scope, plan, lastDocument: id('document', plan.documentCount - 1) });
    const current = result[tenant];
    expect(current.audit).toEqual({ counts: { meta: 1, generations: 2, base: 2 * plan.baseRows,
      overlay: Math.min(plan.pending, plan.orders), pending: plan.pending, documents: 2 * plan.documentCount,
      chunks: 2 * plan.documentChunks }, chunkBytes: 2 * plan.documentBytes });
    expect(current.ready).toBe(true);
    expect(current.pending).toHaveLength(plan.pending);
    expect(current.receipts).toHaveLength(plan.acks);
    expect(current.first).toMatchObject({ generation: 'base-2', cursor: 2, base: { tenant, revision: 2 },
      value: { tenant, revision: 1 }, localRevision: Math.ceil(plan.pending / plan.orders) });
    expect(current.samples).toEqual([name === 'S' ? 65536 : MIB,
      name === 'S' ? 8 * MIB : name === 'L' ? 256 * MIB : MIB].map(bytes => ({ bytes, width: 1, height: 1 })));
  }
  return result;
}
async function runVolume(h, info, name) {
  const context = await h.open(), page = await prepare(context, h.url), metrics = [];
  const before = await page.evaluate(() => CapacityProof.inspect());
  const documentLowerBound = 4 * spec(name).documentBytes;
  const available = before.estimate.quota - before.estimate.usage;
  if (!Number.isFinite(available) || available < documentLowerBound) throw new Error('Documentondergrens past niet');
  console.info('VOLUME START', JSON.stringify({ name, engine: info.project.name, documentLowerBound, available }));
  for (const tenant of ['tenant-a', 'tenant-b']) for (const generation of [1, 2]) {
    await build(page, name, tenant, generation, metrics);
  }
  const warm = await inspect(page, name), after = await page.evaluate(() => navigator.storage.estimate());
  await closeProcess(context);
  await h.stop();
  const cold = await (await h.open('prepared', true)).newPage();
  await cold.goto(h.url + '/orders' + SCOPE);
  expect(await inspect(cold, name)).toEqual(warm);
  expect(h.requests.some(request => request.includes('/orders'))).toBe(false);
  const evidence = { name, engine: info.project.name, before, after, metrics, nativeStored: true,
    coldRestart: true, signedACKs: false, encrypted: false, transport: 'bounded test insertion',
    reserveBudgetComplete: false, documentLowerBound, artifactHash: sha(JSON.stringify(warm)) };
  await info.attach(`volume-${name.toLowerCase()}.json`, { body: JSON.stringify(evidence, null, 2), contentType: 'application/json' });
  console.info('VOLUME RESULT', JSON.stringify(evidence));
  return evidence;
}
module.exports = { runVolume };
