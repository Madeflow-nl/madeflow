const assert = require('node:assert/strict');
const { createHash } = require('node:crypto');
const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const { test, expect, prepare, closeProcess, SCOPE } = require('./harness');
const { rows, spec } = require('./volume-fixture');
const selected = { scope: { tenant: 'tenant-a', actor: 'actor-a', workspace: 'workspace-a' }, collection: '00000000-0000-4000-8000-000000000309', generation: 1 };
const assets = Object.fromEntries(['vault-crypto', 'vault-pages', 'vault-pages-writer', 'pages-fixture', 'domain-batches'].map(name =>
  ['/' + name + '.js', readFileSync(join(__dirname, name + '.js'), 'utf8')]));
test.use({ assets });
function data(generation) {
  const values = [...rows('S', 'tenant-a', generation)];
  values[0].data.extra = { unicode: 'Zoë 🥐', decimal: '001.2300', history: [null, true, { secret: 'ALLEEN-LOKAAL-PAGINA-GEHEIM' }] };
  return values;
}
async function setup(h) { const browser = await h.open(); return { browser, page: await prepare(browser, h.url) }; }

test('M-codec behoudt ieder basisrecord zonder volledige datasetarray', async ({}, info) => {
  test.skip(info.project.name !== 'chromium', 'Node-codecproef eenmaal; native browserproeven hieronder op beide engines');
  test.setTimeout(180_000); require('./domain-batches');
  const counts = { rowCount: spec('M').baseRows, documentCount: spec('M').documentCount };
  const factory = () => rows('M', 'tenant-a', 1), plan = await DomainBatches.plan(selected, counts, factory), original = factory();
  let index = 0, count = 0, previous, decodedManifest;
  for await (const bytes of DomainBatches.records(plan, factory)) {
    if (previous) assert(previous.every(v => v === 0)); previous = bytes;
    if (index === plan.manifest.batchCount) decodedManifest = DomainBatches.decode(bytes, selected, -1);
    else {
      const decoded = DomainBatches.decode(bytes, selected, index, count);
      for (const value of decoded.rows) { assert.deepEqual(value, original.next().value); count++; }
    }
    index++;
  }
  assert(previous.every(v => v === 0)); assert.equal(original.next().done, true); assert.deepEqual(decodedManifest, plan.manifest);
  expect({ count, batches: plan.manifest.batchCount, records: index }).toEqual({ count: 720032, batches: 2813, records: 2814 });
  console.info('DOMAIN M CODEC EVIDENCE ' + JSON.stringify({ count, inventory: plan.inventory, manifest: plan.manifest,
    sources: Object.fromEntries(['domain-batches.js', 'volume-fixture.js'].map(name => [name, createHash('sha256').update(readFileSync(join(__dirname, name))).digest('hex')])), nativeStorage: false }));
});

test('S-basisrecords en lege basis blijven versleuteld koud volledig leesbaar', async ({ harness: h }) => {
  test.setTimeout(120_000); const { browser, page } = await setup(h), values = [data(1), data(2), []];
  const built = await page.evaluate(async ({ selected, values }) => {
    const made = await VaultCrypto.create(selected.scope, 'Een eigen proefzin voor volledige basisgegevens'), credential = { recovery: made.recovery }; made.session.lock();
    const result = [];
    for (const [i, rows] of values.entries()) {
      const s = { ...selected, generation: i + 1 }, source = await PagesFixture.open(s);
      try {
        const plan = await DomainBatches.plan(s, { rowCount: rows.length, documentCount: rows.length ? 17 : 0 }, () => rows.values());
        const summary = await VaultPagesWriter.write({ source: source.source, append: source.append }, s, made.header, credential, plan.inventory, DomainBatches.records(plan, () => rows.values()));
        result.push({ plan, summary, audit: await source.audit() });
      } finally { source.close(); }
    }
    return { result, credential };
  }, { selected, values });
  for (const [i, item] of built.result.entries()) expect(item.audit).toEqual({ rows: i < 2 ? 5 : 3, hits: 0 });
  await closeProcess(browser); await h.stop(); const requests = h.requests.length;
  const cold = await (await h.open('prepared', true)).newPage(); await cold.goto(h.url + '/orders' + SCOPE);
  const restored = await cold.evaluate(async ({ selected, built }) => {
    const result = [];
    for (const [i, expected] of built.result.entries()) {
      const s = { ...selected, generation: i + 1 }, store = await PagesFixture.open(s); let session;
      try {
        const summary = await VaultPages.verify(store.source, s, built.credential), root = await store.source.get('root', 0, summary.revision);
        session = await VaultCrypto.unwrap(root.header, s.scope, built.credential);
        const read = async index => {
          const row = await store.source.get('record', index, summary.revision), meta = { kind: 'blob', id: 'pages-' + s.collection + '-record-' + index, revision: s.generation, index: 0, total: 1, binding: null };
          return session.decrypt(row.envelope, meta);
        };
        let bytes = await read(summary.recordCount - 1), manifest;
        try { manifest = DomainBatches.decode(bytes, s, -1); } finally { bytes.fill(0); }
        const rows = [];
        for (let index = 0; index < manifest.batchCount; index++) {
          bytes = await read(index); try { rows.push(...DomainBatches.decode(bytes, s, index, rows.length).rows); } finally { bytes.fill(0); }
        }
        result.push({ manifest, rows, summary, revision: await store.source.count() });
      } finally { session?.lock(); store.close(); }
    }
    return result;
  }, { selected, built });
  restored.forEach((r, i) => { expect(r.rows).toEqual(values[i]); expect(r.manifest).toEqual(built.result[i].plan.manifest); expect(r.summary).toEqual(built.result[i].summary); expect(r.revision).toEqual({ count: i < 2 ? 5 : 3, revision: i < 2 ? 5 : 3 }); });
  expect(h.requests).toHaveLength(requests);
  console.info('DOMAIN BASIS COLD EVIDENCE ' + JSON.stringify({ generations: restored.map(r => ({ rows: r.rows.length, manifest: r.manifest, summary: r.summary })), cold: true }));
});

test('zelfde lengte maar andere tweede passage krijgt geen domeinmanifest of cryptoroot', async ({ harness: h }) => {
  const { page } = await setup(h), values = data(1);
  const result = await page.evaluate(async ({ selected, values }) => {
    const made = await VaultCrypto.create(selected.scope, 'Een eigen proefzin voor changed inhoud'), credential = { recovery: made.recovery }; made.session.lock();
    const source = await PagesFixture.open(selected), plan = await DomainBatches.plan(selected, { rowCount: values.length, documentCount: 17 }, () => values.values());
    const beforeLength = JSON.stringify(values).length; values[0].data.name = values[0].data.name.replace('klant', 'klanz'); let error;
    try {
      try { await VaultPagesWriter.write({ source: source.source, append: source.append }, selected, made.header, credential, plan.inventory, DomainBatches.records(plan, () => values.values())); }
      catch (e) { error = e.name; }
      const count = await source.source.count(); return { error, count, sameLength: beforeLength === JSON.stringify(values).length,
        root: await source.source.get('root', 0, count.revision), manifest: await source.source.get('record', plan.manifest.batchCount, count.revision) };
    } finally { source.close(); }
  }, { selected, values });
  expect(result).toEqual({ error: 'PagesWriterError', count: { count: 2, revision: 2 }, sameLength: true, root: null, manifest: null });
});

test('onjuiste relaties, niet-verliesloze invoer en verkeerde frames worden geweigerd', async ({ harness: h }) => {
  const { page } = await setup(h);
  const result = await page.evaluate(async ({ selected, values }) => {
    let getters = 0; const errors = [], counts = { rowCount: values.length, documentCount: 17 };
    const bad = async fn => { try { await fn(); errors.push('accepted'); } catch (e) { errors.push(e.name); } };
    const mutations = [v => { v[1].id = v[0].id; }, v => { v[0].data.refs = ['missing-00000000']; }, v => { v[0].data.refs = ['staff-00000005']; },
      v => { v[0].data.documentRefs = ['document-00000017']; }, v => { v[0].data.tenant = 'tenant-b'; }, v => { v[0].data.revision = 2; },
      v => { v.pop(); }, v => { v[0].data.extra = -0; }, v => { v[0].data.extra = '🥐'.repeat(270000); }, v => { v[0].data.extra = Array(1); },
      v => { v[0].data.extra = [1]; v[0].data.extra.hidden = true; }, v => { v[0].data.extra = undefined; },
      v => Object.defineProperty(v[0].data, 'extra', { get() { getters++; return 1; } })];
    for (const mutate of mutations) { const v = structuredClone(values); mutate(v); await bad(() => DomainBatches.plan(selected, counts, () => v.values())); }
    const p = await DomainBatches.plan(selected, counts, () => values.values()), frames = [];
    for await (const b of DomainBatches.records(p, () => values.values())) frames.push(b.slice());
    await bad(() => DomainBatches.decode(frames[1], selected, 0));
    await bad(() => DomainBatches.decode(frames[0], selected, -1));
    await bad(() => DomainBatches.decode(frames[2], selected, 0));
    for (const [index, from, to] of [[0, 0, 1], [1, 256, 0]]) {
      const text = new TextDecoder().decode(frames[index]).replace('"first":' + from, '"first":' + to);
      await bad(() => DomainBatches.decode(new TextEncoder().encode(text), selected, index, to));
    }
    const text = new TextDecoder().decode(frames[0]); await bad(() => DomainBatches.decode(new TextEncoder().encode(text.replace('\n{', '\n {')), selected, 0));
    await bad(() => DomainBatches.decode(new Uint8Array([239, 187, 191, ...frames[0]]), selected, 0));
    const lines = text.split('\n'), oversized = lines[0] + '\n' + lines[1].replace('"count":256', '"count":257') + '\n' + Array(257).fill(lines[2]).join('\n') + '\n';
    await bad(() => DomainBatches.decode(new TextEncoder().encode(oversized), selected, 0));
    const padded = new Uint8Array(frames[0].length + 7); padded.set(frames[0], 7); const view = padded.subarray(7);
    for (const key of ['buffer', 'byteOffset', 'byteLength', 'length']) Object.defineProperty(view, key, { get() { getters++; throw new Error('Getter'); } });
    const offsetRows = DomainBatches.decode(view, selected, 0).rows.length;
    return { errors, getters, offsetRows };
  }, { selected, values: data(1) });
  expect(result).toEqual({ errors: Array(21).fill('DomainError'), getters: 0, offsetRows: 256 });
});
