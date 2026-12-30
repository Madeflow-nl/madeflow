const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const { createServer } = require('node:http');
const { createHash } = require('node:crypto');
const { png } = require('./document-fixture');
const { test, expect, prepare, closeProcess, SCOPE } = require('./harness');
const CHUNK = 1024 * 1024;
const scope = { tenant: 'tenant-a', actor: 'actor-a', workspace: 'workspace-a' };
const sha = bytes => createHash('sha256').update(bytes).digest('hex');

const bytes = png(2 * CHUNK + 37);
const manifest = { id: 'image-a', mime: 'image/png', bytes: bytes.length, hash: sha(bytes),
  parts: [0, 1, 2].map(index => sha(bytes.subarray(index * CHUNK, (index + 1) * CHUNK))) };
test.use({ assets: { '/storage.js': readFileSync(join(__dirname, 'storage.js'), 'utf8') },
  resources: { '/documents/image-a': bytes } });

async function connect(page) {
  await page.evaluate(async ({ scope, manifest }) => {
    window.store = await ProofStore.open(scope);
    window.documentManifest = manifest;
  }, { scope, manifest });
}

async function download(page, index) {
  return page.evaluate(async index => {
    const doc = window.documentManifest;
    const start = index * 1024 * 1024, end = Math.min(doc.bytes, start + 1024 * 1024) - 1;
    window.received = 0;
    const response = await fetch('/documents/image-a', { headers: { Range: `bytes=${start}-${end}` }, cache: 'no-store' });
    if (response.status !== 206 || response.headers.get('Content-Range') !== `bytes ${start}-${end}/${doc.bytes}`
      || Number(response.headers.get('Content-Length')) !== end - start + 1) throw new Error('Ongeldig deelantwoord');
    const reader = response.body.getReader(), bytes = new Uint8Array(end - start + 1);
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      if (window.received + value.length > bytes.length) throw new Error('Te veel bytes');
      bytes.set(value, window.received);
      window.received += value.length;
    }
    if (window.received !== bytes.length) throw new Error('Onvolledig deelantwoord');
    await store.writeChunk('base-b', 'image-a', index, bytes);
  }, index);
}

test('een halve download wordt na koude start hervat zonder opnieuw ontvangen delen', async ({ harness: h }) => {
  const context = await h.open();
  const page = await prepare(context, h.url);
  await connect(page);
  await page.evaluate(async () => {
    await store.begin('base-a', 1, 1);
    await store.append('base-a', [{ id: 'order-a', data: { quantity: 10 } }]);
    await store.seal('base-a');
    await store.activate('base-a', null);
    await store.edit('order-a', 'base-a', 0, 'operation-a', { quantity: 12 });
    await store.begin('base-b', 2, 0, [window.documentManifest]);
  });
  expect(h.transfers).toHaveLength(0);
  const pending = await page.evaluate(() => store.pending());
  expect(await page.evaluate(() => store.missingChunks('base-b', 'image-a'))).toEqual([0, 1, 2]);
  await download(page, 0);
  h.holdResource('/documents/image-a');
  const interrupted = download(page, 1).then(() => ({ failed: false }), () => ({ failed: true }));
  await expect.poll(() => page.evaluate(() => window.received)).toBe(CHUNK / 2);
  h.interruptResource();
  expect(await interrupted).toEqual({ failed: true });
  expect(await page.evaluate(() => store.missingChunks('base-b', 'image-a'))).toEqual([1, 2]);
  await expect(page.evaluate(() => store.seal('base-b'))).rejects.toThrow('Onvolledig document');
  await closeProcess(context);
  await h.stop();
  const resumed = await h.open('prepared', true);
  const cold = await resumed.newPage();
  await cold.goto(h.url + '/orders' + SCOPE);
  await connect(cold);
  expect(await cold.evaluate(() => store.read('order-a'))).toEqual({
    generation: 'base-a', cursor: 1, base: { quantity: 10 }, value: { quantity: 12 }, localRevision: 1,
  });
  expect(await cold.evaluate(() => store.pending())).toEqual(pending);
  const missing = await cold.evaluate(() => store.missingChunks('base-b', 'image-a'));
  expect(missing).toEqual([1, 2]);
  const count = h.transfers.length;
  await h.start();
  await resumed.setOffline(false);
  for (const index of missing) await download(cold, index);
  expect(h.transfers.slice(count).map(t => t.range)).toEqual(['bytes=1048576-2097151', 'bytes=2097152-2097188']);
  await cold.evaluate(async () => { await store.seal('base-b'); await store.activate('base-b', 'base-a'); });
  await closeProcess(resumed);
  await h.stop();
  const final = await (await h.open('prepared', true)).newPage();
  await final.goto(h.url + '/klanten' + SCOPE);
  await connect(final);
  expect(await final.evaluate(async () => {
    const blob = await store.readDocument('image-a');
    const bitmap = await createImageBitmap(blob);
    const digest = await crypto.subtle.digest('SHA-256', await blob.arrayBuffer());
    const result = { bytes: blob.size, mime: blob.type, width: bitmap.width, height: bitmap.height,
      hash: [...new Uint8Array(digest)].map(b => b.toString(16).padStart(2, '0')).join(''),
      ready: await store.ready(), pending: await store.pending() };
    bitmap.close();
    return result;
  })).toEqual({ bytes: manifest.bytes, mime: 'image/png', width: 1, height: 1, hash: manifest.hash, ready: true, pending });
  expect(await final.evaluate(async () => (await (await caches.open('offline-proof-c08-v1')).keys())
    .some(request => new URL(request.url).pathname.startsWith('/documents/')))).toBe(false);
});

test('documentserver en worker weigeren onbekende routes, methoden en ongeldige ranges', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url);
  for (const range of [null, 'bytes=0-', 'bytes=-2', 'bytes=0-1,3-4', 'bytes=2-1', 'bytes=0-1048576',
    'bytes=9007199254740992-9007199254740993', 'bytes=2097189-2097190']) {
    expect(await page.evaluate(async range => {
      const response = await fetch('/documents/image-a', { headers: range ? { Range: range } : {} });
      return { status: response.status, contentRange: response.headers.get('Content-Range') };
    }, range)).toEqual({ status: 416, contentRange: `bytes */${manifest.bytes}` });
  }
  for (const [path, method] of [['/documents/missing', 'GET'], ['/documents/image-a', 'POST']]) {
    expect(await page.evaluate(async ({ path, method }) => (await fetch(path, { method })).status, { path, method })).toBe(503);
  }
});

test('een 200 of verkeerd Content-Range wordt niet als ontvangen documentdeel opgeslagen', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url);
  await connect(page);
  await page.evaluate(() => store.begin('base-b', 1, 0, [window.documentManifest]));
  for (const mode of ['status', 'range']) {
    h.faultResource(mode);
    await expect(download(page, 0)).rejects.toThrow('Ongeldig deelantwoord');
    expect(await page.evaluate(() => store.missingChunks('base-b', 'image-a'))).toEqual([0, 1, 2]);
  }
  await download(page, 0);
  expect(await page.evaluate(() => store.missingChunks('base-b', 'image-a'))).toEqual([1, 2]);
  expect(await page.evaluate(async () => {
    const response = await fetch('/documents/image-a', { headers: { Range: 'bytes=2097152-2097200' } });
    return { status: response.status, range: response.headers.get('Content-Range'), bytes: (await response.arrayBuffer()).byteLength };
  })).toEqual({ status: 206, range: 'bytes 2097152-2097188/2097189', bytes: 37 });
});

test('herstart weigert een bezette eigen poort zonder fallback', async ({ harness: h }) => {
  const port = Number(new URL(h.url).port);
  await h.stop();
  const blocker = createServer();
  await new Promise((resolve, reject) => { blocker.once('error', reject); blocker.listen(port, '127.0.0.1', resolve); });
  try { await expect(h.start()).rejects.toMatchObject({ code: 'EADDRINUSE' }); }
  finally { await new Promise((resolve, reject) => blocker.close(error => error ? reject(error) : resolve())); }
  await h.start();
  const page = await prepare(await h.open(), h.url);
  expect(new URL(page.url()).port).toBe(String(port));
});

test('gedeelde PNG-fixture behoudt de bewezen bytes en begrenst omvang en seed', () => {
  expect(sha(bytes)).toBe('042dd48ded52a46d35a3e1b6d3219db1f4951094f66add2b829256b75ab44777');
  expect(png(65536, 1).length).toBe(65536);
  expect(sha(png(65536, 1))).not.toBe(sha(png(65536, 2)));
  for (const size of [0, 127, 268435457, NaN, Infinity]) expect(() => png(size)).toThrow('Ongeldige PNG-fixture');
  for (const seed of [-1, 4294967296, NaN]) expect(() => png(128, seed)).toThrow('Ongeldige PNG-fixture');
});
