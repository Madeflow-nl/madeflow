const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const { test: base, expect, prepare, closeProcess, SCOPE } = require('./harness');
const { readSignedServer } = require('./pg-oracle');
let fixture, customer, order, customerResult, orderResult;
const test = base.extend({ assets: async ({}, use) => use(Object.fromEntries([
  ...['entity-command', 'entity-ack', 'entity-chain'].map(name => ['/' + name + '.js', readFileSync(join(__dirname, name + '.js'), 'utf8')]),
  ['/entity-context.js', 'globalThis.ENTITY_CONTEXT=' + JSON.stringify(fixture.context) + ';globalThis.ENTITY_TRUST=' + JSON.stringify(fixture.trust) + ';'],
])) });
test.beforeAll(async () => {
  test.setTimeout(1_800_000); fixture = (await readSignedServer()).entity; [customer, order] = fixture.commands;
  [customerResult, orderResult] = fixture.envelopes.map(raw => JSON.parse(JSON.parse(Buffer.from(raw, 'hex').toString()).payload).result);
});
async function call(page, method, ...args) {
  return page.evaluate(async ({ method, args }) => {
    const s = await EntityChain.open(ENTITY_CONTEXT, ENTITY_TRUST);
    try { return { value: await s[method](...args) }; } catch (e) { return { error: e.name }; } finally { s.close(); }
  }, { method, args });
}
const inspect = async page => (await call(page, 'inspect', order.client_uuid)).value;
const stage = page => call(page, 'stageAck', order.operation, fixture.envelopes[1]);
const resume = page => call(page, 'resume', order.operation);
const acceptCustomer = page => call(page, 'accept', customer.operation, fixture.envelopes[0]);
async function seed(page, staged = false) {
  for (const c of [customer, order]) { expect((await call(page, 'start', c)).value).toBeDefined(); expect((await call(page, 'markSent', c.operation)).value).toBeDefined(); }
  if (staged) expect(await stage(page)).toEqual({ value: true });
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

test('vroeg orderACK blijft koud wachten en hervat uitsluitend uit opgeslagen bytes na klantACK', async ({ harness: h }) => {
  const browser = await h.open(), page = await prepare(browser, h.url); await seed(page, true); const staged = await inspect(page);
  expect(staged.identity.state).toBe('pending'); expect(staged.identity.customer).toBe(null); expect(staged.mapping).toBe(null);
  expect(staged.transport.receivedAck).toBe(fixture.envelopes[1]); expect(staged.transport.ack).toBe(null);
  expect(await resume(page)).toEqual({ value: { status: 'waiting-parent', changed: false } }); expect(await inspect(page)).toEqual(staged);
  await closeProcess(browser); await h.stop(); const requests = h.requests.length;
  const coldBrowser = await h.open('prepared', true), cold = await coldBrowser.newPage(); await cold.goto(h.url + '/orders' + SCOPE);
  expect(await inspect(cold)).toEqual(staged); expect(await resume(cold)).toEqual({ value: { status: 'waiting-parent', changed: false } });
  expect(await acceptCustomer(cold)).toEqual({ value: true }); expect(await resume(cold)).toEqual({ value: { status: 'acknowledged', changed: true } });
  const confirmed = await inspect(cold);
  expect(confirmed.identity.binding).toEqual(orderResult); expect(confirmed.identity.customer).toEqual({ ...customerResult, operation: customer.operation });
  expect(confirmed.transport).toEqual({ ...staged.transport, status: 'acknowledged', ack: fixture.envelopes[1] });
  expect(Buffer.from(confirmed.transport.preimage).toString('hex')).toBe(fixture.command_hex[1]); expect(confirmed.mapping.server_id).toBe('9223372036854775807');
  await closeProcess(coldBrowser); const again = await (await h.open('prepared', true)).newPage(); await again.goto(h.url + '/orders' + SCOPE);
  expect(await inspect(again)).toEqual(confirmed); expect(await resume(again)).toEqual({ value: { status: 'acknowledged', changed: false } });
  expect(await stage(again)).toEqual({ value: false }); expect(await inspect(again)).toEqual(confirmed); expect(h.requests).toHaveLength(requests);
});

test('ongeldige eerste ontvangst bezet niets en afwijkende geldige ACK-bytes overschrijven het origineel niet', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url); await seed(page); const original = await dump(page);
  for (const raw of [fixture.envelopes[0], '', '00', '0'.repeat(fixture.envelopes[1].length)]) {
    expect(await call(page, 'stageAck', order.operation, raw)).toEqual({ error: 'EntityChainError' }); expect(await dump(page)).toEqual(original);
  }
  expect(await resume(page)).toEqual({ error: 'EntityChainError' });
  expect(await call(page, 'stageAck', customer.operation, fixture.envelopes[0])).toEqual({ error: 'EntityChainError' });
  expect(await stage(page)).toEqual({ value: true }); const staged = await dump(page); expect(await stage(page)).toEqual({ value: false });
  const rewrapped = Buffer.from(JSON.stringify(JSON.parse(Buffer.from(fixture.envelopes[1], 'hex').toString()), null, 1)).toString('hex');
  expect(await call(page, 'stageAck', order.operation, rewrapped)).toEqual({ error: 'EntityChainError' }); expect(await dump(page)).toEqual(staged);
});

for (const target of ['mappings', 'identities', 'operations']) test(`abort na bevestiging ${target}-write bewaart staged ACK en laat koud hervatten`, async ({ harness: h }) => {
  const browser = await h.open(), page = await prepare(browser, h.url); await seed(page, true); await acceptCustomer(page); const before = await dump(page);
  const result = await page.evaluate(async ({ target, operation }) => {
    const s = await EntityChain.open(ENTITY_CONTEXT, ENTITY_TRUST), method = target === 'mappings' ? 'add' : 'put', original = IDBObjectStore.prototype[method]; let writes = 0;
    IDBObjectStore.prototype[method] = function(...args) {
      const r = original.apply(this, args); if (this.name === target) { const tx = this.transaction; r.addEventListener('success', () => { writes++; tx.abort(); }, { once: true }); } return r;
    };
    try { await s.resume(operation); return { error: 'accepted', writes }; } catch (e) { return { error: e.name, writes }; }
    finally { IDBObjectStore.prototype[method] = original; s.close(); }
  }, { target, operation: order.operation });
  expect(result).toEqual({ error: 'AbortError', writes: 1 }); await closeProcess(browser); await h.stop();
  const cold = await (await h.open('prepared', true)).newPage(); await cold.goto(h.url + '/orders' + SCOPE);
  expect(await dump(cold)).toEqual(before); expect(await resume(cold)).toEqual({ value: { status: 'acknowledged', changed: true } });
});

test('twee tabs hervatten hetzelfde opgeslagen orderACK eenmaal', async ({ harness: h }) => {
  const browser = await h.open(), one = await prepare(browser, h.url); await seed(one, true); await acceptCustomer(one);
  const two = await browser.newPage(); await two.goto(h.url + '/orders' + SCOPE);
  const results = await Promise.all([resume(one), resume(two)]);
  expect(results.map(x => x.value.changed).sort()).toEqual([false, true]); expect(results.every(x => x.value.status === 'acknowledged')).toBe(true);
  expect((await dump(one)).mappings).toHaveLength(2); expect(await inspect(one)).toEqual(await inspect(two));
});

for (const target of ['mapping', 'preimage', 'ack']) test(`klant ${target} wijzigt tijdens echte ordercrypto en bewaart staged order zonder koppeling`, async ({ harness: h }) => {
  const browser = await h.open(), one = await prepare(browser, h.url); await seed(one, true); await acceptCustomer(one);
  const two = await browser.newPage(); await two.goto(h.url + '/orders' + SCOPE);
  await one.evaluate(async operation => {
    const s = await EntityChain.open(ENTITY_CONTEXT, ENTITY_TRUST), native = crypto.subtle.verify.bind(crypto.subtle); let started;
    window.ready = new Promise(resolve => { started = resolve; }); const barrier = new Promise(resolve => { window.release = resolve; });
    crypto.subtle.verify = async (...args) => { started(); await barrier; return native(...args); };
    window.resuming = s.resume(operation).then(value => ({ value }), e => ({ error: e.name })).finally(() => { crypto.subtle.verify = native; s.close(); });
  }, order.operation);
  await one.evaluate(() => window.ready);
  await two.evaluate(async ({ target, customer }) => {
    const db = await new Promise((resolve, reject) => { const r = indexedDB.open('offline-entity-chain-proof-v1'); r.onsuccess = () => resolve(r.result); r.onerror = () => reject(r.error); });
    const name = target === 'mapping' ? 'mappings' : 'operations', key = [customer.tenant, target === 'mapping' ? customer.client_uuid : customer.operation];
    try { await new Promise((resolve, reject) => {
      const tx = db.transaction(target === 'mapping' ? ['identities', 'mappings'] : name, 'readwrite'), store = tx.objectStore(name), r = store.get(key);
      r.onsuccess = () => {
        if (target === 'mapping') {
          r.result.server_id = '42'; const identities = tx.objectStore('identities'), identity = identities.get(key);
          identity.onsuccess = () => { identity.result.binding.server_id = '42'; identities.put(identity.result, key); };
        }
        else if (target === 'preimage') r.result.preimage = r.result.preimage.replace(customer.name, 'Andere naam');
        else r.result.ack = r.result.ack.slice(0, -2) + '20';
        store.put(r.result, key);
      }; tx.oncomplete = resolve; tx.onabort = () => reject(tx.error);
    }); } finally { db.close(); }
  }, { target, customer });
  const changed = await dump(two); expect(await one.evaluate(() => { window.release(); return window.resuming; })).toEqual({ error: 'EntityChainError' });
  expect(await dump(two)).toEqual(changed); expect(changed.mappings).toHaveLength(1);
  expect(changed.operations.find(x => x.operation === order.operation).receivedAck).toBe(fixture.envelopes[1]);
});

test('abort tijdens ontvangst bewaart geen halve staged ACK en koude herhaling mag opnieuw ontvangen', async ({ harness: h }) => {
  const browser = await h.open(), page = await prepare(browser, h.url); await seed(page); const before = await dump(page);
  const result = await page.evaluate(async ({ operation, raw }) => {
    const s = await EntityChain.open(ENTITY_CONTEXT, ENTITY_TRUST), original = IDBObjectStore.prototype.put; let writes = 0;
    IDBObjectStore.prototype.put = function(...args) {
      const r = original.apply(this, args); if (this.name === 'operations') { const tx = this.transaction; r.addEventListener('success', () => { writes++; tx.abort(); }, { once: true }); } return r;
    };
    try { await s.stageAck(operation, raw); return { error: 'accepted', writes }; } catch (e) { return { error: e.name, writes }; }
    finally { IDBObjectStore.prototype.put = original; s.close(); }
  }, { operation: order.operation, raw: fixture.envelopes[1] });
  expect(result).toEqual({ error: 'AbortError', writes: 1 }); await closeProcess(browser); await h.stop();
  const cold = await (await h.open('prepared', true)).newPage(); await cold.goto(h.url + '/orders' + SCOPE);
  expect(await dump(cold)).toEqual(before); expect(await stage(cold)).toEqual({ value: true });
});

for (const target of ['receivedAck', 'relation']) test(`beschadigde opgeslagen ${target} faalt bij inspectie en hervatting zonder reparatie`, async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url); await seed(page, true);
  if (target === 'relation') { await acceptCustomer(page); expect((await resume(page)).value.changed).toBe(true); }
  await page.evaluate(async ({ target, order }) => {
    const db = await new Promise((resolve, reject) => { const r = indexedDB.open('offline-entity-chain-proof-v1'); r.onsuccess = () => resolve(r.result); r.onerror = () => reject(r.error); });
    const name = target === 'receivedAck' ? 'operations' : 'identities', key = [order.tenant, target === 'receivedAck' ? order.operation : order.client_uuid];
    try { await new Promise((resolve, reject) => {
      const tx = db.transaction(name, 'readwrite'), store = tx.objectStore(name), r = store.get(key);
      r.onsuccess = () => {
        if (target === 'relation') r.result.customer.operation = order.operation;
        else {
          const envelope = JSON.parse(new TextDecoder().decode(Uint8Array.from(r.result.receivedAck.match(/../g), h => parseInt(h, 16))));
          envelope.payload += ' '; r.result.receivedAck = [...new TextEncoder().encode(JSON.stringify(envelope))].map(b => b.toString(16).padStart(2, '0')).join('');
        }
        store.put(r.result, key);
      }; tx.oncomplete = resolve; tx.onabort = () => reject(tx.error);
    }); } finally { db.close(); }
  }, { target, order });
  const changed = await dump(page); expect(await call(page, 'inspect', order.client_uuid)).toEqual({ error: 'EntityChainError' });
  expect(await resume(page)).toEqual({ error: 'EntityChainError' }); expect(await stage(page)).toEqual({ error: 'EntityChainError' }); expect(await dump(page)).toEqual(changed);
});

for (const known of [false, true]) test(`gelijktijdige duplicate ontvangst na hervatting blijft no-op, klant al bekend=${known}`, async ({ harness: h }) => {
  const browser = await h.open(), one = await prepare(browser, h.url); await seed(one, true); if (known) await acceptCustomer(one);
  const two = await browser.newPage(); await two.goto(h.url + '/orders' + SCOPE);
  await one.evaluate(async ({ operation, raw }) => {
    const s = await EntityChain.open(ENTITY_CONTEXT, ENTITY_TRUST), native = crypto.subtle.verify.bind(crypto.subtle); let started;
    window.ready = new Promise(resolve => { started = resolve; }); const barrier = new Promise(resolve => { window.release = resolve; });
    crypto.subtle.verify = async (...args) => { started(); await barrier; return native(...args); };
    window.receiving = s.stageAck(operation, raw).then(value => ({ value }), e => ({ error: e.name })).finally(() => { crypto.subtle.verify = native; s.close(); });
  }, { operation: order.operation, raw: fixture.envelopes[1] });
  await one.evaluate(() => window.ready); if (!known) expect(await acceptCustomer(two)).toEqual({ value: true });
  expect(await resume(two)).toEqual({ value: { status: 'acknowledged', changed: true } }); const confirmed = await dump(two);
  expect(await one.evaluate(() => { window.release(); return window.receiving; })).toEqual({ value: false }); expect(await dump(two)).toEqual(confirmed);
});
