const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const { randomUUID } = require('node:crypto');
const { test: base, expect, prepare, closeProcess, SCOPE } = require('./harness');
const test = base.extend({ assets: async ({}, use) => use({
  '/native-crash-barrier.js': readFileSync(join(__dirname, 'native-crash-barrier.js'), 'utf8'),
}) });
async function read(page) {
  return page.evaluate(async () => {
    const db = await new Promise((resolve, reject) => { const r = indexedDB.open('offline-crash-calibration-v1'); r.onsuccess = () => resolve(r.result); r.onerror = () => reject(r.error); });
    try { return await new Promise((resolve, reject) => {
      const tx = db.transaction(['first', 'second']), values = {};
      for (const name of ['first', 'second']) { const r = tx.objectStore(name).get('value'); r.onsuccess = () => { values[name] = r.result; }; }
      tx.oncomplete = () => resolve(values); tx.onabort = () => reject(tx.error);
    }); } finally { db.close(); }
  });
}

for (const target of ['first', 'second']) test(`native dialogbarrière na ${target}-write houdt transactie actief en rolt beide stores koud terug`, async ({ harness: h }) => {
  test.setTimeout(30_000);
  const browser = await h.open(), page = await prepare(browser, h.url), nonce = 'calibration-' + randomUUID();
  const before = { first: 'before-first', second: 'before-second' }; let completed = false, dialog;
  const arriving = page.waitForEvent('dialog', { timeout: 5000 });
  const running = page.evaluate(async ({ target, nonce, before }) => {
    const db = await new Promise((resolve, reject) => {
      const r = indexedDB.open('offline-crash-calibration-v1', 1);
      r.onupgradeneeded = () => { r.result.createObjectStore('first'); r.result.createObjectStore('second'); };
      r.onsuccess = () => resolve(r.result); r.onerror = () => reject(r.error);
    });
    try {
      await new Promise((resolve, reject) => {
        const tx = db.transaction(['first', 'second'], 'readwrite', { durability: 'strict' });
        for (const name of ['first', 'second']) tx.objectStore(name).put(before[name], 'value');
        tx.oncomplete = resolve; tx.onabort = () => reject(tx.error);
      });
      const tx = db.transaction(['first', 'second'], 'readwrite', { durability: 'strict' }), requests = {}, writes = [];
      for (const name of ['first', 'second']) {
        const r = tx.objectStore(name).put('after-' + name, 'value'); r.addEventListener('success', () => writes.push(name), { once: true }); requests[name] = r;
      }
      const result = await NativeCrashBarrier.arm(requests[target], nonce); return { ...result, writes };
    } finally { db.close(); }
  }, { target, nonce, before }).then(value => { completed = true; return { value }; }, error => { completed = true; return { error: error.message }; });
  try {
    dialog = await arriving; expect(dialog.page()).toBe(page); expect(dialog.type()).toBe('alert'); expect(dialog.message()).toBe(nonce);
    await new Promise(resolve => setTimeout(resolve, 120)); expect(completed).toBe(false);
    const dismissedAt = Date.now(); await dialog.dismiss(); dialog = null;
    const outcome = await running; expect(outcome.error).toBeUndefined();
    const { heldMs, returnedAt, ...proof } = outcome.value;
    expect(heldMs).toBeGreaterThanOrEqual(100); expect(returnedAt).toBeGreaterThanOrEqual(dismissedAt);
    expect(proof).toEqual({ outcome: 'abort', writeSuccess: true, activeRequest: true,
      probeError: null, abortError: null, completes: 0, aborts: 1, writes: target === 'first' ? ['first'] : ['first', 'second'] });
  } finally { if (dialog) await dialog.dismiss().catch(() => {}); }
  expect(await read(page)).toEqual(before); await closeProcess(browser); await h.stop(); const requestCount = h.requests.length;
  const cold = await (await h.open('prepared', true)).newPage(); await cold.goto(h.url + '/orders' + SCOPE);
  expect(await read(cold)).toEqual(before); expect(h.requests).toHaveLength(requestCount);
});
