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
async function seed(page, successor = true, sent = true) {
  return page.evaluate(async ({ command, a, b, successor, sent }) => {
    const store = await OperationChain.open(CHAIN_CONTEXT);
    await store.start(command, 10, a); if (sent) await store.markSent(command.operation);
    if (successor) await store.append(1, 1, b, 15);
    const state = await store.inspect(1); store.close(); return state;
  }, { command: fixture.command, a: A, b: B, successor, sent });
}
const inspect = page => page.evaluate(async () => { const s = await OperationChain.open(CHAIN_CONTEXT); try { return await s.inspect(1); } finally { s.close(); } });
async function arm(page) {
  await page.evaluate(async ({ operation, envelope }) => {
    const store = await OperationChain.open(CHAIN_CONTEXT, CHAIN_TRUST), native = crypto.subtle.verify.bind(crypto.subtle);
    let started; window.ackReady = new Promise(resolve => { started = resolve; });
    const barrier = new Promise(resolve => { window.releaseAck = resolve; });
    crypto.subtle.verify = async (...args) => { started(); await barrier; return native(...args); };
    window.ackResult = store.accept(operation, envelope).then(value => ({ value }), error => ({ error: error.name }))
      .finally(() => { crypto.subtle.verify = native; store.close(); });
    envelope.payload = '{}'; // De lopende acceptatie moet al een eigen envelope hebben.
  }, { operation: fixture.command.operation, envelope: fixture.envelope });
  await page.evaluate(() => window.ackReady);
}
const finish = page => page.evaluate(() => { window.releaseAck(); return window.ackResult; });

test('late ACK12 commit atomair en bewaart15 uit tweede tab; koude duplicate verandert niets', async ({ harness: h }) => {
  const browser = await h.open(), one = await prepare(browser, h.url); await seed(one, false);
  const two = await browser.newPage(); await two.goto(h.url + '/orders' + SCOPE); await arm(one);
  await two.evaluate(async id => { const s = await OperationChain.open(CHAIN_CONTEXT); await s.append(1, 1, id, 15); s.close(); }, B);
  expect(await finish(one)).toEqual({ value: true }); const accepted = await inspect(two);
  expect(accepted.chain.base).toEqual({ revision: 1, value: 12 }); expect(accepted.visible).toBe(15);
  expect(accepted.chain.localRevision).toBe(3);
  expect(accepted.chain.intents.map(i => [i.id, i.state, i.value])).toEqual([[A, 'acknowledged', 12], [B, 'pending', 15]]);
  expect(accepted.transports[0].status).toBe('acknowledged'); expect(accepted.transports[0].ack).toEqual(fixture.envelope);
  await closeProcess(browser); await h.stop(); const requests = h.requests.length;
  const cold = await (await h.open('prepared', true)).newPage(); await cold.goto(h.url + '/orders' + SCOPE);
  expect(await inspect(cold)).toEqual(accepted);
  const duplicate = await cold.evaluate(async ({ operation, envelope }) => {
    const s = await OperationChain.open(CHAIN_CONTEXT, CHAIN_TRUST);
    try { return await s.accept(operation, Object.fromEntries(Object.entries(envelope).reverse())); } finally { s.close(); }
  }, { operation: fixture.command.operation, envelope: fixture.envelope });
  expect(duplicate).toBe(false); expect(await inspect(cold)).toEqual(accepted); expect(h.requests).toHaveLength(requests);
});

for (const target of ['chains', 'transports']) test(`native abort na ${target}-write bewaart beide stores na koude herstart`, async ({ harness: h }) => {
  const browser = await h.open(), page = await prepare(browser, h.url), before = await seed(page);
  const result = await page.evaluate(async ({ target, operation, envelope }) => {
    const s = await OperationChain.open(CHAIN_CONTEXT, CHAIN_TRUST), original = IDBObjectStore.prototype.put; let writes = 0;
    IDBObjectStore.prototype.put = function(...args) {
      const request = original.apply(this, args);
      if (this.name === target) { const tx = this.transaction; request.addEventListener('success', () => { writes++; tx.abort(); }, { once: true }); }
      return request;
    };
    try { await s.accept(operation, envelope); return { error: 'accepted', writes }; }
    catch (error) { return { error: error.name, writes }; }
    finally { IDBObjectStore.prototype.put = original; s.close(); }
  }, { target, operation: fixture.command.operation, envelope: fixture.envelope });
  expect(result).toEqual({ error: 'AbortError', writes: 1 }); expect(await inspect(page)).toEqual(before);
  await closeProcess(browser); await h.stop(); const requests = h.requests.length;
  const cold = await (await h.open('prepared', true)).newPage(); await cold.goto(h.url + '/orders' + SCOPE);
  expect(await inspect(cold)).toEqual(before);
  const retried = await cold.evaluate(async ({ operation, envelope }) => {
    const s = await OperationChain.open(CHAIN_CONTEXT, CHAIN_TRUST);
    try { return await s.accept(operation, envelope); } finally { s.close(); }
  }, { operation: fixture.command.operation, envelope: fixture.envelope });
  expect(retried).toBe(true); expect((await inspect(cold)).visible).toBe(15); expect(h.requests).toHaveLength(requests);
});

test('veranderde opslag tijdens echte cryptoverificatie wordt binnen de schrijftransactie opnieuw geweigerd', async ({ harness: h }) => {
  const browser = await h.open(), one = await prepare(browser, h.url); await seed(one, false);
  const two = await browser.newPage(); await two.goto(h.url + '/orders' + SCOPE); await arm(one);
  await two.evaluate(async operation => {
    // Faultinjectie buiten de immutable API: beide rows veranderen terwijl de oude bytes worden geverifieerd.
    const db = await new Promise((resolve, reject) => { const r = indexedDB.open('offline-operation-chain-proof-v1', 1); r.onsuccess = () => resolve(r.result); r.onerror = () => reject(r.error); });
    try {
      await new Promise((resolve, reject) => {
        const tx = db.transaction(['chains', 'transports'], 'readwrite'), key = [CHAIN_CONTEXT.tenant, operation];
        const t = tx.objectStore('transports').get(key);
        t.onsuccess = () => {
          const row = t.result, c = tx.objectStore('chains').get([row.scope, row.objectId]);
          c.onsuccess = () => {
            const command = JSON.parse(row.preimage.split('\n')[1]); command.value = 13; row.preimage = CommandAck.preimage(command);
            c.result.intents[0].value = 13; c.result.localRevision++;
            tx.objectStore('chains').put(c.result, [row.scope, row.objectId]); tx.objectStore('transports').put(row, key);
          };
        };
        tx.oncomplete = resolve; tx.onabort = () => reject(tx.error);
      });
    } finally { db.close(); }
  }, fixture.command.operation);
  const changed = await inspect(two); expect(changed.visible).toBe(13);
  expect(await finish(one)).toEqual({ error: 'ChainError' }); expect(await inspect(two)).toEqual(changed);
});

test('queued, onbekende, ongeldige en ongeverifieerde ACKs behouden de hele keten', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url), queued = await seed(page, true, false);
  const result = await page.evaluate(async ({ operation, unknown, envelope }) => {
    const s = await OperationChain.open(CHAIN_CONTEXT, CHAIN_TRUST), errors = [];
    try {
      try { await s.accept(operation, envelope); errors.push('accepted'); } catch (e) { errors.push(e.name); }
      const beforeSent = await s.inspect(1); await s.markSent(operation); const before = await s.inspect(1);
      for (const [id, proof] of [[unknown, envelope], [operation, { ...envelope, payload: envelope.payload + ' ' }]]) {
        try { await s.accept(id, proof); errors.push('accepted'); } catch (e) { errors.push(e.name); }
      }
      const unverified = await OperationChain.open(CHAIN_CONTEXT);
      try { await unverified.accept(operation, envelope); errors.push('accepted'); } catch (e) { errors.push(e.name); } finally { unverified.close(); }
      const foreign = await OperationChain.open({ ...CHAIN_CONTEXT, generation: 2 }, CHAIN_TRUST);
      try { await foreign.accept(operation, envelope); errors.push('accepted'); } catch (e) { errors.push(e.name); } finally { foreign.close(); }
      return { errors, beforeSent, unchanged: JSON.stringify(before) === JSON.stringify(await s.inspect(1)) };
    } finally { s.close(); }
  }, { operation: fixture.command.operation, unknown: B, envelope: fixture.envelope });
  expect(result.errors).toEqual(new Array(5).fill('ChainError')); expect(result.beforeSent).toEqual(queued); expect(result.unchanged).toBe(true);
});
