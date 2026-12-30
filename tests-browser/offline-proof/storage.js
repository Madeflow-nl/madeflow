// Synthetische IndexedDB-proef. Scopebinding is geen productie-authenticatie.
(() => {
  const id = value => typeof value === 'string' && /^[a-z0-9-]{1,80}$/.test(value);
  const copy = value => JSON.parse(JSON.stringify(value, (key, item) => {
    if (['undefined', 'function', 'symbol'].includes(typeof item)
      || (typeof item === 'number' && !Number.isFinite(item))) throw new Error('Ongeldige JSON-invoer');
    return item;
  }));

  function transaction(db, names, mode, body) {
    return new Promise((resolve, reject) => {
      const tx = db.transaction(names, mode, { durability: 'strict' });
      let value, failure;
      const fail = error => { failure = error; tx.abort(); };
      const store = name => tx.objectStore(name);
      const get = (name, key, callback) => {
        const request = store(name).get(key);
        request.onsuccess = () => {
          try { callback(request.result); } catch (error) { fail(error); }
        };
      };
      tx.oncomplete = () => resolve(value);
      tx.onabort = () => reject(failure || tx.error || new Error('Transactie afgebroken'));
      try { body({ store, get, fail, result: result => { value = result; } }); }
      catch (error) { fail(error); }
    });
  }

  const sorted = (key, v) => v && typeof v === 'object' && !Array.isArray(v) ? Object.fromEntries(Object.keys(v).sort().map(k => [k, v[k]])) : v;
  const CHUNK = 1024 * 1024;
  const hash = async bytes => [...new Uint8Array(await crypto.subtle.digest('SHA-256', bytes))]
    .map(byte => byte.toString(16).padStart(2, '0')).join('');
  function validDocument(doc) {
    const digest = value => typeof value === 'string' && /^[a-f0-9]{64}$/.test(value);
    return doc && id(doc.id) && ['application/octet-stream', 'application/pdf', 'image/png'].includes(doc.mime)
      && Number.isSafeInteger(doc.bytes) && doc.bytes > 0 && doc.bytes <= 256 * CHUNK
      && digest(doc.hash) && Array.isArray(doc.parts) && doc.parts.length === Math.ceil(doc.bytes / CHUNK)
      && doc.parts.every(digest);
  }

  class Store {
    #db;
    #scope;
    constructor(db, scope) { this.#db = db; this.#scope = scope; }
    close() { this.#db.close(); }

    async begin(generation, cursor, expected, documents = []) {
      if (!id(generation) || !Number.isSafeInteger(cursor) || cursor < 1
        || !Number.isSafeInteger(expected) || expected < 0) throw new Error('Ongeldige basis');
      const docs = copy(documents);
      if (!Array.isArray(docs) || !docs.every(validDocument)
        || new Set(docs.map(doc => doc.id)).size !== docs.length) throw new Error('Ongeldig documentmanifest');
      return transaction(this.#db, ['generations', 'documents'], 'readwrite', ({ store }) => {
        store('generations').add({ generation, cursor, expected, count: 0, revision: 0,
          documents: docs.length, phase: 'building' }, [this.#scope, generation]);
        for (const doc of docs) store('documents').add({ ...doc, stage: [this.#scope, generation] },
          [this.#scope, generation, doc.id]);
      });
    }

    async append(generation, records) {
      const rows = copy(records);
      if (!id(generation) || !Array.isArray(rows) || rows.length < 1 || rows.length > 1000
        || rows.some(row => !id(row.id) || !row.data || typeof row.data !== 'object')
        || new Set(rows.map(row => row.id)).size !== rows.length) throw new Error('Ongeldige records');
      return transaction(this.#db, ['generations', 'base'], 'readwrite', ({ store, get }) => {
        get('generations', [this.#scope, generation], stage => {
          if (stage?.phase !== 'building') throw new Error('Basis is niet schrijfbaar');
          let remaining = rows.length;
          for (const row of rows) get('base', [this.#scope, generation, row.id], previous => {
            if (previous && JSON.stringify(previous) !== JSON.stringify(row.data)) throw new Error('Record wijkt af');
            if (!previous) {
              store('base').add(row.data, [this.#scope, generation, row.id]);
              stage.count++;
              stage.revision++;
            }
            if (stage.count > stage.expected) throw new Error('Te veel records');
            if (--remaining === 0) store('generations').put(stage, [this.#scope, generation]);
          });
        });
      });
    }

    async seal(generation) {
      const snapshot = await this.#get('generations', [this.#scope, generation]);
      if (snapshot?.phase !== 'building' || snapshot.count !== snapshot.expected) throw new Error('Onvolledige basis');
      await this.#checkDocuments(generation, snapshot.documents);
      return transaction(this.#db, ['generations'], 'readwrite', ({ store, get }) => {
        get('generations', [this.#scope, generation], stage => {
          if (stage?.phase !== 'building' || stage.revision !== snapshot.revision) throw new Error('Basis gewijzigd tijdens controle');
          stage.phase = 'sealed';
          store('generations').put(stage, [this.#scope, generation]);
        });
      });
    }

    async #get(name, key) {
      return transaction(this.#db, [name], 'readonly', ({ get, result }) => get(name, key, result));
    }

    async writeChunk(generation, documentId, index, input) {
      if (!id(generation) || !id(documentId) || !Number.isSafeInteger(index) || index < 0
        || !(input instanceof Uint8Array)) throw new Error('Ongeldig documentdeel');
      const bytes = new Uint8Array(input); // Kopie voor de eerste await, geen wijzigbare aanroepersbuffer.
      const doc = await this.#get('documents', [this.#scope, generation, documentId]);
      if (!doc || !validDocument(doc)) throw new Error('Onbekend document');
      if (index >= doc.parts.length || bytes.length !== Math.min(CHUNK, doc.bytes - index * CHUNK)) {
        throw new Error('Ongeldig documentdeel');
      }
      if (await hash(bytes) !== doc.parts[index]) throw new Error('Beschadigd documentdeel');
      return transaction(this.#db, ['generations', 'chunks'], 'readwrite', ({ get, store }) => {
        get('generations', [this.#scope, generation], stage => {
          if (stage?.phase !== 'building') throw new Error('Basis is niet schrijfbaar');
          store('chunks').put(bytes, [this.#scope, generation, documentId, index]);
          stage.revision++;
          store('generations').put(stage, [this.#scope, generation]);
        });
      });
    }

    async #parts(generation, documentId) {
      return transaction(this.#db, ['documents', 'chunks'], 'readonly', ({ get, store, result }) => {
        get('documents', [this.#scope, generation, documentId], doc => {
          if (!doc || !validDocument(doc)) throw new Error('Onbekend document');
          const range = IDBKeyRange.bound([this.#scope, generation, documentId, 0],
            [this.#scope, generation, documentId, Number.MAX_SAFE_INTEGER]);
          const request = store('chunks').getAll(range);
          const keys = store('chunks').getAllKeys(range);
          keys.onsuccess = () => result({ doc, parts: request.result, keys: keys.result });
        });
      });
    }

    async #document(generation, documentId) {
      const { doc, parts, keys } = await this.#parts(generation, documentId);
      if (parts.length !== doc.parts.length) throw new Error('Onvolledig document');
      for (let index = 0; index < parts.length; index++) {
        if (keys[index][3] !== index || !(parts[index] instanceof Uint8Array)
          || parts[index].length !== Math.min(CHUNK, doc.bytes - index * CHUNK)
          || await hash(parts[index]) !== doc.parts[index]) throw new Error('Beschadigd documentdeel');
      }
      const blob = new Blob(parts, { type: doc.mime });
      if (blob.size !== doc.bytes || await hash(await blob.arrayBuffer()) !== doc.hash) throw new Error('Beschadigd document');
      return blob;
    }

    async missingChunks(generation, documentId) {
      if (!id(generation) || !id(documentId)) throw new Error('Ongeldig document');
      const { doc, parts, keys } = await this.#parts(generation, documentId);
      const received = new Map(keys.map((key, index) => [key[3], parts[index]])), missing = [];
      for (let index = 0; index < doc.parts.length; index++) {
        const bytes = received.get(index);
        if (!(bytes instanceof Uint8Array) || bytes.length !== Math.min(CHUNK, doc.bytes - index * CHUNK)
          || await hash(bytes) !== doc.parts[index]) missing.push(index);
      }
      return missing;
    }

    async #checkDocuments(generation, expected) {
      const docs = await transaction(this.#db, ['documents'], 'readonly', ({ store, result }) => {
        const request = store('documents').index('stage').getAll([this.#scope, generation]);
        request.onsuccess = () => result(request.result);
      });
      if (docs.length !== expected) throw new Error('Onvolledig documentmanifest');
      for (const doc of docs) await this.#document(generation, doc.id);
    }

    async readDocument(documentId) {
      if (!id(documentId)) throw new Error('Ongeldig document');
      const head = await this.#get('meta', this.#scope);
      if (!head) throw new Error('Geen actieve basis');
      return this.#document(head.generation, documentId);
    }

    async ready() {
      try {
        const head = await this.#get('meta', this.#scope);
        if (!head) return false;
        const stage = await this.#get('generations', [this.#scope, head.generation]);
        if (stage?.phase !== 'active' || stage.count !== stage.expected) return false;
        await this.#checkDocuments(head.generation, stage.documents);
        const current = await this.#get('meta', this.#scope);
        return current?.generation === head.generation && current.cursor === head.cursor;
      } catch { return false; }
    }

    // Alleen-lezen: generatie en cursor van de actieve basis, of null.
    async head() {
      const head = await this.#get('meta', this.#scope);
      return head ? { generation: head.generation, cursor: head.cursor } : null;
    }

    async activate(generation, expectedHead) {
      const snapshot = await this.#get('generations', [this.#scope, generation]);
      if (snapshot?.phase !== 'sealed') throw new Error('Ongeldige activatie');
      await this.#checkDocuments(generation, snapshot.documents);
      return transaction(this.#db, ['meta', 'generations'], 'readwrite', ({ store, get }) => {
        get('meta', this.#scope, head => {
          if ((head?.generation || null) !== expectedHead) throw new Error('Actieve basis gewijzigd');
          get('generations', [this.#scope, generation], stage => {
            if (stage?.phase !== 'sealed' || stage.revision !== snapshot.revision
              || stage.cursor <= (head?.cursor || 0)) throw new Error('Ongeldige activatie');
            store('meta').put({ generation, cursor: stage.cursor }, this.#scope);
            stage.phase = 'active';
            store('generations').put(stage, [this.#scope, generation]);
          });
        });
      });
    }

    async read(objectId) {
      if (!id(objectId)) throw new Error('Ongeldig object');
      return transaction(this.#db, ['meta', 'base', 'overlay'], 'readonly', ({ get, result }) => {
        get('meta', this.#scope, head => {
          if (!head) return result(null);
          get('base', [this.#scope, head.generation, objectId], base => {
            get('overlay', [this.#scope, objectId], overlay => result({
              ...head, base: base || null, value: overlay?.value || base || null,
              localRevision: overlay?.revision || 0,
            }));
          });
        });
      });
    }

    async edit(objectId, expectedHead, expectedRevision, operationId, value) {
      if (!id(objectId) || !id(operationId) || !value || typeof value !== 'object'
        || !Number.isSafeInteger(expectedRevision) || expectedRevision < 0) throw new Error('Ongeldige wijziging');
      const data = copy(value);
      return transaction(this.#db, ['meta', 'overlay', 'pending'], 'readwrite', ({ store, get }) => {
        get('meta', this.#scope, head => {
          if (!head || head.generation !== expectedHead) throw new Error('Actieve basis gewijzigd');
          get('overlay', [this.#scope, objectId], previous => {
            if ((previous?.revision || 0) !== expectedRevision) throw new Error('Verouderde lokale revisie');
            store('overlay').put({ value: data, revision: expectedRevision + 1 }, [this.#scope, objectId]);
            // Een late unieke-sleutelfout moet ook de bovenstaande write terugrollen.
            store('pending').add({ scope: this.#scope, operationId, objectId, value: data,
              baseGeneration: expectedHead, localRevision: expectedRevision + 1 }, [this.#scope, operationId]);
          });
        });
      });
    }

    // Alleen-lezen, één transactie: een wachtende wijziging op een oudere basis is een conflict
    // zodra de rij in de actieve basis afwijkt van de rij waarop de wijziging is gemaakt.
    async conflicts() {
      const same = (a, b) => JSON.stringify(a ?? null, sorted) === JSON.stringify(b ?? null, sorted);
      return transaction(this.#db, ['meta', 'pending', 'base'], 'readonly', ({ store, get, result }) => {
        const found = []; result(found);
        get('meta', this.#scope, head => {
          const request = store('pending').index('scope').getAll(this.#scope);
          request.onsuccess = () => {
            for (const row of request.result) {
              if (!head || row.baseGeneration === head.generation) { if (!head) found.push({ operationId: row.operationId, objectId: row.objectId }); continue; }
              get('base', [this.#scope, row.baseGeneration, row.objectId], before => get('base', [this.#scope, head.generation, row.objectId], now => {
                if (!same(before, now)) found.push({ operationId: row.operationId, objectId: row.objectId });
              }));
            }
          };
        });
      });
    }

    async pending() {
      return transaction(this.#db, ['pending'], 'readonly', ({ store, result }) => {
        const request = store('pending').index('scope').getAll(this.#scope);
        request.onsuccess = () => result(request.result);
      });
    }
  }

  async function open(scope) {
    if (!scope || !['tenant', 'actor', 'workspace'].every(key => id(scope[key]))) throw new Error('Ongeldige scope');
    const binding = JSON.stringify([scope.tenant, scope.actor, scope.workspace]);
    return new Promise((resolve, reject) => {
      const request = indexedDB.open('offline-storage-proof-v1', 2);
      let blocked = false;
      request.onupgradeneeded = () => {
        for (const name of ['meta', 'generations', 'base', 'overlay', 'pending', 'documents', 'chunks']) {
          if (request.result.objectStoreNames.contains(name)) continue;
          const store = request.result.createObjectStore(name);
          if (name === 'pending') store.createIndex('scope', 'scope');
          if (name === 'documents') store.createIndex('stage', 'stage');
        }
      };
      request.onerror = () => reject(request.error);
      request.onblocked = () => { blocked = true; reject(new Error('Database-update geblokkeerd')); };
      request.onsuccess = () => {
        if (blocked) return request.result.close();
        request.result.onversionchange = () => request.result.close();
        resolve(new Store(request.result, binding));
      };
    });
  }
  globalThis.ProofStore = { open };
})();
