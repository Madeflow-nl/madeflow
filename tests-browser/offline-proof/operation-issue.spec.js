const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const { test: base, expect, prepare, closeProcess, SCOPE } = require('./harness');
const { readSignedServer } = require('./pg-oracle');
const A = '00000000-0000-4000-8000-000000000101', B = '00000000-0000-4000-8000-000000000102';
const C = '00000000-0000-4000-8000-000000000103';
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
const accept = page => call(page, 'accept', fixture.command.operation, fixture.envelope);
async function seed(page) {
  await call(page, 'start', fixture.command, 10, A); await call(page, 'markSent', fixture.command.operation);
  await call(page, 'append', 1, 1, B, 15); return inspect(page);
}

for (const reason of ['server-refused', 'outcome-unknown']) test(`${reason} blijft koud zichtbaar; retry en feed wissen de waarschuwing niet`, async ({ harness: h }) => {
  const browser = await h.open(), page = await prepare(browser, h.url), before = await seed(page);
  expect(await call(page, 'recordIssue', fixture.command.operation, 2, reason)).toEqual({ value: true }); const state = await inspect(page);
  expect(state.issues).toEqual([{ operation: fixture.command.operation, reason }]); expect(state.needsReview).toBe(true);
  expect(state.chain.localRevision).toBe(3); expect(state.chain.intents).toEqual(before.chain.intents); expect(state.chain.base).toEqual(before.chain.base);
  expect(state.transports[0]).toEqual({ ...before.transports[0], issue: reason });
  expect(await call(page, 'recordIssue', fixture.command.operation, 3, reason)).toEqual({ value: false }); expect(await inspect(page)).toEqual(state);
  await closeProcess(browser); await h.stop(); const requests = h.requests.length;
  const cold = await (await h.open('prepared', true)).newPage(); await cold.goto(h.url + '/orders' + SCOPE); expect(await inspect(cold)).toEqual(state);
  expect(await call(cold, 'markSent', fixture.command.operation)).toEqual({ value: before.transports[0].preimage }); expect(await inspect(cold)).toEqual(state);
  expect(await call(cold, 'prepare', 1, 3, B, C)).toEqual({ error: 'ChainError' });
  expect(await call(cold, 'replaceQueued', 1, 3, A, fixture.command.operation, C)).toEqual({ error: 'ChainError' });
  expect(await call(cold, 'observe', { schema: 'operation-feed-proof-v1', ...context, object_id: 1, revision: 1, value: 12, deleted: false })).toEqual({ value: true });
  expect((await inspect(cold)).issues).toEqual(state.issues); expect(await accept(cold)).toEqual({ value: true });
  const done = await inspect(cold); expect(done.issues).toEqual([]); expect(done.needsReview).toBe(false); expect(done.visible).toBe(15);
  expect(await call(cold, 'recordIssue', fixture.command.operation, done.chain.localRevision, reason)).toEqual({ error: 'ChainError' });
  expect(await inspect(cold)).toEqual(done); expect(h.requests).toHaveLength(requests);
});

for (const deleted of [false, true]) test(`late ACK wist eigen issue maar behoudt nieuwere basiscontrole, deleted=${deleted}`, async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url); await seed(page);
  await call(page, 'recordIssue', fixture.command.operation, 2, 'outcome-unknown');
  await call(page, 'observe', { schema: 'operation-feed-proof-v1', ...context, object_id: 1, revision: 2, value: deleted ? null : 13, deleted });
  expect(await accept(page)).toEqual({ value: true }); const state = await inspect(page);
  expect(state.issues).toEqual([]); expect(state.needsReview).toBe(true); expect(state.chain.review).toBe(deleted ? 'deleted' : 'base-changed');
  expect(state.chain.base).toEqual({ revision: 2, value: deleted ? null : 13 }); expect(state.visible).toBe(15);
});

test('twee tabbladen registreren één issue; ACK tijdens een nieuwe registratie bewaart eigen15', async ({ harness: h }) => {
  const browser = await h.open(), one = await prepare(browser, h.url); await seed(one);
  const two = await browser.newPage(); await two.goto(h.url + '/orders' + SCOPE);
  const outcomes = await Promise.all(['server-refused', 'outcome-unknown'].map((reason, i) => call(i ? two : one, 'recordIssue', fixture.command.operation, 2, reason)));
  expect(outcomes.filter(r => r.value)).toEqual([{ value: true }]); expect(outcomes.filter(r => r.error)).toEqual([{ error: 'ChainError' }]);
  const before = await inspect(one), winning = before.issues[0].reason;
  expect(await call(two, 'recordIssue', fixture.command.operation, 3, winning)).toEqual({ value: false }); expect(await inspect(two)).toEqual(before);
  await one.evaluate(async ({ operation, envelope }) => {
    const s = await OperationChain.open(CHAIN_CONTEXT, CHAIN_TRUST), native = crypto.subtle.verify.bind(crypto.subtle); let started;
    window.ready = new Promise(resolve => { started = resolve; }); const barrier = new Promise(resolve => { window.release = resolve; });
    crypto.subtle.verify = async (...args) => { started(); await barrier; return native(...args); };
    window.accepted = s.accept(operation, envelope).then(value => ({ value }), error => ({ error: error.name }))
      .finally(() => { crypto.subtle.verify = native; s.close(); });
  }, { operation: fixture.command.operation, envelope: fixture.envelope });
  await one.evaluate(() => window.ready);
  expect(await call(two, 'recordIssue', fixture.command.operation, 3, winning === 'server-refused' ? 'outcome-unknown' : 'server-refused')).toEqual({ value: true });
  expect(await one.evaluate(() => { window.release(); return window.accepted; })).toEqual({ value: true }); const state = await inspect(two);
  expect(state.issues).toEqual([]); expect(state.visible).toBe(15); expect(state.chain.localRevision).toBe(5);
});

for (const target of ['chains', 'transports']) test(`native abort na issue-${target}-write houdt waarschuwing en revisie samen oud`, async ({ harness: h }) => {
  const browser = await h.open(), page = await prepare(browser, h.url), before = await seed(page);
  const result = await page.evaluate(async ({ target, operation }) => {
    const s = await OperationChain.open(CHAIN_CONTEXT), original = IDBObjectStore.prototype.put; let writes = 0;
    IDBObjectStore.prototype.put = function(...args) {
      const r = original.apply(this, args); if (this.name === target) { const tx = this.transaction; r.addEventListener('success', () => { writes++; tx.abort(); }, { once: true }); } return r;
    };
    try { await s.recordIssue(operation, 2, 'server-refused'); return { error: 'accepted', writes }; } catch (e) { return { error: e.name, writes }; }
    finally { IDBObjectStore.prototype.put = original; s.close(); }
  }, { target, operation: fixture.command.operation });
  expect(result).toEqual({ error: 'AbortError', writes: 1 }); await closeProcess(browser); await h.stop();
  const cold = await (await h.open('prepared', true)).newPage(); await cold.goto(h.url + '/orders' + SCOPE);
  expect(await inspect(cold)).toEqual(before); expect(await call(cold, 'recordIssue', fixture.command.operation, 2, 'server-refused')).toEqual({ value: true });
});

test('scope, CAS en getters falen; onafhankelijke keten en haar issue blijven intact bij ACKA', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url), before = await seed(page);
  for (const args of [[fixture.command.operation, 1, 'server-refused'], [C, 2, 'server-refused'], [fixture.command.operation, 2, 'accepted']])
    expect(await call(page, 'recordIssue', ...args)).toEqual({ error: 'ChainError' });
  const result = await page.evaluate(async operation => {
    const errors = []; let reads = 0;
    for (const change of [{ tenant: 2 }, { actor: 'writer_b' }, { workspace: 'other' }, { generation: 2 }, {}]) {
      const s = await OperationChain.open({ ...CHAIN_CONTEXT, ...change });
      try { await s.recordIssue(operation, 2, Object.keys(change).length ? 'server-refused' : { get reason() { reads++; return 'server-refused'; } }); errors.push('accepted'); }
      catch (e) { errors.push(e.name); } finally { s.close(); }
    } return { errors, reads };
  }, fixture.command.operation);
  expect(result).toEqual({ errors: new Array(5).fill('ChainError'), reads: 0 }); expect(await inspect(page)).toEqual(before);
  expect(await call(page, 'start', { ...fixture.command, object_id: 2, operation: C, value: 18 }, 10, C)).toEqual({ value: 1 });
  expect((await call(page, 'markSent', C)).value).toContain(C);
  expect(await call(page, 'recordIssue', C, 1, 'server-refused')).toEqual({ value: true }); const other = (await call(page, 'inspect', 2)).value;
  expect(await call(page, 'recordIssue', fixture.command.operation, 2, 'outcome-unknown')).toEqual({ value: true });
  expect(await accept(page)).toEqual({ value: true }); expect((await inspect(page)).needsReview).toBe(false);
  expect((await call(page, 'inspect', 2)).value).toEqual(other); expect(other.needsReview).toBe(true);
});

test('inspect weigert orphan-issues, verschoven scope en issue op echte acknowledged row zonder opslag te wijzigen', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url); await seed(page);
  const outcomes = await page.evaluate(async ({ operation, wrongIntent, envelope }) => {
    const db = await new Promise((resolve, reject) => { const r = indexedDB.open('offline-operation-chain-proof-v1', 1); r.onsuccess = () => resolve(r.result); r.onerror = () => reject(r.error); });
    const key = [CHAIN_CONTEXT.tenant, operation], s = await OperationChain.open(CHAIN_CONTEXT, CHAIN_TRUST), results = [];
    const row = value => new Promise((resolve, reject) => {
      const tx = db.transaction('transports', value ? 'readwrite' : 'readonly'), store = tx.objectStore('transports'); let saved;
      if (value) store.put(value, key); else { const r = store.get(key); r.onsuccess = () => { saved = r.result; }; }
      tx.oncomplete = () => resolve(saved); tx.onabort = () => reject(tx.error);
    });
    try {
      const original = await row();
      for (const change of [{ issue: 'unknown-reason' }, { issue: 'server-refused', intentId: wrongIntent },
        { issue: 'server-refused', scope: JSON.stringify([CHAIN_CONTEXT.tenant, CHAIN_CONTEXT.actor, 'other', CHAIN_CONTEXT.generation]) }]) {
        const changed = { ...original, ...change }; await row(changed); let error;
        try { await s.inspect(1); error = 'accepted'; } catch (e) { error = e.name; }
        results.push({ error, same: JSON.stringify(await row()) === JSON.stringify(changed) }); await row(original);
      }
      await s.accept(operation, envelope); const acknowledged = await row();
      const changed = { ...acknowledged, issue: 'server-refused' }; await row(changed); let error;
      try { await s.inspect(1); error = 'accepted'; } catch (e) { error = e.name; }
      results.push({ error, same: JSON.stringify(await row()) === JSON.stringify(changed) });
    } finally { s.close(); db.close(); } return results;
  }, { operation: fixture.command.operation, wrongIntent: C, envelope: fixture.envelope });
  expect(outcomes).toEqual(new Array(4).fill({ error: 'ChainError', same: true }));
});
