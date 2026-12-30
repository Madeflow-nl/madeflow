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

async function ready(page) {
  await seed(page); expect((await call(page, 'prepare', 1, 3, B, C)).value).toBeDefined(); return inspect(page);
}
const observe = (page, revision, deleted = false) => call(page, 'observe', {
  schema: 'operation-feed-proof-v1', ...context, object_id: 1, revision, value: deleted ? null : 13, deleted,
});

test('expliciete vervanging bewaart oude bytes en intentie; nieuwe UUID gebruikt actuele basis na koude start', async ({ harness: h }) => {
  const browser = await h.open(), page = await prepare(browser, h.url), original = await ready(page);
  expect(await observe(page, 2)).toEqual({ value: true }); const before = await inspect(page);
  expect(await call(page, 'markSent', C)).toEqual({ error: 'ChainError' });
  const result = await call(page, 'replaceQueued', 1, 5, B, C, D), state = await inspect(page);
  expect(JSON.parse(result.value.split('\n')[1])).toEqual({ ...fixture.command, operation: D, base_revision: 2, value: 15 });
  expect(state.chain.localRevision).toBe(6); expect(state.chain.base).toEqual(before.chain.base); expect(state.chain.review).toBe(null);
  expect(state.chain.intents[1]).toEqual({ ...before.chain.intents[1], operation: D }); expect(state.visible).toBe(15);
  expect(state.transports.find(t => t.operation === fixture.command.operation)).toEqual(original.transports.find(t => t.operation === fixture.command.operation));
  expect(state.transports.find(t => t.operation === C)).toEqual({ ...before.transports.find(t => t.operation === C), status: 'superseded', supersededBy: D });
  expect(state.transports.find(t => t.operation === D)).toMatchObject({ preimage: result.value, intentId: B, supersedes: C, supersededBy: null, status: 'queued', ack: null });
  await closeProcess(browser); await h.stop(); const requests = h.requests.length;
  const cold = await (await h.open('prepared', true)).newPage(); await cold.goto(h.url + '/orders' + SCOPE);
  expect(await inspect(cold)).toEqual(state);
  expect(await call(cold, 'markSent', C)).toEqual({ error: 'ChainError' });
  expect(await call(cold, 'accept', C, fixture.envelope)).toEqual({ error: 'ChainError' });
  expect(await inspect(cold)).toEqual(state); expect(await call(cold, 'markSent', D)).toEqual(result); expect(h.requests).toHaveLength(requests);
});

for (const target of ['old-transport', 'chain', 'new-transport']) test(`native abort na ${target} bewaart oorspronkelijke opdracht en historie`, async ({ harness: h }) => {
  const browser = await h.open(), page = await prepare(browser, h.url); await ready(page); await observe(page, 2); const before = await inspect(page);
  const result = await page.evaluate(async ({ target, intent, oldOperation, operation }) => {
    const s = await OperationChain.open(CHAIN_CONTEXT), method = target === 'new-transport' ? 'add' : 'put';
    const original = IDBObjectStore.prototype[method]; let writes = 0;
    IDBObjectStore.prototype[method] = function(...args) {
      const r = original.apply(this, args);
      if (this.name === (target === 'chain' ? 'chains' : 'transports')) { const tx = this.transaction; r.addEventListener('success', () => { writes++; tx.abort(); }, { once: true }); } return r;
    };
    try { await s.replaceQueued(1, 5, intent, oldOperation, operation); return { error: 'accepted', writes }; }
    catch (e) { return { error: e.name, writes }; } finally { IDBObjectStore.prototype[method] = original; s.close(); }
  }, { target, intent: B, oldOperation: C, operation: D });
  expect(result).toEqual({ error: 'AbortError', writes: 1 }); await closeProcess(browser); await h.stop();
  const cold = await (await h.open('prepared', true)).newPage(); await cold.goto(h.url + '/orders' + SCOPE);
  expect(await inspect(cold)).toEqual(before); expect((await call(cold, 'replaceQueued', 1, 5, B, C, D)).value).toBeDefined();
  expect((await inspect(cold)).transports).toHaveLength(3);
});

test('twee tabs vervangen precies eenmaal; markSent-race kan nooit een verzonden versie vervangen', async ({ harness: h }) => {
  const browser = await h.open(), one = await prepare(browser, h.url); await ready(one); await observe(one, 2);
  const two = await browser.newPage(); await two.goto(h.url + '/orders' + SCOPE); const e = '00000000-0000-4000-8000-000000000105';
  const outcomes = await Promise.all([call(one, 'replaceQueued', 1, 5, B, C, D), call(two, 'replaceQueued', 1, 5, B, C, e)]);
  expect(outcomes.filter(r => r.error)).toEqual([{ error: 'ChainError' }]); const state = await inspect(one);
  expect(state.transports).toHaveLength(3); expect(state.chain.localRevision).toBe(6);
  const current = state.chain.intents[1].operation, next = '00000000-0000-4000-8000-000000000106';
  const [sent, replaced] = await Promise.all([call(one, 'markSent', current), (async () => {
    expect(await observe(two, 3)).toEqual({ value: true }); return call(two, 'replaceQueued', 1, 7, B, current, next);
  })()]);
  const after = await inspect(one), old = after.transports.find(t => t.operation === current);
  expect(Boolean(sent.value)).toBe(!Boolean(replaced.value));
  if (sent.value) { expect(old.status).toBe('sent'); expect(after.chain.intents[1].operation).toBe(current); expect(replaced.error).toBe('ChainError'); }
  else { expect(old.status).toBe('superseded'); expect(after.chain.intents[1].operation).toBe(next); expect(sent.error).toBe('ChainError'); }
  expect(after.visible).toBe(15); expect(await inspect(two)).toEqual(after);
});

test('al verzonden opdracht behoudt originele bytes, ook als een nieuwere basis binnenkomt', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url); await ready(page); const sent = await call(page, 'markSent', C);
  await observe(page, 2); const state = await inspect(page);
  expect(await call(page, 'replaceQueued', 1, 5, B, C, D)).toEqual({ error: 'ChainError' });
  expect(await call(page, 'markSent', C)).toEqual(sent); expect(await inspect(page)).toEqual(state);
});

test('verkeerde CAS, scope, actieve opdracht en late UUID-collision bewaren alle drie de betrokken rows', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url), original = await ready(page);
  expect(await call(page, 'replaceQueued', 1, 4, B, C, D)).toEqual({ error: 'ChainError' }); expect(await inspect(page)).toEqual(original);
  await observe(page, 2); const before = await inspect(page);
  for (const args of [[1, 4, B, C, D], [1, 5, A, C, D], [1, 5, B, A, D], [2, 5, B, C, D], [1, 5, B, C, D + '\n']])
    expect(await call(page, 'replaceQueued', ...args)).toEqual({ error: 'ChainError' });
  for (const operation of [C, fixture.command.operation]) expect(await call(page, 'replaceQueued', 1, 5, B, C, operation)).toEqual({ error: 'ConstraintError' });
  const errors = await page.evaluate(async ({ intent, oldOperation, operation }) => {
    const results = [];
    for (const change of [{ tenant: 2 }, { generation: 2 }, { actor: 'writer_b' }, { workspace: 'other' }]) {
      const s = await OperationChain.open({ ...CHAIN_CONTEXT, ...change });
      try { await s.replaceQueued(1, 5, intent, oldOperation, operation); results.push('accepted'); } catch (e) { results.push(e.name); } finally { s.close(); }
    } return results;
  }, { intent: B, oldOperation: C, operation: D });
  expect(errors).toEqual(new Array(4).fill('ChainError')); expect(await inspect(page)).toEqual(before);
  await observe(page, 3, true); const deleted = await inspect(page);
  expect(await call(page, 'replaceQueued', 1, 6, B, C, D)).toEqual({ error: 'ChainError' }); expect(await inspect(page)).toEqual(deleted);
});

test('64 transports via echte publieke overgangen blijven bewaard;65ste wordt atomair geweigerd', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url); await ready(page);
  const result = await page.evaluate(async ({ intent, operation }) => {
    const s = await OperationChain.open(CHAIN_CONTEXT); let current = operation;
    try {
      for (let revision = 2; revision <= 63; revision++) {
        await s.observe({ schema: 'operation-feed-proof-v1', ...CHAIN_CONTEXT, object_id: 1, revision, value: 13, deleted: false });
        const state = await s.inspect(1), next = '00000000-0000-4000-8000-' + String(1000 + revision).padStart(12, '0');
        await s.replaceQueued(1, state.chain.localRevision, intent, current, next); current = next;
      }
      const full = await s.inspect(1);
      await s.observe({ schema: 'operation-feed-proof-v1', ...CHAIN_CONTEXT, object_id: 1, revision: 64, value: 13, deleted: false });
      const before = await s.inspect(1); let error;
      try { await s.replaceQueued(1, before.chain.localRevision, intent, current, '00000000-0000-4000-8000-000000001999'); error = 'accepted'; }
      catch (e) { error = e.name; }
      return { full, error, same: JSON.stringify(before) === JSON.stringify(await s.inspect(1)) };
    } finally { s.close(); }
  }, { intent: B, operation: C });
  expect(result.error).toBe('ChainError'); expect(result.same).toBe(true); expect(result.full.transports).toHaveLength(64);
  expect(result.full.transports.filter(t => t.status === 'acknowledged')).toHaveLength(1);
  expect(result.full.transports.filter(t => t.status === 'superseded')).toHaveLength(62);
  expect(result.full.transports.filter(t => t.status === 'queued')).toHaveLength(1); expect(result.full.visible).toBe(15);
  for (const row of result.full.transports.filter(t => t.status === 'superseded')) {
    const next = result.full.transports.find(t => t.operation === row.supersededBy); expect(next.supersedes).toBe(row.operation);
    expect(JSON.parse(row.preimage.split('\n')[1]).operation).toBe(row.operation);
  }
});
