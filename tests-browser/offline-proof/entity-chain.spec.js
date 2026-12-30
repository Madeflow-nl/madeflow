const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const { createHash } = require('node:crypto');
const { issuer } = require('./access-issuer');
const { test: base, expect, prepare, closeProcess, SCOPE } = require('./harness');
const { readSignedServer } = require('./pg-oracle');
const X = '00000000-0000-4000-8000-000000000091', Y = '00000000-0000-4000-8000-000000000092';
let fixture, command, payload;
const test = base.extend({ assets: async ({}, use) => use(Object.fromEntries([
  ...['entity-command', 'entity-ack', 'entity-chain'].map(name => ['/' + name + '.js', readFileSync(join(__dirname, name + '.js'), 'utf8')]),
  ['/entity-context.js', 'globalThis.ENTITY_CONTEXT=' + JSON.stringify(fixture.context) + ';globalThis.ENTITY_TRUST=' + JSON.stringify(fixture.trust) + ';'],
])) });
test.beforeAll(async () => {
  test.setTimeout(1_800_000); fixture = (await readSignedServer()).entity; command = fixture.commands[0];
  payload = JSON.parse(JSON.parse(Buffer.from(fixture.envelopes[0], 'hex').toString('utf8')).payload);
});
async function call(page, method, ...args) {
  return page.evaluate(async ({ method, args }) => {
    const s = await EntityChain.open(ENTITY_CONTEXT, ENTITY_TRUST);
    try { return { value: await s[method](...args) }; } catch (e) { return { error: e.name }; } finally { s.close(); }
  }, { method, args });
}
const inspect = async page => (await call(page, 'inspect', command.client_uuid)).value;
const accept = page => call(page, 'accept', command.operation, fixture.envelopes[0]);
async function seed(page, sent = true) {
  const started = await call(page, 'start', command); expect(Buffer.from(started.value).toString('hex')).toBe(fixture.command_hex[0]);
  if (sent) expect(await call(page, 'markSent', command.operation)).toEqual(started); return inspect(page);
}
async function dump(page) {
  return page.evaluate(async () => {
    const db = await new Promise((resolve, reject) => { const r = indexedDB.open('offline-entity-chain-proof-v1'); r.onsuccess = () => resolve(r.result); r.onerror = () => reject(r.error); });
    try { return await new Promise((resolve, reject) => {
      const names = ['identities', 'operations', 'mappings'], tx = db.transaction(names), result = {};
      for (const name of names) { const r = tx.objectStore(name).getAll(null, 16); r.onsuccess = () => { result[name] = r.result; }; }
      tx.oncomplete = () => resolve(result); tx.onabort = () => reject(tx.error);
    }); } finally { db.close(); }
  });
}

test('echte klantmapping en originele ACK worden eenmaal atomair bevestigd en blijven koud bewaard', async ({ harness: h }) => {
  const browser = await h.open(), one = await prepare(browser, h.url), before = await seed(one);
  const two = await browser.newPage(); await two.goto(h.url + '/orders' + SCOPE);
  expect((await Promise.all([accept(one), accept(two)])).map(r => r.value).sort()).toEqual([false, true]); const state = await inspect(one);
  expect(state.identity).toEqual({ ...before.identity, state: 'confirmed', binding: payload.result });
  expect(Object.keys(state.identity).sort()).toEqual(['binding', 'client_uuid', 'kind', 'operation', 'scope', 'state']);
  expect(state.mapping).toEqual({ ...payload.result, scope: before.identity.scope, operation: command.operation, request_hash: payload.request_hash });
  expect(state.mapping.server_id).toBe('9007199254740993'); expect(typeof state.mapping.server_id).toBe('string');
  expect(state.transport).toEqual({ ...before.transport, status: 'acknowledged', ack: fixture.envelopes[0] });
  expect(state.transport.preimage).toBe(before.transport.preimage); expect(await inspect(two)).toEqual(state);
  await closeProcess(browser); await h.stop(); const requests = h.requests.length;
  const cold = await (await h.open('prepared', true)).newPage(); await cold.goto(h.url + '/orders' + SCOPE);
  expect(await inspect(cold)).toEqual(state); expect(await accept(cold)).toEqual({ value: false }); expect(await inspect(cold)).toEqual(state);
  expect(h.requests).toHaveLength(requests);
});

for (const target of ['mappings', 'identities', 'operations']) test(`native abort na ${target}-write bewaart oorspronkelijke pending klant zonder halve koppeling`, async ({ harness: h }) => {
  const browser = await h.open(), page = await prepare(browser, h.url), before = await seed(page);
  const result = await page.evaluate(async ({ target, operation, raw }) => {
    const s = await EntityChain.open(ENTITY_CONTEXT, ENTITY_TRUST), method = target === 'mappings' ? 'add' : 'put', original = IDBObjectStore.prototype[method]; let writes = 0;
    IDBObjectStore.prototype[method] = function(...args) {
      const r = original.apply(this, args); if (this.name === target) { const tx = this.transaction; r.addEventListener('success', () => { writes++; tx.abort(); }, { once: true }); } return r;
    };
    try { await s.accept(operation, raw); return { error: 'accepted', writes }; } catch (e) { return { error: e.name, writes }; }
    finally { IDBObjectStore.prototype[method] = original; s.close(); }
  }, { target, operation: command.operation, raw: fixture.envelopes[0] });
  expect(result).toEqual({ error: 'AbortError', writes: 1 }); await closeProcess(browser); await h.stop();
  const cold = await (await h.open('prepared', true)).newPage(); await cold.goto(h.url + '/orders' + SCOPE);
  expect(await inspect(cold)).toEqual(before); expect(await accept(cold)).toEqual({ value: true }); expect((await inspect(cold)).mapping).toMatchObject(payload.result);
});

for (const same of [true, false]) test(`bestaande mapping bij pending klant wordt nooit overschreven, schijnbaar gelijk=${same}`, async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url), state = await seed(page);
  const mapping = { ...payload.result, scope: state.identity.scope, operation: command.operation, request_hash: payload.request_hash };
  if (!same) mapping.server_id = '42';
  await page.evaluate(async ({ tenant, client, mapping }) => {
    const db = await new Promise((resolve, reject) => { const r = indexedDB.open('offline-entity-chain-proof-v1'); r.onsuccess = () => resolve(r.result); r.onerror = () => reject(r.error); });
    try { await new Promise((resolve, reject) => { const tx = db.transaction('mappings', 'readwrite'); tx.objectStore('mappings').add(mapping, [tenant, client]); tx.oncomplete = resolve; tx.onabort = () => reject(tx.error); }); }
    finally { db.close(); }
  }, { tenant: command.tenant, client: command.client_uuid, mapping });
  const before = await dump(page); expect(await accept(page)).toEqual({ error: 'EntityChainError' }); expect(await dump(page)).toEqual(before);
  expect(await call(page, 'inspect', command.client_uuid)).toEqual({ error: 'EntityChainError' });
});

test('andere reservering tijdens crypto wordt opnieuw geweigerd zonder huidige opslag te veranderen', async ({ harness: h }) => {
  const browser = await h.open(), one = await prepare(browser, h.url); await seed(one);
  const two = await browser.newPage(); await two.goto(h.url + '/orders' + SCOPE);
  await one.evaluate(async ({ operation, raw }) => {
    const s = await EntityChain.open(ENTITY_CONTEXT, ENTITY_TRUST), native = crypto.subtle.verify.bind(crypto.subtle); let started;
    window.ready = new Promise(resolve => { started = resolve; }); const barrier = new Promise(resolve => { window.release = resolve; });
    crypto.subtle.verify = async (...args) => { started(); await barrier; return native(...args); };
    window.accepted = s.accept(operation, raw).then(value => ({ value }), e => ({ error: e.name })).finally(() => { crypto.subtle.verify = native; s.close(); });
  }, { operation: command.operation, raw: fixture.envelopes[0] });
  await one.evaluate(() => window.ready);
  await two.evaluate(async ({ tenant, client, replacement }) => {
    const db = await new Promise((resolve, reject) => { const r = indexedDB.open('offline-entity-chain-proof-v1'); r.onsuccess = () => resolve(r.result); r.onerror = () => reject(r.error); });
    try { await new Promise((resolve, reject) => {
      const tx = db.transaction('identities', 'readwrite'), store = tx.objectStore('identities'), key = [tenant, client], r = store.get(key);
      r.onsuccess = () => { r.result.operation = replacement; store.put(r.result, key); }; tx.oncomplete = resolve; tx.onabort = () => reject(tx.error);
    }); } finally { db.close(); }
  }, { tenant: command.tenant, client: command.client_uuid, replacement: X });
  const changed = await dump(two); expect(await one.evaluate(() => { window.release(); return window.accepted; })).toEqual({ error: 'EntityChainError' });
  expect(await dump(two)).toEqual(changed); expect(changed.mappings).toEqual([]);
});

test('client- en operatie-identiteiten zijn tenantbreed uniek over actor, workspace en generatie', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url); await seed(page); const before = await dump(page);
  expect(await call(page, 'start', { ...command, operation: X })).toEqual({ error: 'ConstraintError' });
  expect(await call(page, 'start', { ...command, client_uuid: Y })).toEqual({ error: 'ConstraintError' });
  expect(await call(page, 'inspect', Y)).toEqual({ value: null }); expect(await dump(page)).toEqual(before);
  const results = await page.evaluate(async ({ command, operation }) => {
    const outcomes = [];
    for (const change of [{ actor: 'writer_b' }, { workspace: 'other' }, { generation: 2 }]) {
      const s = await EntityChain.open({ ...ENTITY_CONTEXT, ...change }, ENTITY_TRUST); let error;
      try { await s.start({ ...command, ...change, operation }); error = 'accepted'; } catch (e) { error = e.name; }
      outcomes.push({ error, hidden: await s.inspect(command.client_uuid) }); s.close();
    } return outcomes;
  }, { command, operation: X });
  expect(results).toEqual(new Array(3).fill({ error: 'ConstraintError', hidden: null })); expect(await dump(page)).toEqual(before);
  const other = await page.evaluate(async command => {
    const change = { tenant: 2, actor: 'writer_b', workspace: 'workspace-b' }, s = await EntityChain.open({ ...ENTITY_CONTEXT, ...change }, ENTITY_TRUST);
    try { await s.start({ ...command, ...change }); await s.markSent(command.operation); return await s.inspect(command.client_uuid); } finally { s.close(); }
  }, command);
  expect(other.transport.status).toBe('sent'); expect(other.identity.client_uuid).toBe(command.client_uuid); expect(await inspect(page)).toEqual(before.identities.length ? {
    identity: before.identities[0], transport: before.operations[0], mapping: null,
  } : null);
});

test('queued ACK, ontbrekende ordervoorganger, vreemde context en ongeldige rawhex falen; callergetters worden niet uitgevoerd', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url), queued = await seed(page, false);
  expect(await accept(page)).toEqual({ error: 'EntityChainError' }); expect(await inspect(page)).toEqual(queued);
  expect(await call(page, 'start', { ...fixture.commands[1], predecessor: X })).toEqual({ error: 'EntityChainError' }); await call(page, 'markSent', command.operation);
  const before = await dump(page);
  for (const raw of [fixture.envelopes[1], '', '0', 'gg', fixture.envelopes[0].toUpperCase(), fixture.envelopes[0] + '\n', '00'.repeat(4097), {}])
    expect(await call(page, 'accept', command.operation, raw)).toEqual({ error: 'EntityChainError' });
  const result = await page.evaluate(async ({ command, raw }) => {
    const s = await EntityChain.open(ENTITY_CONTEXT, ENTITY_TRUST); let reads = 0, error;
    const bad = { ...command }; Object.defineProperty(bad, 'name', { enumerable: true, get() { reads++; return 'Changed'; } });
    try { await s.start(bad); error = 'accepted'; } catch (e) { error = e.name; } finally { s.close(); }
    const foreign = await EntityChain.open({ ...ENTITY_CONTEXT, generation: 2 }, ENTITY_TRUST); let rejected;
    try { await foreign.accept(command.operation, raw); rejected = 'accepted'; } catch (e) { rejected = e.name; } finally { foreign.close(); }
    return { reads, error, rejected };
  }, { command, raw: fixture.envelopes[0] });
  expect(result).toEqual({ reads: 0, error: 'EntityChainError', rejected: 'EntityChainError' }); expect(await dump(page)).toEqual(before);
});

test('twee afzonderlijke clientaliases mogen dezelfde serveridentiteit behouden zonder reverse-unique', async ({ harness: h }) => {
  // Synthetisch getekend aliasgeval; de overige hoofdproeven gebruiken echte opgeslagen PG-ACKs.
  const signing = issuer(), trust = { ...signing.trust, issuer: fixture.trust.issuer, kid: fixture.trust.kid };
  const commands = [command, { ...command, operation: X, client_uuid: Y, name: 'Andere lokale naam' }];
  const raws = commands.map(c => {
    const preimage = 'entity-json-utf8-v1\n' + JSON.stringify(Object.fromEntries(Object.entries(c).sort()));
    const text = JSON.stringify({ ...payload, operation: c.operation, request_hash: createHash('sha256').update(preimage).digest('hex'),
      result: { ...payload.result, client_uuid: c.client_uuid } });
    return Buffer.from(JSON.stringify({ ...signing.sign(text), kid: trust.kid })).toString('hex');
  });
  const page = await prepare(await h.open(), h.url);
  const states = await page.evaluate(async ({ trust, commands, raws }) => {
    const s = await EntityChain.open(ENTITY_CONTEXT, trust);
    try {
      for (let i = 0; i < 2; i++) { await s.start(commands[i]); await s.markSent(commands[i].operation); await s.accept(commands[i].operation, raws[i]); }
      return await Promise.all(commands.map(c => s.inspect(c.client_uuid)));
    } finally { s.close(); }
  }, { trust, commands, raws });
  expect(states.map(s => s.mapping.server_id)).toEqual(new Array(2).fill(payload.result.server_id));
  expect(states.map(s => s.mapping.server_uuid)).toEqual(new Array(2).fill(payload.result.server_uuid));
  expect(states.map(s => s.identity.client_uuid)).toEqual(commands.map(c => c.client_uuid));
  expect(states.map(s => JSON.parse(s.transport.preimage.split('\n')[1]).name)).toEqual(commands.map(c => c.name));
  expect(states.every(s => !Object.hasOwn(s.identity.binding, 'name'))).toBe(true);
});

test('beschadigde bevestigde ACK, binding of mapping wordt niet getoond of door duplicate hersteld', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url); await seed(page); expect(await accept(page)).toEqual({ value: true });
  const original = await dump(page);
  const write = async (target, restore = false) => page.evaluate(async ({ target, restore, original, tenant, operation, client }) => {
    const db = await new Promise((resolve, reject) => { const r = indexedDB.open('offline-entity-chain-proof-v1'); r.onsuccess = () => resolve(r.result); r.onerror = () => reject(r.error); });
    const name = target === 'missing-map' ? 'mappings' : target, key = [tenant, name === 'operations' ? operation : client];
    const row = structuredClone(original[name][0]);
    if (!restore) {
      if (name === 'operations') {
        const envelope = JSON.parse(new TextDecoder().decode(Uint8Array.from(row.ack.match(/../g), h => parseInt(h, 16))));
        envelope.payload += ' '; row.ack = [...new TextEncoder().encode(JSON.stringify(envelope))].map(b => b.toString(16).padStart(2, '0')).join('');
      } else if (name === 'identities') row.binding.server_id = '42'; else row.server_id = '42';
    }
    try { await new Promise((resolve, reject) => {
      const tx = db.transaction(name, 'readwrite'), store = tx.objectStore(name);
      if (!restore && target === 'missing-map') store.delete(key); else store.put(row, key);
      tx.oncomplete = resolve; tx.onabort = () => reject(tx.error);
    }); } finally { db.close(); }
  }, { target, restore, original, tenant: command.tenant, operation: command.operation, client: command.client_uuid });
  for (const target of ['operations', 'identities', 'mappings', 'missing-map']) {
    await write(target); const changed = await dump(page);
    expect(await call(page, 'inspect', command.client_uuid)).toEqual({ error: 'EntityChainError' });
    expect(await accept(page)).toEqual({ error: 'EntityChainError' }); expect(await dump(page)).toEqual(changed);
    await write(target, true); expect(await dump(page)).toEqual(original);
  }
});
