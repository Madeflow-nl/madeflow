const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const { test: base, expect, prepare, closeProcess, SCOPE } = require('./harness');
const { readSignedServer } = require('./pg-oracle');
const X = '00000000-0000-4000-8000-000000000091', Y = '00000000-0000-4000-8000-000000000092';
let fixture, customer, order;
const test = base.extend({ assets: async ({}, use) => use(Object.fromEntries([
  ...['entity-command', 'entity-ack', 'entity-chain'].map(name => ['/' + name + '.js', readFileSync(join(__dirname, name + '.js'), 'utf8')]),
  ['/entity-context.js', 'globalThis.ENTITY_CONTEXT=' + JSON.stringify(fixture.context) + ';globalThis.ENTITY_TRUST=' + JSON.stringify(fixture.trust) + ';'],
])) });
test.beforeAll(async () => { test.setTimeout(1_800_000); fixture = (await readSignedServer()).entity; [customer, order] = fixture.commands; });
async function call(page, method, ...args) {
  return page.evaluate(async ({ method, args }) => {
    const s = await EntityChain.open(ENTITY_CONTEXT, ENTITY_TRUST);
    try { return { value: await s[method](...args) }; } catch (e) { return { error: e.name }; } finally { s.close(); }
  }, { method, args });
}
async function dump(page) {
  return page.evaluate(async () => {
    const db = await new Promise((resolve, reject) => { const r = indexedDB.open('offline-entity-chain-proof-v1'); r.onsuccess = () => resolve(r.result); r.onerror = () => reject(r.error); });
    try { return await new Promise((resolve, reject) => {
      const names = ['identities', 'operations', 'mappings'], tx = db.transaction(names), rows = {};
      for (const name of names) { const r = tx.objectStore(name).getAll(null, 16); r.onsuccess = () => { rows[name] = r.result; }; }
      tx.oncomplete = () => resolve(rows); tx.onabort = () => reject(tx.error);
    }); } finally { db.close(); }
  });
}
async function seed(page) { expect((await call(page, 'start', customer)).value).toBeDefined(); expect((await call(page, 'start', order)).value).toBeDefined(); }

test('order bewaart oorspronkelijke PG-bytes en wacht op verzonden klant, ook na koude offline start', async ({ harness: h }) => {
  const browser = await h.open(), one = await prepare(browser, h.url); await seed(one);
  const queued = await dump(one); expect(await call(one, 'markSent', order.operation)).toEqual({ error: 'EntityChainError' });
  expect(await dump(one)).toEqual(queued); await call(one, 'markSent', customer.operation);
  const two = await browser.newPage(); await two.goto(h.url + '/orders' + SCOPE);
  const sent = await Promise.all([call(one, 'markSent', order.operation), call(two, 'markSent', order.operation)]);
  expect(sent[0]).toEqual(sent[1]); expect(Buffer.from(sent[0].value).toString('hex')).toBe(fixture.command_hex[1]);
  const state = (await call(one, 'inspect', order.client_uuid)).value;
  expect(state.identity.state).toBe('pending'); expect(state.mapping).toBe(null); expect(state.transport.status).toBe('sent');
  expect(JSON.parse(state.transport.preimage.split('\n')[1])).toEqual(order); const before = await dump(one);
  expect(await call(one, 'accept', order.operation, fixture.envelopes[1])).toEqual({ error: 'EntityChainError' }); expect(await dump(one)).toEqual(before);
  await closeProcess(browser); await h.stop(); const requests = h.requests.length;
  const cold = await (await h.open('prepared', true)).newPage(); await cold.goto(h.url + '/orders' + SCOPE);
  expect((await call(cold, 'inspect', order.client_uuid)).value).toEqual(state);
  expect(await call(cold, 'markSent', order.operation)).toEqual(sent[0]);
  expect(await call(cold, 'accept', customer.operation, fixture.envelopes[0])).toEqual({ value: true });
  expect(await call(cold, 'markSent', order.operation)).toEqual(sent[0]); expect(h.requests).toHaveLength(requests);
});

test('bevestigde klant mag een nieuwe order uit een latere epoch krijgen met behoud van originele verwijzing', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url); await call(page, 'start', customer); await call(page, 'markSent', customer.operation);
  expect(await call(page, 'accept', customer.operation, fixture.envelopes[0])).toEqual({ value: true });
  const later = { ...order, epoch: order.epoch + 1 }, started = await call(page, 'start', later);
  expect(JSON.parse(started.value.split('\n')[1])).toEqual(later); expect(await call(page, 'markSent', later.operation)).toEqual(started);
  expect((await call(page, 'inspect', later.client_uuid)).value.identity.state).toBe('pending');
});

test('ontbrekende, andere of verkeerde soort voorganger en vreemde scope reserveren niets', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url); expect(await call(page, 'inspect', order.client_uuid)).toEqual({ value: null });
  const empty = await dump(page);
  expect(await call(page, 'start', order)).toEqual({ error: 'EntityChainError' }); expect(await dump(page)).toEqual(empty);
  await call(page, 'start', customer); const before = await dump(page);
  for (const change of [{ predecessor: X }, { customer_client: Y }]) {
    expect(await call(page, 'start', { ...order, ...change })).toEqual({ error: 'EntityChainError' }); expect(await dump(page)).toEqual(before);
  }
  const results = await page.evaluate(async order => {
    const out = [];
    for (const change of [{ tenant: 2 }, { actor: 'writer_b' }, { workspace: 'other' }, { generation: 2 }]) {
      const s = await EntityChain.open({ ...ENTITY_CONTEXT, ...change }, ENTITY_TRUST);
      try { await s.start({ ...order, ...change }); out.push('accepted'); } catch (e) { out.push(e.name); } finally { s.close(); }
    } return out;
  }, order);
  expect(results).toEqual(new Array(4).fill('EntityChainError')); expect(await dump(page)).toEqual(before);
  await call(page, 'start', order); const after = await dump(page);
  expect(await call(page, 'start', { ...order, operation: X, client_uuid: Y, predecessor: order.operation, customer_client: order.client_uuid })).toEqual({ error: 'EntityChainError' });
  expect(await dump(page)).toEqual(after);
});

test('botsende orderreservering rolt terug en blokkeert een onafhankelijke klant niet', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url); await call(page, 'start', customer);
  const unrelated = { ...customer, operation: X, client_uuid: Y };
  expect((await call(page, 'start', unrelated)).value).toBeDefined(); const before = await dump(page);
  for (const change of [{ operation: X }, { client_uuid: customer.client_uuid }]) {
    expect(await call(page, 'start', { ...order, ...change })).toEqual({ error: 'ConstraintError' }); expect(await dump(page)).toEqual(before);
  }
  expect((await call(page, 'markSent', X)).value).toBeDefined();
  expect((await call(page, 'inspect', customer.client_uuid)).value.transport.status).toBe('queued');
});

for (const target of ['operations', 'identities']) test(`abort na order ${target}-write laat geen halve reservering achter`, async ({ harness: h }) => {
  const browser = await h.open(), page = await prepare(browser, h.url); await call(page, 'start', customer); const before = await dump(page);
  const result = await page.evaluate(async ({ order, target }) => {
    const s = await EntityChain.open(ENTITY_CONTEXT, ENTITY_TRUST), original = IDBObjectStore.prototype.add; let writes = 0;
    IDBObjectStore.prototype.add = function(...args) {
      const r = original.apply(this, args); if (this.name === target) { const tx = this.transaction; r.addEventListener('success', () => { writes++; tx.abort(); }, { once: true }); } return r;
    };
    try { await s.start(order); return { error: 'accepted', writes }; } catch (e) { return { error: e.name, writes }; }
    finally { IDBObjectStore.prototype.add = original; s.close(); }
  }, { order, target });
  expect(result).toEqual({ error: 'AbortError', writes: 1 }); await closeProcess(browser); await h.stop();
  const cold = await (await h.open('prepared', true)).newPage(); await cold.goto(h.url + '/orders' + SCOPE);
  expect(await dump(cold)).toEqual(before); expect((await call(cold, 'start', order)).value).toBeDefined();
});

test('twee tabs reserveren een order eenmaal en bewaren beide oorspronkelijke opdrachten', async ({ harness: h }) => {
  const browser = await h.open(), one = await prepare(browser, h.url); await call(one, 'start', customer);
  const two = await browser.newPage(); await two.goto(h.url + '/orders' + SCOPE);
  const outcomes = await Promise.all([call(one, 'start', order), call(two, 'start', order)]);
  expect(outcomes.filter(x => x.error === 'ConstraintError')).toHaveLength(1); expect(outcomes.filter(x => typeof x.value === 'string')).toHaveLength(1);
  const state = await dump(one); expect(state.identities).toHaveLength(2); expect(state.operations).toHaveLength(2); expect(state.mappings).toEqual([]);
  expect(state.operations.map(x => Buffer.from(x.preimage).toString('hex')).sort()).toEqual([...fixture.command_hex].sort());
});

test('beschadigde huidige klantreservering blokkeert orderverzending en inspectie zonder gegevensverlies', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url); await seed(page); await call(page, 'markSent', customer.operation);
  const original = await dump(page);
  const write = async (target, restore = false) => page.evaluate(async ({ target, restore, customer, original, replacement }) => {
    const db = await new Promise((resolve, reject) => { const r = indexedDB.open('offline-entity-chain-proof-v1'); r.onsuccess = () => resolve(r.result); r.onerror = () => reject(r.error); });
    const name = target === 'preimage' ? 'operations' : target === 'mapping' ? 'mappings' : 'identities';
    const key = [customer.tenant, name === 'operations' ? customer.operation : customer.client_uuid];
    const row = name === 'mappings' ? { unexpected: true } : structuredClone(original[name].find(x => x.client_uuid === customer.client_uuid));
    if (!restore) {
      if (target === 'kind') row.kind = 'order';
      else if (target === 'operation') row.operation = replacement;
      else if (target === 'preimage') row.preimage = row.preimage.replace(customer.client_uuid, replacement);
    }
    try { await new Promise((resolve, reject) => {
      const tx = db.transaction(name, 'readwrite'), store = tx.objectStore(name);
      if (restore && name === 'mappings') store.delete(key); else store.put(row, key);
      tx.oncomplete = resolve; tx.onabort = () => reject(tx.error);
    }); } finally { db.close(); }
  }, { target, restore, customer, original, replacement: X });
  for (const target of ['kind', 'operation', 'preimage', 'mapping']) {
    await write(target); const changed = await dump(page);
    expect(await call(page, 'markSent', order.operation)).toEqual({ error: 'EntityChainError' });
    expect(await call(page, 'inspect', order.client_uuid)).toEqual({ error: 'EntityChainError' }); expect(await dump(page)).toEqual(changed);
    await write(target, true); expect(await dump(page)).toEqual(original);
  }
});

test('gezamenlijk verschoven klantbinding en mapping worden aan de oorspronkelijke klant getoetst', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url); await seed(page); await call(page, 'markSent', customer.operation);
  expect(await call(page, 'accept', customer.operation, fixture.envelopes[0])).toEqual({ value: true });
  const original = await dump(page);
  const write = async (field, restore = false) => page.evaluate(async ({ field, restore, customer, original, replacement }) => {
    const db = await new Promise((resolve, reject) => { const r = indexedDB.open('offline-entity-chain-proof-v1'); r.onsuccess = () => resolve(r.result); r.onerror = () => reject(r.error); });
    const key = [customer.tenant, customer.client_uuid], identity = structuredClone(original.identities.find(x => x.client_uuid === customer.client_uuid));
    const mapping = structuredClone(original.mappings[0]);
    if (!restore) { const value = field === 'kind' ? 'order' : replacement; identity.binding[field] = value; mapping[field] = value; }
    try { await new Promise((resolve, reject) => {
      const tx = db.transaction(['identities', 'mappings'], 'readwrite'); tx.objectStore('identities').put(identity, key); tx.objectStore('mappings').put(mapping, key);
      tx.oncomplete = resolve; tx.onabort = () => reject(tx.error);
    }); } finally { db.close(); }
  }, { field, restore, customer, original, replacement: X });
  for (const field of ['kind', 'client_uuid']) {
    await write(field); const changed = await dump(page);
    expect(await call(page, 'markSent', order.operation)).toEqual({ error: 'EntityChainError' });
    expect(await call(page, 'inspect', order.client_uuid)).toEqual({ error: 'EntityChainError' }); expect(await dump(page)).toEqual(changed);
    await write(field, true); expect(await dump(page)).toEqual(original);
  }
});
