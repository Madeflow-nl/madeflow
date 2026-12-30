// Alleen expliciete selectie: M-bases, documenten, werk, export en assetupdate samen in één profiel.
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { execFileSync } = require('node:child_process');
const { join, resolve } = require('node:path');
const { createHash } = require('node:crypto');
const { test, expect, prepare, closeProcess, SCOPE } = require('./harness');
const { rows, documents } = require('./volume-fixture');
const { png } = require('./document-fixture');
const { runBulkExport } = require('./bulk-work-export');
const assets = Object.fromEntries(['volume-fixture', 'vault-crypto', 'vault-pages', 'vault-pages-writer', 'pages-fixture', 'domain-batches', 'capacity',
  'document-frames', 'encrypted-documents', 'command-ack', 'work-frames', 'reserve-proof'].map(n => ['/' + n + '.js', readFileSync(join(__dirname, n + '.js'), 'utf8')]));
test.use({ assets });
const ROOT = resolve(__dirname, '../..'), hash = b => createHash('sha256').update(b).digest('hex');
const STATIC = execFileSync('git', ['ls-files', '-z', 'static'], { cwd: ROOT, encoding: 'utf8' }).split('\0').filter(Boolean).sort()
  .map(path => ({ path, bytes: readFileSync(join(ROOT, path)) }));
const PER = 30000;
let proof, pending;
test.beforeAll(async () => {
  test.setTimeout(1_800_000); proof = await runBulkExport();
  pending = [1, 2].map(t => proof.rows.slice((t - 1) * PER, t * PER).filter(r => r.ack === null));
});
const encode = r => ({ original: r.original.toString('base64'), ack: r.ack && r.ack.toString('base64') });
const expectedWork = (label, tenant, first, n) => (label === 'work' ? proof.rows.slice((tenant - 1) * PER, tenant * PER) : pending[tenant - 1]).slice(first, first + n).map(encode);
const documentAt = (tenant, generation, id) => { const found = [...documents('M', tenant, generation)].find(d => d.id === id); assert(found); return found; };
const descriptor = (d, b) => { const { seed, ...meta } = d; return { ...meta, hash: hash(b), parts: [hash(b)] }; };
const usage = (a, b) => b.usage - a.usage;

async function expose(page, seenWork) {
  await page.exposeFunction('workSlice', (tenant, first, n) => proof.rows.slice((tenant - 1) * PER + first, (tenant - 1) * PER + Math.min(first + n, PER)).map(encode));
  await page.exposeFunction('compareWork', (label, tenant, first, items) => {
    const key = label + ':' + tenant; assert.equal(first, seenWork.get(key) || 0);
    const expected = expectedWork(label, tenant, first, items.length); assert.equal(expected.length, items.length);
    items.forEach((item, i) => assert.deepEqual(item, expected[i])); seenWork.set(key, first + items.length);
  });
}

test('M-bases, documenten, werk, duurzame export en assetupdatepiek passen samen en blijven koud exact', async ({ harness: h }, info) => {
  test.setTimeout(3_600_000);
  const seenWork = new Map(), seenAssets = new Map(), iterators = new Map(), documentCounts = new Map();
  const warm = await h.open(), page = await prepare(warm, h.url);
  await expose(page, seenWork);
  await page.exposeFunction('documentPlan', (tenant, generation) => [...documents('M', tenant, generation)].map(d => descriptor(d, png(d.bytes, d.seed))));
  await page.exposeFunction('documentPart', (tenant, generation, id, index) => {
    assert.equal(index, 0); const d = documentAt(tenant, generation, id); return png(d.bytes, d.seed).toString('base64');
  });
  await page.exposeFunction('assetBytes', i => STATIC[i].bytes.toString('base64'));
  const built = await page.evaluate(async ({ trust, assetCount }) => {
    const before = await CapacityProof.inspect(), tenants = [];
    for (const [tenant, letter] of [[1, 'a'], [2, 'b']]) {
      const scope = { tenant: 'tenant-' + letter, actor: 'actor-' + letter, workspace: 'workspace-' + letter };
      const made = await VaultCrypto.create(scope, 'Synthetische herstelzin voor de gecombineerde reserve'), credential = { recovery: made.recovery }; made.session.lock();
      const bases = [];
      for (const generation of [1, 2]) bases.push(await ReserveProof.buildBase(scope, generation, made.header, credential));
      const work = await ReserveProof.buildWork(scope, tenant, false, made.header, credential, trust);
      const staged = await ReserveProof.buildWork(scope, tenant, true, made.header, credential, trust);
      tenants.push({ tenant, credential, bases, work, staged });
    }
    const assets = [await ReserveProof.cacheAssets('v1', assetCount), await ReserveProof.cacheAssets('v2', assetCount)];
    return { before, tenants, assets, after: await CapacityProof.inspect() };
  }, { trust: proof.trust, assetCount: STATIC.length });
  for (const t of built.tenants) {
    for (const b of t.bases) {
      expect(b.summary).toMatchObject({ recordCount: 2814, byteCount: 121024173 }); expect(b.inventory).toEqual({ count: 2826, revision: 2826 });
      expect(b.documents.manifest).toMatchObject({ documentCount: 1024, rawBytes: 1073741824 }); expect(b.documents.inventory).toEqual({ count: 2059, revision: 2059 });
    }
    expect(t.work.manifest).toMatchObject({ itemCount: 30000, ackCount: 20000 }); expect(t.staged.manifest).toMatchObject({ itemCount: 10000, ackCount: 0 });
  }
  // Duurzame export: echte browserdownload naar schijf, exacte bytes, geen plaintextwerk.
  const exports = [];
  for (const t of built.tenants) {
    const name = 'werk-export-' + t.tenant + '.bin';
    const [download, made] = await Promise.all([page.waitForEvent('download'), page.evaluate(([item, n]) => ReserveProof.download(item, n), [t.staged, name])]);
    const path = info.outputPath(name); await download.saveAs(path); const file = readFileSync(path), text = file.toString('utf8');
    expect(download.suggestedFilename()).toBe(name); expect({ bytes: file.length, sha256: hash(file) }).toEqual({ bytes: made.bytes, sha256: made.sha256 });
    for (const secret of ['command-proof-v1', 'command-json-ascii', 'writer_', '"operation"', pending[t.tenant - 1][0].original.toString('base64').slice(0, 40)]) expect(text.includes(secret), secret).toBe(false);
    expect(text.endsWith('\n')).toBe(true); exports.push({ tenant: t.tenant, path, lines: text.slice(0, -1).split('\n'), ...made });
  }
  await closeProcess(warm); await h.stop(); const requests = h.requests.length;
  const context = await h.open('prepared', true), cold = await context.newPage();
  await expose(cold, seenWork);
  await cold.exposeFunction('compareDocument', (tenant, generation, index, actual, encoded) => {
    const key = tenant + ':' + generation; assert.equal(index, documentCounts.get(key) || 0); assert.equal(actual.id, 'document-' + String(index).padStart(8, '0'));
    const d = documentAt(tenant, generation, actual.id), b = png(d.bytes, d.seed);
    assert.deepEqual(actual, descriptor(d, b)); assert.deepEqual(Buffer.from(encoded, 'base64'), b); documentCounts.set(key, index + 1);
  });
  await cold.exposeFunction('compareDomainBatch', (tenant, generation, first, values) => {
    const key = tenant + ':' + generation; if (!iterators.has(key)) iterators.set(key, { source: rows('M', tenant, generation), count: 0 });
    const item = iterators.get(key); assert.equal(first, item.count); assert(values.length > 0 && values.length <= 256);
    for (const value of values) { assert.deepEqual(value, item.source.next().value); item.count++; }
  });
  await cold.exposeFunction('compareAsset', (version, i, digest) => {
    assert.equal(i, seenAssets.get(version) || 0); assert.equal(digest, hash(STATIC[i].bytes)); seenAssets.set(version, i + 1);
  });
  await cold.goto(h.url + '/orders' + SCOPE);
  const restored = await cold.evaluate(async ({ tenants, trust, assetCount }) => {
    const result = [];
    for (const t of tenants) {
      const bases = [];
      for (const b of t.bases) bases.push(await ReserveProof.restoreBase(b, t.credential));
      result.push({ tenant: t.tenant, bases, work: await ReserveProof.readWork(t.work, t.credential, trust, 'work'),
        staged: await ReserveProof.readWork(t.staged, t.credential, trust, 'staged') });
    }
    return { tenants: result, assets: [await ReserveProof.readAssets('v1', assetCount), await ReserveProof.readAssets('v2', assetCount)], after: await navigator.storage.estimate() };
  }, { tenants: built.tenants, trust: proof.trust, assetCount: STATIC.length });
  expect(h.requests).toHaveLength(requests); expect(iterators.size).toBe(4); expect(documentCounts.size).toBe(4);
  for (const item of iterators.values()) { expect(item.count).toBe(720032); expect(item.source.next().done).toBe(true); }
  for (const count of documentCounts.values()) expect(count).toBe(1024);
  expect(Object.fromEntries(seenWork)).toEqual({ 'work:1': 30000, 'work:2': 30000, 'staged:1': 10000, 'staged:2': 10000 });
  expect(Object.fromEntries(seenAssets)).toEqual({ v1: STATIC.length, v2: STATIC.length });
  for (const [i, t] of restored.tenants.entries()) {
    const b = built.tenants[i];
    t.bases.forEach((r, g) => {
      expect(r.summary).toEqual(b.bases[g].summary); expect(r.count).toBe(720032); expect(r.inventory).toEqual(b.bases[g].inventory);
      expect(r.documents.summary).toEqual(b.bases[g].documents.summary); expect(r.documents).toMatchObject({ count: 1024, bytes: 1073741824 });
    });
    expect(t.work.summary).toEqual(b.work.summary); expect(t.work.finished).toMatchObject({ count: 30000, acks: 20000, chainHash: b.work.manifest.chainHash });
    expect(t.staged.summary).toEqual(b.staged.summary); expect(t.staged.finished).toMatchObject({ count: 10000, acks: 0, chainHash: b.staged.manifest.chainHash });
  }
  await closeProcess(context);
  // Herimport op een ander, leeg profiel uitsluitend uit het downloadbestand plus herstelmiddel.
  await h.start(); const other = await h.open('reimport'), fresh = await prepare(other, h.url); let current;
  await expose(fresh, seenWork);
  await fresh.exposeFunction('exportLines', (first, n) => current.slice(first, first + n));
  const reimported = [];
  for (const [i, e] of exports.entries()) {
    const t = built.tenants[i]; current = e.lines; seenWork.delete('reimport:' + t.tenant);
    reimported.push(await fresh.evaluate(async ({ item, credential, wrong, trust, lineCount }) => {
      const imported = await ReserveProof.importFile(item.selected, lineCount), summary = await ReserveProof.verifyWith(item.selected, credential);
      let wrongCredential = 'ACCEPTED'; try { await ReserveProof.verifyWith(item.selected, wrong); } catch (e) { wrongCredential = e.name; }
      return { imported, summary, wrongCredential, read: await ReserveProof.readWork(item, credential, trust, 'reimport') };
    }, { item: t.staged, credential: t.credential, wrong: built.tenants[1 - i].credential, trust: proof.trust, lineCount: e.lines.length }));
    expect(reimported[i].summary).toEqual(t.staged.summary); expect(reimported[i].wrongCredential).not.toBe('ACCEPTED');
    expect(reimported[i].read.finished).toMatchObject({ count: 10000, acks: 0, chainHash: t.staged.manifest.chainHash });
    expect(seenWork.get('reimport:' + t.tenant)).toBe(10000);
  }
  // Negatief: één ciphertextteken anders in een geldige, canonieke exportregel; verify weigert.
  const tampered = exports[0].lines.slice(), at = tampered[5].indexOf('"ciphertext":"') + 20;
  tampered[5] = tampered[5].slice(0, at) + (tampered[5][at] === '0' ? '1' : '0') + tampered[5].slice(at + 1); current = tampered;
  const forged = await h.open('reimport-tampered'), forgedPage = await prepare(forged, h.url);
  await forgedPage.exposeFunction('exportLines', (first, n) => current.slice(first, first + n));
  const tamper = await forgedPage.evaluate(async ({ item, credential, lineCount }) => {
    await ReserveProof.importFile(item.selected, lineCount);
    try { await ReserveProof.verifyWith(item.selected, credential); return 'ACCEPTED'; } catch (e) { return e.name; }
  }, { item: built.tenants[0].staged, credential: built.tenants[0].credential, lineCount: tampered.length });
  expect(tamper).not.toBe('ACCEPTED');
  // Reserve: gemeten usage-delta's per deel, samen aanwezig in hetzelfde profiel.
  const sum = f => built.tenants.reduce((n, t) => n + f(t), 0), set = g => sum(t => usage(t.bases[g].usageBefore, t.bases[g].documents.usage));
  const reserve = { firstBase: set(0), secondBase: set(1), work: sum(t => usage(t.work.usageBefore, t.work.usageAfter)),
    exportStage: sum(t => usage(t.staged.usageBefore, t.staged.usageAfter)), previousAssets: usage(built.assets[0].usageBefore, built.assets[0].usageAfter),
    updateAssets: usage(built.assets[1].usageBefore, built.assets[1].usageAfter), exportFileBytes: exports.reduce((n, e) => n + e.bytes, 0),
    usage: built.after.estimate.usage, quota: built.after.estimate.quota, coldUsage: restored.after.usage };
  for (const k of ['firstBase', 'secondBase', 'work', 'exportStage', 'previousAssets', 'updateAssets']) expect(reserve[k], k).toBeGreaterThan(0);
  reserve.headroom = reserve.quota - reserve.usage;
  // Vooraf-begroting met de gemeten delen tegen de lege beginstand; crypto zit al in de gemeten ciphertext.
  reserve.budget = await fresh.evaluate(([parts, estimate]) => CapacityProof.initialBudget(parts, estimate), [{ base: Math.max(reserve.firstBase, reserve.secondBase),
    pending: reserve.work, crypto: 0, export: reserve.exportStage, update: reserve.updateAssets }, built.before.estimate]);
  const evidence = { engine: info.project.name, reserve, before: built.before, after: built.after, persisted: built.after.persistedAfter,
    builds: built.tenants.map(({ credential, ...t }) => t), restored, reimported, tamper, exports: exports.map(({ lines, ...e }) => e),
    assets: { count: STATIC.length, bytes: STATIC.reduce((n, a) => n + a.bytes.length, 0), hash: hash(STATIC.map(a => a.path + ' ' + hash(a.bytes)).join('\n')) },
    items: 60000, acks: 40000, pending: 20000, nativeEncrypted: true, cold: true, requests: 0, reserveMeasuredTogether: true,
    exportHash: proof.evidence.exportHash, inputHash: proof.evidence.inputHash,
    sources: Object.fromEntries(['reserve-volume.spec.js', 'reserve-proof.js', 'work-frames.js', 'encrypted-documents.js', 'volume-fixture.js', 'document-fixture.js', 'bulk-work-export.js']
      .map(n => [n, hash(readFileSync(join(__dirname, n)))])) };
  await info.attach('reserve-volume.json', { body: JSON.stringify(evidence, null, 2), contentType: 'application/json' });
  console.info('RESERVE VOLUME EVIDENCE ' + JSON.stringify(evidence));
});
