// Alleen expliciete selectie: echt werk met ACK's plus blobs naar een andere origin; race, crash en lease.
const assert = require('node:assert/strict');
const { readFileSync, mkdtempSync } = require('node:fs');
const { join } = require('node:path');
const { createHash, randomUUID } = require('node:crypto');
const { test, expect, prepare, closeProcess, SCOPE } = require('./harness');
const { runBulkExport } = require('./bulk-work-export');
const { issuer } = require('./access-issuer');
const transfer = require('./transfer-server');
test.use({ assets: Object.fromEntries(['vault-crypto', 'vault-pages', 'vault-pages-writer', 'pages-fixture', 'command-ack', 'work-frames', 'access', 'transfer']
  .map(n => ['/' + n + '.js', readFileSync(join(__dirname, n + '.js'), 'utf8')])) });
const hash = b => createHash('sha256').update(b).digest('hex'), N = 3000, day = 86400000;
const scope = { tenant: 'tenant-a', actor: 'actor-a', workspace: 'workspace-a' };
const WORK = { scope, collection: '00000000-0000-4000-8000-000000000962', generation: 1 };
const BLOB = { scope, collection: '00000000-0000-4000-8000-000000000109', generation: 1 };
const CONTEXT = { tenant: 1, actor: 'writer_a', workspace: 'workspace-a', generation: 1 };
let proof, items;
test.beforeAll(async () => {
  test.setTimeout(1_800_000); proof = await runBulkExport();
  items = proof.rows.slice(0, N).map(r => ({ original: r.original.toString('base64'), ack: r.ack && r.ack.toString('base64') }));
});

// Gedeelde browserstappen; alleen bundelbytes, bevestigingen en vergelijkingen passeren de grens.
const STEPS = `globalThis.steps = {
  async text(length) { let t = ''; for (let i = 0; t.length < length; i++) t += await globalThis.bundleChunk(i); return t; },
  async verify(sels, credentials) { const out = []; for (const [i, s] of sels.entries()) { const st = await PagesFixture.open(s); try { out.push(await VaultPages.verify(st.source, s, credentials[i])); } finally { st.close(); } } return out; },
  async outcome(f) { try { return await f(); } catch (e) { return e.name; } },
};`;

test('werk en blobs gaan exact eenmaal over; race, crash na consumptie, lease en wachtende bron', async ({ harness: h }, info) => {
  test.setTimeout(600_000);
  const source = h.url.replace('127.0.0.1', 'localhost'), server = transfer.open(mkdtempSync('/private/tmp/offline-transfer-registry-'), transfer.keys());
  const acks = items.filter(i => i.ack).length, from = await h.open('source'), src = await prepare(from, source);
  await src.exposeFunction('items', () => items);
  const [download, made] = await Promise.all([src.waitForEvent('download'), src.evaluate(async ({ WORK, BLOB, CONTEXT, trust, counts }) => {
    const vault = await VaultCrypto.create(WORK.scope, 'Synthetische herstelzin voor overdracht van werk'), credential = { recovery: vault.recovery }; vault.session.lock();
    const list = await globalThis.items(), b = s => Uint8Array.from(atob(s), c => c.charCodeAt(0));
    const factory = async function*() { for (const r of list) yield { original: b(r.original), ack: r.ack && b(r.ack) }; };
    const frames = await WorkFrames.create(trust, CONTEXT), store = await PagesFixture.open(WORK);
    try {
      const planned = await frames.plan(WORK, counts, factory);
      await VaultPagesWriter.write({ source: store.source, append: store.append }, WORK, vault.header, credential, planned.inventory, frames.records(planned, factory));
    } finally { store.close(); }
    const blob = await PagesFixture.create(BLOB, 'Synthetische herstelzin voor blobs');
    const { bytes, sha256 } = await TransferProof.exportBundle('workspace-a', [WORK, BLOB]), url = URL.createObjectURL(new Blob([bytes]));
    const a = document.createElement('a'); a.href = url; a.download = 'werk.bin'; document.body.append(a); a.click(); a.remove();
    return { credentials: [credential, blob.credential], rootHash: blob.rootHash, sha256, bytes: bytes.length };
  }, { WORK, BLOB, CONTEXT, trust: proof.trust, counts: { itemCount: N, ackCount: acks } })]);
  const path = info.outputPath('werk.bin'); await download.saveAs(path); const bundle = readFileSync(path), text = bundle.toString('latin1');
  expect({ bytes: bundle.length, sha256: hash(bundle) }).toEqual({ bytes: made.bytes, sha256: made.sha256 });
  for (const secret of ['command-proof-v1', 'writer_a', items[0].original.slice(0, 40)]) expect(text.includes(secret), secret).toBe(false);
  await closeProcess(from);
  const now = Date.now(), ticket = server.issue({ tenant: 'tenant-a', actor: 'actor-a', source_origin: source, source_workspace: 'workspace-a',
    target_origin: h.url, target_installation: 'installation-b', manifest_sha256: made.sha256, generation: 2 }, now).toString();
  const expected = { tenant: 'tenant-a', actor: 'actor-a', target_installation: 'installation-b', manifest_sha256: made.sha256, generation: 2 };
  const leases = issuer(), access = { tenant: 'tenant-a', actor: 'actor-a', workspace: 'workspace-a', installation: 'installation-b', origin: h.url, scope_version: 1, challenge: 'ab'.repeat(32) };
  const lease = leases.issue(access, now, now, now + 10 * day), expiredLease = leases.issue(access, now - 20 * day, now - 20 * day, now - 15 * day);
  // Twee doelprofielen krijgen online de shell; daarna is de oude origin en elk netwerk weg.
  for (const name of ['target', 'target-2']) { const c = await h.open(name); await prepare(c, h.url); await closeProcess(c); }
  await h.stop(); const requests = h.requests.length, seen = new Map();
  const target = async name => {
    const context = await h.open(name, true), page = await context.newPage();
    await page.exposeFunction('bundleChunk', i => text.slice(i * 4194304, (i + 1) * 4194304));
    await page.exposeFunction('consume', (t, r) => { try { return server.consume(t, r, Date.now()).toString(); } catch (e) { return 'ERROR:' + e.code; } });
    await page.exposeFunction('compareWork', (first, got) => {
      assert.equal(first, seen.get(name) || 0); got.forEach((w, i) => assert.deepEqual(w, items[first + i])); seen.set(name, first + got.length);
    });
    await page.goto(h.url + '/orders' + SCOPE); await page.evaluate(STEPS); return { context, page };
  };
  const shared = { trust: server.trust, ticket, expected, sels: [WORK, BLOB], credentials: made.credentials, length: text.length };
  const stage = page => page.evaluate(async a => {
    const t = await TransferProof.ticket(a.trust, a.ticket, a.expected, Date.now());
    await TransferProof.stage(await steps.text(a.length), t.manifest_sha256, 'workspace-a'); return steps.verify(a.sels, a.credentials);
  }, shared);
  const consume = (page, importId) => page.evaluate(async ({ a, importId }) => {
    const t = await TransferProof.ticket(a.trust, a.ticket, a.expected, Date.now());
    return globalThis.consume(a.ticket, { target_installation: t.target_installation, target_origin: location.origin, import_id: importId, manifest_sha256: t.manifest_sha256 });
  }, { a: shared, importId });
  const [one, two] = [await target('target'), await target('target-2')], imports = [randomUUID(), randomUUID()];
  const staged = [await stage(one.page), await stage(two.page)];
  // Race: beide profielen vragen tegelijk consumptie met een eigen import-ID; precies één wint.
  const answers = await Promise.all([consume(one.page, imports[0]), consume(two.page, imports[1])]);
  expect(answers.filter(a => a.startsWith('ERROR:'))).toEqual(['ERROR:consumed']);
  const w = answers[0].startsWith('ERROR:') ? 1 : 0, winner = w ? 'target-2' : 'target', loser = [one, two][1 - w];
  const loserState = await loser.page.evaluate(async ({ a, text }) => ({ active: await TransferProof.active('tenant-a', 'actor-a'),
    confirmation: await steps.outcome(async () => TransferProof.confirmation(a.trust, text, await TransferProof.ticket(a.trust, a.ticket, a.expected, null), 'x')) }),
  { a: shared, text: answers[1 - w] });
  // Crash: het winnende browserproces stopt na consumptie en vóór activatie.
  await closeProcess([one, two][w].context); await closeProcess(loser.context);
  const resumed = await target(winner);
  const after = await resumed.page.evaluate(async ({ a, importId, lease, expiredLease, accessContext, now, leaseTrust, work, workContext }) => {
    const access = await AccessProof.create(leaseTrust, accessContext), t = await TransferProof.ticket(a.trust, a.ticket, a.expected, Date.now());
    const before = await TransferProof.active('tenant-a', 'actor-a');
    const restage = await steps.outcome(async () => TransferProof.stage(await steps.text(a.length), t.manifest_sha256, 'workspace-a'));
    const verified = await steps.verify(a.sels, a.credentials);
    const text = await globalThis.consume(a.ticket, { target_installation: t.target_installation, target_origin: location.origin, import_id: importId, manifest_sha256: t.manifest_sha256 });
    const c = await TransferProof.confirmation(a.trust, text, t, importId);
    const expired = await steps.outcome(() => TransferProof.activateWithLease(access, expiredLease, now, t, c, text));
    const stillInactive = await TransferProof.active('tenant-a', 'actor-a');
    const activated = [await TransferProof.activateWithLease(access, lease, now, t, c, text), await TransferProof.activateWithLease(access, lease, now, t, c, text)];
    // Oorspronkelijke opdracht- en ACK-bytes koud exact; iedere ACK opnieuw native geverifieerd.
    const st = await PagesFixture.open(a.sels[0]); let session, finished;
    try {
      const summary = await VaultPages.verify(st.source, a.sels[0], a.credentials[0]);
      session = await VaultCrypto.unwrap((await st.source.get('root', 0, summary.revision)).header, a.sels[0].scope, a.credentials[0]);
      const read = async i => session.decrypt((await st.source.get('record', i, summary.revision)).envelope, { kind: 'blob', id: 'pages-' + a.sels[0].collection + '-record-' + i, revision: 1, index: 0, total: 1, binding: null });
      const last = await read(summary.recordCount - 1), reader = await (await WorkFrames.create(work, workContext)).reader(a.sels[0], last); last.fill(0);
      const b64 = b => { let s = ''; for (let i = 0; i < b.length; i += 8192) s += String.fromCharCode(...b.subarray(i, i + 8192)); return btoa(s); };
      for (let i = 0, n = 0; i < reader.manifest.batchCount; i++) {
        const bytes = await read(i), got = await reader.next(bytes); bytes.fill(0);
        await globalThis.compareWork(n, got.map(x => ({ original: b64(x.original), ack: x.ack && b64(x.ack) }))); n += got.length;
      }
      finished = reader.finish();
    } finally { session?.lock(); st.close(); }
    return { before, restage, verified, sameConfirmation: text, expired, stillInactive, activated, finished, active: await TransferProof.active('tenant-a', 'actor-a') };
  }, { a: shared, leaseTrust: leases.trust, work: proof.trust, workContext: CONTEXT, importId: imports[w], lease, expiredLease, accessContext: access, now });
  expect(h.requests).toHaveLength(requests);
  // Bron wacht: zijn data blijft staan tot de voltooiing is geregistreerd.
  const sourceBefore = server.status(Buffer.from(ticket)).completed;
  const back = await (await h.open('source', true)).newPage(); await back.goto(source + '/orders' + SCOPE);
  const sourceCounts = await back.evaluate(async sels => Promise.all(sels.map(async s => { const st = await PagesFixture.open(s); try { return (await st.source.count()).count; } finally { st.close(); } })), [WORK, BLOB]);
  const done = server.complete(Buffer.from(ticket), imports[w]);
  expect(answers[w]).toBe(after.sameConfirmation);
  expect(staged[0]).toEqual(staged[1]); expect(after.verified).toEqual(staged[w]); expect(staged[0][1].rootHash).toBe(made.rootHash);
  expect(loserState).toEqual({ active: null, confirmation: 'TransferError' });
  expect(after).toMatchObject({ before: null, restage: 'TransferError', expired: 'TransferError', stillInactive: null, activated: ['activated', 'existing'],
    finished: { count: N, acks }, active: { import_id: imports[w] } });
  expect(seen.get(winner)).toBe(N); expect(sourceBefore).toBeNull(); expect(sourceCounts).toEqual([staged[0][0].revision, 260]);
  expect(server.status(Buffer.from(ticket)).completed).toEqual(done);
  console.info('TRANSFER E2E EVIDENCE ' + JSON.stringify({ engine: info.project.name, source, target: h.url, items: N, acks, bundle: { bytes: bundle.length, sha256: hash(bundle) },
    winner, staged: staged[w], finished: after.finished, requests: 0, exportHash: proof.evidence.exportHash,
    sources: Object.fromEntries(['transfer.js', 'transfer-e2e.spec.js', 'transfer-server.js', 'work-frames.js'].map(n => [n, hash(readFileSync(join(__dirname, n)))])) }));
});
