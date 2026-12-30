const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const { createHash } = require('node:crypto');
const { test: base, expect, SCOPE } = require('./harness');
const { readSignedServer } = require('./pg-oracle');
const { openOwned } = require('./owned-browser');
let scalar, entity;
const test = base.extend({ assets: async ({}, use) => use(Object.fromEntries([
  ...['command-ack', 'operation-chain', 'entity-command', 'entity-ack', 'entity-chain'].map(name => ['/' + name + '.js', readFileSync(join(__dirname, name + '.js'), 'utf8')]),
  ['/schema-crash-context.js', 'globalThis.SCALAR_CRASH=' + JSON.stringify(scalar) + ';globalThis.ENTITY_CRASH=' + JSON.stringify(entity) + ';'],
])) });
test.beforeAll(async () => {
  test.setTimeout(1_800_000); const f = await readSignedServer(); scalar = f.chain;
  entity = Object.fromEntries(['context', 'trust', 'commands', 'command_hex', 'envelopes'].map(k => [k, f.entity[k]]));
});
const canonical = value => Array.isArray(value) ? value.map(canonical) : value && typeof value === 'object'
  ? Object.fromEntries(Object.keys(value).sort().map(k => [k, canonical(value[k])])) : value;
const digest = value => createHash('sha256').update(JSON.stringify(canonical(value))).digest('hex');
function expectedSchema(scenario, upgraded, settled = false) {
  const legacy = scenario === 'schema-entity-upgrade', isScalar = scenario === 'schema-scalar-new';
  if (!legacy && !upgraded) return null;
  const names = isScalar ? ['chains', 'transports'] : ['identities', 'mappings', ...(upgraded ? ['observations'] : []), 'operations'];
  const stores = names.map(name => ({ name, keyPath: null, autoIncrement: false, indexes: isScalar && name === 'transports'
    ? [{ name: 'object', keyPath: ['scope', 'objectId'], unique: false, multiEntry: false }] : [], keys: [], values: [] }));
  if (legacy) {
    const f = entity, scope = JSON.stringify(['tenant', 'actor', 'workspace', 'generation'].map(k => f.context[k]));
    const payloads = f.envelopes.map(raw => JSON.parse(JSON.parse(Buffer.from(raw, 'hex').toString('utf8')).payload));
    const entries = { identities: [], mappings: [], operations: [] };
    for (const [i, c] of f.commands.entries()) {
      const confirmed = i === 0 || settled, key = [c.tenant, c.client_uuid];
      entries.identities.push([key, { scope, kind: c.kind, client_uuid: c.client_uuid, operation: c.operation,
        state: confirmed ? 'confirmed' : 'pending', binding: confirmed ? payloads[i].result : null,
        ...(i === 1 ? { customer: confirmed ? { ...payloads[0].result, operation: f.commands[0].operation } : null } : {}) }]);
      entries.operations.push([[c.tenant, c.operation], { scope, operation: c.operation, kind: c.kind, client_uuid: c.client_uuid,
        preimage: Buffer.from(f.command_hex[i], 'hex').toString('utf8'), status: confirmed ? 'acknowledged' : 'sent', ack: confirmed ? f.envelopes[i] : null,
        ...(i === 1 ? { receivedAck: f.envelopes[i] } : {}) }]);
      if (confirmed) entries.mappings.push([key, { ...payloads[i].result, scope, operation: c.operation, request_hash: payloads[i].request_hash }]);
    }
    for (const store of stores) {
      const pairs = (entries[store.name] || []).sort((a, b) => a[0][1] < b[0][1] ? -1 : a[0][1] > b[0][1] ? 1 : 0);
      store.keys = pairs.map(p => p[0]); store.values = pairs.map(p => p[1]);
    }
  }
  return { version: isScalar ? 1 : upgraded ? 2 : 1, stores };
}
// Eén koude inspectielifecycle: catalogus, begrensde lege probe en native metadata/records.
async function snapshot(page, scenario) {
  const report = await page.evaluate(async scenario => {
    const name = scenario === 'schema-scalar-new' ? 'offline-operation-chain-proof-v1' : 'offline-entity-chain-proof-v1';
    const listed = (await indexedDB.databases()).filter(info => info.name === name);
    const report = { listedVersions: listed.map(info => info.version), probe: null, state: null };
    if (!listed.length) return report;
    if (listed.length !== 1) throw new Error('Dubbele schemaversie');
    const db = await new Promise((resolve, reject) => {
      const r = indexedDB.open(name); let probing;
      r.onupgradeneeded = event => {
        probing = r.result; report.probe = { oldVersion: event.oldVersion, newVersion: event.newVersion,
          stores: [...probing.objectStoreNames], aborts: 0, completes: 0, error: null };
        r.transaction.addEventListener('abort', () => { report.probe.aborts++; }, { once: true });
        r.transaction.addEventListener('complete', () => { report.probe.completes++; }, { once: true });
        r.transaction.abort(); // Alleen koude inspectie: nooit een ontbrekend schema publiceren.
      };
      r.onsuccess = () => resolve(r.result);
      r.onerror = event => {
        if (!report.probe) return reject(r.error);
        event.preventDefault(); report.probe.error = r.error.name; probing.close(); resolve(null);
      };
    });
    if (!db) return report;
    try {
      if (report.probe) throw new Error('Inspectie publiceerde een nieuw schema');
      const names = [...db.objectStoreNames];
      report.state = names.length ? await new Promise((resolve, reject) => {
        const tx = db.transaction(names), stores = [];
        for (const name of names) {
          const store = tx.objectStore(name), keys = store.getAllKeys(undefined, 65), values = store.getAll(undefined, 65);
          const indexes = [...store.indexNames].map(name => { const index = store.index(name); return { name, keyPath: index.keyPath, unique: index.unique, multiEntry: index.multiEntry }; });
          const row = { name, keyPath: store.keyPath, autoIncrement: store.autoIncrement, indexes }; stores.push(row);
          values.onsuccess = () => { row.keys = keys.result; row.values = values.result; };
        }
        tx.oncomplete = () => resolve({ version: db.version, stores }); tx.onabort = () => reject(tx.error);
      }) : { version: db.version, stores: [] };
      return report;
    } finally { db.close(); }
  }, scenario);
  if (report.probe) {
    expect(scenario).not.toBe('schema-entity-upgrade');
    expect(report.probe).toEqual({ oldVersion: 0, newVersion: 1, stores: [], aborts: 1, completes: 0, error: 'AbortError' });
  }
  console.info('SCHEMA COLD INSPECTION ' + JSON.stringify({ scenario, listedVersions: report.listedVersions, probe: report.probe, actualVersion: report.state?.version ?? null }));
  return report.state;
}
const scenarios = { 'schema-scalar-new': ['store:chains', 'store:transports', 'index:transports.object'],
  'schema-entity-new': ['store:identities', 'store:operations', 'store:mappings', 'store:observations'], 'schema-entity-upgrade': ['store:observations'] };
for (const [scenario, sequence] of Object.entries(scenarios)) for (const point of [...sequence.map((_, i) => ['first', 'second', 'third', 'fourth'][i]), 'complete'])
  test(`${scenario} SIGKILL op ${point} bewaart exact een volledig schema en alle oude bytes`, async ({ harness: h }, info) => {
    test.setTimeout(40_000); let owned;
    try {
      owned = await openOwned(h, info);
      if (scenario === 'schema-entity-upgrade') expect(await owned.seedSchema()).toEqual({ sha256: digest(expectedSchema(scenario, false)) });
      const phase = scenario + '-' + point, phaseEvidence = await owned.armScalar(phase);
      const at = point === 'complete' ? sequence.length : ['first', 'second', 'third', 'fourth'].indexOf(point) + 1;
      expect(phaseEvidence).toMatchObject({ phase, writes: sequence.slice(0, at), completes: point === 'complete' ? 1 : 0, aborts: 0,
        oldVersion: scenario === 'schema-entity-upgrade' ? 1 : 0, newVersion: scenario === 'schema-scalar-new' ? 1 : 2 });
      const proof = await owned.crash(); expect(proof.barrier).toEqual({ phase, nonce: phaseEvidence.nonce, closed: true });
      expect(proof.exit).toEqual({ code: null, signal: 'SIGKILL' }); expect(proof.disconnected).toBe(true);
      console.info('SCHEMA CRASH EVIDENCE ' + JSON.stringify({ engine: info.project.name, phaseEvidence, ...proof }));
      await owned.close(); await h.stop(); const count = h.requests.length;
      const cold = await (await h.open('owned', true)).newPage(); await cold.goto(h.url + '/orders' + SCOPE);
      expect(await snapshot(cold, scenario)).toEqual(expectedSchema(scenario, point === 'complete'));
      await cold.evaluate(async scenario => {
        const scalar = scenario === 'schema-scalar-new', f = scalar ? SCALAR_CRASH : ENTITY_CRASH;
        const s = await (scalar ? OperationChain : EntityChain).open(f.context, f.trust); s.close();
      }, scenario);
      expect(await snapshot(cold, scenario)).toEqual(expectedSchema(scenario, true));
      if (scenario === 'schema-entity-upgrade') {
        expect(await cold.evaluate(async () => {
          const f = ENTITY_CRASH, s = await EntityChain.open(f.context, f.trust);
          try { return [await s.resume(f.commands[1].operation), await s.resume(f.commands[1].operation)]; } finally { s.close(); }
        })).toEqual([{ status: 'acknowledged', changed: true }, { status: 'acknowledged', changed: false }]);
        expect(await snapshot(cold, scenario)).toEqual(expectedSchema(scenario, true, true));
      }
      expect(h.requests).toHaveLength(count);
    } finally { await owned?.close(); }
  });
for (const scenario of Object.keys(scenarios)) test(`${scenario} vrijgave commit schema maar weigert iedere crashclaim`, async ({ harness: h }, info) => {
  test.setTimeout(40_000); let owned;
  try {
    owned = await openOwned(h, info);
    if (scenario === 'schema-entity-upgrade') expect(await owned.seedSchema()).toEqual({ sha256: digest(expectedSchema(scenario, false)) });
    await owned.armScalar(scenario + '-first'); await owned.releaseScalar();
    await expect(owned.crash()).rejects.toThrow('Geen levende eigen browsergroep');
    await expect(owned.close()).rejects.toThrow('Native crashbarrière werd vrijgegeven');
    await h.stop(); const count = h.requests.length;
    const cold = await (await h.open('owned', true)).newPage(); await cold.goto(h.url + '/orders' + SCOPE);
    expect(await snapshot(cold, scenario)).toEqual(expectedSchema(scenario, true)); expect(h.requests).toHaveLength(count);
  } finally { await owned?.close().catch(() => {}); }
});
