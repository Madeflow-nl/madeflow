const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const { test: base, expect, prepare, closeProcess, SCOPE } = require('./harness');
const { readSignedServer } = require('./pg-oracle');
const A = '00000000-0000-4000-8000-000000000101', B = '00000000-0000-4000-8000-000000000102';
const C = '00000000-0000-4000-8000-000000000103', D = '00000000-0000-4000-8000-000000000104';
let fixture, context;
const test = base.extend({ assets: async ({}, use) => use(Object.fromEntries([
  ...['command-ack', 'operation-chain'].map(name => ['/' + name + '.js', readFileSync(join(__dirname, name + '.js'), 'utf8')]),
  ['/chain-context.js', 'globalThis.CHAIN_CONTEXT=' + JSON.stringify(context) + ';globalThis.CHAIN_TRUST=' + JSON.stringify(fixture.trust) + ';'],
])) });
test.beforeAll(async () => {
  test.setTimeout(1_800_000); fixture = (await readSignedServer()).fixture;
  context = Object.fromEntries(['tenant', 'actor', 'workspace', 'generation'].map(key => [key, fixture.command[key]]));
});
async function call(page, method, ...args) {
  return page.evaluate(async ({ method, args }) => {
    const s = await OperationChain.open(CHAIN_CONTEXT, CHAIN_TRUST);
    try { return { value: await s[method](...args) }; } catch (error) { return { error: error.name }; } finally { s.close(); }
  }, { method, args });
}
const inspect = async page => (await call(page, 'inspect', 1)).value;
const accepted = page => call(page, 'accept', fixture.command.operation, fixture.envelope);
async function seed(page, ack = true) {
  expect(await call(page, 'start', fixture.command, 10, A)).toEqual({ value: 1 });
  expect((await call(page, 'markSent', fixture.command.operation)).value).toBeDefined();
  expect(await call(page, 'append', 1, 1, B, 15)).toEqual({ value: 2 });
  if (ack) expect(await accepted(page)).toEqual({ value: true }); return inspect(page);
}

test('koude opvolger15 krijgt eigen UUID en basis1; oorspronkelijke12 en intentie blijven exact', async ({ harness: h }) => {
  const browser = await h.open(), page = await prepare(browser, h.url), before = await seed(page);
  await closeProcess(browser); await h.stop(); const requests = h.requests.length;
  const coldBrowser = await h.open('prepared', true), cold = await coldBrowser.newPage(); await cold.goto(h.url + '/orders' + SCOPE);
  const result = await call(cold, 'prepare', 1, 3, B, C), state = await inspect(cold);
  const expected = { ...fixture.command, operation: C, base_revision: 1, value: 15 };
  expect(JSON.parse(result.value.split('\n')[1])).toEqual(expected);
  expect(state.chain.localRevision).toBe(4); expect(state.chain.base).toEqual(before.chain.base); expect(state.visible).toBe(15);
  expect(state.chain.intents[0]).toEqual(before.chain.intents[0]);
  expect(state.chain.intents[1]).toEqual({ ...before.chain.intents[1], operation: C });
  expect(state.transports.find(t => t.operation === fixture.command.operation)).toEqual(before.transports[0]);
  expect(state.transports.find(t => t.operation === C)).toMatchObject({ intentId: B, preimage: result.value, status: 'queued', ack: null });
  expect(await accepted(cold)).toEqual({ value: false }); expect(await inspect(cold)).toEqual(state);
  expect(await call(cold, 'markSent', C)).toEqual(result); expect(await call(cold, 'markSent', C)).toEqual(result);
  const sent = await inspect(cold); await closeProcess(coldBrowser);
  const restarted = await (await h.open('prepared', true)).newPage(); await restarted.goto(h.url + '/orders' + SCOPE);
  expect(await inspect(restarted)).toEqual(sent); expect(await call(restarted, 'markSent', C)).toEqual(result);
  expect(await accepted(restarted)).toEqual({ value: false }); expect(await inspect(restarted)).toEqual(sent);
  expect(h.requests).toHaveLength(requests);
});

test('twee tabs maken precies één opvolgtransport; verliezer bewaart winnaar', async ({ harness: h }) => {
  const browser = await h.open(), one = await prepare(browser, h.url); await seed(one);
  const two = await browser.newPage(); await two.goto(h.url + '/orders' + SCOPE);
  const outcomes = await Promise.all([call(one, 'prepare', 1, 3, B, C), call(two, 'prepare', 1, 3, B, D)]);
  expect(outcomes.filter(r => r.error)).toEqual([{ error: 'ChainError' }]); expect(outcomes.filter(r => r.value)).toHaveLength(1);
  const state = await inspect(one); expect(state.chain.localRevision).toBe(4); expect(state.transports).toHaveLength(2);
  expect(state.chain.intents[1].operation).toBe(outcomes[0].value ? C : D); expect(await inspect(two)).toEqual(state);
});

for (const change of ['append', 'feed']) test(`nieuwe ${change} tijdens ACK-herverificatie bewaart actuele toestand en maakt geen transport`, async ({ harness: h }) => {
  const browser = await h.open(), one = await prepare(browser, h.url); await seed(one);
  const two = await browser.newPage(); await two.goto(h.url + '/orders' + SCOPE);
  await one.evaluate(async ({ intent, operation }) => {
    const s = await OperationChain.open(CHAIN_CONTEXT, CHAIN_TRUST), native = crypto.subtle.verify.bind(crypto.subtle); let started;
    window.ready = new Promise(resolve => { started = resolve; }); const barrier = new Promise(resolve => { window.release = resolve; });
    crypto.subtle.verify = async (...args) => { started(); await barrier; return native(...args); };
    window.prepared = s.prepare(1, 3, intent, operation).then(value => ({ value }), error => ({ error: error.name }))
      .finally(() => { crypto.subtle.verify = native; s.close(); });
  }, { intent: B, operation: C });
  await one.evaluate(() => window.ready);
  if (change === 'append') expect(await call(two, 'append', 1, 3, D, 18)).toEqual({ value: 4 });
  else expect(await call(two, 'observe', { schema: 'operation-feed-proof-v1', ...context, object_id: 1, revision: 2, value: 13, deleted: false })).toEqual({ value: true });
  const state = await inspect(two);
  expect(await one.evaluate(() => { window.release(); return window.prepared; })).toEqual({ error: 'ChainError' });
  expect(await inspect(two)).toEqual(state); expect(state.transports).toHaveLength(1);
});

for (const target of ['chains', 'transports']) test(`native abort na voorbereiden ${target} laat geen half transport achter bij koude start`, async ({ harness: h }) => {
  const browser = await h.open(), page = await prepare(browser, h.url), before = await seed(page);
  const result = await page.evaluate(async ({ target, intent, operation }) => {
    const s = await OperationChain.open(CHAIN_CONTEXT, CHAIN_TRUST), method = target === 'chains' ? 'put' : 'add';
    const original = IDBObjectStore.prototype[method]; let writes = 0;
    IDBObjectStore.prototype[method] = function(...args) {
      const r = original.apply(this, args); if (this.name === target) { const tx = this.transaction; r.addEventListener('success', () => { writes++; tx.abort(); }, { once: true }); } return r;
    };
    try { await s.prepare(1, 3, intent, operation); return { error: 'accepted', writes }; } catch (e) { return { error: e.name, writes }; }
    finally { IDBObjectStore.prototype[method] = original; s.close(); }
  }, { target, intent: B, operation: C });
  expect(result).toEqual({ error: 'AbortError', writes: 1 }); await closeProcess(browser); await h.stop();
  const cold = await (await h.open('prepared', true)).newPage(); await cold.goto(h.url + '/orders' + SCOPE);
  expect(await inspect(cold)).toEqual(before); expect((await call(cold, 'prepare', 1, 3, B, C)).value).toBeDefined();
  expect((await inspect(cold)).transports).toHaveLength(2);
});

test('onzekere voorganger, verkeerde CAS/intent/scope, ontbrekende verifier en UUID-hergebruik bewaren keten', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url), unknown = await seed(page, false);
  expect(await call(page, 'prepare', 1, 2, B, C)).toEqual({ error: 'ChainError' }); expect(await inspect(page)).toEqual(unknown);
  expect(await accepted(page)).toEqual({ value: true }); const before = await inspect(page);
  for (const args of [[1, 2, B, C], [1, 3, A, C], [1, 3, C, D], [2, 3, B, C], [1, 3, B, C + '\n']])
    expect(await call(page, 'prepare', ...args)).toEqual({ error: 'ChainError' });
  const errors = await page.evaluate(async ({ intent, operation }) => {
    const outcomes = [];
    for (const [scope, trust] of [[CHAIN_CONTEXT, undefined], [{ ...CHAIN_CONTEXT, tenant: 2 }, CHAIN_TRUST], [{ ...CHAIN_CONTEXT, generation: 2 }, CHAIN_TRUST]]) {
      const s = await OperationChain.open(scope, trust);
      try { await s.prepare(1, 3, intent, operation); outcomes.push('accepted'); } catch (e) { outcomes.push(e.name); } finally { s.close(); }
    } return outcomes;
  }, { intent: B, operation: C });
  expect(errors).toEqual(new Array(3).fill('ChainError'));
  expect(await call(page, 'prepare', 1, 3, B, fixture.command.operation)).toEqual({ error: 'ConstraintError' });
  expect(await inspect(page)).toEqual(before);
});

test('nieuwe head of verwijdering houdt opvolger vast voor controle', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url); await seed(page);
  for (const deleted of [false, true]) {
    expect(await call(page, 'observe', { schema: 'operation-feed-proof-v1', ...context, object_id: 1, revision: deleted ? 3 : 2, value: deleted ? null : 13, deleted })).toEqual({ value: true });
    const state = await inspect(page); expect(await call(page, 'prepare', 1, state.chain.localRevision, B, C)).toEqual({ error: 'ChainError' });
    expect(await inspect(page)).toEqual(state); expect(state.visible).toBe(15);
  }
});

for (const timing of ['before', 'during']) test(`beschadigde bewaarde ACK ${timing} verificatie faalt zonder CAS-verschil`, async ({ harness: h }) => {
  const browser = await h.open(), one = await prepare(browser, h.url), original = await seed(one);
  const two = await browser.newPage(); await two.goto(h.url + '/orders' + SCOPE);
  if (timing === 'during') {
    await one.evaluate(async ({ intent, operation }) => {
      const s = await OperationChain.open(CHAIN_CONTEXT, CHAIN_TRUST), native = crypto.subtle.verify.bind(crypto.subtle); let started;
      window.ready = new Promise(resolve => { started = resolve; }); const barrier = new Promise(resolve => { window.release = resolve; });
      crypto.subtle.verify = async (...args) => { started(); await barrier; return native(...args); };
      window.prepared = s.prepare(1, 3, intent, operation).then(value => ({ value }), error => ({ error: error.name }))
        .finally(() => { crypto.subtle.verify = native; s.close(); });
    }, { intent: B, operation: C });
    await one.evaluate(() => window.ready);
  }
  await two.evaluate(async operation => {
    const db = await new Promise((resolve, reject) => { const r = indexedDB.open('offline-operation-chain-proof-v1', 1); r.onsuccess = () => resolve(r.result); r.onerror = () => reject(r.error); });
    try {
      await new Promise((resolve, reject) => {
        const tx = db.transaction('transports', 'readwrite'), store = tx.objectStore('transports'), key = [CHAIN_CONTEXT.tenant, operation], r = store.get(key);
        r.onsuccess = () => { r.result.ack.payload += ' '; store.put(r.result, key); };
        tx.oncomplete = resolve; tx.onabort = () => reject(tx.error);
      });
    } finally { db.close(); }
  }, fixture.command.operation);
  const changed = await inspect(two);
  expect(changed.chain).toEqual(original.chain); expect(changed.transports[0].preimage).toBe(original.transports[0].preimage);
  const result = timing === 'before' ? await call(one, 'prepare', 1, 3, B, C)
    : await one.evaluate(() => { window.release(); return window.prepared; });
  expect(result).toEqual({ error: 'ChainError' }); expect(await inspect(two)).toEqual(changed);
  expect(changed.chain.intents[1].operation).toBe(null); expect(changed.transports).toHaveLength(1);
});
