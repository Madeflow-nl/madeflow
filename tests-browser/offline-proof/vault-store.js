// Eerste opslag van het begrensde pakket. Geen bestaande kluis overschrijven of toegang verlenen.
(() => {
  class StoreError extends Error {
    constructor() { super('Kluisopslag is onvolledig'); this.name = 'StoreError'; }
  }
  class StoreConflictError extends Error {
    constructor() { super('Kluis is inmiddels gewijzigd'); this.name = 'StoreConflictError'; }
  }
  const fail = () => { throw new StoreError(); };
  const aborted = () => new DOMException('Bewerking afgebroken', 'AbortError');
  const scopeValue = scope => {
    if (!scope || Object.keys(scope).length !== 3 || !['tenant', 'actor', 'workspace'].every(key =>
      typeof scope[key] === 'string' && /^[a-z0-9-]{1,80}$/.test(scope[key]))) fail();
    return { tenant: scope.tenant, actor: scope.actor, workspace: scope.workspace };
  };
  const scopeKey = scope => JSON.stringify([scope.tenant, scope.actor, scope.workspace]);
  function transaction(db, mode, body, names = ['heads', 'payloads'], signal) {
    return new Promise((resolve, reject) => {
      const tx = db.transaction(names, mode, { durability: 'strict' });
      let result, failure;
      const abort = error => {
        try { tx.abort(); failure = error; }
        catch (caught) { if (caught.name !== 'InvalidStateError') throw caught; }
      };
      const cancel = () => abort(aborted()), cleanup = () => signal?.removeEventListener('abort', cancel);
      tx.oncomplete = () => { cleanup(); resolve(result); };
      tx.onabort = () => { cleanup(); reject(failure || tx.error || new StoreError()); };
      const guard = callback => (...args) => { try { callback(...args); } catch (error) { abort(error); } };
      signal?.addEventListener('abort', cancel, { once: true });
      if (signal?.aborted) { cancel(); return; }
      guard(() => body(tx, value => { result = value; }, guard))();
    });
  }
  class Store {
    #db; #scope; #key;
    constructor(db, scope) { this.#db = db; this.#scope = scope; this.#key = scopeKey(scope); }
    close() { this.#db.close(); }
    async saveInitial(suppliedArchive, suppliedCredential) {
      const archive = structuredClone(suppliedArchive), credential = structuredClone(suppliedCredential);
      const verified = await VaultPackage.restore(archive, this.#scope, credential);
      for (const record of verified.records) record.bytes.fill(0);
      return transaction(this.#db, 'readwrite', (tx, result) => {
        tx.objectStore('heads').add({ revision: 1, version: archive.version, header: archive.header,
          manifest: archive.manifest, count: archive.records.length }, this.#key);
        archive.records.forEach((envelope, index) => tx.objectStore('payloads').add({ scope: this.#key, index, envelope }, [this.#key, index]));
        result(1); // Belofte wordt uitsluitend op native tx.oncomplete opgelost.
      });
    }
    async readEncrypted() {
      const snapshot = {};
      await transaction(this.#db, 'readonly', tx => {
        const head = tx.objectStore('heads').get(this.#key), index = tx.objectStore('payloads').index('scope');
        const rows = index.getAll(this.#key), keys = index.getAllKeys(this.#key);
        head.onsuccess = () => { snapshot.head = head.result; };
        rows.onsuccess = () => { snapshot.rows = rows.result; };
        keys.onsuccess = () => { snapshot.keys = keys.result; };
      });
      const { head, rows, keys } = snapshot;
      if (!head) { if (rows.length) fail(); return null; }
      if (!Number.isSafeInteger(head.revision) || head.revision < 1 || !Number.isSafeInteger(head.count)
        || head.count < 1 || head.count > 32 || rows.length !== head.count || keys.length !== head.count) fail();
      for (let i = 0; i < rows.length; i++) {
        if (rows[i].scope !== this.#key || rows[i].index !== i || JSON.stringify(keys[i]) !== JSON.stringify([this.#key, i])) fail();
      }
      return { revision: head.revision, archive: { version: head.version, header: head.header,
        manifest: head.manifest, records: rows.map(row => row.envelope) } };
    }
    async rotate(suppliedCredential, newPhrase, expectedRevision, signal) {
      const credential = structuredClone(suppliedCredential);
      if (!Number.isSafeInteger(expectedRevision) || expectedRevision < 1 || expectedRevision >= Number.MAX_SAFE_INTEGER) throw new StoreConflictError();
      if (signal?.aborted) throw aborted();
      const snapshot = await this.readEncrypted();
      if (!snapshot || snapshot.revision !== expectedRevision) throw new StoreConflictError();
      const candidate = await VaultPackage.rotate(snapshot.archive, this.#scope, credential, newPhrase, signal);
      if (JSON.stringify(candidate.records) !== JSON.stringify(snapshot.archive.records)) fail();
      return transaction(this.#db, 'readwrite', (tx, result, guard) => {
        const heads = tx.objectStore('heads'), request = heads.get(this.#key);
        request.onsuccess = guard(() => {
          const head = request.result;
          if (!head || head.revision !== expectedRevision || Object.keys(head).length !== 5
            || head.version !== snapshot.archive.version || head.count !== snapshot.archive.records.length) throw new StoreConflictError();
          if (JSON.stringify([head.header, head.manifest]) !== JSON.stringify([snapshot.archive.header, snapshot.archive.manifest])) throw new StoreConflictError();
          heads.put({ ...head, revision: head.revision + 1, header: candidate.header, manifest: candidate.manifest }, this.#key);
          result(head.revision + 1);
        });
      }, ['heads'], signal); // Alleen native complete/abort beslist, ook bij een te late cancel.
    }
    async restore(suppliedCredential, signal) {
      const credential = structuredClone(suppliedCredential), snapshot = await this.readEncrypted();
      if (!snapshot) fail();
      return VaultPackage.restore(snapshot.archive, this.#scope, credential, signal);
    }
  }
  async function open(suppliedScope) {
    const scope = scopeValue(structuredClone(suppliedScope));
    const db = await new Promise((resolve, reject) => {
      const request = indexedDB.open('offline-vault-proof-v1', 1);
      request.onupgradeneeded = () => {
        request.result.createObjectStore('heads');
        request.result.createObjectStore('payloads').createIndex('scope', 'scope');
      };
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error);
    });
    db.onversionchange = () => db.close();
    return new Store(db, scope);
  }
  globalThis.VaultStore = Object.freeze({ open, StoreError, StoreConflictError });
})();
