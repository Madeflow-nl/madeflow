// Begrensde scalarintenties/transports/ACKs; geen encryptie, toegang of netwerkverzending.
(() => {
  const fields = ['schema', 'tenant', 'actor', 'workspace', 'generation', 'epoch', 'operation', 'object_id', 'base_revision', 'value', 'effect'];
  const context = ['tenant', 'actor', 'workspace', 'generation'], prefix = 'command-json-ascii-v1\n';
  class ChainError extends Error { constructor() { super('Lokale wijzigingsketen is ongeldig of gewijzigd'); this.name = 'ChainError'; } }
  const need = condition => { if (!condition) throw new ChainError(); };
  const full = (pattern, value) => typeof value === 'string' && pattern.exec(value)?.[0] === value;
  const uuid = value => full(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/, value);
  const integer = (value, low = 0) => Number.isSafeInteger(value) && value >= low && value <= 999999999;
  function copy(input, keys, nullableValue = false) {
    need(input && typeof input === 'object' && [Object.prototype, null].includes(Object.getPrototypeOf(input)));
    need(Reflect.ownKeys(input).length === keys.length && keys.every(key => {
      const d = Object.getOwnPropertyDescriptor(input, key), type = ['effect', 'deleted'].includes(key) ? 'boolean'
        : ['tenant', 'generation', 'epoch', 'object_id', 'base_revision', 'revision', 'value'].includes(key) ? 'number' : 'string';
      return d?.enumerable && Object.hasOwn(d, 'value') && (typeof d.value === type || nullableValue && key === 'value' && d.value === null);
    }));
    return structuredClone(input);
  }
  function transaction(db, mode, body) {
    return new Promise((resolve, reject) => {
      const tx = db.transaction(['chains', 'transports'], mode, { durability: 'strict' }); let result, failure;
      const guard = fn => (...args) => { try { fn(...args); } catch (error) { failure = error; tx.abort(); } };
      tx.oncomplete = () => resolve(result); tx.onabort = () => reject(failure || tx.error || new DOMException('Afgebroken', 'AbortError'));
      const get = (name, key, next) => { const r = tx.objectStore(name).get(key); r.onsuccess = guard(() => next(r.result)); };
      guard(() => body({ tx, get, guard, result: value => { result = value; } }))();
    });
  }
  class Store {
    #db; #expected; #scope; #verifier;
    constructor(db, expected, verifier) { this.#verifier = verifier; this.#db = db; this.#expected = expected; this.#scope = JSON.stringify(context.map(k => expected[k])); }
    close() { this.#db.close(); }
    #chainKey(id) { need(integer(id, 1)); return [this.#scope, id]; }
    #command(input) {
      try {
        const command = copy(input, fields), preimage = CommandAck.preimage(command);
        need(preimage.startsWith(prefix) && context.every(key => command[key] === this.#expected[key]) && uuid(command.operation));
        return { command, preimage };
      } catch { throw new ChainError(); }
    }
    #transport(transport, operation) {
      need(transport && transport.scope === this.#scope && transport.operation === operation && uuid(transport.intentId)
        && typeof transport.preimage === 'string' && transport.preimage.length <= 4096
        && ['queued', 'sent', 'acknowledged', 'superseded'].includes(transport.status)
        && (transport.issue === null || transport.status === 'sent' && ['server-refused', 'outcome-unknown'].includes(transport.issue))
        && (transport.supersedes === null || uuid(transport.supersedes) && transport.supersedes !== operation)
        && (transport.status === 'superseded' ? uuid(transport.supersededBy) && transport.supersededBy !== operation : transport.supersededBy === null));
      let input; try { input = JSON.parse(transport.preimage.slice(prefix.length)); } catch { throw new ChainError(); }
      const { command, preimage } = this.#command(input);
      need(preimage === transport.preimage && command.operation === operation && command.object_id === transport.objectId);
      if (transport.status !== 'acknowledged') need(transport.ack === null);
      return { command, preimage };
    }
    #chain(chain, id) {
      need(chain && chain.scope === this.#scope && chain.objectId === id && integer(chain.localRevision, 1)
        && typeof chain.deleted === 'boolean' && (chain.deleted ? chain.base?.value === null : integer(chain.base?.value))
        && [null, chain.deleted ? 'deleted' : 'base-changed'].includes(chain.review) && Number.isSafeInteger(chain.base.revision) && chain.base.revision >= 0 && chain.base.revision <= 1000000000
        && Array.isArray(chain.intents) && chain.intents.length >= 1 && chain.intents.length <= 64);
      const ids = new Set(), operations = new Set();
      chain.intents.forEach((intent, index) => {
        need(uuid(intent.id) && !ids.has(intent.id) && integer(intent.value)
          && intent.predecessor === (index ? chain.intents[index - 1].id : null)
          && ['pending', 'acknowledged'].includes(intent.state)
          && (intent.operation === null ? intent.state === 'pending' : uuid(intent.operation) && !operations.has(intent.operation)));
        ids.add(intent.id); if (intent.operation !== null) operations.add(intent.operation);
      });
    }
    #settle(tx, transport, chain, proof, command, envelope) {
      this.#chain(chain, command.object_id); this.#verifier.binds(proof, command);
      const intent = chain.intents.find(item => item.id === transport.intentId);
      need(intent && intent.operation === command.operation && intent.value === command.value);
      if (transport.status === 'acknowledged') {
        const saved = copy(transport.ack, ['alg', 'kid', 'payload', 'signature']);
        need(intent.state === 'acknowledged' && Object.keys(saved).every(key => saved[key] === envelope[key])
          && chain.base.revision >= proof.result.revision
          && (chain.base.revision !== proof.result.revision || !chain.deleted && chain.base.value === proof.result.value));
        return false;
      }
      need(transport.status === 'sent' && intent.state === 'pending' && chain.localRevision < 999999999);
      if (chain.base.revision < proof.result.revision) {
        need(!chain.deleted && chain.base.revision === command.base_revision);
        chain.base = { revision: proof.result.revision, value: proof.result.value };
      } else if (chain.base.revision === proof.result.revision) need(!chain.deleted && chain.base.value === proof.result.value);
      chain.localRevision++;
      intent.state = 'acknowledged'; transport.status = 'acknowledged'; transport.ack = envelope; transport.issue = null;
      chain.review = chain.intents.some(item => item.state === 'pending')
        ? chain.deleted ? 'deleted' : chain.base.revision > proof.result.revision ? 'base-changed' : null : null;
      tx.objectStore('chains').put(chain, this.#chainKey(command.object_id));
      tx.objectStore('transports').put(transport, [this.#expected.tenant, command.operation]);
      return true;
    }
    async accept(operation, suppliedEnvelope) {
      need(this.#verifier && uuid(operation)); const envelope = copy(suppliedEnvelope, ['alg', 'kid', 'payload', 'signature']);
      const key = [this.#expected.tenant, operation];
      const snapshot = await transaction(this.#db, 'readonly', ({ get, result }) => get('transports', key, result));
      const { command } = this.#transport(snapshot, operation); need(['sent', 'acknowledged'].includes(snapshot.status));
      let proof; try { proof = await this.#verifier.verify(envelope, command); } catch { throw new ChainError(); }
      return transaction(this.#db, 'readwrite', ({ tx, get, result }) => {
        get('transports', key, current => {
          const latest = this.#transport(current, operation);
          need(current.preimage === snapshot.preimage && current.intentId === snapshot.intentId && current.objectId === snapshot.objectId);
          get('chains', this.#chainKey(command.object_id), chain => result(this.#settle(tx, current, chain, proof, latest.command, envelope)));
        });
      });
    }
    #successor(chain, objectId, revision, intentId) {
      this.#chain(chain, objectId);
      need(chain.localRevision === revision && revision < 999999999 && !chain.deleted && chain.review === null);
      const index = chain.intents.findIndex(item => item.state === 'pending'), intent = chain.intents[index];
      need(index > 0 && intent.id === intentId && intent.operation === null);
      const previous = chain.intents[index - 1]; need(previous.state === 'acknowledged' && uuid(previous.operation));
      return { intent, previous };
    }
    #prepared(chain, current, snapshot, proof, previous, intent, operation) {
      const { command, preimage } = this.#transport(current, previous.operation);
      need(current.status === 'acknowledged' && preimage === snapshot.preimage && current.intentId === previous.id
        && current.objectId === chain.objectId && command.value === previous.value);
      const ack = copy(current.ack, ['alg', 'kid', 'payload', 'signature']);
      need(Object.keys(ack).every(key => ack[key] === snapshot.ack[key])); this.#verifier.binds(proof, command);
      need(chain.base.revision === proof.result.revision && chain.base.value === proof.result.value);
      const next = this.#command({ ...command, operation, base_revision: chain.base.revision, value: intent.value });
      return { scope: this.#scope, objectId: chain.objectId, intentId: intent.id, operation,
        preimage: next.preimage, status: 'queued', ack: null, issue: null, supersedes: null, supersededBy: null };
    }
    async prepare(objectId, expectedRevision, intentId, operation) {
      need(this.#verifier && integer(expectedRevision, 1) && uuid(intentId) && uuid(operation)); const key = this.#chainKey(objectId);
      const snapshot = await transaction(this.#db, 'readonly', ({ get, result }) => get('chains', key, chain => {
        const { previous } = this.#successor(chain, objectId, expectedRevision, intentId);
        get('transports', [this.#expected.tenant, previous.operation], result);
      }));
      need(snapshot?.status === 'acknowledged'); const { command } = this.#transport(snapshot, snapshot.operation);
      let proof; try { proof = await this.#verifier.verify(snapshot.ack, command); } catch { throw new ChainError(); }
      return transaction(this.#db, 'readwrite', ({ tx, get, guard, result }) => get('chains', key, chain => {
        const { intent, previous } = this.#successor(chain, objectId, expectedRevision, intentId);
        get('transports', [this.#expected.tenant, previous.operation], current => {
          const next = this.#prepared(chain, current, snapshot, proof, previous, intent, operation);
          const count = tx.objectStore('transports').index('object').count(key);
          count.onsuccess = guard(() => {
            need(count.result < 64); intent.operation = operation; chain.localRevision++;
            tx.objectStore('chains').put(chain, key);
            tx.objectStore('transports').add(next, [this.#expected.tenant, operation]); result(next.preimage);
          });
        });
      }));
    }
    async replaceQueued(objectId, expectedRevision, intentId, oldOperation, operation) {
      need(integer(expectedRevision, 1) && uuid(intentId) && uuid(oldOperation) && uuid(operation)); const key = this.#chainKey(objectId);
      return transaction(this.#db, 'readwrite', ({ tx, get, guard, result }) => get('chains', key, chain => {
        this.#chain(chain, objectId);
        need(chain.localRevision === expectedRevision && expectedRevision < 999999999 && !chain.deleted && chain.review === 'base-changed');
        const intent = chain.intents.find(item => item.state === 'pending');
        need(intent && intent.id === intentId && intent.operation === oldOperation);
        get('transports', [this.#expected.tenant, oldOperation], current => {
          const { command } = this.#transport(current, oldOperation);
          need(current.status === 'queued' && current.intentId === intentId && current.objectId === objectId
            && command.value === intent.value && chain.base.revision > command.base_revision);
          const next = this.#command({ ...command, operation, base_revision: chain.base.revision, value: intent.value });
          const count = tx.objectStore('transports').index('object').count(key);
          count.onsuccess = guard(() => {
            need(count.result < 64); current.status = 'superseded'; current.supersededBy = operation;
            intent.operation = operation; chain.localRevision++; chain.review = null;
            tx.objectStore('transports').put(current, [this.#expected.tenant, oldOperation]);
            tx.objectStore('chains').put(chain, key);
            tx.objectStore('transports').add({ scope: this.#scope, objectId, intentId, operation, preimage: next.preimage,
              status: 'queued', ack: null, issue: null, supersedes: oldOperation, supersededBy: null }, [this.#expected.tenant, operation]);
            result(next.preimage);
          });
        });
      }));
    }
    async recordIssue(operation, expectedRevision, reason) {
      need(uuid(operation) && integer(expectedRevision, 1) && ['server-refused', 'outcome-unknown'].includes(reason));
      return transaction(this.#db, 'readwrite', ({ tx, get, result }) => get('transports', [this.#expected.tenant, operation], transport => {
        const { command } = this.#transport(transport, operation); need(transport.status === 'sent');
        const key = this.#chainKey(command.object_id);
        get('chains', key, chain => {
          this.#chain(chain, command.object_id); need(chain.localRevision === expectedRevision);
          const intent = chain.intents.find(item => item.state === 'pending');
          need(intent && intent.id === transport.intentId && intent.operation === operation && intent.value === command.value);
          if (transport.issue === reason) return result(false);
          need(chain.localRevision < 999999999); transport.issue = reason; chain.localRevision++;
          tx.objectStore('transports').put(transport, [this.#expected.tenant, operation]);
          tx.objectStore('chains').put(chain, key); result(true);
        });
      }));
    }
    async observe(input) {
      const event = copy(input, ['schema', ...context, 'object_id', 'revision', 'value', 'deleted'], true);
      need(event.schema === 'operation-feed-proof-v1' && context.every(key => event[key] === this.#expected[key])
        && (integer(event.revision) || event.revision === 1000000000) && (event.deleted ? event.value === null : integer(event.value)));
      const key = this.#chainKey(event.object_id);
      return transaction(this.#db, 'readwrite', ({ tx, get, result }) => get('chains', key, chain => {
        this.#chain(chain, event.object_id);
        if (event.revision < chain.base.revision) return result(false);
        if (event.revision === chain.base.revision) {
          need(event.deleted === chain.deleted && event.value === chain.base.value); return result(false);
        }
        need(chain.localRevision < 999999999 && (!chain.deleted || event.deleted));
        chain.base = { revision: event.revision, value: event.value }; chain.deleted = event.deleted; chain.localRevision++;
        chain.review = chain.intents.some(item => item.state === 'pending') ? event.deleted ? 'deleted' : 'base-changed' : null;
        tx.objectStore('chains').put(chain, key); result(true); // Feed sluit zelf nooit een intentie of transport af.
      }));
    }
    async start(input, confirmedValue, intentId) {
      const { command: c, preimage } = this.#command(input); need(integer(confirmedValue) && uuid(intentId));
      const key = this.#chainKey(c.object_id);
      return transaction(this.#db, 'readwrite', ({ tx, result }) => {
        tx.objectStore('chains').add({ scope: this.#scope, objectId: c.object_id, localRevision: 1,
          base: { revision: c.base_revision, value: confirmedValue }, deleted: false, review: null,
          intents: [{ id: intentId, predecessor: null, value: c.value, operation: c.operation, state: 'pending' }] }, key);
        tx.objectStore('transports').add({ scope: this.#scope, objectId: c.object_id, intentId,
          operation: c.operation, preimage, status: 'queued', ack: null, issue: null, supersedes: null, supersededBy: null }, [this.#expected.tenant, c.operation]);
        result(1);
      });
    }
    async append(objectId, expectedRevision, intentId, value) {
      const key = this.#chainKey(objectId); need(integer(expectedRevision, 1) && uuid(intentId) && integer(value));
      return transaction(this.#db, 'readwrite', ({ tx, get, result }) => {
        get('chains', key, chain => {
          this.#chain(chain, objectId); need(chain.localRevision === expectedRevision && chain.localRevision < 999999999);
          need(chain.intents.length < 64 && !chain.intents.some(intent => intent.id === intentId));
          chain.intents.push({ id: intentId, predecessor: chain.intents.at(-1).id, value, operation: null, state: 'pending' });
          if (chain.deleted) chain.review = 'deleted';
          chain.localRevision++; tx.objectStore('chains').put(chain, key); result(chain.localRevision);
        });
      });
    }
    async markSent(operation) {
      need(uuid(operation));
      return transaction(this.#db, 'readwrite', ({ tx, get, result }) => {
        get('transports', [this.#expected.tenant, operation], transport => {
          need(transport && transport.scope === this.#scope && transport.operation === operation && ['queued', 'sent'].includes(transport.status));
          const { command, preimage } = this.#transport(transport, operation);
          get('chains', this.#chainKey(command.object_id), chain => {
            this.#chain(chain, command.object_id);
            const intent = chain.intents.find(item => item.id === transport.intentId);
            need(intent && intent.operation === operation && intent.value === command.value && intent.state === 'pending');
            if (transport.status === 'queued') {
              need(!chain.deleted && chain.review === null && chain.base.revision === command.base_revision
                && chain.intents.find(item => item.state === 'pending').id === intent.id);
              transport.status = 'sent'; tx.objectStore('transports').put(transport, [this.#expected.tenant, operation]);
            }
            result(preimage); // Alleen een lokale statusovergang; deze proef voert geen request uit.
          });
        });
      });
    }
    async inspect(objectId) {
      const key = this.#chainKey(objectId);
      return transaction(this.#db, 'readonly', ({ tx, get, guard, result }) => {
        get('chains', key, chain => {
          if (!chain) return result(null);
          this.#chain(chain, objectId);
          const request = tx.objectStore('transports').index('object').getAll(key, 65);
          request.onsuccess = guard(() => {
            need(request.result.length <= 64);
            const pending = chain.intents.filter(intent => intent.state === 'pending'), issues = [], byOperation = new Map();
            for (const transport of request.result) {
              const { command } = this.#transport(transport, transport.operation); need(transport.objectId === objectId && !byOperation.has(transport.operation));
              byOperation.set(transport.operation, { transport, command });
              if (transport.issue !== null) {
                need(pending.some(intent => intent.id === transport.intentId && intent.operation === transport.operation && intent.value === command.value));
                issues.push({ operation: transport.operation, reason: transport.issue });
              }
            }
            for (const intent of chain.intents.filter(item => item.operation !== null)) {
              const entry = byOperation.get(intent.operation);
              need(entry && entry.transport.intentId === intent.id && entry.command.value === intent.value
                && (intent.state === 'acknowledged' ? entry.transport.status === 'acknowledged' : ['queued', 'sent'].includes(entry.transport.status)));
            }
            result({ chain, transports: request.result, issues, needsReview: chain.review !== null || issues.length > 0,
              visible: pending.length ? pending.at(-1).value : chain.deleted ? null : chain.base.value });
          });
        });
      });
    }
  }
  async function open(input, suppliedTrust) {
    const expected = copy(input, context);
    need(integer(expected.tenant, 1) && integer(expected.generation, 1) && ['writer_a', 'writer_b'].includes(expected.actor)
      && full(/^[a-z0-9-]{1,80}$/, expected.workspace));
    let verifier = null;
    if (suppliedTrust !== undefined) {
      const trust = copy(suppliedTrust, ['issuer', 'kid', 'spki']);
      need(trust.issuer === 'offline-proof-ack-issuer' && trust.kid === 'ack-key-1' && full(/^[a-f0-9]{182}$/, trust.spki));
      try { verifier = await CommandAck.create(trust, expected); } catch { throw new ChainError(); }
    }
    const db = await new Promise((resolve, reject) => {
      const request = indexedDB.open('offline-operation-chain-proof-v1', 1);
      request.onupgradeneeded = () => {
        request.result.createObjectStore('chains');
        request.result.createObjectStore('transports').createIndex('object', ['scope', 'objectId']);
      };
      request.onsuccess = () => resolve(request.result); request.onerror = () => reject(request.error);
    });
    db.onversionchange = () => db.close(); return new Store(db, expected, verifier);
  }
  globalThis.OperationChain = Object.freeze({ open, ChainError });
})();
