const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const { test: base, expect, SCOPE } = require('./harness');
const { readSignedServer } = require('./pg-oracle');
const { openOwned } = require('./owned-browser');
const A = '00000000-0000-4000-8000-000000000101', B = '00000000-0000-4000-8000-000000000102';
let fixture;
const test = base.extend({ assets: async ({}, use) => use(Object.fromEntries([
  ...['command-ack', 'operation-chain'].map(name => ['/' + name + '.js', readFileSync(join(__dirname, name + '.js'), 'utf8')]),
  ['/scalar-crash-context.js', 'globalThis.SCALAR_CRASH=' + JSON.stringify(fixture) + ';'],
])) });
test.beforeAll(async () => { test.setTimeout(1_800_000); fixture = (await readSignedServer()).chain; });
async function rows(page) {
  return page.evaluate(async () => {
    const db = await new Promise((resolve, reject) => {
      const r = indexedDB.open('offline-operation-chain-proof-v1'); r.onupgradeneeded = () => r.transaction.abort();
      r.onsuccess = () => resolve(r.result); r.onerror = () => reject(r.error);
    });
    try { return await new Promise((resolve, reject) => {
      const tx = db.transaction(['chains', 'transports']), result = {};
      for (const name of ['chains', 'transports']) {
        const store = tx.objectStore(name), keys = store.getAllKeys(undefined, 65), values = store.getAll(undefined, 65);
        values.onsuccess = () => { result[name] = { keys: keys.result, values: values.result }; };
      }
      tx.oncomplete = () => resolve(result); tx.onabort = () => reject(tx.error);
    }); } finally { db.close(); }
  });
}
function expectedRows(action) {
  const f = fixture, scope = JSON.stringify(['tenant', 'actor', 'workspace', 'generation'].map(k => f.context[k]));
  const preimage = Buffer.from(f.command_hex[0], 'hex').toString('utf8');
  const intents = [{ id: A, predecessor: null, value: 12, operation: f.commands[0].operation, state: 'pending' }];
  if (action === 'append') intents.push({ id: B, predecessor: A, value: 15, operation: null, state: 'pending' });
  return { chains: { keys: [[scope, 1]], values: [{ scope, objectId: 1, localRevision: action === 'append' ? 2 : 1,
    base: { revision: 0, value: 10 }, deleted: false, review: null, intents }] },
  transports: { keys: [[f.context.tenant, f.commands[0].operation]], values: [{ scope, objectId: 1, intentId: A,
    operation: f.commands[0].operation, preimage, status: action === 'send' ? 'sent' : 'queued', ack: null, issue: null, supersedes: null, supersededBy: null }] } };
}
async function apply(page, action) {
  return page.evaluate(async ({ action, a, b }) => {
    const s = await OperationChain.open(SCALAR_CRASH.context, SCALAR_CRASH.trust);
    try {
      let value;
      if (action === 'start') value = await s.start(SCALAR_CRASH.commands[0], 10, a);
      else if (action === 'append') value = await s.append(1, 1, b, 15);
      else if (action === 'send') value = await s.markSent(SCALAR_CRASH.commands[0].operation);
      else throw new Error('Onbekende vaste proefactie');
      return { value };
    } catch (e) { return { error: e.name }; } finally { s.close(); }
  }, { action, a: A, b: B });
}
for (const action of ['start', 'append', 'send']) for (const point of action === 'start' ? ['first', 'second', 'complete'] : ['first', 'complete'])
  test(`scalar ${action} SIGKILL op ${point} bewaart alle rows en sleutels koud`, async ({ harness: h }, info) => {
    test.setTimeout(40_000); let owned;
    try {
      owned = await openOwned(h, info); const before = await owned.seedMutation(action), phase = action + '-' + point;
      expect(before).toEqual(action === 'start' ? { chains: { keys: [], values: [] }, transports: { keys: [], values: [] } } : expectedRows('start'));
      const phaseEvidence = await owned.armScalar(phase), sequence = action === 'start' ? ['chains.add', 'transports.add'] : [action === 'append' ? 'chains.put' : 'transports.put'];
      expect(phaseEvidence).toMatchObject({ phase, writes: point === 'first' ? sequence.slice(0, 1) : sequence, completes: point === 'complete' ? 1 : 0, aborts: 0 });
      const proof = await owned.crash(); expect(proof.barrier).toEqual({ phase, nonce: phaseEvidence.nonce, closed: true });
      expect(proof.exit).toEqual({ code: null, signal: 'SIGKILL' }); expect(proof.disconnected).toBe(true);
      console.info('SCALAR MUTATION CRASH EVIDENCE ' + JSON.stringify({ engine: info.project.name, phaseEvidence, ...proof }));
      await owned.close(); await h.stop(); const count = h.requests.length;
      const cold = await (await h.open('owned', true)).newPage(); await cold.goto(h.url + '/orders' + SCOPE);
      expect(await rows(cold)).toEqual(point === 'complete' ? expectedRows(action) : before);
      const result = await apply(cold, action), success = { value: action === 'start' ? 1 : action === 'append' ? 2 : expectedRows(action).transports.values[0].preimage };
      const repeated = action === 'send' ? success : { error: action === 'start' ? 'ConstraintError' : 'ChainError' };
      expect(result).toEqual(point === 'complete' ? repeated : success); expect(await rows(cold)).toEqual(expectedRows(action));
      expect(await apply(cold, action)).toEqual(repeated); expect(await rows(cold)).toEqual(expectedRows(action));
      expect(h.requests).toHaveLength(count);
    } finally { await owned?.close(); }
  });
