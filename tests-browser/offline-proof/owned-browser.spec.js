const { randomUUID } = require('node:crypto');
const { test, expect, SCOPE } = require('./harness');
const { openOwned } = require('./owned-browser');

for (const mode of ['graceful', 'crash']) test(`eigen browsergroep ${mode} bewaart een native gecommitteerde marker in het koude profiel`, async ({ harness: h }, info) => {
  test.setTimeout(40_000); const marker = 'owned-' + randomUUID(); let owned;
  try {
    owned = await openOwned(h, info); expect(await owned.seed(marker)).toBe(marker);
    const proof = mode === 'crash' ? await owned.crash() : await owned.close();
    expect(proof.launches).toBe(1); expect(proof.workerPid).not.toBe(proof.launchPid);
    expect(proof.owner).toEqual({ pid: proof.launchPid, ppid: proof.workerPid, pgid: proof.launchPid, uid: process.getuid() });
    expect(proof.exit).toEqual(mode === 'crash' ? { code: null, signal: 'SIGKILL' } : { code: 0, signal: null });
    expect(proof.disconnected).toBe(true); expect(proof.browserVersion).toBeTruthy();
    console.info('OWNED BROWSER EVIDENCE ' + JSON.stringify({ mode, engine: info.project.name, ...proof }));
    await owned.close(); await h.stop(); const before = h.requests.length;
    const cold = await (await h.open('owned', true)).newPage(); await cold.goto(h.url + '/orders' + SCOPE);
    const actual = await cold.evaluate(async () => {
      const db = await new Promise((resolve, reject) => {
        const r = indexedDB.open('offline-owned-process-v1'); r.onupgradeneeded = () => r.transaction.abort();
        r.onsuccess = () => resolve(r.result); r.onerror = () => reject(r.error);
      });
      try { return await new Promise((resolve, reject) => {
        const tx = db.transaction('probe'), r = tx.objectStore('probe').get('marker');
        tx.oncomplete = () => resolve(r.result); tx.onabort = () => reject(tx.error);
      }); } finally { db.close(); }
    });
    expect(actual).toBe(marker); expect(h.requests).toHaveLength(before);
  } finally { await owned?.close(); }
});
