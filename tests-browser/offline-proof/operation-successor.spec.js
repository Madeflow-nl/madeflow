const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const { test: base, expect, prepare, closeProcess, SCOPE } = require('./harness');
const { readSignedServer } = require('./pg-oracle');
const A = '00000000-0000-4000-8000-000000000101', B = '00000000-0000-4000-8000-000000000102';
const C = '00000000-0000-4000-8000-000000000103';
let fixture, envelopes;
const test = base.extend({ assets: async ({}, use) => use(Object.fromEntries([
  ...['command-ack', 'operation-chain'].map(name => ['/' + name + '.js', readFileSync(join(__dirname, name + '.js'), 'utf8')]),
  ['/chain-context.js', 'globalThis.CHAIN_CONTEXT=' + JSON.stringify(fixture.context) + ';globalThis.CHAIN_TRUST=' + JSON.stringify(fixture.trust) + ';'],
])) });
test.beforeAll(async () => {
  test.setTimeout(1_800_000); fixture = (await readSignedServer()).chain;
  envelopes = fixture.envelopes.map(hex => JSON.parse(Buffer.from(hex, 'hex').toString('utf8')));
});
async function call(page, method, ...args) {
  return page.evaluate(async ({ method, args }) => {
    const s = await OperationChain.open(CHAIN_CONTEXT, CHAIN_TRUST);
    try { return { value: await s[method](...args) }; } catch (error) { return { error: error.name }; } finally { s.close(); }
  }, { method, args });
}
const inspect = async page => (await call(page, 'inspect', 1)).value;
const accept = (page, index) => call(page, 'accept', fixture.commands[index].operation, envelopes[index]);
async function seed(page, sent = true) {
  expect(await call(page, 'start', fixture.commands[0], 10, A)).toEqual({ value: 1 });
  const initial = await call(page, 'markSent', fixture.commands[0].operation);
  expect(Buffer.from(initial.value).toString('hex')).toBe(fixture.command_hex[0]);
  expect(await call(page, 'append', 1, 1, B, 15)).toEqual({ value: 2 }); expect(await accept(page, 0)).toEqual({ value: true });
  const next = await call(page, 'prepare', 1, 3, B, fixture.commands[1].operation);
  expect(Buffer.from(next.value).toString('hex')).toBe(fixture.command_hex[1]);
  if (sent) expect(await call(page, 'markSent', fixture.commands[1].operation)).toEqual(next); return inspect(page);
}

test('echte A/B-bytes sluiten beide intenties na koude start; twee lokale ACK-handlers verwerken slechts eenmaal', async ({ harness: h }) => {
  const browser = await h.open(), page = await prepare(browser, h.url), sent = await seed(page);
  expect(sent.chain.base).toEqual({ revision: 1, value: 12 }); expect(sent.chain.intents.map(i => i.state)).toEqual(['acknowledged', 'pending']);
  await closeProcess(browser); await h.stop(); const requests = h.requests.length;
  const coldBrowser = await h.open('prepared', true), one = await coldBrowser.newPage(); await one.goto(h.url + '/orders' + SCOPE);
  const two = await coldBrowser.newPage(); await two.goto(h.url + '/orders' + SCOPE);
  expect(await inspect(one)).toEqual(sent);
  const outcomes = await Promise.all([accept(one, 1), accept(two, 1)]);
  expect(outcomes.map(r => r.value).sort()).toEqual([false, true]); const done = await inspect(one);
  expect(done.chain.base).toEqual({ revision: 2, value: 15 }); expect(done.chain.localRevision).toBe(5); expect(done.visible).toBe(15);
  expect(done.chain.intents.map(i => i.state)).toEqual(['acknowledged', 'acknowledged']); expect(done.chain.review).toBe(null);
  for (let i = 0; i < 2; i++) {
    expect(done.transports.find(t => t.operation === fixture.commands[i].operation)).toMatchObject({ status: 'acknowledged', ack: envelopes[i] });
    expect(await accept(two, i)).toEqual({ value: false });
  }
  expect(await inspect(two)).toEqual(done); await closeProcess(coldBrowser);
  const restarted = await (await h.open('prepared', true)).newPage(); await restarted.goto(h.url + '/orders' + SCOPE);
  expect(await inspect(restarted)).toEqual(done); expect(await accept(restarted, 1)).toEqual({ value: false }); expect(h.requests).toHaveLength(requests);
});

test('echt ACK15 bewaart18 die tab2 tijdens native crypto invoert', async ({ harness: h }) => {
  const browser = await h.open(), one = await prepare(browser, h.url); await seed(one);
  const two = await browser.newPage(); await two.goto(h.url + '/orders' + SCOPE);
  await one.evaluate(async ({ operation, envelope }) => {
    const s = await OperationChain.open(CHAIN_CONTEXT, CHAIN_TRUST), native = crypto.subtle.verify.bind(crypto.subtle); let started;
    window.ready = new Promise(resolve => { started = resolve; }); const barrier = new Promise(resolve => { window.release = resolve; });
    crypto.subtle.verify = async (...args) => { started(); await barrier; return native(...args); };
    window.accepted = s.accept(operation, envelope).then(value => ({ value }), error => ({ error: error.name }))
      .finally(() => { crypto.subtle.verify = native; s.close(); });
  }, { operation: fixture.commands[1].operation, envelope: envelopes[1] });
  await one.evaluate(() => window.ready); expect(await call(two, 'append', 1, 4, C, 18)).toEqual({ value: 5 });
  expect(await one.evaluate(() => { window.release(); return window.accepted; })).toEqual({ value: true }); const state = await inspect(two);
  expect(state.chain.base).toEqual({ revision: 2, value: 15 }); expect(state.visible).toBe(18); expect(state.chain.localRevision).toBe(6);
  expect(state.chain.intents.map(i => [i.value, i.state])).toEqual([[12, 'acknowledged'], [15, 'acknowledged'], [18, 'pending']]);
});

for (const target of ['chains', 'transports']) test(`abort na echte ACKB-${target}-write behoudt A-bevestiging en pendingB koud`, async ({ harness: h }) => {
  const browser = await h.open(), page = await prepare(browser, h.url), before = await seed(page);
  const result = await page.evaluate(async ({ target, operation, envelope }) => {
    const s = await OperationChain.open(CHAIN_CONTEXT, CHAIN_TRUST), original = IDBObjectStore.prototype.put; let writes = 0;
    IDBObjectStore.prototype.put = function(...args) {
      const r = original.apply(this, args); if (this.name === target) { const tx = this.transaction; r.addEventListener('success', () => { writes++; tx.abort(); }, { once: true }); } return r;
    };
    try { await s.accept(operation, envelope); return { error: 'accepted', writes }; } catch (e) { return { error: e.name, writes }; }
    finally { IDBObjectStore.prototype.put = original; s.close(); }
  }, { target, operation: fixture.commands[1].operation, envelope: envelopes[1] });
  expect(result).toEqual({ error: 'AbortError', writes: 1 }); await closeProcess(browser); await h.stop();
  const cold = await (await h.open('prepared', true)).newPage(); await cold.goto(h.url + '/orders' + SCOPE);
  expect(await inspect(cold)).toEqual(before); expect(await accept(cold, 1)).toEqual({ value: true });
  expect((await inspect(cold)).chain.base).toEqual({ revision: 2, value: 15 });
});

for (const order of ['before', 'after']) test(`nieuwere feed ${order} echt ACK15 bewaart head17 en eigen18`, async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url); await seed(page); expect(await call(page, 'append', 1, 4, C, 18)).toEqual({ value: 5 });
  if (order === 'after') expect(await accept(page, 1)).toEqual({ value: true });
  expect(await call(page, 'observe', { schema: 'operation-feed-proof-v1', ...fixture.context, object_id: 1, revision: 3, value: 17, deleted: false })).toEqual({ value: true });
  if (order === 'before') expect(await accept(page, 1)).toEqual({ value: true });
  const state = await inspect(page); expect(state.chain.base).toEqual({ revision: 3, value: 17 }); expect(state.visible).toBe(18);
  expect(state.chain.review).toBe('base-changed'); expect(state.chain.intents.map(i => i.state)).toEqual(['acknowledged', 'acknowledged', 'pending']);
  expect(await accept(page, 0)).toEqual({ value: false }); expect(await accept(page, 1)).toEqual({ value: false }); expect(await inspect(page)).toEqual(state);
});

test('verwisselde of gewijzigde echte ACKs en verkeerde generatie bewaren pendingB', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url), before = await seed(page);
  for (const [operation, envelope] of [[fixture.commands[1].operation, envelopes[0]], [fixture.commands[0].operation, envelopes[1]],
    [fixture.commands[1].operation, { ...envelopes[1], payload: envelopes[1].payload + ' ' }]])
    expect(await call(page, 'accept', operation, envelope)).toEqual({ error: 'ChainError' });
  const rejected = await page.evaluate(async ({ operation, envelope }) => {
    const s = await OperationChain.open({ ...CHAIN_CONTEXT, generation: 2 }, CHAIN_TRUST);
    try { await s.accept(operation, envelope); return 'accepted'; } catch (e) { return e.name; } finally { s.close(); }
  }, { operation: fixture.commands[1].operation, envelope: envelopes[1] });
  expect(rejected).toBe('ChainError'); expect(await inspect(page)).toEqual(before);
});

test('twee lokale verzenders krijgen vanuit queuedB exact dezelfde oorspronkelijke PG-opdracht', async ({ harness: h }) => {
  const browser = await h.open(), one = await prepare(browser, h.url), before = await seed(one, false);
  const two = await browser.newPage(); await two.goto(h.url + '/orders' + SCOPE);
  expect(before.transports.find(t => t.operation === fixture.commands[1].operation).status).toBe('queued');
  const outcomes = await Promise.all([call(one, 'markSent', fixture.commands[1].operation), call(two, 'markSent', fixture.commands[1].operation)]);
  expect(outcomes[0]).toEqual(outcomes[1]); expect(Buffer.from(outcomes[0].value).toString('hex')).toBe(fixture.command_hex[1]);
  const state = await inspect(one); expect(state.chain).toEqual(before.chain); expect(state.transports).toHaveLength(2);
  expect(state.transports.find(t => t.operation === fixture.commands[1].operation).status).toBe('sent');
  expect(await inspect(two)).toEqual(state);
});
