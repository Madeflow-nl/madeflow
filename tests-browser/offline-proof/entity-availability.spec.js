const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const { createHash } = require('node:crypto');
const { issuer } = require('./access-issuer');
const { test: base, expect, prepare, closeProcess, SCOPE } = require('./harness');
const { readSignedServer } = require('./pg-oracle');
const X = '00000000-0000-4000-8000-000000000091', Y = '00000000-0000-4000-8000-000000000092';
const U = { state: 'unknown', revision: null };
let fixture, customer, order, payloads;
const test = base.extend({ assets: async ({}, use) => use(Object.fromEntries([
  ...['entity-command', 'entity-ack', 'entity-chain'].map(name => ['/' + name + '.js', readFileSync(join(__dirname, name + '.js'), 'utf8')]),
  ['/entity-context.js', 'globalThis.ENTITY_CONTEXT=' + JSON.stringify(fixture.context) + ';globalThis.ENTITY_TRUST=' + JSON.stringify(fixture.trust) + ';'],
])) });
test.beforeAll(async () => {
  test.setTimeout(1_800_000); fixture = (await readSignedServer()).entity; [customer, order] = fixture.commands;
  payloads = fixture.envelopes.map(raw => JSON.parse(JSON.parse(Buffer.from(raw, 'hex').toString()).payload));
});
async function call(page, method, ...args) {
  return page.evaluate(async ({ method, args }) => {
    let s; try { s = await EntityChain.open(ENTITY_CONTEXT, ENTITY_TRUST); return { value: await s[method](...args) }; }
    catch (e) { return { error: e.name }; } finally { s?.close(); }
  }, { method, args });
}
const availability = (page, client = customer.client_uuid) => call(page, 'availability', client);
const observation = (index, revision, deleted) => ({ schema: 'entity-existence-proof-v1', ...fixture.context,
  kind: fixture.commands[index].kind, server_uuid: payloads[index].result.server_uuid, revision, deleted });
async function dump(page) {
  return page.evaluate(async () => {
    const db = await new Promise((resolve, reject) => { const r = indexedDB.open('offline-entity-chain-proof-v1'); r.onsuccess = () => resolve(r.result); r.onerror = () => reject(r.error); });
    try { return await new Promise((resolve, reject) => {
      const names = [...db.objectStoreNames], tx = db.transaction(names), rows = {};
      for (const name of names) { const r = tx.objectStore(name).getAll(null, 32); r.onsuccess = () => { rows[name] = r.result; }; }
      tx.oncomplete = () => resolve({ version: db.version, rows }); tx.onabort = () => reject(tx.error);
    }); } finally { db.close(); }
  });
}
async function seed(page, both = false) {
  for (const c of both ? [customer, order] : [customer]) {
    expect((await call(page, 'start', c)).value).toBeDefined(); expect((await call(page, 'markSent', c.operation)).value).toBeDefined();
  }
  if (both) expect(await call(page, 'stageAck', order.operation, fixture.envelopes[1])).toEqual({ value: true });
}
async function legacy(page, block = false) {
  // Synthetisch schema1 met het actuele F2b-recordformaat en oorspronkelijke PG-bytes.
  await page.evaluate(async ({ fixture, payloads, block }) => {
    const names = ['identities', 'operations', 'mappings'], scope = JSON.stringify(['tenant', 'actor', 'workspace', 'generation'].map(k => fixture.context[k]));
    const db = await new Promise((resolve, reject) => {
      const r = indexedDB.open('offline-entity-chain-proof-v1', 1); r.onupgradeneeded = () => names.forEach(n => r.result.createObjectStore(n));
      r.onsuccess = () => resolve(r.result); r.onerror = () => reject(r.error);
    });
    await new Promise((resolve, reject) => {
      const tx = db.transaction(names, 'readwrite');
      fixture.commands.forEach((c, i) => {
        const confirmed = i === 0, preimage = new TextDecoder().decode(Uint8Array.from(fixture.command_hex[i].match(/../g), h => parseInt(h, 16)));
        tx.objectStore('operations').add({ scope, operation: c.operation, kind: c.kind, client_uuid: c.client_uuid, preimage,
          status: confirmed ? 'acknowledged' : 'sent', ack: confirmed ? fixture.envelopes[i] : null, ...(confirmed ? {} : { receivedAck: fixture.envelopes[i] }) }, [c.tenant, c.operation]);
        tx.objectStore('identities').add({ scope, kind: c.kind, client_uuid: c.client_uuid, operation: c.operation,
          state: confirmed ? 'confirmed' : 'pending', binding: confirmed ? payloads[i].result : null, ...(confirmed ? {} : { customer: null }) }, [c.tenant, c.client_uuid]);
        if (confirmed) tx.objectStore('mappings').add({ ...payloads[i].result, scope, operation: c.operation, request_hash: payloads[i].request_hash }, [c.tenant, c.client_uuid]);
      });
      tx.oncomplete = resolve; tx.onabort = () => reject(tx.error);
    });
    if (block) { db.onversionchange = () => {}; window.blocker = db; } else db.close();
  }, { fixture, payloads, block });
}

test('schema1 upgrade bewaart alle huidige receiptdata en staged order blijft hervatbaar', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url); await legacy(page); const before = await dump(page);
  expect(before.version).toBe(1); expect(await availability(page, order.client_uuid)).toEqual({ value: { self: U, customer: U, needsReview: false } });
  const after = await dump(page); expect(after.version).toBe(2); expect(after.rows.observations).toEqual([]);
  for (const name of Object.keys(before.rows)) expect(after.rows[name]).toEqual(before.rows[name]);
  expect(await call(page, 'resume', order.operation)).toEqual({ value: { status: 'acknowledged', changed: true } });
});

test('afgewezen geblokkeerde upgrade muteert later niets, expliciete nieuwe poging mag wel', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url); await legacy(page, true); const before = await dump(page);
  expect(await availability(page)).toEqual({ error: 'EntityChainError' }); await page.evaluate(() => window.blocker.close());
  expect(await dump(page)).toEqual(before); expect(await availability(page)).toEqual({ value: { self: U, customer: null, needsReview: false } });
  expect((await dump(page)).version).toBe(2);
});

test('beschadigd schema1 wordt niet stil aangevuld met lege stores', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url);
  await page.evaluate(async () => {
    const db = await new Promise(resolve => { const r = indexedDB.open('offline-entity-chain-proof-v1', 1); r.onupgradeneeded = () => r.result.createObjectStore('identities'); r.onsuccess = () => resolve(r.result); });
    try { await new Promise(resolve => { const tx = db.transaction('identities', 'readwrite'); tx.objectStore('identities').add({ retained: true }, 'sentinel'); tx.oncomplete = resolve; }); } finally { db.close(); }
  });
  const before = await dump(page); expect(await availability(page)).toEqual({ error: 'EntityChainError' }); expect(await dump(page)).toEqual(before);
});

test('ACK zonder feed blijft unknown en tombstone vóór ACK blijft na bevestiging deleted', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url); await seed(page);
  expect(await availability(page)).toEqual({ value: { self: U, customer: null, needsReview: false } });
  expect(await call(page, 'observe', observation(0, 4, true))).toEqual({ value: true });
  expect(await call(page, 'accept', customer.operation, fixture.envelopes[0])).toEqual({ value: true });
  const expected = { value: { self: { state: 'deleted', revision: 4 }, customer: null, needsReview: true } };
  expect(await availability(page)).toEqual(expected); const before = await dump(page);
  expect(await call(page, 'accept', customer.operation, fixture.envelopes[0])).toEqual({ value: false }); expect(await dump(page)).toEqual(before);
  expect(await availability(page)).toEqual(expected);
});

test('staged orderbewijs vindt eigen tombstone en koude bevestiging wist geen klant- of orderwaarneming', async ({ harness: h }) => {
  const browser = await h.open(), page = await prepare(browser, h.url); await seed(page, true);
  await call(page, 'observe', observation(1, 2, true)); await call(page, 'observe', observation(0, 3, true));
  expect(await availability(page, order.client_uuid)).toEqual({ value: { self: { state: 'deleted', revision: 2 }, customer: U, needsReview: true } });
  await closeProcess(browser); await h.stop(); const cold = await (await h.open('prepared', true)).newPage(); await cold.goto(h.url + '/orders' + SCOPE);
  await call(cold, 'accept', customer.operation, fixture.envelopes[0]); const before = (await dump(cold)).rows.observations;
  expect(await call(cold, 'resume', order.operation)).toEqual({ value: { status: 'acknowledged', changed: true } });
  expect(await availability(cold, order.client_uuid)).toEqual({ value: { self: { state: 'deleted', revision: 2 }, customer: { state: 'deleted', revision: 3 }, needsReview: true } });
  expect((await dump(cold)).rows.observations).toEqual(before);
});

test('clientaliases delen stableUUID-waarneming, numeriek ID met andere UUID blijft onafhankelijk', async ({ harness: h }) => {
  const signing = issuer(), trust = { ...signing.trust, issuer: fixture.trust.issuer, kid: fixture.trust.kid };
  const commands = [customer, { ...customer, operation: X, client_uuid: Y }, { ...customer, operation: order.operation, client_uuid: order.client_uuid }];
  const raws = commands.map((c, i) => {
    const preimage = 'entity-json-utf8-v1\n' + JSON.stringify(Object.fromEntries(Object.entries(c).sort()));
    const text = JSON.stringify({ ...payloads[0], operation: c.operation, request_hash: createHash('sha256').update(preimage).digest('hex'),
      result: { ...payloads[0].result, client_uuid: c.client_uuid, server_uuid: i === 2 ? X : payloads[0].result.server_uuid } });
    return Buffer.from(JSON.stringify({ ...signing.sign(text), kid: trust.kid })).toString('hex');
  });
  const page = await prepare(await h.open(), h.url);
  const states = await page.evaluate(async ({ commands, raws, trust, observation }) => {
    const s = await EntityChain.open(ENTITY_CONTEXT, trust);
    try {
      for (let i = 0; i < commands.length; i++) { await s.start(commands[i]); await s.markSent(commands[i].operation); await s.accept(commands[i].operation, raws[i]); }
      await s.observe(observation); return await Promise.all(commands.map(c => s.availability(c.client_uuid)));
    } finally { s.close(); }
  }, { commands, raws, trust, observation: observation(0, 1, true) });
  expect(states).toEqual([{ self: { state: 'deleted', revision: 1 }, customer: null, needsReview: true },
    { self: { state: 'deleted', revision: 1 }, customer: null, needsReview: true }, { self: U, customer: null, needsReview: false }]);
});

test('twee tabs bewaren hoogste feedrevisie; conflict en herleving veranderen niets', async ({ harness: h }) => {
  const browser = await h.open(), one = await prepare(browser, h.url); await seed(one); await call(one, 'accept', customer.operation, fixture.envelopes[0]);
  const two = await browser.newPage(); await two.goto(h.url + '/orders' + SCOPE);
  const outcomes = await Promise.all([call(one, 'observe', observation(0, 1, false)), call(two, 'observe', observation(0, 2, true))]);
  expect(outcomes.every(x => typeof x.value === 'boolean')).toBe(true); const before = await dump(one);
  expect(await call(one, 'observe', observation(0, 1, false))).toEqual({ value: false });
  expect(await call(one, 'observe', observation(0, 2, true))).toEqual({ value: false });
  for (const value of [observation(0, 2, false), observation(0, 3, false)]) expect(await call(one, 'observe', value)).toEqual({ error: 'EntityChainError' });
  expect(await dump(one)).toEqual(before); expect((await availability(two)).value.self).toEqual({ state: 'deleted', revision: 2 });
});

test('abort van observatiewrite bewaart koud de vorige waarneming en alle receiptdata', async ({ harness: h }) => {
  const browser = await h.open(), page = await prepare(browser, h.url); await seed(page); await call(page, 'observe', observation(0, 1, false)); const before = await dump(page);
  const result = await page.evaluate(async value => {
    const s = await EntityChain.open(ENTITY_CONTEXT, ENTITY_TRUST), original = IDBObjectStore.prototype.put; let writes = 0;
    IDBObjectStore.prototype.put = function(...args) { const r = original.apply(this, args); if (this.name === 'observations') { const tx = this.transaction; r.addEventListener('success', () => { writes++; tx.abort(); }, { once: true }); } return r; };
    try { await s.observe(value); return { error: 'accepted', writes }; } catch (e) { return { error: e.name, writes }; } finally { IDBObjectStore.prototype.put = original; s.close(); }
  }, observation(0, 2, true));
  expect(result).toEqual({ error: 'AbortError', writes: 1 }); await closeProcess(browser); await h.stop();
  const cold = await (await h.open('prepared', true)).newPage(); await cold.goto(h.url + '/orders' + SCOPE); expect(await dump(cold)).toEqual(before);
});

test('feed heeft exacte primitieve invoer en scope; inputmutatie en vreemde scope veranderen eigen waarneming niet', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url); await seed(page); await call(page, 'accept', customer.operation, fixture.envelopes[0]);
  const before = await dump(page), valid = observation(0, 1, true);
  for (const change of [{ schema: 'other' }, { tenant: 2 }, { actor: 'writer_b' }, { workspace: 'other' }, { generation: 2 },
    { kind: 'other' }, { server_uuid: X + ' ' }, { revision: -1 }, { revision: 0.5 }, { revision: 1000000001 }, { deleted: 1 }, { extra: true }]) {
    expect(await call(page, 'observe', { ...valid, ...change })).toEqual({ error: 'EntityChainError' }); expect(await dump(page)).toEqual(before);
  }
  const result = await page.evaluate(async valid => {
    const s = await EntityChain.open(ENTITY_CONTEXT, ENTITY_TRUST); let reads = 0, error;
    try {
      const bad = { ...valid }; Object.defineProperty(bad, 'revision', { enumerable: true, get() { reads++; return 1; } });
      try { await s.observe(bad); error = 'accepted'; } catch (e) { error = e.name; }
      const receiving = s.observe(valid); valid.revision = 99; valid.deleted = false; await receiving;
    } finally { s.close(); }
    const foreign = await EntityChain.open({ ...ENTITY_CONTEXT, generation: 2 }, ENTITY_TRUST);
    try { await foreign.observe({ ...valid, generation: 2 }); } finally { foreign.close(); }
    return { reads, error };
  }, valid);
  expect(result).toEqual({ reads: 0, error: 'EntityChainError' });
  expect(await availability(page)).toEqual({ value: { self: { state: 'deleted', revision: 1 }, customer: null, needsReview: true } });
});

test('beschadigde bestaande waarneming is een fout, nooit unknown of stil te vervangen', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url); await seed(page); await call(page, 'accept', customer.operation, fixture.envelopes[0]);
  const value = observation(0, 1, true); await call(page, 'observe', value);
  await page.evaluate(async value => {
    const db = await new Promise((resolve, reject) => { const r = indexedDB.open('offline-entity-chain-proof-v1'); r.onsuccess = () => resolve(r.result); r.onerror = () => reject(r.error); });
    try { await new Promise((resolve, reject) => {
      const tx = db.transaction('observations', 'readwrite'), scope = JSON.stringify(['tenant', 'actor', 'workspace', 'generation'].map(k => value[k]));
      tx.objectStore('observations').put({ ...value, deleted: 'false' }, [scope, value.kind, value.server_uuid]); tx.oncomplete = resolve; tx.onabort = () => reject(tx.error);
    }); } finally { db.close(); }
  }, value);
  const changed = await dump(page); expect(await availability(page)).toEqual({ error: 'EntityChainError' });
  expect(await call(page, 'observe', observation(0, 2, true))).toEqual({ error: 'EntityChainError' }); expect(await dump(page)).toEqual(changed);
});

for (const change of ['feed', 'mapping']) test(`availability herleest actuele ${change} na native cryptografie`, async ({ harness: h }) => {
  const browser = await h.open(), one = await prepare(browser, h.url); await seed(one); await call(one, 'accept', customer.operation, fixture.envelopes[0]);
  const two = await browser.newPage(); await two.goto(h.url + '/orders' + SCOPE);
  await one.evaluate(async client => {
    const s = await EntityChain.open(ENTITY_CONTEXT, ENTITY_TRUST), native = crypto.subtle.verify.bind(crypto.subtle); let started;
    window.ready = new Promise(resolve => { started = resolve; }); const barrier = new Promise(resolve => { window.release = resolve; });
    crypto.subtle.verify = async (...args) => { started(); await barrier; return native(...args); };
    window.checking = s.availability(client).then(value => ({ value }), e => ({ error: e.name })).finally(() => { crypto.subtle.verify = native; s.close(); });
  }, customer.client_uuid);
  await one.evaluate(() => window.ready);
  if (change === 'feed') expect(await call(two, 'observe', observation(0, 8, true))).toEqual({ value: true });
  else await two.evaluate(async ({ customer, replacement }) => {
    const db = await new Promise((resolve, reject) => { const r = indexedDB.open('offline-entity-chain-proof-v1'); r.onsuccess = () => resolve(r.result); r.onerror = () => reject(r.error); });
    try { await new Promise((resolve, reject) => {
      const tx = db.transaction(['identities', 'mappings'], 'readwrite'), key = [customer.tenant, customer.client_uuid];
      for (const name of ['identities', 'mappings']) {
        const store = tx.objectStore(name), r = store.get(key);
        r.onsuccess = () => { if (name === 'identities') r.result.binding.server_uuid = replacement; else r.result.server_uuid = replacement; store.put(r.result, key); };
      } tx.oncomplete = resolve; tx.onabort = () => reject(tx.error);
    }); } finally { db.close(); }
  }, { customer, replacement: X });
  const before = await dump(two), result = await one.evaluate(() => { window.release(); return window.checking; });
  expect(result).toEqual(change === 'feed' ? { value: { self: { state: 'deleted', revision: 8 }, customer: null, needsReview: true } } : { error: 'EntityChainError' });
  expect(await dump(two)).toEqual(before);
});

for (const version of [1, 2]) test(`schema${version} met juiste namen maar verkeerde native sleutelmetadata wordt geweigerd`, async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url);
  await page.evaluate(async version => {
    const db = await new Promise((resolve, reject) => {
      const r = indexedDB.open('offline-entity-chain-proof-v1', version);
      r.onupgradeneeded = () => {
        r.result.createObjectStore('identities', version === 1 ? { keyPath: 'id' } : { autoIncrement: true });
        for (const name of version === 1 ? ['operations', 'mappings'] : ['operations', 'mappings', 'observations']) r.result.createObjectStore(name);
      }; r.onsuccess = () => resolve(r.result); r.onerror = () => reject(r.error);
    });
    try { await new Promise((resolve, reject) => {
      const tx = db.transaction('identities', 'readwrite'); tx.objectStore('identities').add({ id: 'retained', value: 'preserve' });
      tx.oncomplete = resolve; tx.onabort = () => reject(tx.error);
    }); } finally { db.close(); }
  }, version);
  const before = await dump(page); expect(await availability(page)).toEqual({ error: 'EntityChainError' }); expect(await dump(page)).toEqual(before);
});
