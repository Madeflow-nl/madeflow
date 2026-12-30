// Vaste IPC-acties voor één eigen proefbrowser; geen vrije scripts of commando's.
const { resolve, join } = require('node:path');
const { realpathSync, statSync } = require('node:fs');
const playwright = require(join(__dirname, 'node_modules/playwright-core'));
if (require(join(__dirname, 'node_modules/playwright-core/package.json')).version !== '1.64.0') throw new Error('Onbekende worker-runtime');
let context, page, scalarDialog, scalarRunning, busy = false, opened = false, stopping = false;
const send = value => { if (process.connected) process.send(value); };
process.once('disconnect', () => process.exit(stopping ? 0 : 1));
process.once('SIGTERM', () => process.exit(1)); // Playwrights eigen exit-handler ruimt zijn geregistreerde browsergroep op.

async function open(input) {
  if (opened || !input || Object.keys(input).sort().join(',') !== 'engine,origin,profile'
    || !['chromium', 'webkit'].includes(input.engine) || typeof input.origin !== 'string' || /^http:\/\/127\.0\.0\.1:[1-9][0-9]{0,4}$/.exec(input.origin)?.[0] !== input.origin
    || typeof input.profile !== 'string' || realpathSync(input.profile) !== resolve(input.profile)
    || !statSync(input.profile).isDirectory() || statSync(input.profile).uid !== process.getuid()) throw new Error('Ongeldige eigen browserstart');
  opened = true;
  context = await playwright[input.engine].launchPersistentContext(input.profile, {
    headless: true, serviceWorkers: 'allow',
    env: Object.fromEntries(['PATH', 'HOME', 'TMPDIR'].filter(k => process.env[k]).map(k => [k, process.env[k]])),
  });
  context.browser().once('disconnected', () => send({ event: 'disconnected' }));
  page = await context.newPage(); await page.goto(input.origin + '?tenant=tenant-a&actor=actor-a');
  await page.getByRole('button', { name: 'Proef voorbereiden' }).click();
  await page.locator('#status').filter({ hasText: 'Proef gereed' }).waitFor();
  return { browserVersion: context.browser().version() };
}
async function seed(marker) {
  if (!page || typeof marker !== 'string' || marker.length > 80 || /^[a-z0-9-]+$/.exec(marker)?.[0] !== marker) throw new Error('Ongeldige proefmarker');
  return page.evaluate(async marker => {
    const db = await new Promise((resolve, reject) => {
      const r = indexedDB.open('offline-owned-process-v1', 1); r.onupgradeneeded = () => r.result.createObjectStore('probe');
      r.onsuccess = () => resolve(r.result); r.onerror = () => reject(r.error);
    });
    try { return await new Promise((resolve, reject) => {
      const tx = db.transaction('probe', 'readwrite', { durability: 'strict' }); tx.objectStore('probe').put(marker, 'marker');
      tx.oncomplete = () => resolve(marker); tx.onabort = () => reject(tx.error);
    }); } finally { db.close(); }
  }, marker);
}
async function scalarSeed() {
  if (!page) throw new Error('Geen eigen proefpagina');
  return page.evaluate(async () => {
    const f = SCALAR_CRASH, s = await OperationChain.open(f.context, f.trust);
    try {
      await s.start(f.commands[0], 10, '00000000-0000-4000-8000-000000000101');
      await s.markSent(f.commands[0].operation); await s.append(1, 1, '00000000-0000-4000-8000-000000000102', 15);
      return await s.inspect(1);
    } finally { s.close(); }
  });
}
// Vaste seed en ruwe snapshot delen één gecontroleerde lifecycle.
async function mutationSeed(action) {
  if (!page || !['start', 'append', 'send', 'prepare', 'replace', 'feed', 'issue'].includes(action)) throw new Error('Onbekende vaste mutatieproef');
  return page.evaluate(async action => {
    const f = SCALAR_CRASH, s = await OperationChain.open(f.context, f.trust);
    try {
      if (action !== 'start') await s.start(f.commands[0], 10, '00000000-0000-4000-8000-000000000101');
      if (['prepare', 'replace', 'feed', 'issue'].includes(action)) {
        await s.markSent(f.commands[0].operation); await s.append(1, 1, '00000000-0000-4000-8000-000000000102', 15);
        if (['prepare', 'replace'].includes(action)) {
          const raw = Uint8Array.from(f.envelopes[0].match(/../g), h => parseInt(h, 16));
          await s.accept(f.commands[0].operation, JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(raw)));
        }
        if (action === 'replace') {
          await s.prepare(1, 3, '00000000-0000-4000-8000-000000000102', f.commands[1].operation);
          await s.observe({ schema: 'operation-feed-proof-v1', ...f.context, object_id: 1, revision: 2, value: 17, deleted: false });
        }
      }
    }
    finally { s.close(); }
    const db = await new Promise((resolve, reject) => {
      const r = indexedDB.open('offline-operation-chain-proof-v1'); r.onupgradeneeded = () => r.transaction.abort();
      r.onsuccess = () => resolve(r.result); r.onerror = () => reject(r.error);
    });
    try { return await new Promise((resolve, reject) => {
      const tx = db.transaction(['chains', 'transports']), result = {};
      for (const name of ['chains', 'transports']) {
        const store = tx.objectStore(name), keys = store.getAllKeys(undefined, 65), values = store.getAll(undefined, 65);
        values.onsuccess = () => { result[name] = { keys: keys.result, values: values.result }; };
      }
      tx.oncomplete = () => resolve(result); tx.onabort = () => reject(tx.error);
    }); } finally { db.close(); }
  }, action);
}
// Vaste entityseed en begrensde digest houden rawACKs buiten de worker-IPC.
async function entitySeed(scenario) {
  if (!page || !['entity-order-start', 'entity-order-send', 'entity-order-stage', 'entity-customer-accept', 'entity-order-resume', 'entity-order-delete'].includes(scenario)) throw new Error('Onbekende vaste entityproef');
  return page.evaluate(async scenario => {
    const f = ENTITY_CRASH, s = await EntityChain.open(f.context, f.trust);
    try {
      await s.start(f.commands[0]);
      if (['entity-customer-accept', 'entity-order-resume', 'entity-order-delete'].includes(scenario)) {
        await s.markSent(f.commands[0].operation); await s.start(f.commands[1]); await s.markSent(f.commands[1].operation);
        await s.stageAck(f.commands[1].operation, f.envelopes[1]);
        if (scenario !== 'entity-customer-accept') await s.accept(f.commands[0].operation, f.envelopes[0]);
        if (scenario === 'entity-order-delete') await s.resume(f.commands[1].operation);
        for (const [index, raw] of f.envelopes.entries()) {
          const payload = JSON.parse(JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(Uint8Array.from(raw.match(/../g), h => parseInt(h, 16)))).payload);
          const deleted = index === 0 || scenario !== 'entity-order-delete';
          await s.observe({ schema: 'entity-existence-proof-v1', ...f.context, kind: payload.result.kind,
            server_uuid: payload.result.server_uuid, revision: deleted ? 2 : 1, deleted });
        }
      } else {
        if (scenario !== 'entity-order-start') await s.markSent(f.commands[0].operation);
        if (scenario === 'entity-order-send') await s.accept(f.commands[0].operation, f.envelopes[0]);
        if (scenario !== 'entity-order-start') await s.start(f.commands[1]);
        if (scenario === 'entity-order-stage') await s.markSent(f.commands[1].operation);
      }
    } finally { s.close(); }
    const db = await new Promise((resolve, reject) => {
      const r = indexedDB.open('offline-entity-chain-proof-v1'); r.onupgradeneeded = () => r.transaction.abort();
      r.onsuccess = () => resolve(r.result); r.onerror = () => reject(r.error);
    });
    let snapshot;
    try { snapshot = await new Promise((resolve, reject) => {
      const names = ['identities', 'operations', 'mappings', 'observations'], tx = db.transaction(names), rows = {};
      for (const name of names) {
        const store = tx.objectStore(name), keys = store.getAllKeys(undefined, 65), values = store.getAll(undefined, 65);
        values.onsuccess = () => { rows[name] = { keys: keys.result, values: values.result }; };
      }
      tx.oncomplete = () => resolve({ version: db.version, stores: [...db.objectStoreNames], rows }); tx.onabort = () => reject(tx.error);
    }); } finally { db.close(); }
    const canonical = value => Array.isArray(value) ? value.map(canonical) : value && typeof value === 'object'
      ? Object.fromEntries(Object.keys(value).sort().map(k => [k, canonical(value[k])])) : value;
    const hash = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(JSON.stringify(canonical(snapshot))));
    return { schema: 'entity-crash-seed-v1', scenario,
      counts: Object.fromEntries(Object.entries(snapshot.rows).map(([name, rows]) => [name, rows.values.length])),
      sha256: [...new Uint8Array(hash)].map(b => b.toString(16).padStart(2, '0')).join('') };
  }, scenario);
}
// Echte schema1-seed met huidige receiptbytes; de nieuwe applicatie-open draait pas bij de barrière.
async function schemaSeed(value) {
  if (!page || value !== null) throw new Error('Schema-seed heeft geen vrije invoer');
  return page.evaluate(async () => {
    const name = 'offline-entity-chain-proof-v1', f = ENTITY_CRASH, names = ['identities', 'operations', 'mappings'];
    if ((await indexedDB.databases()).some(info => info.name === name)) throw new Error('Schema-seed is niet leeg');
    const db = await new Promise((resolve, reject) => {
      const r = indexedDB.open(name, 1); r.onupgradeneeded = () => names.forEach(name => r.result.createObjectStore(name));
      r.onsuccess = () => resolve(r.result); r.onerror = () => reject(r.error);
    });
    let snapshot;
    try {
      const scope = JSON.stringify(['tenant', 'actor', 'workspace', 'generation'].map(k => f.context[k]));
      const decode = hex => new TextDecoder('utf-8', { fatal: true }).decode(Uint8Array.from(hex.match(/../g), h => parseInt(h, 16)));
      await new Promise((resolve, reject) => {
        const tx = db.transaction(names, 'readwrite', { durability: 'strict' });
        f.commands.forEach((c, i) => {
          const confirmed = i === 0, payload = JSON.parse(JSON.parse(decode(f.envelopes[i])).payload);
          tx.objectStore('operations').add({ scope, operation: c.operation, kind: c.kind, client_uuid: c.client_uuid, preimage: decode(f.command_hex[i]),
            status: confirmed ? 'acknowledged' : 'sent', ack: confirmed ? f.envelopes[i] : null, ...(confirmed ? {} : { receivedAck: f.envelopes[i] }) }, [c.tenant, c.operation]);
          tx.objectStore('identities').add({ scope, kind: c.kind, client_uuid: c.client_uuid, operation: c.operation, state: confirmed ? 'confirmed' : 'pending',
            binding: confirmed ? payload.result : null, ...(confirmed ? {} : { customer: null }) }, [c.tenant, c.client_uuid]);
          if (confirmed) tx.objectStore('mappings').add({ ...payload.result, scope, operation: c.operation, request_hash: payload.request_hash }, [c.tenant, c.client_uuid]);
        });
        tx.oncomplete = resolve; tx.onabort = () => reject(tx.error);
      });
      snapshot = await new Promise((resolve, reject) => {
        const tx = db.transaction(names), stores = [];
        for (const name of [...db.objectStoreNames]) {
          const store = tx.objectStore(name), keys = store.getAllKeys(undefined, 65), values = store.getAll(undefined, 65);
          const indexes = [...store.indexNames].map(name => { const index = store.index(name); return { name, keyPath: index.keyPath, unique: index.unique, multiEntry: index.multiEntry }; });
          const row = { name, keyPath: store.keyPath, autoIncrement: store.autoIncrement, indexes }; stores.push(row);
          values.onsuccess = () => { row.keys = keys.result; row.values = values.result; };
        }
        tx.oncomplete = () => resolve({ version: db.version, stores }); tx.onabort = () => reject(tx.error);
      });
    } finally { db.close(); }
    const canonical = value => Array.isArray(value) ? value.map(canonical) : value && typeof value === 'object'
      ? Object.fromEntries(Object.keys(value).sort().map(k => [k, canonical(value[k])])) : value;
    const hash = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(JSON.stringify(canonical(snapshot))));
    return { sha256: [...new Uint8Array(hash)].map(b => b.toString(16).padStart(2, '0')).join('') };
  });
}
// Eén echte upgrade-lifecycle: vaste schemacalls, native complete en fout pas buiten upgradeneeded.
async function schemaAttempt({ phase, nonce, plan }) {
  const scalar = plan.action === 'schema-scalar-new', f = scalar ? SCALAR_CRASH : ENTITY_CRASH;
  const database = scalar ? 'offline-operation-chain-proof-v1' : 'offline-entity-chain-proof-v1';
  const original = { open: IDBFactory.prototype.open, store: IDBDatabase.prototype.createObjectStore, index: IDBObjectStore.prototype.createIndex };
  const writes = []; let s, tx, completed, oldVersion, newVersion, opens = 0, completes = 0, aborts = 0;
  const hold = () => alert(JSON.stringify({ nonce, phase, writes, completes, aborts, oldVersion, newVersion }));
  const note = (label, transaction) => {
    if (!tx || transaction !== tx || tx.mode !== 'versionchange' || plan.writes[writes.length] !== label) throw new Error('Onverwachte native schemacall');
    writes.push(label); if (writes.length === plan.stop) hold();
  };
  IDBFactory.prototype.open = function(...args) {
    const r = original.open.apply(this, args); if (args[0] !== database) return r;
    if (++opens !== 1) throw new Error('Meer dan één applicatie-open');
    r.addEventListener('upgradeneeded', event => {
      tx = r.transaction; oldVersion = event.oldVersion; newVersion = event.newVersion;
      if (oldVersion !== plan.oldVersion || newVersion !== plan.newVersion || tx.mode !== 'versionchange') throw new Error('Onverwachte native schemaversie');
      completed = new Promise(resolve => tx.addEventListener('complete', () => { completes++; resolve(); }, { once: true }));
      tx.addEventListener('abort', () => { aborts++; }, { once: true });
    }, { once: true }); return r;
  };
  IDBDatabase.prototype.createObjectStore = function(...args) {
    const store = original.store.apply(this, args); if (this.name === database) note('store:' + store.name, store.transaction); return store;
  };
  IDBObjectStore.prototype.createIndex = function(...args) {
    const index = original.index.apply(this, args); if (this.transaction.db.name === database) note('index:' + this.name + '.' + index.name, this.transaction); return index;
  };
  try {
    s = await (scalar ? OperationChain : EntityChain).open(f.context, f.trust);
    if (!completed || writes.length !== plan.writes.length) throw new Error('Native schemaovergang ontbreekt');
    await completed; if (plan.stop === null) hold();
    throw new Error('Schemabarrière onverwacht vrijgegeven na complete');
  } finally {
    IDBFactory.prototype.open = original.open; IDBDatabase.prototype.createObjectStore = original.store;
    IDBObjectStore.prototype.createIndex = original.index; s?.close();
  }
}

const phasePlans = {
  chains: { action: 'ack', stop: 1, writes: ['chains', 'transports'] },
  transports: { action: 'ack', stop: 2, writes: ['chains', 'transports'] },
  complete: { action: 'ack', stop: null, writes: ['chains', 'transports'] },
};
for (const [action, writes] of Object.entries({ start: ['chains.add', 'transports.add'], append: ['chains.put'], send: ['transports.put'],
  prepare: ['chains.put', 'transports.add'], replace: ['transports.put', 'chains.put', 'transports.add'],
  feed: ['chains.put'], issue: ['transports.put', 'chains.put'],
  'entity-order-start': ['operations.add', 'identities.add'], 'entity-order-send': ['operations.put'], 'entity-order-stage': ['operations.put'],
  'entity-customer-accept': ['mappings.add', 'identities.put', 'operations.put'], 'entity-order-resume': ['mappings.add', 'identities.put', 'operations.put'],
  'entity-order-delete': ['observations.put'] })) {
  for (const [point, stop] of [...writes.map((_, i) => [['first', 'second', 'third'][i], i + 1]), ['complete', null]]) phasePlans[action + '-' + point] = { action, writes, stop, family: action.startsWith('entity-') ? 'entity' : 'scalar' };
}
for (const [action, writes] of Object.entries({ 'schema-scalar-new': ['store:chains', 'store:transports', 'index:transports.object'],
  'schema-entity-new': ['store:identities', 'store:operations', 'store:mappings', 'store:observations'], 'schema-entity-upgrade': ['store:observations'] })) {
  for (const [point, stop] of [...writes.map((_, i) => [['first', 'second', 'third', 'fourth'][i], i + 1]), ['complete', null]])
    phasePlans[action + '-' + point] = { action, writes, stop, family: 'schema', oldVersion: action === 'schema-entity-upgrade' ? 1 : 0, newVersion: action === 'schema-scalar-new' ? 1 : 2 };
}
// Vaste scalar/entity-instrumentatie; één transactie en één lifecycle delen de onderstaande callbacks.
async function scalarArm(input) {
  if (!page || !input || Object.keys(input).sort().join(',') !== 'nonce,phase'
    || !Object.hasOwn(phasePlans, input.phase) || typeof input.nonce !== 'string'
    || input.nonce.length > 80 || /^[a-z0-9-]+$/.exec(input.nonce)?.[0] !== input.nonce) throw new Error('Ongeldige scalarbarrière');
  const arriving = page.waitForEvent('dialog', { timeout: 5000 });
  const running = page.evaluate(phasePlans[input.phase].family === 'schema' ? schemaAttempt : async ({ phase, nonce, plan }) => {
    const entity = plan.family === 'entity', f = entity ? ENTITY_CRASH : SCALAR_CRASH;
    const s = await (entity ? EntityChain.open(f.context, f.trust) : OperationChain.open(f.context, f.trust));
    const database = entity ? 'offline-entity-chain-proof-v1' : 'offline-operation-chain-proof-v1';
    const names = entity ? ['identities', 'operations', 'mappings', 'observations'] : ['chains', 'transports'];
    const original = { put: IDBObjectStore.prototype.put, add: IDBObjectStore.prototype.add }, writes = [], issued = [];
    let tx, completed, completes = 0, aborts = 0;
    const hold = () => alert(JSON.stringify({ nonce, phase, writes, completes, aborts }));
    for (const method of ['put', 'add']) IDBObjectStore.prototype[method] = function(...args) {
      const r = original[method].apply(this, args);
      if (this.transaction.db.name !== database) return r;
      const label = this.name + (plan.action === 'ack' ? '' : '.' + method);
      if (this.transaction.mode !== 'readwrite' || !names.includes(this.name)
        || tx && tx !== this.transaction || plan.writes[issued.length] !== label) throw new Error('Onverwachte scalartransactie');
      issued.push(label);
      if (!tx) {
        tx = this.transaction;
        completed = new Promise(resolve => tx.addEventListener('complete', () => { completes++; resolve(); }, { once: true }));
        tx.addEventListener('abort', () => { aborts++; }, { once: true });
      }
      r.addEventListener('success', () => { writes.push(label); if (writes.length === plan.stop) hold(); }, { once: true });
      return r;
    };
    try {
      if (plan.action === 'ack') {
        const raw = Uint8Array.from(f.envelopes[0].match(/../g), h => parseInt(h, 16));
        const envelope = JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(raw));
        if (await s.accept(f.commands[0].operation, envelope) !== true) throw new Error('ACK was al verwerkt');
      } else if (plan.action === 'start') await s.start(f.commands[0], 10, '00000000-0000-4000-8000-000000000101');
      else if (plan.action === 'append') await s.append(1, 1, '00000000-0000-4000-8000-000000000102', 15);
      else if (plan.action === 'send') await s.markSent(f.commands[0].operation);
      else if (plan.action === 'prepare') await s.prepare(1, 3, '00000000-0000-4000-8000-000000000102', f.commands[1].operation);
      else if (plan.action === 'replace') await s.replaceQueued(1, 5, '00000000-0000-4000-8000-000000000102', f.commands[1].operation, '00000000-0000-4000-8000-000000000104');
      else if (plan.action === 'feed') await s.observe({ schema: 'operation-feed-proof-v1', ...f.context, object_id: 1, revision: 1, value: null, deleted: true });
      else if (plan.action === 'issue') await s.recordIssue(f.commands[0].operation, 2, 'outcome-unknown');
      else if (plan.action === 'entity-order-start') await s.start(f.commands[1]);
      else if (plan.action === 'entity-order-send') await s.markSent(f.commands[1].operation);
      else if (plan.action === 'entity-order-stage') await s.stageAck(f.commands[1].operation, f.envelopes[1]);
      else if (plan.action === 'entity-customer-accept') await s.accept(f.commands[0].operation, f.envelopes[0]);
      else if (plan.action === 'entity-order-resume') await s.resume(f.commands[1].operation);
      else if (plan.action === 'entity-order-delete') {
        const payload = JSON.parse(JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(Uint8Array.from(f.envelopes[1].match(/../g), h => parseInt(h, 16)))).payload);
        await s.observe({ schema: 'entity-existence-proof-v1', ...f.context, kind: payload.result.kind, server_uuid: payload.result.server_uuid, revision: 2, deleted: true });
      }
      else throw new Error('Onbekende vaste proefactie');
      if (plan.stop === null) { if (!completed) throw new Error('Geen native write'); await completed; hold(); }
      throw new Error('Barrière onverwacht vrijgegeven');
    } finally { for (const method of ['put', 'add']) IDBObjectStore.prototype[method] = original[method]; s.close(); }
  }, { ...input, plan: phasePlans[input.phase] }).then(value => ({ value }), error => ({ error: String(error.message).slice(0, 1000) }));
  // Beide aflopen zijn afgehandeld, ook wanneer SIGKILL de nog lopende evaluatie later afbreekt.
  scalarRunning = running;
  running.then(result => {
    const closed = result.error?.split('\n')[0] === 'page.evaluate: Target page, context or browser has been closed';
    send({ event: closed ? 'barrier-closed' : 'barrier-returned', ...input, detail: result.error?.split('\n')[0] || 'normale terugkeer' });
  });
  const dialog = await Promise.race([arriving, running.then(() => { throw new Error('ACK eindigde vóór crashbarrière'); })]);
  if (dialog.page() !== page || dialog.type() !== 'alert' || Buffer.byteLength(dialog.message()) > 1024) throw new Error('Onverwachte proefdialoog');
  const proof = JSON.parse(dialog.message()), plan = phasePlans[input.phase], expected = { ...input,
    writes: plan.stop === null ? plan.writes : plan.writes.slice(0, plan.stop), completes: plan.stop === null ? 1 : 0, aborts: 0 };
  if (plan.family === 'schema') Object.assign(expected, { oldVersion: plan.oldVersion, newVersion: plan.newVersion });
  if (Object.keys(proof).sort().join(',') !== Object.keys(expected).sort().join(',')
    || Object.keys(expected).some(k => JSON.stringify(proof[k]) !== JSON.stringify(expected[k]))) throw new Error('ACK-fasebewijs wijkt af');
  scalarDialog = dialog; return proof;
}
async function scalarRelease(value) {
  if (value !== null || !scalarDialog) throw new Error('Geen eigen scalarbarrière');
  await scalarDialog.dismiss(); await scalarRunning; return null;
}

process.on('message', async message => {
  if (!message || Object.keys(message).sort().join(',') !== 'action,id,value' || !Number.isSafeInteger(message.id)
    || message.id < 1 || message.id > 64 || Buffer.byteLength(JSON.stringify(message)) > 4096
    || !['open', 'seed', 'stop', 'scalarSeed', 'scalarArm', 'scalarRelease', 'mutationSeed', 'entitySeed', 'schemaSeed'].includes(message.action)) return process.exit(1);
  if (message.action === 'stop') {
    stopping = true;
    try { await context?.close(); process.send({ id: message.id, value: null }, () => process.disconnect()); }
    catch (error) { send({ id: message.id, error: error.message }); process.exit(1); }
    return;
  }
  if (busy || stopping) return send({ id: message.id, error: 'Eigen browser is bezig of gesloten' });
  busy = true;
  try {
    const actions = { open, seed, scalarSeed, scalarArm, scalarRelease, mutationSeed, entitySeed, schemaSeed };
    if (message.action === 'scalarSeed' && message.value !== null) throw new Error('Scalarseed heeft geen vrije invoer');
    send({ id: message.id, value: await actions[message.action](message.value) });
  }
  catch (error) { send({ id: message.id, error: String(error.message).slice(0, 2000) }); }
  finally { busy = false; }
});
