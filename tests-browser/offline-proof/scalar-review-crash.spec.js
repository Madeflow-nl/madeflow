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
function expectedRows(action, applied) {
  const f = fixture, scope = JSON.stringify(['tenant', 'actor', 'workspace', 'generation'].map(k => f.context[k]));
  const deleted = action === 'feed' && applied, operation = f.commands[0].operation;
  return { chains: { keys: [[scope, 1]], values: [{ scope, objectId: 1, localRevision: applied ? 3 : 2,
    base: { revision: deleted ? 1 : 0, value: deleted ? null : 10 }, deleted, review: deleted ? 'deleted' : null,
    intents: [{ id: A, predecessor: null, value: 12, operation, state: 'pending' },
      { id: B, predecessor: A, value: 15, operation: null, state: 'pending' }] }] },
  transports: { keys: [[f.context.tenant, operation]], values: [{ scope, objectId: 1, intentId: A, operation,
    preimage: Buffer.from(f.command_hex[0], 'hex').toString('utf8'), status: 'sent', ack: null,
    issue: action === 'issue' && applied ? 'outcome-unknown' : null, supersedes: null, supersededBy: null }] } };
}
async function apply(page, action, current = false) {
  return page.evaluate(async ({ action, current }) => {
    const s = await OperationChain.open(SCALAR_CRASH.context, SCALAR_CRASH.trust);
    try {
      if (action === 'feed') return { value: await s.observe({ schema: 'operation-feed-proof-v1', ...SCALAR_CRASH.context,
        object_id: 1, revision: 1, value: null, deleted: true }) };
      if (action === 'issue') return { value: await s.recordIssue(SCALAR_CRASH.commands[0].operation, current ? 3 : 2, 'outcome-unknown') };
      throw new Error('Onbekende vaste controleproef');
    } catch (e) { return { error: e.name }; } finally { s.close(); }
  }, { action, current });
}
for (const action of ['feed', 'issue']) for (const point of action === 'feed' ? ['first', 'complete'] : ['first', 'second', 'complete'])
  test(`scalar ${action} SIGKILL op ${point} bewaart eigen invoer en controletoestand koud`, async ({ harness: h }, info) => {
    test.setTimeout(40_000); let owned;
    try {
      owned = await openOwned(h, info); const before = await owned.seedMutation(action), phase = action + '-' + point;
      expect(before).toEqual(expectedRows(action, false));
      const phaseEvidence = await owned.armScalar(phase), sequence = action === 'feed' ? ['chains.put'] : ['transports.put', 'chains.put'];
      expect(phaseEvidence).toMatchObject({ phase, writes: point === 'first' ? sequence.slice(0, 1) : sequence, completes: point === 'complete' ? 1 : 0, aborts: 0 });
      const proof = await owned.crash(); expect(proof.barrier).toEqual({ phase, nonce: phaseEvidence.nonce, closed: true });
      expect(proof.exit).toEqual({ code: null, signal: 'SIGKILL' }); expect(proof.disconnected).toBe(true);
      console.info('SCALAR REVIEW CRASH EVIDENCE ' + JSON.stringify({ engine: info.project.name, phaseEvidence, ...proof }));
      await owned.close(); await h.stop(); const count = h.requests.length;
      const cold = await (await h.open('owned', true)).newPage(); await cold.goto(h.url + '/orders' + SCOPE);
      expect(await rows(cold)).toEqual(expectedRows(action, point === 'complete'));
      const repeated = action === 'feed' ? { value: false } : { error: 'ChainError' };
      expect(await apply(cold, action)).toEqual(point === 'complete' ? repeated : { value: true });
      expect(await rows(cold)).toEqual(expectedRows(action, true)); expect(await apply(cold, action)).toEqual(repeated);
      expect(await apply(cold, action, true)).toEqual({ value: false });
      if (action === 'feed') expect(await cold.evaluate(async () => {
        const s = await OperationChain.open(SCALAR_CRASH.context, SCALAR_CRASH.trust);
        try {
          const raw = Uint8Array.from(SCALAR_CRASH.envelopes[0].match(/../g), h => parseInt(h, 16));
          await s.accept(SCALAR_CRASH.commands[0].operation, JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(raw)));
          return 'accepted';
        } catch (e) { return e.name; } finally { s.close(); }
      })).toBe('ChainError');
      expect(await rows(cold)).toEqual(expectedRows(action, true)); expect(h.requests).toHaveLength(count);
    } finally { await owned?.close(); }
  });
