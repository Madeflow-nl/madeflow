// Eigen proef-IDB. Gedeelde intrekking en tijd; runtimekluis/monotone klok volgen apart.
(() => {
  class AccessStateError extends Error {
    constructor() { super('Gedeelde offline toegang niet geldig'); this.name = 'AccessStateError'; }
  }
  const require = value => { if (!value) throw new AccessStateError(); };
  const integer = value => Number.isSafeInteger(value) && value >= 0;
  const shape = (value, keys) => value && typeof value === 'object' && !Array.isArray(value)
    && Object.keys(value).length === keys.length && keys.every(key => Object.hasOwn(value, key));
  const id = value => typeof value === 'string' && /^[a-z0-9-]{1,80}$/.test(value);
  const next = value => { require(integer(value) && value < Number.MAX_SAFE_INTEGER); return value + 1; };
  const challenge = () => [...crypto.getRandomValues(new Uint8Array(32))].map(value => value.toString(16).padStart(2, '0')).join('');
  function validate(meta, state) {
    require(shape(meta, ['installation', 'origin', 'epoch', 'highWater']) && id(meta.installation)
      && meta.origin === location.origin && integer(meta.epoch) && integer(meta.highWater));
    require(shape(state, ['revision', 'scope_version', 'epoch', 'challenge', 'lease']) && integer(state.revision) && state.revision > 0
      && integer(state.scope_version) && state.scope_version > 0 && integer(state.epoch) && state.epoch <= meta.epoch
      && typeof state.challenge === 'string' && /^[a-f0-9]{64}$/.test(state.challenge)
      && (state.lease === null || shape(state.lease, ['alg', 'kid', 'payload', 'signature'])));
  }
  function transact(db, key, clock, scope, change, initialize = false, revoke = false) {
    return new Promise((resolve, reject) => {
      const tx = db.transaction(['metadata', 'states'], 'readwrite', { durability: 'strict' });
      const metadata = tx.objectStore('metadata'), states = tx.objectStore('states'); let result, failure, count = 0;
      tx.oncomplete = () => failure ? reject(failure) : resolve(result);
      tx.onabort = () => reject(new AccessStateError());
      const metaRequest = metadata.get('installation'), stateRequest = states.get(key), totalRequest = states.count();
      const loaded = () => {
        if (++count !== 3) return;
        try {
          let now = revoke ? null : clock(); require(revoke || integer(now)); let meta = metaRequest.result, state = stateRequest.result;
          if (meta === undefined) { require(initialize && state === undefined && totalRequest.result === 0); meta = { installation: crypto.randomUUID(), origin: location.origin, epoch: 0, highWater: now }; }
          const created = state === undefined; if (created) {
            require(initialize); state = { revision: 1, scope_version: scope.scope_version, epoch: meta.epoch, challenge: challenge(), lease: null };
          }
          validate(meta, state); if (revoke) now = meta.highWater; require(now >= meta.highWater); meta.highWater = now;
          // Domeinafwijzing bewaart hogere waargenomen tijd; native abort bewaart niets half.
          let update; try { update = change({ meta, state, now }); } catch (error) { failure = new AccessStateError(); }
          const newMeta = update?.meta || meta, newState = update?.state || state; validate(newMeta, newState);
          try { metadata.put(newMeta, 'installation'); if (created || update?.state) states.put(newState, key); }
          catch { tx.abort(); return; }
          result = update?.value;
        } catch { failure = new AccessStateError(); }
      };
      metaRequest.onsuccess = loaded; stateRequest.onsuccess = loaded; totalRequest.onsuccess = loaded;
    });
  }
  class State {
    #db; #scope; #trust; #clock; #key;
    constructor(db, scope, trust, clock) {
      this.#db = db; this.#scope = scope; this.#trust = trust; this.#clock = clock;
      this.#key = JSON.stringify([scope.tenant, scope.actor, scope.workspace]);
    }
    #run(change, revoke = false) { return transact(this.#db, this.#key, this.#clock, this.#scope, change, false, revoke); }
    #context(snapshot) { return { ...this.#scope, installation: snapshot.meta.installation, origin: snapshot.meta.origin, challenge: snapshot.state.challenge }; }
    #same(before, after) {
      require(before.meta.installation === after.meta.installation && before.meta.epoch === after.meta.epoch
        && JSON.stringify(before.state) === JSON.stringify(after.state));
    }
    close() { this.#db.close(); }
    async authorization() { try { return await this.#run(snapshot => ({ value: this.#context(snapshot) })); } catch { throw new AccessStateError(); } }
    async requestAuthorization() {
      try { return await this.#run(snapshot => {
        const state = { revision: next(snapshot.state.revision), scope_version: this.#scope.scope_version,
          epoch: snapshot.meta.epoch, challenge: challenge(), lease: null };
        return { state, value: this.#context({ ...snapshot, state }) };
      }); } catch { throw new AccessStateError(); }
    }
    async authorize(suppliedEnvelope) {
      try {
        const envelope = structuredClone(suppliedEnvelope), before = await this.#run(snapshot => ({ value: snapshot }));
        require(before.state.lease === null && before.state.epoch === before.meta.epoch && before.state.scope_version === this.#scope.scope_version);
        const verifier = await AccessProof.create(this.#trust, this.#context(before)), lease = await verifier.verify(envelope, before.now);
        return await this.#run(after => {
          this.#same(before, after); verifier.status(lease, after.now, false);
          const state = { ...after.state, revision: next(after.state.revision), lease: envelope };
          return { state, value: state.revision };
        });
      } catch { throw new AccessStateError(); }
    }
    async check(complete = false) {
      try {
        require(typeof complete === 'boolean'); const before = await this.#run(snapshot => ({ value: snapshot }));
        require(before.state.lease !== null && before.state.epoch === before.meta.epoch && before.state.scope_version === this.#scope.scope_version);
        const verifier = await AccessProof.create(this.#trust, this.#context(before)), lease = await verifier.verify(before.state.lease, before.now);
        return await this.#run(after => {
          this.#same(before, after); const status = verifier.status(lease, after.now, complete);
          return { value: { status, revision: after.state.revision, epoch: after.meta.epoch } };
        });
      } catch { throw new AccessStateError(); }
    }
    async logout() {
      // Intrekken vereist geen betrouwbare klok; highWater en alle versleutelde inhoud blijven behouden.
      try { return await this.#run(snapshot => ({ meta: { ...snapshot.meta, epoch: next(snapshot.meta.epoch) }, value: true }), true); }
      catch { throw new AccessStateError(); }
    }
  }
  async function open(suppliedTrust, suppliedScope, clock = () => Date.now()) {
    let db;
    try {
      const trust = structuredClone(suppliedTrust), scope = structuredClone(suppliedScope);
      require(typeof clock === 'function' && shape(scope, ['tenant', 'actor', 'workspace', 'scope_version'])
        && ['tenant', 'actor', 'workspace'].every(key => id(scope[key])) && integer(scope.scope_version) && scope.scope_version > 0);
      db = await new Promise((resolve, reject) => {
        const request = indexedDB.open('offline-access-proof-v1', 1);
        request.onupgradeneeded = () => { request.result.createObjectStore('metadata'); request.result.createObjectStore('states'); };
        request.onsuccess = () => resolve(request.result); request.onerror = () => reject(request.error);
      });
      db.onversionchange = () => db.close();
      await transact(db, JSON.stringify([scope.tenant, scope.actor, scope.workspace]), clock, scope, () => ({}), true);
      return new State(db, scope, trust, clock);
    } catch { db?.close(); throw new AccessStateError(); }
  }
  globalThis.AccessState = Object.freeze({ open, AccessStateError });
})();
