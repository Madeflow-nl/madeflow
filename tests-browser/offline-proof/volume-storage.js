// Alleen meetinstrumenten en ACK-opslagfixtures, geen ontvangstbewijsprotocol of autorisatie.
(() => {
  function binding(scope) {
    if (!scope || !['tenant', 'actor', 'workspace'].every(key =>
      typeof scope[key] === 'string' && /^[a-z0-9-]{1,80}$/.test(scope[key]))) throw new Error('Ongeldige volumescope');
    return JSON.stringify([scope.tenant, scope.actor, scope.workspace]);
  }
  const range = scope => IDBKeyRange.bound([scope], [scope, []]);
  function open(name, receipts = false) {
    return new Promise((resolve, reject) => {
      const request = indexedDB.open(name);
      request.onupgradeneeded = () => {
        if (receipts) request.result.createObjectStore('receipts');
        else request.transaction.abort(); // Audit maakt nooit zelf een ontbrekende basisdatabase.
      };
      request.onerror = () => reject(request.error);
      request.onblocked = () => reject(new Error('Volumeopslag geblokkeerd'));
      request.onsuccess = () => resolve(request.result);
    });
  }
  async function receiptTransaction(scope, rows) {
    const key = binding(scope), db = await open('offline-volume-receipts-v1', true);
    try {
      return await new Promise((resolve, reject) => {
        const tx = db.transaction('receipts', rows ? 'readwrite' : 'readonly', { durability: 'strict' });
        const store = tx.objectStore('receipts');
        let result;
        if (rows) for (const row of rows) store.add(row, [key, row.operationId]);
        else { const request = store.getAll(range(key)); request.onsuccess = () => { result = request.result; }; }
        tx.oncomplete = () => resolve(result);
        tx.onabort = () => reject(tx.error);
      });
    } finally { db.close(); }
  }
  async function putReceipts(scope, rows) {
    binding(scope);
    if (!Array.isArray(rows) || !rows.length || rows.length > 500 || rows.some(row =>
      !row || typeof row.operationId !== 'string' || typeof row.payloadHash !== 'string'
      || !/^[a-z0-9-]{1,80}$/.test(row.operationId) || !/^[a-f0-9]{64}$/.test(row.payloadHash)
      || row.outcome !== 'fixture-accepted')) throw new Error('Ongeldige ACK-fixture');
    return receiptTransaction(scope, structuredClone(rows));
  }
  async function audit(scope) {
    const key = binding(scope), db = await open('offline-storage-proof-v1');
    try {
      return await new Promise((resolve, reject) => {
        const names = ['meta', 'generations', 'base', 'overlay', 'pending', 'documents', 'chunks'];
        const tx = db.transaction(names, 'readonly'), result = { counts: {}, chunkBytes: 0 };
        for (const name of names) {
          const request = tx.objectStore(name).count(name === 'meta' ? key : range(key));
          request.onsuccess = () => { result.counts[name] = request.result; };
        }
        const cursor = tx.objectStore('chunks').openCursor(range(key));
        cursor.onsuccess = () => {
          if (!cursor.result) return;
          result.chunkBytes += cursor.result.value.byteLength;
          cursor.result.continue();
        };
        tx.oncomplete = () => resolve(result);
        tx.onabort = () => reject(tx.error);
      });
    } finally { db.close(); }
  }
  globalThis.VolumeProof = { putReceipts, receipts: scope => receiptTransaction(scope), audit };
})();
