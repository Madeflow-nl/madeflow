const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const { test: base, expect, prepare, closeProcess, SCOPE } = require('./harness');
const { readSignedServer } = require('./pg-oracle');
const A = '00000000-0000-4000-8000-000000000101', B = '00000000-0000-4000-8000-000000000102';
let fixture, context;
const test = base.extend({ assets: async ({}, use) => use(Object.fromEntries([
  ...['command-ack', 'operation-chain'].map(name => ['/' + name + '.js', readFileSync(join(__dirname, name + '.js'), 'utf8')]),
  ['/chain-context.js', 'globalThis.CHAIN_CONTEXT=' + JSON.stringify(context) + ';globalThis.CHAIN_TRUST=' + JSON.stringify(fixture.trust) + ';'],
])) });
test.beforeAll(async () => {
  test.setTimeout(1_800_000); fixture = (await readSignedServer()).fixture;
  context = Object.fromEntries(['tenant', 'actor', 'workspace', 'generation'].map(key => [key, fixture.command[key]]));
});
const feed = (revision, value, deleted = false) => ({ schema: 'operation-feed-proof-v1', ...context, object_id: 1, revision, value, deleted });
async function seed(page, successor = true, sent = true) {
  return page.evaluate(async ({ command, a, b, successor, sent }) => {
    const s = await OperationChain.open(CHAIN_CONTEXT);
    try {
      await s.start(command, 10, a); if (sent) await s.markSent(command.operation);
      if (successor) await s.append(1, 1, b, 15); return await s.inspect(1);
    } finally { s.close(); }
  }, { command: fixture.command, a: A, b: B, successor, sent });
}
async function call(page, method, ...args) {
  return page.evaluate(async ({ method, args }) => {
    const s = await OperationChain.open(CHAIN_CONTEXT, CHAIN_TRUST);
    try { return { value: await s[method](...args) }; } catch (error) { return { error: error.name }; } finally { s.close(); }
  }, { method, args });
}
const inspect = async page => (await call(page, 'inspect', 1)).value;
const accept = page => call(page, 'accept', fixture.command.operation, fixture.envelope);

for (const order of ['before', 'after']) test(`gelijke feedwaarde is nooit ACK; eigen bevestiging ${order} feed bewaart15`, async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url); await seed(page);
  if (order === 'after') {
    expect(await call(page, 'observe', feed(1, 12))).toEqual({ value: true });
    const pending = await inspect(page);
    expect(pending.chain.intents.map(i => i.state)).toEqual(['pending', 'pending']);
    expect(pending.transports[0].status).toBe('sent'); expect(pending.chain.review).toBe('base-changed');
  }
  expect(await accept(page)).toEqual({ value: true });
  if (order === 'before') expect(await call(page, 'observe', feed(1, 12))).toEqual({ value: false });
  const done = await inspect(page);
  expect(done.chain.base).toEqual({ revision: 1, value: 12 }); expect(done.visible).toBe(15);
  expect(done.chain.review).toBe(null); expect(done.chain.intents.map(i => i.state)).toEqual(['acknowledged', 'pending']);
  expect(await accept(page)).toEqual({ value: false }); expect(await inspect(page)).toEqual(done);
});

for (const order of ['before', 'after']) test(`andere nieuwere basis ${order} ACK blijft staan; oude feed rolt niets terug`, async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url); await seed(page);
  if (order === 'after') expect(await accept(page)).toEqual({ value: true });
  expect(await call(page, 'observe', feed(2, 13))).toEqual({ value: true });
  if (order === 'before') expect(await accept(page)).toEqual({ value: true });
  const state = await inspect(page);
  expect(state.chain.base).toEqual({ revision: 2, value: 13 }); expect(state.visible).toBe(15); expect(state.chain.review).toBe('base-changed');
  expect(state.chain.intents.map(i => i.state)).toEqual(['acknowledged', 'pending']);
  expect(await call(page, 'observe', feed(1, 12))).toEqual({ value: false });
  expect(await call(page, 'observe', feed(2, 13))).toEqual({ value: false });
  expect(await call(page, 'observe', feed(2, 99))).toEqual({ error: 'ChainError' });
  expect(await accept(page)).toEqual({ value: false }); expect(await inspect(page)).toEqual(state);
});

for (const deleted of [false, true]) test(`zelfde ACK-revisie met tegenstrijdige inhoud (${deleted}) bewaart alles`, async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url); await seed(page);
  expect(await call(page, 'observe', feed(1, deleted ? null : 13, deleted))).toEqual({ value: true }); const state = await inspect(page);
  expect(await accept(page)).toEqual({ error: 'ChainError' }); expect(await inspect(page)).toEqual(state);
  expect(state.chain.intents.map(i => i.state)).toEqual(['pending', 'pending']); expect(state.transports[0].status).toBe('sent');
});

test('feed uit tweede tab tijdens echte ACK-crypto wordt binnen transactie behouden', async ({ harness: h }) => {
  const browser = await h.open(), one = await prepare(browser, h.url); await seed(one);
  const two = await browser.newPage(); await two.goto(h.url + '/orders' + SCOPE);
  await one.evaluate(async ({ operation, envelope }) => {
    const s = await OperationChain.open(CHAIN_CONTEXT, CHAIN_TRUST), native = crypto.subtle.verify.bind(crypto.subtle); let started;
    window.ready = new Promise(resolve => { started = resolve; }); const barrier = new Promise(resolve => { window.release = resolve; });
    crypto.subtle.verify = async (...args) => { started(); await barrier; return native(...args); };
    window.settled = s.accept(operation, envelope).then(value => ({ value }), error => ({ error: error.name }))
      .finally(() => { crypto.subtle.verify = native; s.close(); });
  }, { operation: fixture.command.operation, envelope: fixture.envelope });
  await one.evaluate(() => window.ready); expect(await call(two, 'observe', feed(2, 13))).toEqual({ value: true });
  expect(await one.evaluate(() => { window.release(); return window.settled; })).toEqual({ value: true });
  const state = await inspect(two); expect(state.chain.base).toEqual({ revision: 2, value: 13 }); expect(state.visible).toBe(15);
  expect(state.chain.review).toBe('base-changed'); expect(state.transports[0].status).toBe('acknowledged');
});

test('koude tombstone bewaart15 en exacte retry; late ACK of latere live-feed herleeft niets', async ({ harness: h }) => {
  const browser = await h.open(), page = await prepare(browser, h.url), before = await seed(page);
  expect(await call(page, 'observe', feed(3, null, true))).toEqual({ value: true });
  const deleted = await inspect(page); expect(deleted.chain.deleted).toBe(true); expect(deleted.chain.review).toBe('deleted');
  expect(deleted.chain.base).toEqual({ revision: 3, value: null });
  expect(await call(page, 'observe', feed(3, null, true))).toEqual({ value: false }); expect(deleted.visible).toBe(15); expect(deleted.transports).toEqual(before.transports);
  await closeProcess(browser); await h.stop(); const requests = h.requests.length;
  const cold = await (await h.open('prepared', true)).newPage(); await cold.goto(h.url + '/orders' + SCOPE);
  expect(await inspect(cold)).toEqual(deleted);
  expect(await call(cold, 'markSent', fixture.command.operation)).toEqual({ value: before.transports[0].preimage });
  expect(await accept(cold)).toEqual({ value: true }); const settled = await inspect(cold);
  expect(settled.chain.base).toEqual({ revision: 3, value: null }); expect(settled.chain.deleted).toBe(true);
  expect(settled.chain.review).toBe('deleted'); expect(settled.visible).toBe(15);
  expect(await call(cold, 'observe', feed(1, 12))).toEqual({ value: false });
  expect(await call(cold, 'observe', feed(4, 20))).toEqual({ error: 'ChainError' });
  expect(await inspect(cold)).toEqual(settled); expect(h.requests).toHaveLength(requests);
});

test('tombstone zonder pending toont geen oude waarde; onafhankelijke objectketen blijft uitvoerbaar', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url); await seed(page, false); expect(await accept(page)).toEqual({ value: true });
  expect(await call(page, 'observe', feed(2, null, true))).toEqual({ value: true });
  const state = await inspect(page); expect(state.visible).toBe(null); expect(state.chain.deleted).toBe(true); expect(state.chain.review).toBe(null);
  expect(await call(page, 'start', { ...fixture.command, object_id: 2, operation: B }, 10, B)).toEqual({ value: 1 });
  expect((await call(page, 'markSent', B)).value).toContain(B); expect(await inspect(page)).toEqual(state);
  expect(state.chain.base).toEqual({ revision: 2, value: null });
  expect(await call(page, 'observe', feed(2, null, true))).toEqual({ value: false });
  expect(await call(page, 'append', 1, state.chain.localRevision, B, 15)).toEqual({ value: state.chain.localRevision + 1 });
  const appended = await inspect(page); expect(appended.visible).toBe(15); expect(appended.chain.review).toBe('deleted');
});

test('queued transport wordt bij nieuwe basis tegengehouden, ook als nieuwe waarde gelijk is', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url), before = await seed(page, true, false);
  expect(await call(page, 'observe', feed(2, 12))).toEqual({ value: true }); const changed = await inspect(page);
  expect(changed.chain.review).toBe('base-changed'); expect(changed.transports).toEqual(before.transports);
  expect(await call(page, 'markSent', fixture.command.operation)).toEqual({ error: 'ChainError' });
  expect(await inspect(page)).toEqual(changed);
});

test('feed sluit cursor, verkeerde scope, typefouten en getters uit zonder invoer te wijzigen', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url), before = await seed(page);
  const result = await page.evaluate(async input => {
    const s = await OperationChain.open(CHAIN_CONTEXT); let reads = 0; const errors = [];
    const getter = { ...input }; Object.defineProperty(getter, 'value', { enumerable: true, get() { reads++; return 12; } });
    const invalid = [getter, { ...input, cursor: 9000 }, { ...input, revision: 1.5 }, { ...input, revision: 1000000001 },
      { ...input, tenant: 2 }, { ...input, actor: 'writer_b' }, { ...input, workspace: 'other' }, { ...input, generation: 2 },
      { ...input, object_id: 2 }, { ...input, schema: 'other' }, { ...input, value: null }, { ...input, deleted: true },
      { ...input, deleted: 'false' }, { ...input, value: { n: 12 } }, { ...input, revision: 0 }];
    try { for (const item of invalid) { try { await s.observe(item); errors.push('accepted'); } catch (e) { errors.push(e.name); } } }
    finally { s.close(); } return { reads, errors };
  }, feed(1, 12));
  expect(result.reads).toBe(0); expect(result.errors).toEqual(new Array(15).fill('ChainError')); expect(await inspect(page)).toEqual(before);
  // Revisie0 is geldig voor dezelfde initiële basis; de eerdere0/12 was een inhoudsconflict.
  expect(await call(page, 'observe', feed(0, 10))).toEqual({ value: false }); expect(await inspect(page)).toEqual(before);
  expect(await call(page, 'observe', feed(1000000000, 13))).toEqual({ value: true });
  expect((await inspect(page)).chain.base).toEqual({ revision: 1000000000, value: 13 });
});

test('native abort na feed-write bewaart oorspronkelijke basis en beide intenties na herstart', async ({ harness: h }) => {
  const browser = await h.open(), page = await prepare(browser, h.url), before = await seed(page);
  const result = await page.evaluate(async input => {
    const s = await OperationChain.open(CHAIN_CONTEXT), original = IDBObjectStore.prototype.put; let writes = 0;
    IDBObjectStore.prototype.put = function(...args) {
      const r = original.apply(this, args); if (this.name === 'chains') { const tx = this.transaction; r.addEventListener('success', () => { writes++; tx.abort(); }, { once: true }); } return r;
    };
    try { await s.observe(input); return { error: 'accepted', writes }; } catch (e) { return { error: e.name, writes }; }
    finally { IDBObjectStore.prototype.put = original; s.close(); }
  }, feed(2, 13));
  expect(result).toEqual({ error: 'AbortError', writes: 1 }); await closeProcess(browser); await h.stop();
  const cold = await (await h.open('prepared', true)).newPage(); await cold.goto(h.url + '/orders' + SCOPE);
  expect(await inspect(cold)).toEqual(before); expect(await call(cold, 'observe', feed(2, 13))).toEqual({ value: true });
  expect((await inspect(cold)).visible).toBe(15);
});
