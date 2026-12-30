const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const { createHash } = require('node:crypto');
const { issuer } = require('./access-issuer');
const { test: base, expect, prepare, SCOPE } = require('./harness');
const { readSignedServer } = require('./pg-oracle');
const X = '00000000-0000-4000-8000-000000000091', Y = '00000000-0000-4000-8000-000000000092';
let fixture, customer, order, customerResult;
const test = base.extend({ assets: async ({}, use) => use(Object.fromEntries([
  ...['entity-command', 'entity-ack', 'entity-chain'].map(name => ['/' + name + '.js', readFileSync(join(__dirname, name + '.js'), 'utf8')]),
  ['/entity-context.js', 'globalThis.ENTITY_CONTEXT=' + JSON.stringify(fixture.context) + ';globalThis.ENTITY_TRUST=' + JSON.stringify(fixture.trust) + ';'],
])) });
test.beforeAll(async () => {
  test.setTimeout(1_800_000); fixture = (await readSignedServer()).entity; [customer, order] = fixture.commands;
  customerResult = JSON.parse(JSON.parse(Buffer.from(fixture.envelopes[0], 'hex').toString()).payload).result;
});
async function call(page, method, ...args) {
  const output = await page.evaluate(async ({ method, args }) => {
    const s = await EntityChain.open(ENTITY_CONTEXT, ENTITY_TRUST);
    try { return { value: await s[method](...args) }; } catch (e) { return { error: e.name }; } finally { s.close(); }
  }, { method, args }); return output;
}
const feed = deleted => ({ schema: 'entity-existence-proof-v1', ...fixture.context,
  kind: 'customer', server_uuid: customerResult.server_uuid, revision: 2, deleted });
async function seed(page, confirmed = true) {
  await call(page, 'start', customer); await call(page, 'markSent', customer.operation);
  if (confirmed) expect(await call(page, 'accept', customer.operation, fixture.envelopes[0])).toEqual({ value: true });
  expect((await call(page, 'start', order)).value).toBeDefined();
}
async function dump(page) {
  return page.evaluate(async () => {
    const db = await new Promise((resolve, reject) => { const r = indexedDB.open('offline-entity-chain-proof-v1'); r.onsuccess = () => resolve(r.result); r.onerror = () => reject(r.error); });
    try { return await new Promise((resolve, reject) => {
      const names = [...db.objectStoreNames], tx = db.transaction(names), rows = {};
      for (const name of names) { const r = tx.objectStore(name).getAll(null, 32); r.onsuccess = () => { rows[name] = r.result; }; }
      tx.oncomplete = () => resolve(rows); tx.onabort = () => reject(tx.error);
    }); } finally { db.close(); }
  });
}

test('bekend verwijderde klant blokkeert eerste orderverzending en behoudt onafhankelijke invoer', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url); await seed(page); await call(page, 'observe', feed(true)); const before = await dump(page);
  expect(await call(page, 'markSent', order.operation)).toEqual({ error: 'EntityChainError' }); expect(await dump(page)).toEqual(before);
  const another = { ...customer, operation: X, client_uuid: Y };
  const started = await call(page, 'start', another); expect(await call(page, 'markSent', X)).toEqual(started);
  expect((await call(page, 'inspect', order.client_uuid)).value.transport.status).toBe('queued');
});

test('eerder sent order houdt exacte retrybytes en late ACK wist de klanttombstone niet', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url); await seed(page); const sent = await call(page, 'markSent', order.operation);
  expect(Buffer.from(sent.value).toString('hex')).toBe(fixture.command_hex[1]); await call(page, 'observe', feed(true)); const before = await dump(page);
  expect(await call(page, 'markSent', order.operation)).toEqual(sent); expect(await dump(page)).toEqual(before);
  expect(await call(page, 'stageAck', order.operation, fixture.envelopes[1])).toEqual({ value: true });
  expect(await call(page, 'resume', order.operation)).toEqual({ value: { status: 'acknowledged', changed: true } });
  expect((await call(page, 'availability', order.client_uuid)).value).toEqual({ self: { state: 'unknown', revision: null }, customer: { state: 'deleted', revision: 2 }, needsReview: true });
});

for (const change of ['deletion', 'mapping']) test(`eerste verzending bindt actuele ${change} binnen RW na native parentcrypto`, async ({ harness: h }) => {
  const browser = await h.open(), one = await prepare(browser, h.url); await seed(one);
  const two = await browser.newPage(); await two.goto(h.url + '/orders' + SCOPE);
  await one.evaluate(async operation => {
    const s = await EntityChain.open(ENTITY_CONTEXT, ENTITY_TRUST), native = crypto.subtle.verify.bind(crypto.subtle); let started;
    window.ready = new Promise(resolve => { started = resolve; }); const barrier = new Promise(resolve => { window.release = resolve; });
    crypto.subtle.verify = async (...args) => { started(); await barrier; return native(...args); };
    window.sending = s.markSent(operation).then(value => ({ value }), e => ({ error: e.name })).finally(() => { crypto.subtle.verify = native; s.close(); });
  }, order.operation);
  await one.evaluate(() => window.ready);
  if (change === 'deletion') await call(two, 'observe', feed(true));
  else await two.evaluate(async ({ customer, replacement }) => {
    const db = await new Promise((resolve, reject) => { const r = indexedDB.open('offline-entity-chain-proof-v1'); r.onsuccess = () => resolve(r.result); r.onerror = () => reject(r.error); });
    try { await new Promise((resolve, reject) => {
      const tx = db.transaction(['identities', 'mappings'], 'readwrite'), key = [customer.tenant, customer.client_uuid];
      for (const name of ['identities', 'mappings']) { const store = tx.objectStore(name), r = store.get(key);
        r.onsuccess = () => { if (name === 'identities') r.result.binding.server_uuid = replacement; else r.result.server_uuid = replacement; store.put(r.result, key); };
      } tx.oncomplete = resolve; tx.onabort = () => reject(tx.error);
    }); } finally { db.close(); }
  }, { customer, replacement: X });
  const changed = await dump(two); expect(await one.evaluate(() => { window.release(); return window.sending; })).toEqual({ error: 'EntityChainError' });
  expect(await dump(two)).toEqual(changed);
});

for (const deleted of [false, true]) test(`klant bevestigt na native snapshot; nieuwe parentverificatie ziet deleted=${deleted}`, async ({ harness: h }) => {
  const browser = await h.open(), one = await prepare(browser, h.url); await seed(one, false);
  const two = await browser.newPage(); await two.goto(h.url + '/orders' + SCOPE);
  await one.evaluate(async operation => {
    const s = await EntityChain.open(ENTITY_CONTEXT, ENTITY_TRUST), original = IDBDatabase.prototype.transaction;
    const setter = Object.getOwnPropertyDescriptor(IDBTransaction.prototype, 'oncomplete').set, verify = crypto.subtle.verify.bind(crypto.subtle);
    let started, intercepted = false; window.verifications = 0;
    window.ready = new Promise(resolve => { started = resolve; }); const barrier = new Promise(resolve => { window.release = resolve; });
    crypto.subtle.verify = (...args) => { window.verifications++; return verify(...args); };
    IDBDatabase.prototype.transaction = function(...args) {
      const tx = original.apply(this, args);
      if (this.name === 'offline-entity-chain-proof-v1' && args[1] === 'readonly' && !intercepted) {
        intercepted = true;
        Object.defineProperty(tx, 'oncomplete', { set(callback) { setter.call(tx, event => { started(); barrier.then(() => callback(event)); }); } });
      } return tx;
    };
    window.sending = s.markSent(operation).then(value => ({ value }), e => ({ error: e.name })).finally(() => {
      IDBDatabase.prototype.transaction = original; crypto.subtle.verify = verify; s.close();
    });
  }, order.operation);
  await one.evaluate(() => window.ready); expect(await call(two, 'accept', customer.operation, fixture.envelopes[0])).toEqual({ value: true });
  await call(two, 'observe', feed(deleted)); const before = await dump(two);
  const result = await one.evaluate(async () => { window.release(); return { result: await window.sending, verifications: window.verifications }; });
  expect(result.verifications).toBeGreaterThan(0);
  if (deleted) { expect(result.result).toEqual({ error: 'EntityChainError' }); expect(await dump(two)).toEqual(before); }
  else expect(Buffer.from(result.result.value).toString('hex')).toBe(fixture.command_hex[1]);
});

test('twee tabs vanuit queued met echte bevestigde klant leveren dezelfde oorspronkelijke transportbytes', async ({ harness: h }) => {
  const browser = await h.open(), one = await prepare(browser, h.url); await seed(one);
  const two = await browser.newPage(); await two.goto(h.url + '/orders' + SCOPE);
  const results = await Promise.all([call(one, 'markSent', order.operation), call(two, 'markSent', order.operation)]);
  expect(results[0]).toEqual(results[1]); expect(Buffer.from(results[0].value).toString('hex')).toBe(fixture.command_hex[1]);
  const state = await dump(one); expect(state.operations).toHaveLength(2); expect(state.mappings).toHaveLength(1);
  expect((await call(two, 'inspect', order.client_uuid)).value.transport.status).toBe('sent');
});

test('beide klantaliases met dezelfde UUID blokkeren; andere stableUUID met hetzelfde numerieke ID blijft verzendbaar', async ({ harness: h }) => {
  const signing = issuer(), trust = { ...signing.trust, issuer: fixture.trust.issuer, kid: fixture.trust.kid };
  const id = n => '00000000-0000-4000-8000-' + String(n).padStart(12, '0');
  const customers = [customer, { ...customer, operation: X, client_uuid: Y }, { ...customer, operation: id(93), client_uuid: id(94) }];
  const orders = customers.map((c, i) => ({ ...order, operation: id(95 + i * 2), client_uuid: id(96 + i * 2), customer_client: c.client_uuid, predecessor: c.operation }));
  const payload = JSON.parse(JSON.parse(Buffer.from(fixture.envelopes[0], 'hex').toString()).payload);
  const raws = customers.map((c, i) => {
    const preimage = 'entity-json-utf8-v1\n' + JSON.stringify(Object.fromEntries(Object.entries(c).sort()));
    const text = JSON.stringify({ ...payload, operation: c.operation, request_hash: createHash('sha256').update(preimage).digest('hex'),
      result: { ...payload.result, client_uuid: c.client_uuid, server_uuid: i === 2 ? X : payload.result.server_uuid } });
    return Buffer.from(JSON.stringify({ ...signing.sign(text), kid: trust.kid })).toString('hex');
  });
  const page = await prepare(await h.open(), h.url);
  const result = await page.evaluate(async ({ customers, orders, raws, trust, observation }) => {
    const s = await EntityChain.open(ENTITY_CONTEXT, trust), outcomes = [];
    try {
      for (let i = 0; i < customers.length; i++) {
        await s.start(customers[i]); await s.markSent(customers[i].operation); await s.accept(customers[i].operation, raws[i]); await s.start(orders[i]);
      }
      await s.observe(observation);
      for (const order of orders) { try { outcomes.push({ value: await s.markSent(order.operation) }); } catch (e) { outcomes.push({ error: e.name }); } }
      return { outcomes, states: await Promise.all(orders.map(c => s.inspect(c.client_uuid))) };
    } finally { s.close(); }
  }, { customers, orders, raws, trust, observation: feed(true) });
  expect(result.outcomes.slice(0, 2)).toEqual(new Array(2).fill({ error: 'EntityChainError' }));
  expect(JSON.parse(result.outcomes[2].value.split('\n')[1])).toEqual(orders[2]);
  expect(result.states.map(s => s.transport.status)).toEqual(['queued', 'queued', 'sent']);
});

test('nieuw staged eigen ACK tijdens retry wordt opnieuw native geverifieerd zonder opslagwijziging', async ({ harness: h }) => {
  const browser = await h.open(), one = await prepare(browser, h.url); await seed(one); const sent = await call(one, 'markSent', order.operation);
  const two = await browser.newPage(); await two.goto(h.url + '/orders' + SCOPE);
  await one.evaluate(async operation => {
    const s = await EntityChain.open(ENTITY_CONTEXT, ENTITY_TRUST), native = crypto.subtle.verify.bind(crypto.subtle); let started;
    window.verifiedKinds = []; window.ready = new Promise(resolve => { started = resolve; }); const barrier = new Promise(resolve => { window.release = resolve; });
    crypto.subtle.verify = async (...args) => { window.verifiedKinds.push(JSON.parse(new TextDecoder().decode(args[3])).result.kind); started(); await barrier; return native(...args); };
    window.sending = s.markSent(operation).then(value => ({ value }), e => ({ error: e.name })).finally(() => { crypto.subtle.verify = native; s.close(); });
  }, order.operation);
  await one.evaluate(() => window.ready); expect(await call(two, 'stageAck', order.operation, fixture.envelopes[1])).toEqual({ value: true });
  const before = await dump(two); const result = await one.evaluate(async () => { window.release(); return { outcome: await window.sending, checks: window.verifiedKinds }; });
  expect(result.outcome).toEqual(sent); expect(result.checks).toContain('order'); expect(await dump(two)).toEqual(before);
});
