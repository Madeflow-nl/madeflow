// Originoverdracht op twee loopbackorigins (localhost als bron, 127.0.0.1 als doel), eigen profielen.
const { readFileSync, mkdtempSync } = require('node:fs');
const { join } = require('node:path');
const { createHash, randomUUID } = require('node:crypto');
const { test, expect, prepare, closeProcess } = require('./harness');
const transfer = require('./transfer-server');
test.use({ assets: Object.fromEntries(['vault-crypto', 'vault-pages', 'pages-fixture', 'transfer'].map(n => ['/' + n + '.js', readFileSync(join(__dirname, n + '.js'), 'utf8')])) });
const scope = { tenant: 'tenant-a', actor: 'actor-a', workspace: 'workspace-a' };
const selections = [109, 110].map(n => ({ scope, collection: '00000000-0000-4000-8000-000000000' + n, generation: 1 }));
const now = Date.now(), hash = b => createHash('sha256').update(b).digest('hex');

test('alleen een geldig ticket voor dit doel opent staging; consumptie, activatie en voltooiing exact eenmaal', async ({ harness: h }, info) => {
  test.setTimeout(240_000);
  const source = h.url.replace('127.0.0.1', 'localhost'), registry = mkdtempSync('/private/tmp/offline-transfer-registry-');
  const server = transfer.open(registry, transfer.keys());
  // Bron (eigen profiel en origin): twee versleutelde collecties, echte download als bundel.
  const from = await h.open('source'), sourcePage = await prepare(from, source);
  const made = await sourcePage.evaluate(async sels => Promise.all(sels.map(s => PagesFixture.create(s, 'Synthetische herstelzin voor overdracht'))), selections);
  const [download, exported] = await Promise.all([sourcePage.waitForEvent('download'), sourcePage.evaluate(async sels => {
    const { bytes, sha256 } = await TransferProof.exportBundle('workspace-a', sels), url = URL.createObjectURL(new Blob([bytes]));
    const a = document.createElement('a'); a.href = url; a.download = 'overdracht.bin'; document.body.append(a); a.click(); a.remove();
    return { bytes: bytes.length, sha256, origin: location.origin };
  }, selections)]);
  const path = info.outputPath('overdracht.bin'); await download.saveAs(path); const bundle = readFileSync(path);
  expect({ bytes: bundle.length, sha256: hash(bundle), origin: exported.origin }).toEqual({ bytes: exported.bytes, sha256: exported.sha256, origin: source });
  expect(bundle.includes(Buffer.from(await sourcePage.evaluate(() => PagesFixture.canary)))).toBe(false);
  await closeProcess(from);
  // Doel: andere origin en profiel; Node is het onlinekanaal naar de proefserver.
  const context = { tenant: 'tenant-a', actor: 'actor-a', source_origin: source, source_workspace: 'workspace-a',
    target_origin: h.url, target_installation: 'installation-b', manifest_sha256: exported.sha256, generation: 2 };
  const good = server.issue(context, now).toString();
  const wrong = { tenant: server.issue({ ...context, tenant: 'tenant-b' }, now).toString(),
    origin: server.issue({ ...context, target_origin: 'http://127.0.0.1:1' }, now).toString(),
    expired: server.issue(context, now - transfer.TTL).toString(), forged: good.replace('installation-b', 'installation-c'),
    manifest: server.issue({ ...context, manifest_sha256: 'cd'.repeat(32) }, now).toString() };
  const to = await h.open('target'), page = await prepare(to, h.url), text = bundle.toString('latin1');
  await page.exposeFunction('bundleChunk', i => text.slice(i * 4194304, (i + 1) * 4194304));
  await page.exposeFunction('consume', (ticketText, request) => {
    try { return server.consume(ticketText, request, Date.now()).toString(); } catch (e) { return 'ERROR:' + e.code; }
  });
  const imports = [randomUUID(), randomUUID()];
  const result = await page.evaluate(async ({ trust, good, wrong, expected, imports, made, sels, length }) => {
    let text = ''; for (let i = 0; text.length < length; i++) text += await globalThis.bundleChunk(i);
    const outcome = async f => { try { await f(); return 'ACCEPTED'; } catch (e) { return e.name; } };
    const counts = async () => Promise.all(sels.map(async s => { const st = await PagesFixture.open(s); try { return (await st.source.count()).count; } finally { st.close(); } }));
    const refused = {};
    for (const [name, t] of Object.entries(wrong)) refused[name] = await outcome(() => TransferProof.ticket(trust, t, expected, Date.now()));
    refused.confirmationAsTicket = 'pending';
    const t = await TransferProof.ticket(trust, good, expected, Date.now());
    refused.badManifest = await outcome(() => TransferProof.stage(text, 'cd'.repeat(32), 'workspace-a'));
    refused.otherWorkspace = await outcome(() => TransferProof.stage(text, t.manifest_sha256, 'workspace-x'));
    const emptyAfterRefusals = await counts();
    const before = await TransferProof.active('tenant-a', 'actor-a');
    await TransferProof.stage(text, t.manifest_sha256, 'workspace-a');
    refused.secondStage = await outcome(() => TransferProof.stage(text, t.manifest_sha256, 'workspace-a'));
    const summaries = [];
    for (const [i, s] of sels.entries()) { const st = await PagesFixture.open(s); try { summaries.push(await VaultPages.verify(st.source, s, made[i].credential)); } finally { st.close(); } }
    refused.wrongCredential = await outcome(async () => { const st = await PagesFixture.open(sels[0]); try { await VaultPages.verify(st.source, sels[0], made[1].credential); } finally { st.close(); } });
    const request = id => ({ target_installation: 'installation-b', target_origin: location.origin, import_id: id, manifest_sha256: t.manifest_sha256 });
    const first = await globalThis.consume(good, request(imports[0])), lost = await globalThis.consume(good, request(imports[0]));
    const other = await globalThis.consume(good, request(imports[1]));
    const c = await TransferProof.confirmation(trust, first, t, imports[0]);
    refused.confirmationAsTicket = await outcome(() => TransferProof.ticket(trust, first, expected, Date.now()));
    refused.confirmationOtherImport = await outcome(() => TransferProof.confirmation(trust, first, t, imports[1]));
    const activated = [await TransferProof.activate(t, c, first), await TransferProof.activate(t, c, first)];
    refused.otherActivation = await outcome(() => TransferProof.activate({ ...t, ticket_id: crypto.randomUUID() }, c, first));
    return { refused, emptyAfterRefusals, before, summaries, sameConfirmation: first === lost, other, activated,
      active: await TransferProof.active('tenant-a', 'actor-a'), counts: await counts(), origin: location.origin };
  }, { trust: server.trust, good, wrong, expected: { ...context, generation: 2 }, imports, made, sels: selections, length: text.length });
  expect(result.refused).toEqual({ tenant: 'TransferError', origin: 'TransferError', expired: 'TransferError', forged: 'TransferError',
    manifest: 'TransferError', confirmationAsTicket: 'TransferError', badManifest: 'TransferError', otherWorkspace: 'TransferError',
    secondStage: 'TransferError', wrongCredential: 'PagesError', confirmationOtherImport: 'TransferError', otherActivation: 'TransferError' });
  expect(result.emptyAfterRefusals).toEqual([0, 0]); expect(result.before).toBeNull(); expect(result.origin).not.toBe(source);
  result.summaries.forEach((s, i) => expect(s).toMatchObject({ recordCount: 257, rootHash: made[i].rootHash }));
  expect(result.sameConfirmation).toBe(true); expect(result.other).toBe('ERROR:consumed');
  expect(result.activated).toEqual(['activated', 'existing']); expect(result.active).toMatchObject({ import_id: imports[0] });
  expect(result.counts).toEqual([260, 260]);
  const done = server.complete(Buffer.from(good), imports[0]);
  expect(server.status(Buffer.from(good)).completed).toEqual(done);
  console.info('TRANSFER BROWSER EVIDENCE ' + JSON.stringify({ engine: info.project.name, source, target: result.origin, bundle: { bytes: bundle.length, sha256: hash(bundle) },
    refused: result.refused, activated: result.activated, summaries: result.summaries, completed: true,
    sources: Object.fromEntries(['transfer.js', 'transfer.spec.js', 'transfer-server.js'].map(n => [n, hash(readFileSync(join(__dirname, n)))])) }));
});
