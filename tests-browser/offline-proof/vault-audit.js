// Audit uitsluitend van eigen synthetische browserprofielen; nooit productieprofielen openen.
(() => {
  async function scan(needles) {
    if (!Array.isArray(needles) || !needles.length || needles.some(value => typeof value !== 'string' || !value)) throw new Error('Canaries vereist');
    const hits = new Set(), seen = new WeakSet(), decoder = new TextDecoder();
    async function visit(value, area) {
      if (value && typeof value === 'object') { if (seen.has(value)) return; seen.add(value); }
      if (value instanceof CryptoKey) { hits.add(area + ':CryptoKey'); return; }
      if (value instanceof Blob) return visit(await value.arrayBuffer(), area);
      if (value instanceof ArrayBuffer || ArrayBuffer.isView(value)) {
        const bytes = value instanceof ArrayBuffer ? new Uint8Array(value) : new Uint8Array(value.buffer, value.byteOffset, value.byteLength);
        return visit(decoder.decode(bytes), area);
      }
      if (typeof value === 'string' && needles.some(needle => value.includes(needle))) hits.add(area + ':plaintext');
      if (value && typeof value === 'object') for (const [key, item] of Object.entries(value)) { await visit(key, area); await visit(item, area); }
    }
    for (const { name } of await indexedDB.databases()) {
      const db = await new Promise((resolve, reject) => {
        const request = indexedDB.open(name); request.onsuccess = () => resolve(request.result); request.onerror = () => reject(request.error);
      });
      try {
        const values = await new Promise((resolve, reject) => {
          const names = [...db.objectStoreNames], values = [];
          if (!names.length) { resolve(values); return; }
          const tx = db.transaction(names, 'readonly');
          for (const name of names) for (const method of ['getAll', 'getAllKeys']) {
            const request = tx.objectStore(name)[method](); request.onsuccess = () => values.push(request.result);
          }
          tx.oncomplete = () => resolve(values); tx.onabort = () => reject(tx.error);
        });
        await visit(values, 'idb');
      } finally { db.close(); }
    }
    for (const name of await caches.keys()) {
      const cache = await caches.open(name); await visit(name, 'cache');
      for (const request of await cache.keys()) {
        const response = await cache.match(request);
        await visit([request.url, [...request.headers], [...response.headers], await response.arrayBuffer()], 'cache');
      }
    }
    for (const [name, storage] of [['localStorage', localStorage], ['sessionStorage', sessionStorage]]) {
      for (let i = 0; i < storage.length; i++) { const key = storage.key(i); await visit([key, storage.getItem(key)], name); }
    }
    return [...hits].sort();
  }
  globalThis.VaultAudit = Object.freeze({ scan });
})();
