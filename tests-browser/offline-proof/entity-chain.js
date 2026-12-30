// Begrensde klantidentiteit, afhankelijke orderwachtrij en ontvangstbewijs; geen volledige serverprojectie of toegangslease.
(() => {
  const context = ['tenant', 'actor', 'workspace', 'generation'], prefix = 'entity-json-utf8-v1\n';
  const stores = ['identities', 'operations', 'mappings', 'observations'];
  class EntityChainError extends Error { constructor() { super('Lokale identiteit of ontvangstbewijs is ongeldig of gewijzigd'); this.name = 'EntityChainError'; } }
  const need = condition => { if (!condition) throw new EntityChainError(); };
  const full = (pattern, value) => typeof value === 'string' && pattern.exec(value)?.[0] === value;
  const uuid = value => full(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/, value);
  const integer = value => Number.isSafeInteger(value) && value >= 1 && value <= 999999999;
  const raw = value => typeof value === 'string' && value.length > 0 && value.length <= 8192 && full(/^(?:[a-f0-9]{2})+$/, value);
  const bytes = value => { need(raw(value)); return Uint8Array.from(value.match(/../g), h => parseInt(h, 16)); };
  const equal = (value, expected) => value && typeof value === 'object' && !Array.isArray(value)
    && Object.keys(value).length === Object.keys(expected).length && Object.keys(expected).every(key => Object.hasOwn(value, key) && value[key] === expected[key]);
  function expectedContext(input) {
    need(input && typeof input === 'object' && [Object.prototype, null].includes(Object.getPrototypeOf(input))
      && Reflect.ownKeys(input).length === context.length && context.every(key => {
        const d = Object.getOwnPropertyDescriptor(input, key);
        return d?.enumerable && Object.hasOwn(d, 'value') && typeof d.value === (['tenant', 'generation'].includes(key) ? 'number' : 'string');
      }));
    const value = structuredClone(input);
    need(integer(value.tenant) && integer(value.generation) && ['writer_a', 'writer_b'].includes(value.actor) && full(/^[a-z0-9-]{1,80}$/, value.workspace));
    return value;
  }
  function transaction(db, mode, body) {
    return new Promise((resolve, reject) => {
      const tx = db.transaction(stores, mode, { durability: 'strict' }); let result, failure;
      const guard = fn => (...args) => { try { fn(...args); } catch (e) { failure = e; tx.abort(); } };
      tx.oncomplete = () => resolve(result); tx.onabort = () => reject(failure || tx.error || new DOMException('Afgebroken', 'AbortError'));
      const get = (store, key, next) => { const r = tx.objectStore(store).get(key); r.onsuccess = guard(() => next(r.result)); };
      guard(() => body({ tx, get, result: value => { result = value; } }))();
    });
  }
  class Store {
    #db; #expected; #scope; #verifier;
    constructor(db, expected, verifier) { this.#db = db; this.#expected = expected; this.#scope = JSON.stringify(context.map(key => expected[key])); this.#verifier = verifier; }
    close() { this.#db.close(); }
    #key(id) { need(uuid(id)); return [this.#expected.tenant, id]; }
    #command(input) {
      try {
        const preimage = EntityCommand.preimage(input); need(preimage.startsWith(prefix) && new TextEncoder().encode(preimage).length <= 4096);
        const command = JSON.parse(preimage.slice(prefix.length));
        need(['customer', 'order'].includes(command.kind) && context.every(key => command[key] === this.#expected[key])); return { command, preimage };
      } catch { throw new EntityChainError(); }
    }
    #operation(row, operation) {
      need(row && row.scope === this.#scope && row.operation === operation && ['customer', 'order'].includes(row.kind) && uuid(row.client_uuid)
        && typeof row.preimage === 'string' && row.preimage.length <= 4096 && ['queued', 'sent', 'acknowledged'].includes(row.status)
        && (row.status === 'acknowledged' ? raw(row.ack) : row.ack === null));
      if (row.kind === 'order') need(row.status === 'queued' ? row.receivedAck === null
        : row.status === 'acknowledged' ? row.receivedAck === row.ack : row.receivedAck === null || raw(row.receivedAck));
      let input; try { input = JSON.parse(row.preimage.slice(prefix.length)); } catch { throw new EntityChainError(); }
      const value = this.#command(input);
      need(value.preimage === row.preimage && value.command.kind === row.kind && value.command.operation === operation && value.command.client_uuid === row.client_uuid); return value;
    }
    #identity(identity, command) {
      need(identity && identity.scope === this.#scope && identity.client_uuid === command.client_uuid && identity.kind === command.kind
        && identity.operation === command.operation && ['pending', 'confirmed'].includes(identity.state)
        && (identity.state === 'pending' ? identity.binding === null : identity.binding && typeof identity.binding === 'object'));
      if (command.kind === 'order') need(identity.state === 'pending' ? identity.customer === null : identity.customer && typeof identity.customer === 'object');
    }
    #mapping(command, proof) { return { ...proof.result, scope: this.#scope, operation: command.operation, request_hash: proof.request_hash }; }
    #confirmed(transport, identity, mapping, command, proof, parentProof) {
      this.#verifier.binds(proof, command);
      need(transport.status === 'acknowledged' && identity.state === 'confirmed' && equal(identity.binding, proof.result)
        && equal(mapping, this.#mapping(command, proof)));
      if (command.kind === 'order') need(parentProof && equal(identity.customer, { ...parentProof.result, operation: command.predecessor }));
    }
    async #verify(rawHex, command) {
      try { return await this.#verifier.verify(bytes(rawHex), command); } catch { throw new EntityChainError(); }
    }
    #parent(get, command, sending, next) {
      if (command.kind === 'customer') return next(null);
      // Alleen lokale reservering/transportstructuur; dit verklaart geen klant als live of geaccepteerd.
      get('operations', this.#key(command.predecessor), transport => {
        const { command: parent } = this.#operation(transport, command.predecessor);
        need(parent.kind === 'customer' && parent.client_uuid === command.customer_client
          && (!sending || ['sent', 'acknowledged'].includes(transport.status)));
        const key = this.#key(parent.client_uuid);
        get('identities', key, identity => get('mappings', key, mapping => {
          this.#identity(identity, parent);
          if (transport.status === 'acknowledged') {
            need(identity.state === 'confirmed' && full(/^[a-f0-9]{64}$/, mapping?.request_hash)
              && equal(identity.binding, { kind: 'customer', client_uuid: parent.client_uuid, server_id: mapping.server_id, server_uuid: mapping.server_uuid })
              && equal(mapping, { ...identity.binding, scope: this.#scope, operation: parent.operation, request_hash: mapping.request_hash }));
          } else need(identity.state === 'pending' && mapping === undefined);
          next({ command: parent, transport, identity, mapping });
        }));
      });
    }
    async start(input) {
      const { command: c, preimage } = this.#command(input), key = this.#key(c.client_uuid);
      return transaction(this.#db, 'readwrite', ({ tx, get, result }) => this.#parent(get, c, false, () => get('mappings', key, mapping => {
        need(mapping === undefined);
        tx.objectStore('operations').add({ scope: this.#scope, operation: c.operation, kind: c.kind, client_uuid: c.client_uuid,
          preimage, status: 'queued', ack: null, ...(c.kind === 'order' ? { receivedAck: null } : {}) }, this.#key(c.operation));
        tx.objectStore('identities').add({ scope: this.#scope, kind: c.kind, client_uuid: c.client_uuid,
          operation: c.operation, state: 'pending', binding: null, ...(c.kind === 'order' ? { customer: null } : {}) }, key); result(preimage);
      })));
    }
    async markSent(operation) {
      this.#key(operation);
      for (let attempt = 0; attempt < 2; attempt++) {
        const result = await this.#send(operation); if (result !== 'recheck') return result;
      }
      throw new EntityChainError();
    }
    async #send(operation) {
      const snapshot = await this.#snapshot(operation); need(['queued', 'sent'].includes(snapshot.transport.status));
      const proofs = await this.#proofs(snapshot);
      return transaction(this.#db, 'readwrite', ({ tx, get, result }) => this.#read(get, operation, current => {
        const row = current.transport; need(row.preimage === snapshot.transport.preimage && ['queued', 'sent'].includes(row.status));
        if (row.receivedAck !== snapshot.transport.receivedAck) return result('recheck');
        if (proofs.own) this.#verifier.binds(proofs.own, current.command);
        if (current.parent) {
          const parent = current.parent; need(['sent', 'acknowledged'].includes(parent.transport.status)
            && parent.transport.preimage === snapshot.parent.transport.preimage);
          if (parent.transport.status === 'acknowledged') {
            if (!proofs.parent) return result('recheck');
            need(parent.transport.ack === snapshot.parent.transport.ack);
            this.#confirmed(parent.transport, parent.identity, parent.mapping, parent.command, proofs.parent);
          } else need(!proofs.parent && parent.transport.ack === snapshot.parent.transport.ack);
        }
        const finish = observation => {
          need(row.status === 'sent' || observation.state !== 'deleted');
          if (row.status === 'queued') { row.status = 'sent'; tx.objectStore('operations').put(row, this.#key(operation)); }
          result(row.preimage);
        };
        if (current.parent && row.status === 'queued') this.#observed(get, proofs.parent, finish);
        else finish({ state: 'unknown' });
      }));
    }
    #settle(tx, current, identity, mapping, command, snapshot, proof, rawHex, parentProof) {
      need(current.preimage === snapshot.preimage && current.client_uuid === snapshot.client_uuid);
      this.#identity(identity, command); this.#verifier.binds(proof, command);
      if (current.status === 'acknowledged') {
        need(current.ack === rawHex); this.#confirmed(current, identity, mapping, command, proof, parentProof); return false;
      }
      need(current.status === 'sent' && identity.state === 'pending' && mapping === undefined);
      const key = this.#key(command.client_uuid); identity.state = 'confirmed'; identity.binding = { ...proof.result };
      if (command.kind === 'order') { need(parentProof); identity.customer = { ...parentProof.result, operation: command.predecessor }; }
      current.status = 'acknowledged'; current.ack = rawHex;
      tx.objectStore('mappings').add(this.#mapping(command, proof), key);
      tx.objectStore('identities').put(identity, key); tx.objectStore('operations').put(current, this.#key(command.operation)); return true;
    }
    async accept(operation, rawHex) {
      const key = this.#key(operation); need(raw(rawHex));
      const snapshot = await transaction(this.#db, 'readonly', ({ get, result }) => get('operations', key, result));
      const { command } = this.#operation(snapshot, operation); need(command.kind === 'customer' && ['sent', 'acknowledged'].includes(snapshot.status));
      const proof = await this.#verify(rawHex, command);
      return transaction(this.#db, 'readwrite', ({ tx, get, result }) => get('operations', key, current => {
        const latest = this.#operation(current, operation), identityKey = this.#key(command.client_uuid);
        get('identities', identityKey, identity => get('mappings', identityKey, mapping =>
          result(this.#settle(tx, current, identity, mapping, latest.command, snapshot, proof, rawHex))));
      }));
    }
    #read(get, operation, next) {
      get('operations', this.#key(operation), transport => {
        const { command } = this.#operation(transport, operation), key = this.#key(command.client_uuid);
        get('identities', key, identity => get('mappings', key, mapping => {
          this.#identity(identity, command);
          if (transport.status !== 'acknowledged') need(identity.state === 'pending' && mapping === undefined);
          this.#parent(get, command, transport.status !== 'queued', parent => next({ command, transport, identity, mapping, parent }));
        }));
      });
    }
    #snapshot(operation) { return transaction(this.#db, 'readonly', ({ get, result }) => this.#read(get, operation, result)); }
    async #proofs(state) {
      const { command, transport, identity, mapping, parent } = state, rawHex = transport.ack ?? transport.receivedAck;
      const own = rawHex ? await this.#verify(rawHex, command) : null; let parentProof = null;
      if (parent?.transport.status === 'acknowledged') {
        parentProof = await this.#verify(parent.transport.ack, parent.command);
        this.#confirmed(parent.transport, parent.identity, parent.mapping, parent.command, parentProof);
      }
      if (transport.status === 'acknowledged') this.#confirmed(transport, identity, mapping, command, own, parentProof);
      return { own, parent: parentProof };
    }
    async stageAck(operation, rawHex) {
      this.#key(operation); need(raw(rawHex));
      for (let attempt = 0; attempt < 2; attempt++) {
        const result = await this.#receive(operation, rawHex); if (result !== 'recheck') return result;
      }
      throw new EntityChainError();
    }
    async #receive(operation, rawHex) {
      const snapshot = await this.#snapshot(operation);
      need(snapshot.command.kind === 'order' && ['sent', 'acknowledged'].includes(snapshot.transport.status));
      const proof = await this.#verify(rawHex, snapshot.command);
      const parentProof = snapshot.parent.transport.status === 'acknowledged' ? (await this.#proofs(snapshot)).parent : null;
      return transaction(this.#db, 'readwrite', ({ tx, get, result }) => this.#read(get, operation, current => {
        need(current.transport.preimage === snapshot.transport.preimage); this.#verifier.binds(proof, current.command);
        need(current.transport.receivedAck === null || current.transport.receivedAck === rawHex);
        if (current.transport.status === 'acknowledged') {
          need(current.transport.ack === rawHex);
          if (!parentProof) return result('recheck'); // Een andere tab bevestigde intussen; nieuw snapshot en native bewijs, zonder write.
          need(current.parent.transport.ack === snapshot.parent.transport.ack);
          this.#confirmed(current.parent.transport, current.parent.identity, current.parent.mapping, current.parent.command, parentProof);
          this.#confirmed(current.transport, current.identity, current.mapping, current.command, proof, parentProof); return result(false);
        }
        need(current.transport.status === 'sent');
        if (current.transport.receivedAck === rawHex) return result(false);
        current.transport.receivedAck = rawHex; tx.objectStore('operations').put(current.transport, this.#key(operation)); result(true);
      }));
    }
    async resume(operation) {
      this.#key(operation); const snapshot = await this.#snapshot(operation);
      need(snapshot.command.kind === 'order' && raw(snapshot.transport.receivedAck));
      const proofs = await this.#proofs(snapshot);
      if (!proofs.parent) return { status: 'waiting-parent', changed: false };
      return transaction(this.#db, 'readwrite', ({ tx, get, result }) => this.#read(get, operation, current => {
        need(current.transport.preimage === snapshot.transport.preimage && current.transport.receivedAck === snapshot.transport.receivedAck
          && current.parent.transport.preimage === snapshot.parent.transport.preimage && current.parent.transport.ack === snapshot.parent.transport.ack);
        this.#confirmed(current.parent.transport, current.parent.identity, current.parent.mapping, current.parent.command, proofs.parent);
        const changed = this.#settle(tx, current.transport, current.identity, current.mapping, current.command,
          snapshot.transport, proofs.own, current.transport.receivedAck, proofs.parent);
        result({ status: 'acknowledged', changed });
      }));
    }
    #byClient(clientUuid) {
      const key = this.#key(clientUuid);
      return transaction(this.#db, 'readonly', ({ get, result }) => get('identities', key, identity => {
        if (!identity || identity.scope !== this.#scope) return result(null);
        this.#read(get, identity.operation, state => { need(state.command.client_uuid === clientUuid); result(state); });
      }));
    }
    async inspect(clientUuid) {
      const state = await this.#byClient(clientUuid); if (!state) return null;
      await this.#proofs(state);
      return { identity: state.identity, transport: state.transport, mapping: state.mapping ?? null };
    }
    #observation(input) {
      const fields = ['schema', ...context, 'kind', 'server_uuid', 'revision', 'deleted'];
      need(input && typeof input === 'object' && [Object.prototype, null].includes(Object.getPrototypeOf(input))
        && Reflect.ownKeys(input).length === fields.length && fields.every(key => {
          const d = Object.getOwnPropertyDescriptor(input, key), type = key === 'deleted' ? 'boolean'
            : ['tenant', 'generation', 'revision'].includes(key) ? 'number' : 'string';
          return d?.enumerable && Object.hasOwn(d, 'value') && typeof d.value === type;
        }));
      const value = structuredClone(input);
      need(value.schema === 'entity-existence-proof-v1' && context.every(k => value[k] === this.#expected[k])
        && ['customer', 'order'].includes(value.kind) && uuid(value.server_uuid)
        && Number.isSafeInteger(value.revision) && value.revision >= 0 && value.revision <= 1000000000);
      return value;
    }
    async observe(input) {
      const value = this.#observation(input), key = [this.#scope, value.kind, value.server_uuid];
      return transaction(this.#db, 'readwrite', ({ tx, get, result }) => get('observations', key, stored => {
        if (stored !== undefined) {
          const old = this.#observation(stored); need(old.kind === value.kind && old.server_uuid === value.server_uuid);
          if (old.revision > value.revision) return result(false);
          if (old.revision === value.revision) { need(old.deleted === value.deleted); return result(false); }
          need(!old.deleted || value.deleted);
        }
        tx.objectStore('observations').put(value, key); result(true);
      }));
    }
    #observed(get, proof, next) {
      if (!proof) return next({ state: 'unknown', revision: null });
      const { kind, server_uuid } = proof.result;
      get('observations', [this.#scope, kind, server_uuid], stored => {
        if (stored === undefined) return next({ state: 'unknown', revision: null });
        const value = this.#observation(stored); need(value.kind === kind && value.server_uuid === server_uuid);
        next({ state: value.deleted ? 'deleted' : 'live', revision: value.revision });
      });
    }
    #bindState(current, snapshot, proofs) {
      const same = (a, b) => a.preimage === b.preimage && a.status === b.status && a.ack === b.ack && a.receivedAck === b.receivedAck;
      need(same(current.transport, snapshot.transport));
      if (proofs.own) this.#verifier.binds(proofs.own, current.command);
      if (current.parent) {
        need(same(current.parent.transport, snapshot.parent.transport));
        if (proofs.parent) this.#confirmed(current.parent.transport, current.parent.identity, current.parent.mapping, current.parent.command, proofs.parent);
      }
      if (current.transport.status === 'acknowledged') this.#confirmed(current.transport, current.identity, current.mapping, current.command, proofs.own, proofs.parent);
    }
    async availability(clientUuid) {
      const snapshot = await this.#byClient(clientUuid); if (!snapshot) return null;
      const proofs = await this.#proofs(snapshot);
      return transaction(this.#db, 'readonly', ({ get, result }) => this.#read(get, snapshot.command.operation, current => {
        this.#bindState(current, snapshot, proofs);
        this.#observed(get, proofs.own, self => {
          const finish = customer => result({ self, customer, needsReview: self.state === 'deleted' || customer?.state === 'deleted' });
          if (current.command.kind === 'customer') finish(null); else this.#observed(get, proofs.parent, finish);
        });
      }));
    }

  }
  async function open(input, trust) {
    const expected = expectedContext(input); let verifier;
    try { verifier = await EntityAck.create(trust, expected); } catch { throw new EntityChainError(); }
    const db = await new Promise((resolve, reject) => {
      const request = indexedDB.open('offline-entity-chain-proof-v1', 2); let rejected = false, failure;
      const shape = names => {
        if ([...request.result.objectStoreNames].sort().join(',') !== [...names].sort().join(',')) return false;
        const tx = request.transaction || (names.length ? request.result.transaction(names) : null);
        return names.every(name => { const store = tx.objectStore(name); return store.keyPath === null && store.autoIncrement === false; });
      };
      request.onblocked = () => { rejected = true; failure = new EntityChainError(); reject(failure); };
      request.onupgradeneeded = event => {
        try {
          need(!rejected && [0, 1].includes(event.oldVersion) && shape(event.oldVersion ? stores.slice(0, 3) : []));
          for (const name of event.oldVersion ? ['observations'] : stores) request.result.createObjectStore(name);
        } catch (error) { failure = error; request.transaction.abort(); }
      };
      request.onsuccess = () => {
        if (rejected) return request.result.close();
        if (!shape(stores)) { request.result.close(); return reject(new EntityChainError()); }
        resolve(request.result);
      };
      request.onerror = () => reject(failure || request.error);
    });
    db.onversionchange = () => db.close(); return new Store(db, expected, verifier);
  }
  globalThis.EntityChain = Object.freeze({ open, EntityChainError });
})();
