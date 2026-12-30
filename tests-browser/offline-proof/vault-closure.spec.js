const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const { randomUUID, createHash } = require('node:crypto');
const { crc32 } = require('node:zlib');
const { test, expect, prepare, closeProcess, SCOPE } = require('./harness');
const { png } = require('./document-fixture');
const scope = { tenant: 'tenant-a', actor: 'actor-a', workspace: 'workspace-a' };
const phrase = 'Een exacte synthetische passphrase voor closure';
test.use({ assets: Object.fromEntries(['vault-crypto', 'vault-package', 'vault-store', 'vault-audit', 'vault-lifecycle'].map(name =>
  [`/${name}.js`, readFileSync(join(__dirname, `${name}.js`), 'utf8')])) });
function content(actor = scope.actor) {
  const kinds = ['base', 'overlay', 'search', 'pending', 'ack'], ids = Object.fromEntries(kinds.map(kind => [kind, randomUUID()]));
  const canaries = Object.fromEntries([...kinds, 'document'].map(kind => [kind, `${kind}-canary-${randomUUID()}`]));
  const text = Buffer.from('proof\0' + canaries.document), type = Buffer.from('tEXt'), size = Buffer.alloc(4), crc = Buffer.alloc(4);
  size.writeUInt32BE(text.length); crc.writeUInt32BE(crc32(Buffer.concat([type, text])));
  const original = png(65536), document = Buffer.concat([original.subarray(0, -12), size, type, text, crc, original.subarray(-12)]);
  const data = [
    { kind: 'base', objectId: 'order-a', customer: canaries.base, quantity: 10 },
    { kind: 'overlay', objectId: 'order-a', quantity: 12, note: canaries.overlay },
    { kind: 'search', objectId: 'order-a', text: canaries.search },
    { kind: 'pending', operationUUID: ids.pending, originalActor: actor, quantity: 12, note: canaries.pending },
    { kind: 'ack-fixture', operationUUID: ids.pending, verified: false, note: canaries.ack },
  ];
  const links = [[ids.overlay], [ids.base], [ids.base], [ids.base, ids.overlay], [ids.pending]];
  return { ids, data, links, canaries, document };
}
async function fixture(page, input, tenant = scope) {
  return page.evaluate(async ({ scope, phrase, ids, data, links, document }) => {
    const made = await VaultCrypto.create(scope, phrase), meta = (kind, id) => ({ kind, id, revision: 1, index: 0, total: 1, binding: null });
    const records = data.map((row, index) => ({ meta: meta('operation', Object.values(ids)[index]),
      bytes: new TextEncoder().encode(JSON.stringify(row)), links: links[index] }));
    records.push({ meta: meta('blob', 'document-a'), bytes: Uint8Array.from(atob(document), v => v.charCodeAt(0)), links: [ids.base] });
    const archive = await VaultPackage.seal(made.session, made.header, records); made.session.lock();
    return { archive, recovery: made.recovery };
  }, { scope: tenant, phrase, ids: input.ids, data: input.data, links: input.links, document: input.document.toString('base64') });
}
function capture(context) {
  const messages = [], requests = [];
  context.on('page', page => { page.on('console', value => messages.push(value.text())); page.on('pageerror', error => messages.push(error.message)); });
  context.on('request', request => requests.push(request.allHeaders().then(headers => ({ url: request.url(), headers, body: request.postData() }))));
  return async () => JSON.stringify({ messages, requests: await Promise.all(requests) });
}

test('herstel in leeg tweede profiel wordt duurzaam en werkt koud uitsluitend uit doel-IDB met alle inhoudscanaries', async ({ harness: h }) => {
  const source = await h.open('source'), sourceLog = capture(source), page = await prepare(source, h.url), input = content();
  const saved = await fixture(page, input), needles = [...Object.values(input.canaries), phrase, saved.recovery];
  const sourceAudit = await page.evaluate(async ({ saved, scope, needles }) => {
    const store = await VaultStore.open(scope); await store.saveInitial(saved.archive, { recovery: saved.recovery });
    const lifecycle = VaultLifecycle.create(() => {}); lifecycle.select(scope);
    await lifecycle.unlock(saved.archive, { recovery: saved.recovery }); lifecycle.lock(); store.close();
    return VaultAudit.scan(needles);
  }, { saved, scope, needles });
  expect(sourceAudit).toEqual([]); await closeProcess(source);
  const target = await h.open('target'), targetLog = capture(target), targetPage = await prepare(target, h.url);
  const beforeRequests = h.requests.length;
  const initial = await targetPage.evaluate(async ({ saved, scope }) => {
    const store = await VaultStore.open(scope), before = await store.readEncrypted();
    const revision = await store.saveInitial(saved.archive, { recovery: saved.recovery }); store.close(); return { before, revision };
  }, { saved, scope });
  expect(initial).toEqual({ before: null, revision: 1 });
  expect(await targetPage.evaluate(needles => VaultAudit.scan(needles), needles)).toEqual([]);
  await closeProcess(target); await h.stop();
  const coldContext = await h.open('target', true), coldLog = capture(coldContext), cold = await coldContext.newPage();
  await cold.goto(h.url + '/orders' + SCOPE);
  const restored = await cold.evaluate(async ({ scope, recovery }) => {
    const store = await VaultStore.open(scope), raw = await store.readEncrypted(), lifecycle = VaultLifecycle.create(() => {});
    lifecycle.select(scope); let locked;
    try { lifecycle.read(raw.archive.records[0].meta.id); locked = false; } catch { locked = true; }
    await lifecycle.unlock(raw.archive, { recovery });
    const data = raw.archive.records.filter(row => row.meta.kind === 'operation').map(row =>
      JSON.parse(new TextDecoder().decode(lifecycle.read(row.meta.id))));
    const bytes = lifecycle.read('document-a'), digest = [...new Uint8Array(await crypto.subtle.digest('SHA-256', bytes))]
      .map(value => value.toString(16).padStart(2, '0')).join('');
    const bitmap = await createImageBitmap(new Blob([bytes], { type: 'image/png' })), width = bitmap.width; bitmap.close();
    lifecycle.lock(); const wiped = bytes.every(value => value === 0); store.close();
    return { locked, wiped, data, digest, width };
  }, { scope, recovery: saved.recovery });
  expect(restored).toEqual({ locked: true, wiped: true, data: input.data, digest: createHash('sha256').update(input.document).digest('hex'), width: 1 });
  expect(await cold.evaluate(needles => VaultAudit.scan(needles), needles)).toEqual([]);
  expect(h.requests).toHaveLength(beforeRequests);
  for (const log of [await sourceLog(), await targetLog(), await coldLog()]) for (const needle of needles) expect(log).not.toContain(needle);
});

test('gebruikerwissel wist A-buffers en scherm, stopt lopend A-resultaat en behoudt B en alle ciphertexts', async ({ harness: h }) => {
  const context = await h.open(), logs = capture(context), page = await prepare(context, h.url);
  const inputA = content(), scopeB = { ...scope, actor: 'actor-b' }, inputB = content(scopeB.actor);
  const savedA = await fixture(page, inputA), savedB = await fixture(page, inputB, scopeB);
  const needles = [...Object.values(inputA.canaries), ...Object.values(inputB.canaries), phrase, savedA.recovery, savedB.recovery];
  const result = await page.evaluate(async ({ savedA, savedB, scope, scopeB, idA, idB, needles }) => {
    const first = await VaultStore.open(scope), second = await VaultStore.open(scopeB);
    await first.saveInitial(savedA.archive, { recovery: savedA.recovery }); await second.saveInitial(savedB.archive, { recovery: savedB.recovery });
    const before = JSON.stringify([await first.readEncrypted(), await second.readEncrypted()]);
    const view = document.createElement('output'); document.body.append(view);
    const lifecycle = VaultLifecycle.create(() => { view.textContent = ''; }); lifecycle.select(scope);
    await lifecycle.unlock(savedA.archive, { recovery: savedA.recovery }); const heldA = lifecycle.read(idA);
    view.textContent = new TextDecoder().decode(heldA); const showedA = view.textContent.length > 0;
    lifecycle.select(scopeB); const cleared = view.textContent === '', wipedA = heldA.every(value => value === 0);
    let wrongScope; try { await lifecycle.unlock(savedA.archive, { recovery: savedA.recovery }); wrongScope = 'released'; }
    catch (error) { wrongScope = error.name; }
    lifecycle.select(scope); let signal, resume, calls = 0;
    const started = new Promise(resolve => { signal = resolve; }), barrier = new Promise(resolve => { resume = resolve; });
    const decrypt = crypto.subtle.decrypt.bind(crypto.subtle);
    crypto.subtle.decrypt = async (...args) => { if (++calls === 2) { signal(); await barrier; } return decrypt(...args); };
    const openingA = lifecycle.unlock(savedA.archive, { recovery: savedA.recovery }).then(() => 'released', error => error.name);
    await started; lifecycle.select(scopeB); await lifecycle.unlock(savedB.archive, { recovery: savedB.recovery });
    const heldB = lifecycle.read(idB); view.textContent = new TextDecoder().decode(heldB);
    resume(); const lateA = await openingA; crypto.subtle.decrypt = decrypt;
    const current = JSON.parse(new TextDecoder().decode(lifecycle.read(idB))), viewStillB = view.textContent === JSON.stringify(current);
    lifecycle.lock(); const wipedB = heldB.every(value => value === 0), finalClear = view.textContent === '';
    const preserved = before === JSON.stringify([await first.readEncrypted(), await second.readEncrypted()]); first.close(); second.close();
    return { showedA, cleared, wipedA, wrongScope, lateA, current, viewStillB, wipedB, finalClear, preserved, leaks: await VaultAudit.scan(needles) };
  }, { savedA, savedB, scope, scopeB, idA: inputA.ids.pending, idB: inputB.ids.pending, needles });
  expect(result).toEqual({ showedA: true, cleared: true, wipedA: true, wrongScope: 'VaultLockedError', lateA: 'VaultLockedError',
    current: inputB.data[3], viewStillB: true, wipedB: true, finalClear: true, preserved: true, leaks: [] });
  for (const needle of needles) expect(await logs()).not.toContain(needle);
});

test('niet-clonebare ontgrendelinvoer laat eerder vrijgegeven buffers en scherm niet open', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url), input = content(), saved = await fixture(page, input);
  const result = await page.evaluate(async ({ saved, scope, id }) => {
    let screen = ''; const lifecycle = VaultLifecycle.create(() => { screen = ''; }); lifecycle.select(scope); const results = [];
    for (const field of ['archive', 'credential']) {
      await lifecycle.unlock(saved.archive, { recovery: saved.recovery }); const bytes = lifecycle.read(id); screen = 'open';
      const archive = field === 'archive' ? { invalid: () => {} } : saved.archive;
      const credential = field === 'credential' ? { invalid: () => {} } : { recovery: saved.recovery };
      let error; try { await lifecycle.unlock(archive, credential); error = 'released'; } catch (failure) { error = failure.name; }
      let closed; try { lifecycle.read(id); closed = false; } catch { closed = true; }
      results.push({ error, closed, wiped: bytes.every(value => value === 0), screen });
    }
    return results;
  }, { saved, scope, id: input.ids.pending });
  expect(result).toEqual(new Array(2).fill({ error: 'DataCloneError', closed: true, wiped: true, screen: '' }));
});
