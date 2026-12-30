const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const { createHash } = require('node:crypto');
const { test, expect, prepare, closeProcess, SCOPE } = require('./harness');
const scope = { tenant: 'tenant-a', actor: 'actor-a', workspace: 'workspace-a' };
const bytes = Buffer.alloc(1024 * 1024 + 37, 73);
const sha = value => createHash('sha256').update(value).digest('hex');
const manifest = { id: 'document-a', mime: 'application/octet-stream', bytes: bytes.length,
  hash: sha(bytes), parts: [sha(bytes.subarray(0, 1024 * 1024)), sha(bytes.subarray(1024 * 1024))] };
test.use({ assets: { '/storage.js': readFileSync(join(__dirname, 'storage.js'), 'utf8') } });

async function setup(page) {
  await page.evaluate(async ({ scope, manifest }) => {
    window.store = await ProofStore.open(scope);
    await store.begin('base-a', 1, 1);
    await store.append('base-a', [{ id: 'order-a', data: { quantity: 10 } }]);
    await store.seal('base-a');
    await store.activate('base-a', null);
    await store.edit('order-a', 'base-a', 0, 'operation-a', { quantity: 12 });
    await store.begin('base-b', 2, 1, [manifest]);
    await store.append('base-b', [{ id: 'order-a', data: { quantity: 11 } }]);
  }, { scope, manifest });
}

async function put(page, index, byte = 73) {
  await page.evaluate(async ({ index, byte }) => {
    const bytes = new Uint8Array(index === 0 ? 1024 * 1024 : 37).fill(byte);
    await store.writeChunk('base-b', 'document-a', index, bytes);
  }, { index, byte });
}

test('alleen metadata en een deelbestand activeren geen nieuwe basis', async ({ harness: h }) => {
  const context = await h.open();
  const page = await prepare(context, h.url);
  await setup(page);
  await expect(page.evaluate(() => store.seal('base-b'))).rejects.toThrow('Onvolledig document');
  await put(page, 0);
  await expect(page.evaluate(() => store.seal('base-b'))).rejects.toThrow('Onvolledig document');
  await expect(page.evaluate(() => store.activate('base-b', 'base-a'))).rejects.toThrow('Ongeldige activatie');
  const before = await page.evaluate(() => store.pending());
  await closeProcess(context);
  await h.stop();
  const reopened = await h.open('prepared', true);
  const cold = await reopened.newPage();
  await cold.goto(h.url + '/orders' + SCOPE);
  await cold.evaluate(async scope => { window.store = await ProofStore.open(scope); }, scope);
  expect(await cold.evaluate(() => store.read('order-a'))).toEqual({
    generation: 'base-a', cursor: 1, base: { quantity: 10 }, value: { quantity: 12 }, localRevision: 1,
  });
  expect(await cold.evaluate(() => store.pending())).toEqual(before);
  await put(cold, 1);
  await cold.evaluate(async () => { await store.seal('base-b'); await store.activate('base-b', 'base-a'); });
  expect(await cold.evaluate(async () => {
    const blob = await store.readDocument('document-a');
    const digest = await crypto.subtle.digest('SHA-256', await blob.arrayBuffer());
    return { bytes: blob.size, mime: blob.type,
      hash: [...new Uint8Array(digest)].map(b => b.toString(16).padStart(2, '0')).join('') };
  })).toEqual({ bytes: manifest.bytes, mime: manifest.mime, hash: manifest.hash });
  expect(await cold.evaluate(() => store.ready())).toBe(true);
  expect(await cold.evaluate(() => store.pending())).toEqual(before);
  await closeProcess(reopened);
  const complete = await (await h.open('prepared', true)).newPage();
  await complete.goto(h.url + '/klanten' + SCOPE);
  expect(await complete.evaluate(async scope => {
    const db = await ProofStore.open(scope);
    const data = new Uint8Array(await (await db.readDocument('document-a')).arrayBuffer());
    const result = { length: data.length, allBytesCorrect: data.every(byte => byte === 73),
      ready: await db.ready(), pending: await db.pending() };
    db.close();
    return result;
  }, scope)).toEqual({ length: manifest.bytes, allBytesCorrect: true, ready: true, pending: before });
});

test('verkeerde bytes en documentidentiteiten laten bewaard werk intact', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url);
  await setup(page);
  await expect(put(page, 0, 74)).rejects.toThrow('Beschadigd documentdeel');
  await expect(page.evaluate(() => store.writeChunk('base-b', 'missing', 0, new Uint8Array(1))))
    .rejects.toThrow('Onbekend document');
  await expect(page.evaluate(() => store.writeChunk('base-b', 'document-a', 2, new Uint8Array(1))))
    .rejects.toThrow('Ongeldig documentdeel');
  await put(page, 0);
  await put(page, 0);
  await expect(put(page, 0, 74)).rejects.toThrow('Beschadigd documentdeel');
  await put(page, 1);
  await page.evaluate(async () => { await store.seal('base-b'); await store.activate('base-b', 'base-a'); });
  await expect(put(page, 1)).rejects.toThrow('Basis is niet schrijfbaar');
  expect(await page.evaluate(() => store.read('order-a'))).toMatchObject({
    generation: 'base-b', cursor: 2, base: { quantity: 11 }, value: { quantity: 12 }, localRevision: 1,
  });
  for (const different of [ { tenant: 'tenant-b' }, { actor: 'actor-b' }, { workspace: 'workspace-b' } ]) {
    expect(await page.evaluate(async scope => {
      const other = await ProofStore.open(scope);
      try { return { ready: await other.ready(), pending: await other.pending() }; }
      finally { other.close(); }
    }, { ...scope, ...different })).toEqual({ ready: false, pending: [] });
    await expect(page.evaluate(async scope => {
      const other = await ProofStore.open(scope);
      try { await other.readDocument('document-a'); } finally { other.close(); }
    }, { ...scope, ...different })).rejects.toThrow('Geen actieve basis');
    const otherBytes = Buffer.alloc(bytes.length, 75);
    const otherManifest = { ...manifest, hash: sha(otherBytes),
      parts: [sha(otherBytes.subarray(0, 1024 * 1024)), sha(otherBytes.subarray(1024 * 1024))] };
    expect(await page.evaluate(async ({ scope, manifest }) => {
      const other = await ProofStore.open(scope);
      try {
        await other.begin('base-b', 2, 0, [manifest]);
        await other.writeChunk('base-b', 'document-a', 0, new Uint8Array(1024 * 1024).fill(75));
        await other.writeChunk('base-b', 'document-a', 1, new Uint8Array(37).fill(75));
        await other.seal('base-b');
        await other.activate('base-b', null);
        const blob = await other.readDocument('document-a');
        return { length: blob.size, different: new Uint8Array(await blob.arrayBuffer()).every(b => b === 75) };
      } finally { other.close(); }
    }, { scope: { ...scope, ...different }, manifest: otherManifest })).toEqual({ length: bytes.length, different: true });
  }
  expect(await page.evaluate(async () => new Uint8Array(await (await store.readDocument('document-a'))
    .arrayBuffer()).every(b => b === 73))).toBe(true);
});

for (const fault of ['delete', 'corrupt', 'before-activation']) test(`${fault} van opgeslagen bytes blokkeert gereedheid`, async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url);
  await setup(page);
  await put(page, 0);
  await put(page, 1);
  await page.evaluate(async fault => {
    await store.seal('base-b');
    if (fault !== 'before-activation') await store.activate('base-b', 'base-a');
  }, fault);
  const pending = await page.evaluate(() => store.pending());
  await page.evaluate(async ({ scope, fault }) => {
    const db = await new Promise((resolve, reject) => {
      const request = indexedDB.open('offline-storage-proof-v1');
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error);
    });
    await new Promise((resolve, reject) => {
      const tx = db.transaction('chunks', 'readwrite');
      const key = [JSON.stringify([scope.tenant, scope.actor, scope.workspace]), 'base-b', 'document-a', 1];
      if (fault === 'delete') tx.objectStore('chunks').delete(key);
      else tx.objectStore('chunks').put(new Uint8Array(37).fill(74), key);
      tx.oncomplete = resolve;
      tx.onabort = () => reject(tx.error);
    });
    db.close();
  }, { scope, fault });
  if (fault === 'before-activation') {
    await expect(page.evaluate(() => store.activate('base-b', 'base-a'))).rejects.toThrow('Beschadigd documentdeel');
    expect(await page.evaluate(() => store.read('order-a'))).toMatchObject({ generation: 'base-a', cursor: 1, value: { quantity: 12 } });
  } else {
    expect(await page.evaluate(() => store.ready())).toBe(false);
    await expect(page.evaluate(() => store.readDocument('document-a'))).rejects.toThrow();
  }
  expect(await page.evaluate(() => store.pending())).toEqual(pending);
});

test('een onjuist totaalhash en ongeldig manifest worden geweigerd', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url);
  await page.evaluate(async scope => { window.store = await ProofStore.open(scope); }, scope);
  await expect(page.evaluate(manifest => store.begin('bad', 1, 0, [manifest]), { ...manifest, bytes: 0 }))
    .rejects.toThrow('Ongeldig documentmanifest');
  await page.evaluate(manifest => store.begin('base-b', 1, 0, [manifest]), { ...manifest, hash: '0'.repeat(64) });
  await put(page, 0);
  await put(page, 1);
  await expect(page.evaluate(() => store.seal('base-b'))).rejects.toThrow('Beschadigd document');
  expect(await page.evaluate(() => store.ready())).toBe(false);
  expect(await page.evaluate(() => store.read('order-a'))).toBeNull();
});

test('een gelijktijdige write tijdens hashcontrole blokkeert de verouderde seal', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url);
  await setup(page);
  await put(page, 0);
  await put(page, 1);
  expect(await page.evaluate(async () => {
    const original = crypto.subtle.digest.bind(crypto.subtle);
    let signal, resume, first = true;
    const hashing = new Promise(resolve => { signal = resolve; });
    const release = new Promise(resolve => { resume = resolve; });
    crypto.subtle.digest = async (...args) => {
      if (first) { first = false; signal(); await release; }
      return original(...args);
    };
    try {
      const sealing = store.seal('base-b').then(() => 'unexpected-success', error => error.message);
      await hashing;
      await store.writeChunk('base-b', 'document-a', 1, new Uint8Array(37).fill(73));
      resume();
      return await sealing;
    } finally { resume(); crypto.subtle.digest = original; }
  })).toBe('Basis gewijzigd tijdens controle');
  await expect(page.evaluate(() => store.activate('base-b', 'base-a'))).rejects.toThrow('Ongeldige activatie');
  await page.evaluate(() => store.seal('base-b'));
  await page.evaluate(() => store.activate('base-b', 'base-a'));
  expect(await page.evaluate(() => store.ready())).toBe(true);
});

test('wijziging van de aanroepersbuffer na aanbieden verandert de opgeslagen bytes niet', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url);
  await setup(page);
  await page.evaluate(async () => {
    const offered = new Uint8Array(1024 * 1024).fill(73);
    const writing = store.writeChunk('base-b', 'document-a', 0, offered);
    offered.fill(74);
    await writing;
  });
  await put(page, 1);
  await page.evaluate(async () => { await store.seal('base-b'); await store.activate('base-b', 'base-a'); });
  expect(await page.evaluate(async () => new Uint8Array(await (await store.readDocument('document-a'))
    .arrayBuffer()).every(b => b === 73))).toBe(true);
});
