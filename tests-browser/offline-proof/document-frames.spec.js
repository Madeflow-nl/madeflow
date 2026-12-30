const assert = require('node:assert/strict');
const { createHash } = require('node:crypto');
const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const { test, expect, prepare, closeProcess, SCOPE } = require('./harness');
const { png } = require('./document-fixture');
const selection = { scope: { tenant: 'tenant-a', actor: 'actor-a', workspace: 'workspace-a' }, collection: '00000000-0000-4000-8000-000000000970', generation: 1 };
const hash = b => createHash('sha256').update(b).digest('hex');
const originals = [png(65536, 17), png(1048576 + 37, 18)];
const documents = originals.map((b, i) => ({ id: 'document-' + String(i).padStart(8, '0'), mime: 'image/png', bytes: b.length,
  owner: i ? 'product-00000000' : 'invoice-00000000', source: i ? 'document-00000000' : null, hash: hash(b),
  parts: Array.from({ length: Math.ceil(b.length / 1048576) }, (_, n) => hash(b.subarray(n * 1048576, (n + 1) * 1048576))) }));
const assets = Object.fromEntries(['vault-crypto', 'vault-pages', 'vault-pages-writer', 'pages-fixture', 'document-frames'].map(n =>
  ['/' + n + '.js', readFileSync(join(__dirname, n + '.js'), 'utf8')]));
test.use({ assets });
async function source(page) {
  await page.exposeFunction('documentPart', (id, index) => {
    const b = originals[Number(id.slice(-8))]; return b.subarray(index * 1048576, (index + 1) * 1048576).toString('base64');
  });
  await page.evaluate(() => { globalThis.readChunk = async (d, i) => { globalThis.lastInput?.fill(0);
    globalThis.lastInput = Uint8Array.from(atob(await documentPart(d.id, i)), c => c.charCodeAt(0)); return globalThis.lastInput; }; });
}

test('volledige documenten en een lege collectie blijven native encrypted koud exact behouden', async ({ harness: h }, info) => {
  test.setTimeout(120000); const warm = await h.open(), page = await prepare(warm, h.url); await source(page);
  const built = await page.evaluate(async ({ selection, documents }) => {
    const made = await VaultCrypto.create(selection.scope, 'Een afzonderlijke proefzin voor volledige documenten'), credential = { recovery: made.recovery }; made.session.lock();
    const results = [];
    for (const generation of [1, 2]) {
      const s = { ...selection, generation }, store = await PagesFixture.open(s);
      try {
        const plan = await DocumentFrames.plan(s, generation === 1 ? documents : []);
        const summary = await VaultPagesWriter.write({ source: store.source, append: store.append }, s, made.header, credential, plan.inventory, DocumentFrames.records(plan, readChunk));
        results.push({ summary, manifest: plan.manifest });
      } finally { globalThis.lastInput?.fill(0); store.close(); }
    }
    return { credential, results };
  }, { selection, documents });
  await closeProcess(warm); await h.stop(); const requests = h.requests.length, compared = [];
  const cold = await (await h.open('prepared', true)).newPage();
  await cold.exposeFunction('compareDocument', (d, encoded) => {
    const i = compared.length; assert.deepEqual(d, documents[i]); assert.deepEqual(Buffer.from(encoded, 'base64'), originals[i]); compared.push(i);
  });
  await cold.goto(h.url + '/orders' + SCOPE);
  // Geen documentmanifest of originele bytes mee naar de koude browser.
  const result = await cold.evaluate(async ({ selection, credential }) => {
    const results = [];
    for (const generation of [1, 2]) {
      const s = { ...selection, generation }, store = await PagesFixture.open(s); let session, lastPlain;
      try {
        const summary = await VaultPages.verify(store.source, s, credential), root = await store.source.get('root', 0, summary.revision);
        session = await VaultCrypto.unwrap(root.header, s.scope, credential);
        const manifest = await DocumentFrames.inspect(s, { recordCount: summary.recordCount, byteCount: summary.byteCount }, async i => {
          const r = await store.source.get('record', i, summary.revision);
          lastPlain?.fill(0); lastPlain = await session.decrypt(r.envelope, { kind: 'blob', id: 'pages-' + s.collection + '-record-' + i, revision: generation, index: 0, total: 1, binding: null }); return lastPlain;
        }, async (d, bytes) => {
          const blob = new Blob([bytes], { type: d.mime }), bitmap = await createImageBitmap(blob);
          if (bitmap.width !== 1 || bitmap.height !== 1) throw new Error('Onjuist documentbeeld'); bitmap.close();
          const encoded = await new Promise((resolve, reject) => { const reader = new FileReader(); reader.onload = () => resolve(reader.result.split(',')[1]); reader.onerror = reject; reader.readAsDataURL(blob); });
          await compareDocument(d, encoded);
        });
        const current = await store.source.count(); if (current.revision !== summary.revision) throw new Error('Gewijzigde collectie');
        results.push({ manifest, summary });
      } finally { lastPlain?.fill(0); session?.lock(); store.close(); }
    }
    return results;
  }, { selection, credential: built.credential });
  expect(result).toEqual(built.results); expect(compared).toEqual([0, 1]); expect(h.requests).toHaveLength(requests);
  console.info('DOCUMENT FRAMES COLD ' + JSON.stringify({ engine: info.project.name, documents: 2, bytes: 1114149, chunks: 3, empty: true, fullByteComparison: true, imageDecode: true, requests: 0 }));
});

test('verkeerde documentbytes, identiteit, totalen en bindings geven geen volledig archief', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url); await source(page);
  const evidence = await page.evaluate(async ({ selection, documents }) => {
    const plan = await DocumentFrames.plan(selection, documents), frames = [];
    for await (const b of DocumentFrames.records(plan, readChunk)) frames.push(b.slice());
    const reject = async f => { try { await f(); } catch (e) { if (e.name === 'DocumentError') return; throw e; } throw new Error('Onterecht aanvaard'); };
    let rejected = 0, getterCalls = 0;
    const inspect = (s, inventory, values) => DocumentFrames.inspect(s, inventory, i => values[i], () => {});
    for (const field of ['tenant', 'actor', 'workspace']) {
      await reject(() => inspect({ ...selection, scope: { ...selection.scope, [field]: 'other' } }, plan.inventory, frames)); rejected++;
    }
    for (const change of [{ generation: 2 }, { collection: '00000000-0000-4000-8000-000000000971' }]) {
      await reject(() => inspect({ ...selection, ...change }, plan.inventory, frames)); rejected++;
    }
    for (const mutate of [v => v.pop(), v => v.splice(1, 1), v => v.push(v[1]), v => v[1].fill(9), v => { [v[1], v[3]] = [v[3], v[1]]; },
      v => { v[0] = new TextEncoder().encode(' ' + new TextDecoder().decode(v[0])); },
      v => { const t = new TextDecoder().decode(v.at(-1)); v[v.length - 1] = new TextEncoder().encode(t.replace(/"chainHash":"[a-f0-9]{64}"/, '"chainHash":"' + '0'.repeat(64) + '"')); }]) {
      const values = frames.map(b => b.slice()); mutate(values); await reject(() => inspect(selection, { ...plan.inventory, recordCount: values.length }, values)); rejected++;
    }
    for (const mutate of [d => d[0].hash = '0'.repeat(64), d => d[0].parts[0] = '0'.repeat(64), d => d[0].bytes++,
      d => d[1].id = d[0].id, d => d[0].source = d[1].id, d => d[1].parts.pop(), d => d[0].owner = 'bad']) {
      const changed = structuredClone(documents); mutate(changed);
      await reject(async () => { const p = await DocumentFrames.plan(selection, changed); for await (const b of DocumentFrames.records(p, readChunk)) b.fill(0); }); rejected++;
    }
    const withGetter = structuredClone(documents); Object.defineProperty(withGetter[0], 'hash', { get() { getterCalls++; return documents[0].hash; } });
    await reject(() => DocumentFrames.plan(selection, withGetter)); rejected++;
    await reject(() => inspect(selection, { ...plan.inventory, byteCount: plan.inventory.byteCount + 1 }, frames)); rejected++;
    const digest = crypto.subtle.digest; let hashes = 0;
    crypto.subtle.digest = function(...args) { hashes++; return digest.apply(this, args); };
    try {
      for (const excessive of [Array(8192).fill(Array(40).fill(null)), Array(8192).fill(Array(6).fill('x'.repeat(256)))]) {
        await reject(() => DocumentFrames.plan(selection, excessive)); rejected++;
      }
    } finally { crypto.subtle.digest = digest; }
    if (hashes !== 0) throw new Error('Metadata passeerde de kopieergrens');
    let captured;
    await reject(() => DocumentFrames.inspect(selection, plan.inventory, i => frames[i], (d, b) => { captured = b; throw new Error('Bezoek afgebroken'); }));
    if (!captured.every(v => v === 0)) throw new Error('Eigen bezoekbuffer niet gewist');
    const iterator = DocumentFrames.records(plan, readChunk)[Symbol.asyncIterator](), first = await iterator.next();
    await iterator.return(); if (!first.value.every(v => v === 0)) throw new Error('Eigen frame niet gewist');
    let visits = 0; await inspect(selection, plan.inventory, frames); // Caller-owned buffers remain intact.
    await DocumentFrames.inspect(selection, plan.inventory, i => frames[i], () => { visits++; });
    globalThis.lastInput?.fill(0); return { rejected, getterCalls, visits };
  }, { selection, documents });
  expect(evidence).toEqual({ rejected: 23, getterCalls: 0, visits: 2 });
});

test('een verkeerde fullhash publiceert geen root en laat de eerdere collectie intact', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url); await source(page);
  const result = await page.evaluate(async ({ selection, documents }) => {
    const made = await VaultCrypto.create(selection.scope, 'Een eigen herstelzin voor onvolledige documenten'), credential = { recovery: made.recovery }; made.session.lock();
    const first = await PagesFixture.open(selection), other = { ...selection, generation: 2 }, second = await PagesFixture.open(other);
    try {
      const plan = await DocumentFrames.plan(selection, documents), originals = structuredClone(plan);
      const records = DocumentFrames.records(plan, readChunk);
      const before = await VaultPagesWriter.write({ source: first.source, append: first.append }, selection, made.header, credential, plan.inventory, records);
      const changed = structuredClone(documents); changed[1].hash = '0'.repeat(64);
      const bad = await DocumentFrames.plan(other, changed);
      let failed = false;
      try { await VaultPagesWriter.write({ source: second.source, append: second.append }, other, made.header, credential, bad.inventory, DocumentFrames.records(bad, readChunk)); }
      catch (e) { if (e.name !== 'PagesWriterError') throw e; failed = true; }
      const state = await second.source.count(), root = await second.source.get('root', 0, state.revision);
      let refused = false; try { await VaultPages.verify(second.source, other, credential); } catch (e) { if (e.name !== 'PagesError') throw e; refused = true; }
      const after = await VaultPages.verify(first.source, selection, credential);
      return { failed, refused, root, partialRows: state.count, unchanged: JSON.stringify(before) === JSON.stringify(after), planUnchanged: JSON.stringify(plan) === JSON.stringify(originals) };
    } finally { globalThis.lastInput?.fill(0); first.close(); second.close(); }
  }, { selection, documents });
  expect(result).toEqual({ failed: true, refused: true, root: null, partialRows: 3, unchanged: true, planUnchanged: true });
});
