const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const { test: base, expect, prepare, closeProcess, SCOPE } = require('./harness');
const { issuer } = require('./access-issuer');
const { readSignedServer } = require('./pg-oracle');
const scope = { tenant: 'tenant-a', actor: 'actor-a', workspace: 'workspace-a' };
let fixture;
const bytes = value => Array.from(Buffer.from(JSON.stringify(value)));
const test = base.extend({ assets: async ({}, use) => use(Object.fromEntries([
  ...['command-admission', 'command-ack', 'access', 'storage'].map(name => ['/' + name + '.js', readFileSync(join(__dirname, name + '.js'), 'utf8')]),
  ['/admission-trust.js', 'globalThis.ADMISSION_TRUST=' + JSON.stringify(fixture.trust) + ';globalThis.ADMISSION_CONTEXT=' + JSON.stringify(fixture.context) + ';'],
])) });
test.beforeAll(async () => { test.setTimeout(1_800_000); fixture = (await readSignedServer()).admission; });
async function seed(page) {
  await page.evaluate(async ({ scope, fixture }) => {
    const db = await ProofStore.open(scope);
    await db.begin('base-1', 1, 1); await db.append('base-1', [{ id: 'order-1', data: { amount: 10 } }]);
    await db.seal('base-1'); await db.activate('base-1', null);
    for (let i = 0; i < 2; i++) await db.edit('order-1', 'base-1', i, fixture.commands[i].operation,
      { command: fixture.commands[i], ticketHex: fixture.tickets[i] });
    db.close();
  }, { scope, fixture });
}

test('echte oude en nieuwe PG-admission blijven koud verifieerbaar; expiry bewaart het oorspronkelijke werk', async ({ harness: h }) => {
  const warm = await h.open(), page = await prepare(warm, h.url); await seed(page);
  await closeProcess(warm); await h.stop(); const requests = h.requests.length;
  const cold = await (await h.open('prepared', true)).newPage(); await cold.goto(h.url + '/orders' + SCOPE);
  const result = await cold.evaluate(async ({ scope, now }) => {
    const db = await ProofStore.open(scope), before = await db.pending();
    const verifier = await CommandAdmission.create(ADMISSION_TRUST, ADMISSION_CONTEXT), checks = [];
    for (const { value: { command, ticketHex } } of before) {
      const ticket = Uint8Array.from(ticketHex.match(/../g), value => parseInt(value, 16));
      const proof = await verifier.verify(ticket, command);
      checks.push({ epoch: proof.epoch, frozen: Object.isFrozen(proof), bound: verifier.binds(proof, command),
        live: verifier.status(proof, command, now).firstSubmissionAllowed,
        before: verifier.status(proof, command, proof.issued_at - 1).firstSubmissionAllowed,
        issued: verifier.status(proof, command, proof.issued_at).firstSubmissionAllowed,
        edge: verifier.status(proof, command, proof.expires_at - 1),
        expired: verifier.status(proof, command, proof.expires_at),
        after: verifier.status(proof, command, proof.expires_at + 1).firstSubmissionAllowed });
    }
    const first = before[0].value, second = before[1].value; let crossed;
    try { await verifier.verify(Uint8Array.from(first.ticketHex.match(/../g), n => parseInt(n, 16)), second.command); crossed = 'accepted'; }
    catch (error) { crossed = error.name; }
    const after = await db.pending(); db.close();
    return { checks, crossed, preserved: JSON.stringify(before) === JSON.stringify(after), values: after.map(row => row.value) };
  }, { scope, now: fixture.now });
  expect(result.crossed).toBe('AdmissionError'); expect(result.preserved).toBe(true);
  expect(result.values).toEqual(fixture.commands.map((command, i) => ({ command, ticketHex: fixture.tickets[i] })));
  for (let i = 0; i < 2; i++) {
    const payload = JSON.parse(JSON.parse(Buffer.from(fixture.tickets[i], 'hex').toString()).payload);
    expect(result.checks[i]).toEqual({ epoch: i + 1, frozen: true, bound: true, live: true, before: false, issued: true,
      edge: { epoch: i + 1, expiresAt: payload.expires_at, remainingMs: 1, firstSubmissionAllowed: true },
      expired: { epoch: i + 1, expiresAt: payload.expires_at, remainingMs: 0, firstSubmissionAllowed: false }, after: false });
  }
  expect(h.requests).toHaveLength(requests);
});

test('ook geldig getekende verkeerde protocolvelden, duplicaatkeys en getallexemen bewaren pending', async ({ harness: h }) => {
  const signing = issuer(), trust = { ...signing.trust, issuer: fixture.trust.issuer, kid: fixture.trust.kid };
  const payload = JSON.parse(JSON.parse(Buffer.from(fixture.tickets[0], 'hex').toString()).payload);
  const signed = (text, coding) => ({ ...signing.sign(text, coding), kid: trust.kid });
  const text = JSON.stringify(payload), good = signed(text);
  const changes = [{ kind: 'lease' }, { kind: 'ack' }, { schema: 'other' }, { protocol_version: 2 }, { protocol_version: true },
    { algorithm: 'none' }, { audience: 'other' }, { issuer: 'other' }, { kid: 'other' }, { tenant: 2 }, { actor: 'writer_b' },
    { workspace: 'other' }, { generation: 2 }, { epoch: 2 }, { epoch: 0 }, { epoch: 1000000000 },
    { command_schema: 'entity-command-proof-v1' }, { extra: true }, { issued_at: -1 }, { issued_at: true },
    { expires_at: payload.expires_at + 1 }, { expires_at: payload.expires_at - 1 },
    { issued_at: Number.MAX_SAFE_INTEGER, expires_at: Number.MAX_SAFE_INTEGER }, { expires_at: 'later' }];
  const invalid = changes.map(change => bytes(signed(JSON.stringify({ ...payload, ...change }))));
  for (const key of Object.keys(payload)) { const missing = { ...payload }; delete missing[key]; invalid.push(bytes(signed(JSON.stringify(missing)))); }
  for (const altered of ['null', '[]', '{', text.replace('{', '{"tenant":1,'), text.replace('{', '{"\\u0074enant":1,'),
    text.replace('"tenant":1', '"tenant":1e0'), text.replace('"epoch":1', '"epoch":1.0000000000000001'),
    text.replace('"issued_at":' + payload.issued_at, '"issued_at":' + payload.issued_at + '.0')]) invalid.push(bytes(signed(altered)));
  for (const envelope of [{ ...good, alg: 'none' }, { ...good, kid: 'unknown' }, { ...good, extra: true },
    { ...good, signature: '00'.repeat(64) }, { ...good, signature: good.signature.slice(2) }, { ...good, signature: good.signature + '00' },
    { ...good, payload: good.payload + ' ' }, { ...good, signature: signing.sign(text, 'der').signature },
    { ...good, signature: issuer().sign(text).signature }]) invalid.push(bytes(envelope));
  const outer = JSON.stringify(good);
  for (const altered of [outer.replace('{', '{"alg":"ES256",'), outer.replace('{', '{"\\u0061lg":"ES256",'), 'null', '[]', '{'])
    invalid.push(Array.from(Buffer.from(altered)));
  invalid.push([255], [0xc0, 0xaf], new Array(4097).fill(32), []);
  const page = await prepare(await h.open(), h.url); await seed(page);
  const result = await page.evaluate(async ({ trust, context, invalid, good, command, scope }) => {
    const db = await ProofStore.open(scope), before = await db.pending();
    const verifier = await CommandAdmission.create(trust, context), errors = [];
    for (const raw of invalid) { try { await verifier.verify(Uint8Array.from(raw), command); errors.push('accepted'); } catch (error) { errors.push(error.name); } }
    const proof = await verifier.verify(Uint8Array.from(good), command), after = await db.pending(); db.close();
    return { errors, bound: verifier.binds(proof, command), preserved: JSON.stringify(before) === JSON.stringify(after) };
  }, { trust, context: fixture.context, invalid, good: bytes(good), command: fixture.commands[0], scope });
  expect(result.errors).toEqual(new Array(invalid.length).fill('AdmissionError'));
  expect(result.bound).toBe(true); expect(result.preserved).toBe(true);
});

test('invoer vóór await en eigen lokale snapshot blijven exact; hetzelfde ticket kan een ander nieuw commando dekken', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url);
  const result = await page.evaluate(async ({ trust, context, raw, command, now }) => {
    const original = structuredClone({ trust, context, raw, command });
    const opening = CommandAdmission.create(trust, context); trust.spki = '00'; context.actor = 'writer_b';
    const verifier = await opening, packet = Uint8Array.from(raw), checking = verifier.verify(packet, command);
    packet.fill(0); command.value = 99; const proof = await checking, errors = [];
    const other = await CommandAdmission.create(original.trust, original.context);
    for (const run of [() => verifier.binds({ ...proof }, original.command), () => other.binds(proof, original.command),
      () => verifier.binds(proof, command), () => verifier.status(proof, original.command, NaN),
      () => verifier.status(proof, original.command, -1), () => verifier.status(proof, original.command, true),
      () => verifier.status(proof, original.command, Number.MAX_SAFE_INTEGER + 1)]) {
      try { run(); errors.push('accepted'); } catch (error) { errors.push(error.name); }
    }
    const another = await verifier.verify(Uint8Array.from(original.raw), command);
    return { errors, original: verifier.binds(proof, original.command), another: verifier.binds(another, command),
      expired: verifier.status(proof, original.command, proof.expires_at).firstSubmissionAllowed,
      frozen: Object.isFrozen(verifier.status(proof, original.command, now)) };
  }, { trust: fixture.trust, context: fixture.context, raw: Array.from(Buffer.from(fixture.tickets[0], 'hex')),
    command: fixture.commands[0], now: fixture.now });
  expect(result).toEqual({ errors: new Array(7).fill('AdmissionError'), original: true, another: true, expired: false, frozen: true });
});

test('strikte types, trust en scope falen gesloten; admission is geen lease of ACK', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url); await seed(page);
  const result = await page.evaluate(async ({ trust, context, raw, command, scope }) => {
    const db = await ProofStore.open(scope), before = await db.pending(), errors = [];
    const verifier = await CommandAdmission.create(trust, context), packet = Uint8Array.from(raw);
    const untrusted = { ...trust }; Object.defineProperty(untrusted, 'kid', { enumerable: true, get() { throw new Error('getter'); } });
    const inputs = [[{ ...trust, issuer: 'other' }, context], [{ ...trust, spki: '00' }, context],
      [{ ...trust, privateKey: 'forbidden' }, context], [untrusted, context], [trust, { ...context, tenant: true }],
      [trust, { ...context, workspace: 'workspace-a\n' }], [trust, { ...context, extra: true }]];
    for (const args of inputs) { try { await CommandAdmission.create(...args); errors.push('accepted'); } catch (error) { errors.push(error.name); } }
    const oversized = new Uint8Array(4097).fill(32); oversized.set(packet);
    Object.defineProperty(oversized, 'byteLength', { value: 1 });
    for (const input of [raw, packet.buffer, new DataView(packet.buffer), null, 'ticket', oversized]) {
      try { await verifier.verify(input, command); errors.push('accepted'); } catch (error) { errors.push(error.name); }
    }
    const bad = [{ ...command, value: true }, { ...command, operation: command.operation + '\n' },
      { ...command, extra: true }, { ...command, epoch: 2 }, { ...command, schema: 'entity-command-proof-v1' }];
    for (const c of bad) { try { await verifier.verify(packet, c); errors.push('accepted'); } catch (error) { errors.push(error.name); } }
    const padded = new Uint8Array(4104).fill(32); padded.set(packet, 4);
    padded.fill(255, 0, 4); padded.fill(255, 4100);
    const maximum = new Uint8Array(padded.buffer, 4, 4096), atLimit = await verifier.verify(maximum, command);
    const envelope = JSON.parse(new TextDecoder().decode(packet));
    const access = await AccessProof.create(trust, { tenant: 'tenant-a', actor: 'actor-a', workspace: 'workspace-a',
      installation: 'installation-a', origin: location.origin, scope_version: 1, challenge: 'ab'.repeat(32) });
    const ack = await CommandAck.create(trust, context), kinds = [];
    for (const run of [() => access.verify(envelope, 1793836800000), () => ack.verify(envelope, command)]) {
      try { await run(); kinds.push('accepted'); } catch (error) { kinds.push(error.name); }
    }
    const after = await db.pending(); db.close();
    return { errors, kinds, atLimit: verifier.binds(atLimit, command), preserved: JSON.stringify(before) === JSON.stringify(after) };
  }, { trust: fixture.trust, context: fixture.context, raw: Array.from(Buffer.from(fixture.tickets[0], 'hex')), command: fixture.commands[0], scope });
  expect(result.errors).toEqual(new Array(18).fill('AdmissionError'));
  expect(result.kinds).toEqual(['AccessError', 'AckError']); expect(result.atLimit).toBe(true); expect(result.preserved).toBe(true);
});
