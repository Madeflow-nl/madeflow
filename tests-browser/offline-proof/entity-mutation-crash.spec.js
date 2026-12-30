const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const { createHash } = require('node:crypto');
const { test: base, expect, SCOPE } = require('./harness');
const { readSignedServer } = require('./pg-oracle');
const { openOwned } = require('./owned-browser');
let fixture;
const test = base.extend({ assets: async ({}, use) => use(Object.fromEntries([
  ...['entity-command', 'entity-ack', 'entity-chain'].map(name => ['/' + name + '.js', readFileSync(join(__dirname, name + '.js'), 'utf8')]),
  ['/entity-crash-context.js', 'globalThis.ENTITY_CRASH=' + JSON.stringify(fixture) + ';'],
])) });
test.beforeAll(async () => {
  test.setTimeout(1_800_000); const f = (await readSignedServer()).entity;
  fixture = Object.fromEntries(['context', 'trust', 'commands', 'command_hex', 'envelopes'].map(k => [k, f[k]]));
});
const canonical = value => Array.isArray(value) ? value.map(canonical) : value && typeof value === 'object'
  ? Object.fromEntries(Object.keys(value).sort().map(k => [k, canonical(value[k])])) : value;
const digest = value => createHash('sha256').update(JSON.stringify(canonical(value))).digest('hex');
function expectedRows(scenario, applied) {
  const f = fixture, scope = JSON.stringify(['tenant', 'actor', 'workspace', 'generation'].map(k => f.context[k]));
  const names = ['identities', 'operations', 'mappings', 'observations'], entries = Object.fromEntries(names.map(n => [n, []]));
  const extended = ['entity-customer-accept', 'entity-order-resume', 'entity-order-delete'].includes(scenario);
  const payloads = f.envelopes.map(raw => JSON.parse(JSON.parse(Buffer.from(raw, 'hex').toString('utf8')).payload)), parent = payloads[0];
  const confirmed = ['entity-order-send', 'entity-order-resume', 'entity-order-delete'].includes(scenario) || scenario === 'entity-customer-accept' && applied;
  const orderConfirmed = scenario === 'entity-order-delete' || scenario === 'entity-order-resume' && applied;
  const indexes = scenario === 'entity-order-start' && !applied ? [0] : [0, 1];
  for (const index of indexes) {
    const c = f.commands[index], own = index === 0 ? confirmed : orderConfirmed, key = [f.context.tenant, c.client_uuid];
    const identity = { scope, kind: c.kind, client_uuid: c.client_uuid, operation: c.operation, state: own ? 'confirmed' : 'pending', binding: own ? payloads[index].result : null };
    if (index === 1) identity.customer = own ? { ...parent.result, operation: f.commands[0].operation } : null;
    const status = index === 0 ? confirmed ? 'acknowledged' : scenario === 'entity-order-start' ? 'queued' : 'sent'
      : own ? 'acknowledged' : extended || scenario === 'entity-order-stage' || scenario === 'entity-order-send' && applied ? 'sent' : 'queued';
    const operation = { scope, operation: c.operation, kind: c.kind, client_uuid: c.client_uuid,
      preimage: Buffer.from(f.command_hex[index], 'hex').toString('utf8'), status, ack: own ? f.envelopes[index] : null };
    if (index === 1) operation.receivedAck = extended || scenario === 'entity-order-stage' && applied ? f.envelopes[1] : null;
    entries.identities.push([key, identity]); entries.operations.push([[f.context.tenant, c.operation], operation]);
    if (own) entries.mappings.push([key, { ...payloads[index].result, scope, operation: c.operation, request_hash: payloads[index].request_hash }]);
  }
  if (extended) for (const [index, payload] of payloads.entries()) {
    const deleted = index === 0 || scenario !== 'entity-order-delete' || applied;
    const event = { schema: 'entity-existence-proof-v1', ...f.context, kind: payload.result.kind, server_uuid: payload.result.server_uuid, revision: deleted ? 2 : 1, deleted };
    entries.observations.push([[scope, event.kind, event.server_uuid], event]);
  }
  const rows = Object.fromEntries(names.map(name => {
    const pairs = entries[name].sort((a, b) => a[0][1] < b[0][1] ? -1 : a[0][1] > b[0][1] ? 1 : 0);
    return [name, { keys: pairs.map(p => p[0]), values: pairs.map(p => p[1]) }];
  }));
  return { version: 2, stores: [...names].sort(), rows };
}
async function rows(page) {
  return page.evaluate(async () => {
    const db = await new Promise((resolve, reject) => {
      const r = indexedDB.open('offline-entity-chain-proof-v1'); r.onupgradeneeded = () => r.transaction.abort();
      r.onsuccess = () => resolve(r.result); r.onerror = () => reject(r.error);
    });
    try { return await new Promise((resolve, reject) => {
      const names = ['identities', 'operations', 'mappings', 'observations'], tx = db.transaction(names), rows = {};
      for (const name of names) {
        const store = tx.objectStore(name), keys = store.getAllKeys(undefined, 65), values = store.getAll(undefined, 65);
        values.onsuccess = () => { rows[name] = { keys: keys.result, values: values.result }; };
      }
      tx.oncomplete = () => resolve({ version: db.version, stores: [...db.objectStoreNames], rows }); tx.onabort = () => reject(tx.error);
    }); } finally { db.close(); }
  });
}
async function apply(page, scenario) {
  return page.evaluate(async scenario => {
    const f = ENTITY_CRASH, s = await EntityChain.open(f.context, f.trust), order = f.commands[1];
    try {
      if (scenario === 'entity-order-start') return { value: await s.start(order) };
      if (scenario === 'entity-order-send') return { value: await s.markSent(order.operation) };
      if (scenario === 'entity-order-stage') return { value: await s.stageAck(order.operation, f.envelopes[1]) };
      if (scenario === 'entity-customer-accept') return { value: await s.accept(f.commands[0].operation, f.envelopes[0]) };
      if (scenario === 'entity-order-resume') return { value: await s.resume(order.operation) };
      if (scenario === 'entity-order-delete') {
        const payload = JSON.parse(JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(Uint8Array.from(f.envelopes[1].match(/../g), h => parseInt(h, 16)))).payload);
        return { value: await s.observe({ schema: 'entity-existence-proof-v1', ...f.context, kind: payload.result.kind, server_uuid: payload.result.server_uuid, revision: 2, deleted: true }) };
      }
      throw new Error('Onbekende vaste entityproef');
    } catch (e) { return { error: e.name }; } finally { s.close(); }
  }, scenario);
}
const scenarios = { 'entity-order-start': ['operations.add', 'identities.add'], 'entity-order-send': ['operations.put'], 'entity-order-stage': ['operations.put'],
  'entity-customer-accept': ['mappings.add', 'identities.put', 'operations.put'], 'entity-order-resume': ['mappings.add', 'identities.put', 'operations.put'],
  'entity-order-delete': ['observations.put'] };
for (const [scenario, sequence] of Object.entries(scenarios))
  for (const point of [...sequence.map((_, i) => ['first', 'second', 'third'][i]), 'complete'])
    test(`${scenario} SIGKILL op ${point} bewaart alle gekoppelde rows koud`, async ({ harness: h }, info) => {
      test.setTimeout(40_000); let owned;
      try {
        owned = await openOwned(h, info); const before = expectedRows(scenario, false), phase = scenario + '-' + point;
        expect(await owned.seedEntity(scenario)).toEqual({ schema: 'entity-crash-seed-v1', scenario,
          counts: Object.fromEntries(Object.entries(before.rows).map(([name, rows]) => [name, rows.values.length])), sha256: digest(before) });
        const phaseEvidence = await owned.armScalar(phase), countAtPoint = point === 'complete' ? sequence.length : ['first', 'second', 'third'].indexOf(point) + 1;
        expect(phaseEvidence).toMatchObject({ phase, writes: sequence.slice(0, countAtPoint), completes: point === 'complete' ? 1 : 0, aborts: 0 });
        const proof = await owned.crash(); expect(proof.barrier).toEqual({ phase, nonce: phaseEvidence.nonce, closed: true });
        expect(proof.exit).toEqual({ code: null, signal: 'SIGKILL' }); expect(proof.disconnected).toBe(true);
        console.info('ENTITY MUTATION CRASH EVIDENCE ' + JSON.stringify({ engine: info.project.name, phaseEvidence, ...proof }));
        await owned.close(); await h.stop(); const count = h.requests.length;
        const cold = await (await h.open('owned', true)).newPage(); await cold.goto(h.url + '/orders' + SCOPE);
        expect(await rows(cold)).toEqual(expectedRows(scenario, point === 'complete'));
        const preimage = Buffer.from(fixture.command_hex[1], 'hex').toString('utf8');
        const boolean = ['entity-order-stage', 'entity-customer-accept', 'entity-order-delete'].includes(scenario), resuming = scenario === 'entity-order-resume';
        const success = { value: resuming ? { status: 'acknowledged', changed: true } : boolean ? true : preimage };
        const repeated = scenario === 'entity-order-start' ? { error: 'ConstraintError' } : { value: resuming ? { status: 'acknowledged', changed: false } : boolean ? false : preimage };
        expect(await apply(cold, scenario)).toEqual(point === 'complete' ? repeated : success);
        expect(await rows(cold)).toEqual(expectedRows(scenario, true)); expect(await apply(cold, scenario)).toEqual(repeated);
        if (scenario === 'entity-order-stage') {
          const checked = await cold.evaluate(async () => {
            const f = ENTITY_CRASH, s = await EntityChain.open(f.context, f.trust);
            try { return { state: await s.inspect(f.commands[1].client_uuid), result: await s.resume(f.commands[1].operation) }; } finally { s.close(); }
          });
          expect(checked.result).toEqual({ status: 'waiting-parent', changed: false });
          expect(checked.state.transport.receivedAck).toBe(fixture.envelopes[1]); expect(checked.state.identity.state).toBe('pending');
          expect(checked.state.mapping).toBe(null);
        }
        if (['entity-customer-accept', 'entity-order-resume', 'entity-order-delete'].includes(scenario)) expect(await cold.evaluate(async () => {
          const f = ENTITY_CRASH, s = await EntityChain.open(f.context, f.trust);
          try { return await s.availability(f.commands[1].client_uuid); } finally { s.close(); }
        })).toEqual({ self: { state: 'deleted', revision: 2 }, customer: { state: 'deleted', revision: 2 }, needsReview: true });
        expect(await rows(cold)).toEqual(expectedRows(scenario, true)); expect(h.requests).toHaveLength(count);
      } finally { await owned?.close(); }
    });
