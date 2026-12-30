// Synthetische lokale lifecycle; geen toegangslease, online autorisatie of duurzame logout.
(() => {
  class VaultLockedError extends Error {
    constructor() { super('Lokale kluis is vergrendeld'); this.name = 'VaultLockedError'; }
  }
  const wipe = result => { if (result) for (const record of result.records) record.bytes.fill(0); };
  class Lifecycle {
    #scope = null; #records = null; #epoch = 0; #controller = null; #clear;
    constructor(clear) { if (typeof clear !== 'function') throw new TypeError('Opruimcallback vereist'); this.#clear = clear; }
    lock() {
      this.#epoch++; this.#controller?.abort(); this.#controller = null;
      wipe(this.#records); this.#records = null; this.#clear();
    }
    select(suppliedScope) {
      this.lock(); this.#scope = null;
      const scope = structuredClone(suppliedScope);
      if (!scope || Object.keys(scope).length !== 3 || !['tenant', 'actor', 'workspace'].every(key =>
        typeof scope[key] === 'string' && /^[a-z0-9-]{1,80}$/.test(scope[key]))) throw new VaultLockedError();
      this.#scope = { tenant: scope.tenant, actor: scope.actor, workspace: scope.workspace };
    }
    async unlock(suppliedArchive, suppliedCredential) {
      this.lock();
      const archive = structuredClone(suppliedArchive), credential = structuredClone(suppliedCredential);
      if (!this.#scope) throw new VaultLockedError();
      const scope = { ...this.#scope }, epoch = this.#epoch, controller = new AbortController();
      this.#controller = controller; let result;
      try {
        result = await VaultPackage.restore(archive, scope, credential, controller.signal);
        if (epoch !== this.#epoch || controller.signal.aborted) throw new VaultLockedError();
        this.#records = result; return result.records.length;
      } catch {
        wipe(result); throw new VaultLockedError();
      } finally { if (this.#controller === controller) this.#controller = null; }
    }
    read(id, index = 0) {
      if (!this.#records) throw new VaultLockedError();
      const record = this.#records.records.find(record => record.meta.id === id && record.meta.index === index);
      if (!record) throw new VaultLockedError();
      return record.bytes; // Eigen uitleenbuffer: lock wist ook deze referentie, geen onwisbare kopie.
    }
  }
  globalThis.VaultLifecycle = Object.freeze({ create: clear => new Lifecycle(clear), VaultLockedError });
})();
