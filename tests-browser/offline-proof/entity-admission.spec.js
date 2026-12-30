const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const { test: base, expect, prepare, closeProcess, SCOPE } = require('./harness');
const { issuer } = require('./access-issuer');
const { readSignedServer } = require('./pg-oracle');
const scope = { tenant: 'tenant-a', actor: 'actor-a', workspace: 'workspace-a' };
let fixture, scalar;
const test = base.extend({ scalarAssets: [false, { option: true }], assets: async ({ scalarAssets }, use) => use(Object.fromEntries([
  ...['entity-command', 'command-admission', 'storage', ...(scalarAssets ? ['command-ack'] : [])].map(name => ['/' + name + '.js', readFileSync(join(__dirname, name + '.js'), 'utf8')]),
  ['/entity-admission-trust.js', 'globalThis.ENTITY_ADMISSION_TRUST=' + JSON.stringify(fixture.admission_trust)
    + ';globalThis.ENTITY_CONTEXT=' + JSON.stringify(fixture.context) + ';'],
])) });
test.beforeAll(async () => {
  test.setTimeout(1_800_000); const result = await readSignedServer(); fixture = result.entity; scalar = result.admission.commands[0];
});
async function seed(page) {
  await page.evaluate(async ({ scope, fixture }) => {
    const db = await ProofStore.open(scope);
    await db.begin('base-1', 1, 1); await db.append('base-1', [{ id: 'order-1', data: { amount: 10 } }]);
    await db.seal('base-1'); await db.activate('base-1', null);
    for (let i = 0; i < 2; i++) await db.edit('order-1', 'base-1', i, fixture.commands[i].operation,
      { command: fixture.commands[i], ticketHex: fixture.ticket });
    db.close();
  }, { scope, fixture });
}

test('geregistreerd entityticket dekt beide oorspronkelijke opdrachten na koude start; expiry wist niets', async ({ harness: h }) => {
  const warm = await h.open(), page = await prepare(warm, h.url); await seed(page);
  await closeProcess(warm); await h.stop(); const requests = h.requests.length;
  const cold = await (await h.open('prepared', true)).newPage(); await cold.goto(h.url + '/klanten' + SCOPE);
  const result = await cold.evaluate(async ({ scope, now }) => {
    const db = await ProofStore.open(scope), before = await db.pending();
    const verifier = await CommandAdmission.createEntity(ENTITY_ADMISSION_TRUST, ENTITY_CONTEXT), checks = [];
    for (const { value: { command, ticketHex } } of before) {
      const raw = Uint8Array.from(ticketHex.match(/../g), n => parseInt(n, 16)), proof = await verifier.verify(raw, command);
      checks.push({ operation: command.operation, schema: proof.command_schema, bound: verifier.binds(proof, command),
        frozen: Object.isFrozen(proof), duration: proof.expires_at - proof.issued_at,
        states: [proof.issued_at - 1, now, proof.expires_at - 1, proof.expires_at, proof.expires_at + 1]
          .map(time => verifier.status(proof, command, time).firstSubmissionAllowed),
        expired: verifier.status(await verifier.verify(raw, command), command, proof.expires_at).remainingMs });
    }
    const after = await db.pending(); db.close(); return { checks, scalarCodecAbsent: typeof CommandAck === 'undefined', preserved: JSON.stringify(before) === JSON.stringify(after) };
  }, { scope, now: fixture.now });
  expect(result).toEqual({ checks: fixture.commands.map(c => ({ operation: c.operation, schema: 'entity-command-proof-v1',
    bound: true, frozen: true, duration: 30 * 86400000, states: [false, true, true, false, false], expired: 0 })), scalarCodecAbsent: true, preserved: true });
  expect(h.requests).toHaveLength(requests);
});

test.describe('beide vaste profielen', () => {
  test.use({ scalarAssets: true });
test('vaste scalar/entityprofielen weigeren beide crossings met dezelfde geldige ondertekening', async ({ harness: h }) => {
  const signing = issuer(), trust = { ...signing.trust, issuer: fixture.admission_trust.issuer, kid: fixture.admission_trust.kid };
  const payload = JSON.parse(JSON.parse(Buffer.from(fixture.ticket, 'hex')).payload);
  const signed = command_schema => Array.from(Buffer.from(JSON.stringify({ ...signing.sign(JSON.stringify({ ...payload, command_schema })), kid: trust.kid })));
  const page = await prepare(await h.open(), h.url); await seed(page);
  const result = await page.evaluate(async ({ trust, context, customer, scalar, entityRaw, scalarRaw, unknownRaw, scope }) => {
    const db = await ProofStore.open(scope), before = await db.pending();
    const entity = await CommandAdmission.createEntity(trust, context), plain = await CommandAdmission.create(trust, context);
    const e = Uint8Array.from(entityRaw), s = Uint8Array.from(scalarRaw);
    const proof = await entity.verify(e, customer), scalarProof = await plain.verify(s, scalar), errors = [];
    for (const [verifier, ticket, command] of [[entity, s, customer], [plain, e, scalar], [entity, e, scalar], [plain, s, customer],
      [entity, Uint8Array.from(unknownRaw), customer], [plain, Uint8Array.from(unknownRaw), scalar],
      [entity, e, { ...customer, epoch: customer.epoch + 1 }], [entity, e, { ...customer, tenant: 2 }]]) {
      try { await verifier.verify(ticket, command); errors.push('accepted'); } catch (error) { errors.push(error.name); }
    }
    const changed = { ...customer, name: 'Een andere nieuwe klant' };
    try { entity.binds(proof, changed); errors.push('accepted'); } catch (error) { errors.push(error.name); }
    try { entity.binds({ ...proof }, customer); errors.push('accepted'); } catch (error) { errors.push(error.name); }
    const other = await CommandAdmission.createEntity(trust, context);
    try { other.binds(proof, customer); errors.push('accepted'); } catch (error) { errors.push(error.name); }
    const newlyVerified = await entity.verify(e, changed), after = await db.pending(); db.close();
    return { errors, sameEpochCanCoverNewCommand: entity.binds(newlyVerified, changed), originalBound: entity.binds(proof, customer),
      scalarBound: plain.binds(scalarProof, scalar), preserved: JSON.stringify(before) === JSON.stringify(after) };
  }, { trust, context: fixture.context, customer: fixture.commands[0], scalar: { ...scalar, ...fixture.context, epoch: fixture.commands[0].epoch },
    entityRaw: signed('entity-command-proof-v1'), scalarRaw: signed('command-proof-v1'), unknownRaw: signed('unknown'), scope });
  expect(result).toEqual({ errors: new Array(11).fill('AdmissionError'), sameEpochCanCoverNewCommand: true,
    originalBound: true, scalarBound: true, preserved: true });
});

});

test('entityadmission neemt eigen snapshots vóór await en beide factories weigeren geneste trustgetters', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url);
  const result = await page.evaluate(async fixture => {
    const original = structuredClone(fixture), opening = CommandAdmission.createEntity(fixture.admission_trust, fixture.context);
    fixture.admission_trust.spki = '00'; fixture.context.actor = 'writer_b'; const verifier = await opening;
    const raw = Uint8Array.from(original.ticket.match(/../g), h => parseInt(h, 16)), command = structuredClone(original.commands[0]);
    const checking = verifier.verify(raw, command); raw.fill(0); command.name = 'Later'; const proof = await checking;
    let reads = 0; const errors = [];
    for (const name of ['create', 'createEntity']) {
      const badTrust = { ...original.admission_trust, spki: { get value() { reads++; return 'x'; } } };
      try { await CommandAdmission[name](badTrust, original.context); errors.push('accepted'); } catch (error) { errors.push(error.name); }
    }
    return { errors, reads, bound: verifier.binds(proof, original.commands[0]), status: verifier.status(proof, original.commands[0], original.now) };
  }, fixture);
  expect(result.errors).toEqual(['AdmissionError', 'AdmissionError']); expect(result.reads).toBe(0); expect(result.bound).toBe(true);
  expect(result.status).toEqual({ epoch: fixture.commands[0].epoch, expiresAt: fixture.now + 30 * 86400000,
    remainingMs: 30 * 86400000, firstSubmissionAllowed: true });
});
