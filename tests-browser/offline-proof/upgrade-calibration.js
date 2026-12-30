// Alleen versionchange-kalibratie in een eigen database; geen proceskill of applicatiemigratie.
(() => {
  const name = 'offline-upgrade-calibration-v1';
  async function seed() {
    if ((await indexedDB.databases()).some(info => info.name === name)) throw new Error('Kalibratieprofiel is niet leeg');
    const db = await new Promise((resolve, reject) => {
      const r = indexedDB.open(name, 1);
      r.onupgradeneeded = () => r.result.createObjectStore('kept', { keyPath: 'id' }).createIndex('label', 'label', { unique: true });
      r.onsuccess = () => resolve(r.result); r.onerror = () => reject(r.error);
    });
    try { await new Promise((resolve, reject) => {
      const tx = db.transaction('kept', 'readwrite', { durability: 'strict' }); tx.objectStore('kept').add({ id: 7, label: 'kept', value: 'before' });
      tx.oncomplete = resolve; tx.onabort = () => reject(tx.error);
    }); } finally { db.close(); }
  }
  async function inspect() {
    const entries = (await indexedDB.databases()).filter(info => info.name === name);
    if (!entries.length) return null; // Geen gepubliceerde versie; open zou zelf een database aanmaken.
    if (entries.length !== 1) throw new Error('Dubbele kalibratiedatabase');
    const db = await new Promise((resolve, reject) => {
      const r = indexedDB.open(name); r.onupgradeneeded = () => r.transaction.abort();
      r.onsuccess = () => resolve(r.result); r.onerror = () => reject(r.error);
    });
    try {
      if (db.version !== entries[0].version) throw new Error('Kalibratieschema veranderde tijdens inspectie');
      const names = [...db.objectStoreNames]; if (!names.length) return { version: db.version, stores: [] };
      return await new Promise((resolve, reject) => {
        const tx = db.transaction(names), stores = [];
        for (const name of names) {
          const store = tx.objectStore(name), keys = store.getAllKeys(undefined, 16), values = store.getAll(undefined, 16);
          const indexes = [...store.indexNames].map(name => { const index = store.index(name); return { name, keyPath: index.keyPath, unique: index.unique, multiEntry: index.multiEntry }; });
          const row = { name, keyPath: store.keyPath, autoIncrement: store.autoIncrement, indexes }; stores.push(row);
          values.onsuccess = () => { row.keys = keys.result; row.values = values.result; };
        }
        tx.oncomplete = () => resolve({ version: db.version, stores }); tx.onabort = () => reject(tx.error);
      });
    } finally { db.close(); }
  }
  // Eén native upgrade-event en zijn terminale open-afloop delen het meetrapport.
  function run(mode, point, nonce) {
    if (!['fresh', 'upgrade'].includes(mode) || !['store', 'index'].includes(point) || typeof nonce !== 'string'
      || nonce.length > 80 || /^[a-z0-9-]+$/.exec(nonce)?.[0] !== nonce) throw new Error('Ongeldige upgradekalibratie');
    return new Promise((resolve, reject) => {
      const proof = { mode, point, oldVersion: null, newVersion: null, steps: [], schemaProbe: false, indexProbe: false,
        requestProbe: false, manualAbort: false, error: null, aborts: 0, completes: 0, heldMs: null, returnedAt: null };
      const r = indexedDB.open(name, mode === 'fresh' ? 1 : 2); let connection;
      r.onblocked = () => reject(new Error('Onverwacht geblokkeerde kalibratie'));
      r.onupgradeneeded = event => {
        const tx = r.transaction; connection = r.result; proof.oldVersion = event.oldVersion; proof.newVersion = event.newVersion;
        tx.addEventListener('abort', () => { proof.aborts++; }, { once: true });
        tx.addEventListener('complete', () => { proof.completes++; }, { once: true });
        try {
          if (tx.mode !== 'versionchange' || event.oldVersion !== (mode === 'fresh' ? 0 : 1)) throw new Error('Onverwachte native upgrade');
          const store = connection.createObjectStore('new'); proof.steps.push('store');
          if (point === 'index') { store.createIndex('new-index', 'value'); proof.steps.push('index'); }
          const started = performance.now(); alert(nonce); proof.heldMs = performance.now() - started; proof.returnedAt = Date.now();
          const probe = connection.createObjectStore('probe'); proof.schemaProbe = probe instanceof IDBObjectStore;
          proof.indexProbe = probe.createIndex('probe-index', 'value') instanceof IDBIndex;
          const request = probe.put({ value: 'probe' }, 'probe-key'); proof.requestProbe = request instanceof IDBRequest && request.readyState === 'pending';
          request.onerror = event => event.preventDefault();
          tx.abort(); proof.manualAbort = true; // Uitsluitend kalibratie; nooit als vervanging voor een procescrash.
        } catch (error) {
          proof.error = error.name; try { tx.abort(); } catch { /* De fout blijft meetbaar in het rapport. */ }
        }
      };
      r.onerror = event => { event.preventDefault(); connection?.close(); resolve({ ...proof, outcome: 'aborted-open', openError: r.error?.name }); };
      r.onsuccess = () => { r.result.close(); resolve({ ...proof, outcome: 'opened', openError: null }); };
    });
  }
  globalThis.UpgradeCalibration = Object.freeze({ seed, inspect, run });
})();
