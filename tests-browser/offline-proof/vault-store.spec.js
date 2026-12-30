const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const { randomUUID, createHash } = require('node:crypto');
const { test, expect, prepare, closeProcess, SCOPE } = require('./harness');
const { png } = require('./document-fixture');
const scope = { tenant: 'tenant-a', actor: 'actor-a', workspace: 'workspace-a' };
const phrase = 'Een afzonderlijke exacte offline passphrase';
const operation = 'b8fbec2e-3b3d-4c74-8114-4b25dd8946c6', document = png(1048613, 81);
test.use({ assets: Object.fromEntries(['vault-crypto', 'vault-package', 'vault-store', 'vault-audit'].map(name =>
  [`/${name}.js`, readFileSync(join(__dirname, `${name}.js`), 'utf8')])) });

async function fixture(page, tenant = scope, canary = `canary-${randomUUID()}`) {
  return page.evaluate(async ({ scope, phrase, operation, base64, canary }) => {
    const made = await VaultCrypto.create(scope, phrase), bytes = Uint8Array.from(atob(base64), v => v.charCodeAt(0));
    const meta = (kind, id, index = 0, total = 1) => ({ kind, id, revision: 1, index, total, binding: null });
    const records = [{ meta: meta('operation', operation), bytes: new TextEncoder().encode(canary), links: ['document-a'] },
      ...[bytes.slice(0, 1048576), bytes.slice(1048576)].map((bytes, index) =>
        ({ meta: meta('blob', 'document-a', index, 2), bytes, links: [operation] }))];
    const archive = await VaultPackage.seal(made.session, made.header, records); made.session.lock();
    return { archive, recovery: made.recovery };
  }, { scope: tenant, phrase, operation, base64: document.toString('base64'), canary });
}
function capture(context) {
  const consoleMessages = [], requests = [];
  context.on('page', page => {
    page.on('console', message => consoleMessages.push(message.text()));
    page.on('pageerror', error => consoleMessages.push(error.message));
  });
  context.on('request', request => requests.push(request.allHeaders().then(headers =>
    ({ url: request.url(), headers, body: request.postData() }))));
  return async () => ({ consoleMessages, requests: await Promise.all(requests) });
}

test('versleutelde IDB overleeft koude start zonder canary, credential of CryptoKey in opslag', async ({ harness: h }) => {
  const context = await h.open(), captured = capture(context), page = await prepare(context, h.url);
  const canary = `canary-${randomUUID()}`, saved = await fixture(page, scope, canary), beforeRequests = h.requests.length;
  const initial = await page.evaluate(async ({ saved, scope, phrase, canary }) => {
    const store = await VaultStore.open(scope);
    const revision = await store.saveInitial(saved.archive, { passphrase: phrase });
    const encrypted = await store.readEncrypted(); store.close();
    return { revision, encrypted, leaks: await VaultAudit.scan([canary, phrase, saved.recovery]) };
  }, { saved, scope, phrase, canary });
  expect(initial).toEqual({ revision: 1, encrypted: { revision: 1, archive: saved.archive }, leaks: [] });
  expect(h.requests).toHaveLength(beforeRequests);
  await closeProcess(context); await h.stop();
  const coldContext = await h.open('prepared', true), coldCaptured = capture(coldContext), cold = await coldContext.newPage();
  await cold.goto(h.url + '/orders' + SCOPE);
  const restored = await cold.evaluate(async ({ scope, recovery }) => {
    const store = await VaultStore.open(scope), raw = await store.readEncrypted();
    const result = await store.restore({ recovery }); store.close();
    const blob = new Blob(result.records.slice(1).map(record => record.bytes), { type: 'image/png' });
    const bitmap = await createImageBitmap(blob); const width = bitmap.width; bitmap.close();
    const hash = [...new Uint8Array(await crypto.subtle.digest('SHA-256', await blob.arrayBuffer()))]
      .map(v => v.toString(16).padStart(2, '0')).join('');
    return { revision: raw.revision, operation: result.records[0].meta.id, text: new TextDecoder().decode(result.records[0].bytes),
      hash, width };
  }, { scope, recovery: saved.recovery });
  expect(restored).toEqual({ revision: 1, operation, text: canary, hash: createHash('sha256').update(document).digest('hex'), width: 1 });
  expect(await cold.evaluate(needles => VaultAudit.scan(needles), [canary, phrase, saved.recovery])).toEqual([]);
  for (const needle of [canary, phrase, saved.recovery]) {
    expect(JSON.stringify(await captured())).not.toContain(needle);
    expect(JSON.stringify(await coldCaptured())).not.toContain(needle);
  }
  expect(h.requests).toHaveLength(beforeRequests);
});

test('bestaand werk en andere scopes blijven behouden bij verkeerde of dubbele initialisatie', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url), saved = await fixture(page);
  const otherScope = { ...scope, tenant: 'tenant-b' }, other = await fixture(page, otherScope);
  const actual = await page.evaluate(async ({ saved, other, scope, otherScope }) => {
    const first = await VaultStore.open(scope), second = await VaultStore.open(otherScope);
    await first.saveInitial(saved.archive, { recovery: saved.recovery });
    await second.saveInitial(other.archive, { recovery: other.recovery });
    const before = JSON.stringify([await first.readEncrypted(), await second.readEncrypted()]), errors = [];
    for (const [store, archive, recovery] of [[first, saved.archive, '0'.repeat(64)], [first, other.archive, other.recovery],
      [second, saved.archive, saved.recovery], [first, saved.archive, saved.recovery]]) {
      try { await store.saveInitial(archive, { recovery }); errors.push('saved'); } catch (error) { errors.push(error.name); }
    }
    for (const key of ['actor', 'workspace']) {
      const third = await VaultStore.open({ ...scope, [key]: 'other' });
      try { await third.saveInitial(saved.archive, { recovery: saved.recovery }); errors.push('saved'); }
      catch (error) { errors.push(error.name); }
      if (await third.readEncrypted() !== null) errors.push('created'); third.close();
    }
    const unchanged = before === JSON.stringify([await first.readEncrypted(), await second.readEncrypted()]);
    const original = await first.restore({ recovery: saved.recovery }); first.close(); second.close();
    return { errors, unchanged, operation: original.records[0].meta.id };
  }, { saved, other, scope, otherScope });
  expect(actual).toEqual({ errors: ['PackageError', 'PackageError', 'PackageError', 'ConstraintError', 'PackageError', 'PackageError'], unchanged: true, operation });
});

test('late native ConstraintError commit niets en koude herlezing ziet geen halve kluis', async ({ harness: h }) => {
  const context = await h.open(), page = await prepare(context, h.url), saved = await fixture(page);
  const actual = await page.evaluate(async ({ saved, scope }) => {
    const store = await VaultStore.open(scope), original = IDBObjectStore.prototype.add; let writes = 0;
    IDBObjectStore.prototype.add = function(value, key) {
      if (this.name === 'payloads' && ++writes === 2) return original.call(this, value, [key[0], 0]);
      return original.call(this, value, key);
    };
    let error; try { await store.saveInitial(saved.archive, { recovery: saved.recovery }); error = 'saved'; }
    catch (failure) { error = failure.name; } finally { IDBObjectStore.prototype.add = original; }
    const snapshot = await store.readEncrypted(); store.close(); return { error, writes, snapshot };
  }, { saved, scope });
  expect(actual).toEqual({ error: 'ConstraintError', writes: 3, snapshot: null });
  await closeProcess(context); await h.stop();
  const cold = await (await h.open('prepared', true)).newPage(); await cold.goto(h.url + SCOPE);
  expect(await cold.evaluate(async scope => { const store = await VaultStore.open(scope); const result = await store.readEncrypted(); store.close(); return result; }, scope)).toBeNull();
});

test('mutatie tijdens verificatie verandert de opgeslagen kopie niet; corrupte bytes blijven bewaard', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url), saved = await fixture(page);
  const actual = await page.evaluate(async ({ saved, scope }) => {
    const original = JSON.stringify(saved.archive), store = await VaultStore.open(scope), credential = { recovery: saved.recovery };
    const saving = store.saveInitial(saved.archive, credential); saved.archive.records.pop(); credential.recovery = '0'.repeat(64);
    await saving;
    const unchanged = JSON.stringify((await store.readEncrypted()).archive) === original;
    await new Promise((resolve, reject) => {
      const opening = indexedDB.open('offline-vault-proof-v1'); opening.onerror = () => reject(opening.error);
      opening.onsuccess = () => {
        const db = opening.result, tx = db.transaction('payloads', 'readwrite'), rows = tx.objectStore('payloads');
        const key = [JSON.stringify([scope.tenant, scope.actor, scope.workspace]), 2], request = rows.get(key);
        request.onsuccess = () => { const row = request.result; row.envelope.ciphertext = '0'.repeat(row.envelope.ciphertext.length); rows.put(row, key); };
        tx.oncomplete = () => { db.close(); resolve(); }; tx.onabort = () => { db.close(); reject(tx.error); };
      };
    });
    const damaged = JSON.stringify(await store.readEncrypted()); let error;
    try { await store.restore({ recovery: saved.recovery }); error = 'released'; } catch (failure) { error = failure.name; }
    const preserved = damaged === JSON.stringify(await store.readEncrypted()); store.close(); return { unchanged, error, preserved };
  }, { saved, scope });
  expect(actual).toEqual({ unchanged: true, error: 'PackageError', preserved: true });
});

test('canaryaudit detecteert bewust geplaatste plaintext en een native niet-exporteerbare CryptoKey', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url), canary = `canary-${randomUUID()}`;
  const result = await page.evaluate(async canary => {
    const key = await crypto.subtle.generateKey({ name: 'AES-GCM', length: 256 }, false, ['encrypt']);
    const binaryCanary = canary + '-binary', cyclic = {}; cyclic.self = cyclic;
    await new Promise((resolve, reject) => {
      const request = indexedDB.open('audit-positive-control', 1);
      request.onupgradeneeded = () => request.result.createObjectStore('probe');
      request.onsuccess = () => {
        const db = request.result, tx = db.transaction('probe', 'readwrite'), store = tx.objectStore('probe');
        store.put({ key, text: canary, binary: new TextEncoder().encode(binaryCanary), cyclic }, canary);
        tx.oncomplete = () => { db.close(); resolve(); }; tx.onabort = () => { db.close(); reject(tx.error); };
      }; request.onerror = () => reject(request.error);
    });
    localStorage.setItem('audit', canary); sessionStorage.setItem('audit', canary);
    const cache = await caches.open('audit-positive');
    await cache.put('/audit/' + canary, new Response(canary, { headers: { 'x-audit': canary } }));
    return { all: await VaultAudit.scan([canary]), binaryOnly: await VaultAudit.scan([binaryCanary]) };
  }, canary);
  expect(result.all).toEqual(expect.arrayContaining(['idb:plaintext', 'idb:CryptoKey', 'cache:plaintext', 'localStorage:plaintext', 'sessionStorage:plaintext']));
  expect(result.binaryOnly).toEqual(['idb:CryptoKey', 'idb:plaintext']);
});
