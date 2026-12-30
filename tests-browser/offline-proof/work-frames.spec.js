// Alleen expliciete selectie: verse PG-export, native ACK-verificatie, versleutelde opslag en koude herstart.
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const { createHash } = require('node:crypto');
const { test, expect, prepare, closeProcess, SCOPE } = require('./harness');
const { runBulkExport } = require('./bulk-work-export');
const assets = Object.fromEntries(['vault-crypto', 'vault-pages', 'vault-pages-writer', 'pages-fixture', 'command-ack', 'work-frames', 'capacity']
  .map(n => ['/' + n + '.js', readFileSync(join(__dirname, n + '.js'), 'utf8')]));
test.use({ assets });
const hash = b => createHash('sha256').update(b).digest('hex');
let proof;
test.beforeAll(async () => { test.setTimeout(1_800_000); proof = await runBulkExport(); });

const TENANTS = [1, 2], PER = 30000;
const slice = (tenant, first, n) => proof.rows.slice((tenant - 1) * PER + first, (tenant - 1) * PER + Math.min(first + n, PER))
  .map(r => ({ original: r.original.toString('base64'), ack: r.ack && r.ack.toString('base64') }));

test('60.000 originele opdrachten en 40.000 native geverifieerde ACKs blijven versleuteld koud exact', async ({ harness: h }, info) => {
  test.setTimeout(1_800_000);
  const warm = await h.open(), page = await prepare(warm, h.url);
  await page.exposeFunction('workSlice', (tenant, first, n) => slice(tenant, first, n));
  const built = await page.evaluate(async trust => {
    const before = await CapacityProof.inspect(), result = [];
    const bytes = s => Uint8Array.from(atob(s), c => c.charCodeAt(0));
    for (const tenant of [1, 2]) {
      const letter = tenant === 1 ? 'a' : 'b', scope = { tenant: 'tenant-' + letter, actor: 'actor-' + letter, workspace: 'workspace-' + letter };
      const context = { tenant, actor: 'writer_' + letter, workspace: 'workspace-' + letter, generation: 1 };
      const made = await VaultCrypto.create(scope, 'Synthetische herstelzin voor oorspronkelijk M-werk'), credential = { recovery: made.recovery }; made.session.lock();
      const selected = { scope, collection: '00000000-0000-4000-8000-000000000962', generation: 1 }, frames = await WorkFrames.create(trust, context);
      const factory = async function*() {
        for (let first = 0; first < 30000; first += 1000) {
          for (const r of await globalThis.workSlice(tenant, first, 1000)) yield { original: bytes(r.original), ack: r.ack === null ? null : bytes(r.ack) };
        }
      };
      // Negatief vóór schrijven: een ACK van de andere tenant of een verdubbelde opdracht wordt geweigerd.
      const rejected = [];
      for (const [name, items] of Object.entries({
        andereTenant: async function*() { for (const r of await globalThis.workSlice(3 - tenant, 0, 2)) yield { original: bytes(r.original), ack: r.ack && bytes(r.ack) }; },
        dubbel: async function*() { const [r] = await globalThis.workSlice(tenant, 0, 1); for (let i = 0; i < 2; i++) yield { original: bytes(r.original), ack: bytes(r.ack) }; },
        verkeerdeAck: async function*() { const [a, b] = await globalThis.workSlice(tenant, 0, 2); yield { original: bytes(a.original), ack: bytes(b.ack) }; yield { original: bytes(b.original), ack: bytes(a.ack) }; },
        telling: async function*() { const [r] = await globalThis.workSlice(tenant, 0, 1); yield { original: bytes(r.original), ack: bytes(r.ack) }; },
      })) {
        try { await frames.plan(selected, { itemCount: 2, ackCount: 2 }, items); rejected.push(name + ':ACCEPTED'); }
        catch (e) { rejected.push(name + ':' + e.name); }
      }
      const store = await PagesFixture.open(selected), start = performance.now();
      try {
        const planned = await frames.plan(selected, { itemCount: 30000, ackCount: 20000 }, factory);
        const summary = await VaultPagesWriter.write({ source: store.source, append: store.append }, selected, made.header, credential,
          planned.inventory, frames.records(planned, factory));
        result.push({ tenant, context, selected, credential, summary, manifest: planned.manifest, inventory: await store.source.count(),
          rejected, elapsedMs: performance.now() - start });
        console.info('WORK FRAMES BUILD ' + JSON.stringify({ ...result.at(-1), credential: undefined }));
      } finally { store.close(); }
    }
    return { before, result, after: await CapacityProof.inspect() };
  }, proof.trust);
  for (const b of built.result) {
    expect(b.rejected).toEqual(['andereTenant:WorkFramesError', 'dubbel:WorkFramesError', 'verkeerdeAck:WorkFramesError', 'telling:WorkFramesError']);
    expect(b.manifest).toMatchObject({ itemCount: 30000, ackCount: 20000 });
  }
  await closeProcess(warm); await h.stop(); const requests = h.requests.length;
  const context = await h.open('prepared', true), cold = await context.newPage(), seen = new Map();
  await cold.exposeFunction('compareWork', (tenant, first, items) => {
    assert.equal(first, seen.get(tenant) || 0);
    const expected = slice(tenant, first, items.length); assert.equal(expected.length, items.length);
    items.forEach((item, i) => assert.deepEqual(item, expected[i])); seen.set(tenant, first + items.length);
  });
  await cold.goto(h.url + '/orders' + SCOPE);
  const restored = await cold.evaluate(async ({ items, trust }) => {
    const result = [], b64 = b => { let s = ''; for (let i = 0; i < b.length; i += 8192) s += String.fromCharCode(...b.subarray(i, i + 8192)); return btoa(s); };
    for (const item of items) {
      const { selected, credential, context } = item, store = await PagesFixture.open(selected); let session;
      try {
        const start = performance.now(), summary = await VaultPages.verify(store.source, selected, credential);
        const root = await store.source.get('root', 0, summary.revision); session = await VaultCrypto.unwrap(root.header, selected.scope, credential);
        const read = async index => session.decrypt((await store.source.get('record', index, summary.revision)).envelope,
          { kind: 'blob', id: 'pages-' + selected.collection + '-record-' + index, revision: selected.generation, index: 0, total: 1, binding: null });
        const frames = await WorkFrames.create(trust, context), last = await read(summary.recordCount - 1);
        const reader = await frames.reader(selected, last); last.fill(0);
        // Negatief: een gewijzigd eerste frame wordt geweigerd; daarna een verse lezer voor de echte scan.
        const tampered = await read(0), at = new TextDecoder().decode(tampered).lastIndexOf('"original":"') + 40; let tamper = 'ACCEPTED';
        tampered[at] = tampered[at] === 65 ? 66 : 65; // Geldige base64, ander origineel: alleen de diepe controle vangt dit.
        try { await (await frames.reader(selected, await read(summary.recordCount - 1))).next(tampered); } catch (e) { tamper = e.name; } finally { tampered.fill(0); }
        // Tweede negatief: één teken in een ACK-handtekening; alleen native ES256 kan dit weigeren.
        const signed = await read(0), text = new TextDecoder().decode(signed), ackAt = text.indexOf('"ack":"') + 7, old = text.slice(ackAt, text.indexOf('"', ackAt));
        const ack = atob(old), cut = ack.length - 10, forged = btoa(ack.slice(0, cut) + (ack[cut] === '0' ? '1' : '0') + ack.slice(cut + 1));
        signed.set(new TextEncoder().encode(forged), ackAt); let tamperAck = 'ACCEPTED'; // Zelfde lengte, geldig hex, alleen ES256 faalt.
        try { await (await frames.reader(selected, await read(summary.recordCount - 1))).next(signed); } catch (e) { tamperAck = e.name; } finally { signed.fill(0); }
        let count = 0;
        for (let index = 0; index < reader.manifest.batchCount; index++) {
          const bytes = await read(index), got = await reader.next(bytes); bytes.fill(0);
          await globalThis.compareWork(context.tenant, count, got.map(w => ({ original: b64(w.original), ack: w.ack && b64(w.ack) }))); count += got.length;
        }
        const finished = reader.finish(), inventory = await store.source.count();
        if (inventory.revision !== summary.revision || inventory.count !== item.inventory.count) throw new Error('Werk gewijzigd tijdens koude lezing');
        result.push({ tenant: context.tenant, summary, manifest: reader.manifest, finished, tamper, tamperAck, inventory, elapsedMs: performance.now() - start });
        console.info('WORK FRAMES COLD ' + JSON.stringify(result.at(-1)));
      } finally { session?.lock(); store.close(); }
    }
    return result;
  }, { items: built.result, trust: proof.trust });
  expect([...seen.values()]).toEqual([30000, 30000]); expect(h.requests).toHaveLength(requests);
  for (const [i, r] of restored.entries()) {
    expect(r.summary).toEqual(built.result[i].summary); expect(r.manifest).toEqual(built.result[i].manifest);
    expect(r.finished).toMatchObject({ count: 30000, acks: 20000, chainHash: built.result[i].manifest.chainHash });
    expect(r.tamper).toBe('WorkFramesError'); expect(r.tamperAck).toBe('WorkFramesError'); expect(r.inventory).toEqual(built.result[i].inventory);
  }
  const evidence = { engine: info.project.name, items: 60000, acks: 40000, pending: 20000, nativeAckVerification: true, cold: true, requests: 0,
    exportHash: proof.evidence.exportHash, inputHash: proof.evidence.inputHash, deliveredHash: proof.evidence.deliveredHash,
    builds: built.result.map(({ credential, ...b }) => b), restored, before: built.before, after: built.after, reserveBudgetComplete: false,
    sources: Object.fromEntries(['work-frames.spec.js', 'work-frames.js', 'command-ack.js', 'bulk-work-export.js'].map(n => [n, hash(readFileSync(join(__dirname, n)))])) };
  console.info('WORK FRAMES EVIDENCE ' + JSON.stringify(evidence));
});
