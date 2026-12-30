const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const { test: base, expect, SCOPE } = require('./harness');
const { readSignedServer } = require('./pg-oracle');
const { openOwned } = require('./owned-browser');
const D = '00000000-0000-4000-8000-000000000104';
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
function expectedRows(action, applied) {
  const f = fixture, scope = JSON.stringify(['tenant', 'actor', 'workspace', 'generation'].map(k => f.context[k])), replacing = action === 'replace';
  const a = f.commands[0].operation, b = f.commands[1].operation, active = replacing && applied ? D : b;
  const preimage = index => Buffer.from(f.command_hex[index], 'hex').toString('utf8');
  const next = { ...f.commands[1], operation: D, base_revision: 2 };
  const nextBytes = 'command-json-ascii-v1\n' + JSON.stringify(Object.fromEntries(Object.keys(next).sort().map(k => [k, next[k]])));
  const intents = [{ id: A, predecessor: null, value: 12, operation: a, state: 'acknowledged' },
    { id: B, predecessor: A, value: 15, operation: replacing || applied ? active : null, state: 'pending' }];
  const row = (intentId, operation, bytes) => ({ scope, objectId: 1, intentId, operation, preimage: bytes,
    status: 'queued', ack: null, issue: null, supersedes: null, supersededBy: null });
  const transports = [{ ...row(A, a, preimage(0)), status: 'acknowledged', ack: JSON.parse(Buffer.from(f.envelopes[0], 'hex').toString('utf8')) }];
  if (replacing || applied) transports.push({ ...row(B, b, preimage(1)), status: replacing && applied ? 'superseded' : 'queued', supersededBy: replacing && applied ? D : null });
  if (replacing && applied) transports.push({ ...row(B, D, nextBytes), supersedes: b });
  transports.sort((a, b) => a.operation < b.operation ? -1 : a.operation > b.operation ? 1 : 0);
  return { chains: { keys: [[scope, 1]], values: [{ scope, objectId: 1, localRevision: replacing ? applied ? 6 : 5 : applied ? 4 : 3,
    base: { revision: replacing ? 2 : 1, value: replacing ? 17 : 12 }, deleted: false, review: replacing && !applied ? 'base-changed' : null, intents }] },
  transports: { keys: transports.map(t => [f.context.tenant, t.operation]), values: transports } };
}
async function apply(page, action) {
  return page.evaluate(async ({ action, b, d }) => {
    const s = await OperationChain.open(SCALAR_CRASH.context, SCALAR_CRASH.trust);
    try {
      const operation = SCALAR_CRASH.commands[1].operation;
      if (action === 'prepare') return { value: await s.prepare(1, 3, b, operation) };
      if (action === 'replace') return { value: await s.replaceQueued(1, 5, b, operation, d) };
      throw new Error('Onbekende vaste opvolgerproef');
    } catch (e) { return { error: e.name }; } finally { s.close(); }
  }, { action, b: B, d: D });
}
for (const action of ['prepare', 'replace']) for (const point of action === 'prepare' ? ['first', 'second', 'complete'] : ['first', 'second', 'third', 'complete'])
  test(`scalar ${action} SIGKILL op ${point} bewaart voorganger en transporthistorie koud`, async ({ harness: h }, info) => {
    test.setTimeout(40_000); let owned;
    try {
      owned = await openOwned(h, info); const before = await owned.seedMutation(action), phase = action + '-' + point;
      expect(before).toEqual(expectedRows(action, false));
      const phaseEvidence = await owned.armScalar(phase), sequence = action === 'prepare' ? ['chains.put', 'transports.add'] : ['transports.put', 'chains.put', 'transports.add'];
      const countAtPoint = point === 'complete' ? sequence.length : ['first', 'second', 'third'].indexOf(point) + 1;
      expect(phaseEvidence).toMatchObject({ phase, writes: sequence.slice(0, countAtPoint), completes: point === 'complete' ? 1 : 0, aborts: 0 });
      const proof = await owned.crash(); expect(proof.barrier).toEqual({ phase, nonce: phaseEvidence.nonce, closed: true });
      expect(proof.exit).toEqual({ code: null, signal: 'SIGKILL' }); expect(proof.disconnected).toBe(true);
      console.info('SCALAR SUCCESSOR CRASH EVIDENCE ' + JSON.stringify({ engine: info.project.name, phaseEvidence, ...proof }));
      await owned.close(); await h.stop(); const count = h.requests.length;
      const cold = await (await h.open('owned', true)).newPage(); await cold.goto(h.url + '/orders' + SCOPE);
      expect(await rows(cold)).toEqual(expectedRows(action, point === 'complete'));
      const after = expectedRows(action, true), operation = action === 'prepare' ? fixture.commands[1].operation : D;
      const success = { value: after.transports.values.find(t => t.operation === operation).preimage };
      expect(await apply(cold, action)).toEqual(point === 'complete' ? { error: 'ChainError' } : success);
      expect(await rows(cold)).toEqual(after); expect(await apply(cold, action)).toEqual({ error: 'ChainError' });
      expect(await rows(cold)).toEqual(after); expect(h.requests).toHaveLength(count);
    } finally { await owned?.close(); }
  });
