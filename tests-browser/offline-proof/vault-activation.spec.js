const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const { test, expect, prepare, closeProcess, SCOPE } = require('./harness');
const scope = { tenant: 'tenant-a', actor: 'actor-a', workspace: 'workspace-a' };
const oldPhrase = 'Oorspronkelijke exacte passphrase', newPhrase = 'Nieuwe exacte passphrase voor opslag';
const operation = 'b8fbec2e-3b3d-4c74-8114-4b25dd8946c6';
test.use({ assets: Object.fromEntries(['vault-crypto', 'vault-package', 'vault-store'].map(name =>
  [`/${name}.js`, readFileSync(join(__dirname, `${name}.js`), 'utf8')])) });
async function seed(page) {
  return page.evaluate(async ({ scope, oldPhrase, operation }) => {
    const made = await VaultCrypto.create(scope, oldPhrase), meta = { kind: 'operation', id: operation, revision: 1, index: 0, total: 1, binding: null };
    const archive = await VaultPackage.seal(made.session, made.header, [{ meta, links: [], bytes: new Uint8Array([12]) }]);
    made.session.lock(); const store = await VaultStore.open(scope); await store.saveInitial(archive, { recovery: made.recovery }); store.close();
    return { archive, recovery: made.recovery };
  }, { scope, oldPhrase, operation });
}
async function credentials(page, phrases, recovery) {
  return page.evaluate(async ({ scope, phrases, recovery }) => {
    const store = await VaultStore.open(scope), outcomes = [];
    for (const credential of [...phrases.map(passphrase => ({ passphrase })), { recovery }]) {
      try { const value = await store.restore(credential); outcomes.push({ operation: value.records[0].meta.id, bytes: [...value.records[0].bytes] }); }
      catch (error) { outcomes.push(error.name); }
    }
    store.close(); return outcomes;
  }, { scope, phrases, recovery });
}

test('abort na head-write bewaart koud de oude kluis; geslaagde head-only omschakeling bewaart koud de nieuwe', async ({ harness: h }) => {
  const context = await h.open(), page = await prepare(context, h.url), saved = await seed(page);
  const failed = await page.evaluate(async ({ scope, oldPhrase, newPhrase }) => {
    const store = await VaultStore.open(scope), before = JSON.stringify(await store.readEncrypted()), abort = new AbortController();
    const put = IDBObjectStore.prototype.put; let writes = 0;
    IDBObjectStore.prototype.put = function(...args) {
      const request = put.apply(this, args);
      if (this.name === 'heads') { writes++; request.onsuccess = () => abort.abort(); }
      return request;
    };
    let outcome; try { await store.rotate({ passphrase: oldPhrase }, newPhrase, 1, abort.signal); outcome = 'committed'; }
    catch (error) { outcome = error.name; } finally { IDBObjectStore.prototype.put = put; }
    const unchanged = before === JSON.stringify(await store.readEncrypted()); store.close(); return { writes, outcome, unchanged };
  }, { scope, oldPhrase, newPhrase });
  expect(failed).toEqual({ writes: 1, outcome: 'AbortError', unchanged: true });
  await closeProcess(context); await h.stop();
  const firstCold = await h.open('prepared', true), cold = await firstCold.newPage(); await cold.goto(h.url + SCOPE);
  const success = { operation, bytes: [12] };
  expect(await credentials(cold, [oldPhrase, newPhrase], saved.recovery)).toEqual([success, 'PackageError', success]);
  const rotated = await cold.evaluate(async ({ scope, oldPhrase, newPhrase }) => {
    const store = await VaultStore.open(scope), before = await store.readEncrypted(), writes = [];
    const originals = Object.fromEntries(['add', 'put', 'delete', 'clear'].map(name => [name, IDBObjectStore.prototype[name]]));
    for (const [name, original] of Object.entries(originals)) IDBObjectStore.prototype[name] = function(...args) {
      writes.push([this.name, name]); return original.apply(this, args);
    };
    let revision; try { revision = await store.rotate({ passphrase: oldPhrase }, newPhrase, 1); }
    finally { for (const [name, original] of Object.entries(originals)) IDBObjectStore.prototype[name] = original; }
    const after = await store.readEncrypted(); store.close();
    return { revision, writes, samePayload: JSON.stringify(before.archive.records) === JSON.stringify(after.archive.records) };
  }, { scope, oldPhrase, newPhrase });
  expect(rotated).toEqual({ revision: 2, writes: [['heads', 'put']], samePayload: true });
  await closeProcess(firstCold);
  const secondCold = await (await h.open('prepared', true)).newPage(); await secondCold.goto(h.url + SCOPE);
  expect(await credentials(secondCold, [newPhrase, oldPhrase], saved.recovery)).toEqual([success, 'PackageError', success]);
});

test('twee echte tabs op dezelfde revisie laten precies één nieuwe credential winnen', async ({ harness: h }) => {
  const context = await h.open(), first = await prepare(context, h.url), saved = await seed(first), second = await prepare(context, h.url);
  const phrases = [newPhrase + ' tab a', newPhrase + ' tab b'];
  for (const page of [first, second]) await page.evaluate(() => {
    const encrypt = crypto.subtle.encrypt.bind(crypto.subtle); let resume;
    const gate = new Promise(resolve => { resume = resolve; }); globalThis.releaseRotation = resume; globalThis.rotationReady = false;
    crypto.subtle.encrypt = async (...args) => { globalThis.rotationReady = true; await gate; return encrypt(...args); };
  });
  const running = [first, second].map((page, index) => page.evaluate(async ({ scope, oldPhrase, phrase }) => {
    const store = await VaultStore.open(scope);
    try { return { status: 'committed', revision: await store.rotate({ passphrase: oldPhrase }, phrase, 1) }; }
    catch (error) { return { status: error.name }; } finally { store.close(); }
  }, { scope, oldPhrase, phrase: phrases[index] }));
  await expect.poll(async () => Promise.all([first, second].map(page => page.evaluate(() => rotationReady)))).toEqual([true, true]);
  await Promise.all([first, second].map(page => page.evaluate(() => releaseRotation())));
  const outcomes = await Promise.all(running), winner = outcomes.findIndex(item => item.status === 'committed');
  expect(outcomes.filter(item => item.status === 'committed')).toEqual([{ status: 'committed', revision: 2 }]);
  expect(outcomes.filter(item => item.status !== 'committed')).toEqual([{ status: 'StoreConflictError' }]);
  const raw = await first.evaluate(async scope => { const store = await VaultStore.open(scope); const raw = await store.readEncrypted(); store.close(); return raw; }, scope);
  expect(raw.revision).toBe(2); expect(raw.archive.records).toEqual(saved.archive.records);
  await closeProcess(context); await h.stop();
  const cold = await (await h.open('prepared', true)).newPage(); await cold.goto(h.url + SCOPE);
  expect(await credentials(cold, [phrases[winner], phrases[1 - winner], oldPhrase], saved.recovery)).toEqual([
    { operation, bytes: [12] }, 'PackageError', 'PackageError', { operation, bytes: [12] },
  ]);
});

test('te late abort tijdens native committing wordt niet als teruggedraaide opslag gemeld', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url), saved = await seed(page);
  const actual = await page.evaluate(async ({ scope, oldPhrase, newPhrase }) => {
    const store = await VaultStore.open(scope), abort = new AbortController(), put = IDBObjectStore.prototype.put;
    IDBObjectStore.prototype.put = function(...args) {
      const request = put.apply(this, args);
      if (this.name === 'heads') { this.transaction.commit(); abort.abort(); }
      return request;
    };
    let result; try { result = await store.rotate({ passphrase: oldPhrase }, newPhrase, 1, abort.signal); }
    catch (error) { result = error.name; } finally { IDBObjectStore.prototype.put = put; }
    const raw = await store.readEncrypted(); store.close(); return { result, revision: raw.revision, aborted: abort.signal.aborted };
  }, { scope, oldPhrase, newPhrase });
  expect(actual).toEqual({ result: 2, revision: 2, aborted: true });
  expect(await credentials(page, [newPhrase, oldPhrase], saved.recovery)).toEqual([{ operation, bytes: [12] }, 'PackageError', { operation, bytes: [12] }]);
});

test('verkeerde revisie, credential en vooraf afgebroken rotatie behouden de volledige bestaande opslag', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url); await seed(page);
  const actual = await page.evaluate(async ({ scope, oldPhrase, newPhrase }) => {
    const store = await VaultStore.open(scope), before = JSON.stringify(await store.readEncrypted()), errors = [];
    for (const revision of [0, -1, 1.5, '1', Number.MAX_SAFE_INTEGER, 2]) {
      try { await store.rotate({ passphrase: oldPhrase }, newPhrase, revision); errors.push('committed'); }
      catch (error) { errors.push(error.name); }
    }
    try { await store.rotate({ passphrase: oldPhrase + ' ' }, newPhrase, 1); errors.push('committed'); }
    catch (error) { errors.push(error.name); }
    const abort = new AbortController(); abort.abort();
    try { await store.rotate({ passphrase: oldPhrase }, newPhrase, 1, abort.signal); errors.push('committed'); }
    catch (error) { errors.push(error.name); }
    const unchanged = before === JSON.stringify(await store.readEncrypted()); store.close(); return { errors, unchanged };
  }, { scope, oldPhrase, newPhrase });
  expect(actual).toEqual({ errors: [...new Array(6).fill('StoreConflictError'), 'PackageError', 'AbortError'], unchanged: true });
});

for (const field of ['count', 'version']) test(`gewijzigde head-${field} tijdens voorbereiding wordt niet overgenomen bij rotatie`, async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url); await seed(page);
  await page.evaluate(() => {
    const encrypt = crypto.subtle.encrypt.bind(crypto.subtle); let resume;
    const gate = new Promise(resolve => { resume = resolve; }); globalThis.releaseRotation = resume; globalThis.rotationReady = false;
    crypto.subtle.encrypt = async (...args) => { globalThis.rotationReady = true; await gate; return encrypt(...args); };
  });
  const rotating = page.evaluate(async ({ scope, oldPhrase, newPhrase }) => {
    const store = await VaultStore.open(scope);
    try { return await store.rotate({ passphrase: oldPhrase }, newPhrase, 1); }
    catch (error) { return error.name; } finally { store.close(); }
  }, { scope, oldPhrase, newPhrase });
  await expect.poll(() => page.evaluate(() => rotationReady)).toBe(true);
  const changed = await page.evaluate(async ({ scope, field }) => {
    globalThis.readRawHead = async mutation => new Promise((resolve, reject) => {
      const opening = indexedDB.open('offline-vault-proof-v1'); opening.onerror = () => reject(opening.error);
      opening.onsuccess = () => {
        const db = opening.result, tx = db.transaction('heads', mutation ? 'readwrite' : 'readonly'), heads = tx.objectStore('heads');
        const key = JSON.stringify([scope.tenant, scope.actor, scope.workspace]), request = heads.get(key); let result;
        request.onsuccess = () => {
          const head = request.result;
          if (mutation) { head[field] = field === 'count' ? 2 : 'changed-version'; heads.put(head, key); }
          result = JSON.stringify(head);
        };
        tx.oncomplete = () => { db.close(); resolve(result); }; tx.onabort = () => { db.close(); reject(tx.error); };
      };
    });
    return readRawHead(true);
  }, { scope, field });
  await page.evaluate(() => releaseRotation());
  expect(await rotating).toBe('StoreConflictError');
  expect(await page.evaluate(() => readRawHead(false))).toBe(changed);
});
