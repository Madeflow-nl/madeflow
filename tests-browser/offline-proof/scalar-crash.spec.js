const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const { test: base, expect, SCOPE } = require('./harness');
const { readSignedServer } = require('./pg-oracle');
const { openOwned } = require('./owned-browser');
let fixture;
const test = base.extend({ assets: async ({}, use) => use(Object.fromEntries([
  ...['command-ack', 'operation-chain'].map(name => ['/' + name + '.js', readFileSync(join(__dirname, name + '.js'), 'utf8')]),
  ['/scalar-crash-context.js', 'globalThis.SCALAR_CRASH=' + JSON.stringify(fixture) + ';'],
])) });
test.beforeAll(async () => { test.setTimeout(1_800_000); fixture = (await readSignedServer()).chain; });

for (const phase of ['chains', 'transports', 'complete']) test(`echte SIGKILL bij scalar ACK ${phase} bewaart volledige toestand en nieuwere invoer koud`, async ({ harness: h }, info) => {
  test.setTimeout(40_000); let owned;
  try {
    owned = await openOwned(h, info); const before = await owned.seedScalar();
    expect(before.chain.base).toEqual({ revision: 0, value: 10 }); expect(before.visible).toBe(15);
    expect(before.transports[0].status).toBe('sent');
    expect(Buffer.from(before.transports[0].preimage).toString('hex')).toBe(fixture.command_hex[0]);
    const arming = owned.armScalar(phase);
    await expect(owned.crash()).rejects.toThrow('Native crashfase is nog niet bereikt');
    const barrier = await arming;
    expect(barrier).toMatchObject({ phase, writes: phase === 'chains' ? ['chains'] : ['chains', 'transports'], completes: phase === 'complete' ? 1 : 0, aborts: 0 });
    const proof = await owned.crash(); expect(proof.barrier).toEqual({ phase, nonce: barrier.nonce, closed: true }); expect(proof.exit).toEqual({ code: null, signal: 'SIGKILL' }); expect(proof.disconnected).toBe(true);
    console.info('SCALAR CRASH EVIDENCE ' + JSON.stringify({ engine: info.project.name, phaseEvidence: barrier, ...proof }));
    await owned.close(); await h.stop(); const count = h.requests.length;
    const cold = await (await h.open('owned', true)).newPage(); await cold.goto(h.url + '/orders' + SCOPE);
    const recovered = await cold.evaluate(async () => {
      const s = await OperationChain.open(SCALAR_CRASH.context, SCALAR_CRASH.trust);
      try {
        const before = await s.inspect(1), raw = Uint8Array.from(SCALAR_CRASH.envelopes[0].match(/../g), h => parseInt(h, 16));
        const envelope = JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(raw));
        const applied = await s.accept(SCALAR_CRASH.commands[0].operation, envelope), after = await s.inspect(1);
        const duplicate = await s.accept(SCALAR_CRASH.commands[0].operation, envelope);
        return { before, applied, after, duplicate, final: await s.inspect(1) };
      } finally { s.close(); }
    });
    if (phase !== 'complete') expect(recovered.before).toEqual(before); else expect(recovered.before).toEqual(recovered.after);
    expect(recovered.applied).toBe(phase !== 'complete'); expect(recovered.duplicate).toBe(false);
    expect(recovered.final).toEqual(recovered.after); expect(recovered.after.visible).toBe(15);
    expect(recovered.after.chain).toMatchObject({ base: { revision: 1, value: 12 }, localRevision: 3, deleted: false, review: null });
    expect(recovered.after.chain.intents.map(i => [i.value, i.state])).toEqual([[12, 'acknowledged'], [15, 'pending']]);
    expect(recovered.after.transports[0]).toMatchObject({ status: 'acknowledged', preimage: before.transports[0].preimage,
      ack: JSON.parse(Buffer.from(fixture.envelopes[0], 'hex').toString('utf8')) });
    expect(h.requests).toHaveLength(count);
  } finally { await owned?.close(); }
});

test('vrijgegeven ACK-barrière weigert crashclaim voordat de eigen procesgroep wordt gestopt', async ({ harness: h }, info) => {
  test.setTimeout(40_000); let owned;
  try {
    owned = await openOwned(h, info); const before = await owned.seedScalar(); await owned.armScalar('chains');
    await owned.releaseScalar(); await expect(owned.crash()).rejects.toThrow('Geen levende eigen browsergroep');
    await expect(owned.close()).rejects.toThrow('Native crashbarrière werd vrijgegeven');
    await h.stop(); const count = h.requests.length;
    const cold = await (await h.open('owned', true)).newPage(); await cold.goto(h.url + '/orders' + SCOPE);
    expect(await cold.evaluate(async () => {
      const s = await OperationChain.open(SCALAR_CRASH.context); try { return await s.inspect(1); } finally { s.close(); }
    })).toMatchObject({ chain: { base: { revision: 1, value: 12 }, localRevision: 3 }, visible: before.visible }); expect(h.requests).toHaveLength(count);
  } finally { await owned?.close().catch(() => {}); }
});
