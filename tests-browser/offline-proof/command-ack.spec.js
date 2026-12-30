const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const { createHash } = require('node:crypto');
const { test: base, expect, prepare, closeProcess, SCOPE } = require('./harness');
const { issuer } = require('./access-issuer');
const { readSignedServer } = require('./pg-oracle');
const scope = { tenant: 'tenant-a', actor: 'actor-a', workspace: 'workspace-a' };
let fixture;
const test = base.extend({ assets: async ({}, use) => use({
  '/command-ack.js': readFileSync(join(__dirname, 'command-ack.js'), 'utf8'),
  '/storage.js': readFileSync(join(__dirname, 'storage.js'), 'utf8'),
  '/ack-trust.js': 'globalThis.ACK_TRUST = ' + JSON.stringify(fixture.trust) + ';',
}) });
test.beforeAll(async () => { test.setTimeout(1_800_000); fixture = (await readSignedServer()).fixture; });
const context = command => Object.fromEntries(['tenant', 'actor', 'workspace', 'generation'].map(key => [key, command[key]]));
async function seed(page, value) {
  await page.evaluate(async ({ scope, value }) => {
    const db = await ProofStore.open(scope);
    await db.begin('base-1', 1, 1); await db.append('base-1', [{ id: 'order-1', data: { amount: 10 } }]);
    await db.seal('base-1'); await db.activate('base-1', null);
    await db.edit('order-1', 'base-1', 0, 'operation-1', value); db.close();
  }, { scope, value });
}

test('echt opgeslagen Python/PG-ACK verifieert native na koude offline start met cached publickey en IDB-pending', async ({ harness: h }) => {
  const warm = await h.open(), page = await prepare(warm, h.url);
  await seed(page, { command: fixture.command, received: fixture.envelope });
  await closeProcess(warm); await h.stop(); const beforeRequests = h.requests.length;
  const cold = await (await h.open('prepared', true)).newPage(); await cold.goto(h.url + '/orders' + SCOPE);
  const result = await cold.evaluate(async scope => {
    const db = await ProofStore.open(scope), before = await db.pending(), { command, received } = before[0].value;
    const expected = Object.fromEntries(['tenant', 'actor', 'workspace', 'generation'].map(key => [key, command[key]]));
    const verifier = await CommandAck.create(ACK_TRUST, expected), ack = await verifier.verify(received, command);
    const reversed = Object.fromEntries(Object.entries(command).reverse());
    const exact = CommandAck.preimage(reversed) === CommandAck.preimage(command);
    const bound = verifier.binds(ack, reversed), after = await db.pending(); db.close();
    return { ack, bound, exact, preserved: JSON.stringify(before) === JSON.stringify(after),
      frozen: Object.isFrozen(ack) && Object.isFrozen(ack.result) };
  }, scope);
  expect(result).toEqual({ ack: JSON.parse(fixture.envelope.payload), bound: true, exact: true, preserved: true, frozen: true });
  expect(h.requests).toHaveLength(beforeRequests);
});

test('ook geldig getekende verkeerde context, berichtsoort, result en JSON behouden native pending', async ({ harness: h }) => {
  const signing = issuer(), command = fixture.command;
  const payload = { ...JSON.parse(fixture.envelope.payload), issuer: signing.trust.issuer, kid: signing.trust.kid };
  const good = signing.sign(JSON.stringify(payload));
  const changes = [{ kind: 'lease' }, { kind: 'admission' }, { algorithm: 'none' }, { audience: 'other' }, { issuer: 'other' },
    { kid: 'other' }, { protocol_version: 2 }, { schema: 'other' }, { hash_profile: 'other' }, { code: 'rejected' },
    { tenant: 2 }, { actor: 'writer_b' }, { workspace: 'other' }, { generation: 2 }, { epoch: 2 },
    { operation: '00000000-0000-4000-8000-000000000002' }, { request_hash: '0'.repeat(64) }, { extra: true },
    { result: { ...payload.result, object_id: 2 } }, { result: { ...payload.result, revision: 2 } },
    { result: { ...payload.result, value: 15 } }, { result: { ...payload.result, extra: true } }];
  const invalid = changes.map(change => signing.sign(JSON.stringify({ ...payload, ...change })));
  const missing = { ...payload }; delete missing.epoch; invalid.push(signing.sign(JSON.stringify(missing)));
  for (const text of ['null', '[]', '{', ' '.repeat(4097) + good.payload,
    good.payload.replace('{', '{"tenant":1,'), good.payload.replace('{', '{"\\u0074enant":1,'),
    good.payload.replace('"result":{', '"result":{"revision":1,'),
    good.payload.replace('"revision":1', '"revision":1.0000000000000001'),
    good.payload.replace('"tenant":1', '"tenant":1e0')]) invalid.push(signing.sign(text));
  invalid.push({ ...good, alg: 'none' }, { ...good, kid: 'unknown' }, { ...good, signature: '00'.repeat(64) },
    { ...good, signature: good.signature.slice(2) }, { ...good, signature: good.signature + '00' },
    { ...good, payload: good.payload + ' ' }, { ...good, extra: true }, signing.sign(good.payload, 'der'), issuer().sign(good.payload));
  const page = await prepare(await h.open(), h.url); await seed(page, { command });
  const result = await page.evaluate(async ({ trust, expected, invalid, good, scope }) => {
    const db = await ProofStore.open(scope), before = await db.pending(), command = before[0].value.command;
    const verifier = await CommandAck.create(trust, expected), errors = [];
    for (const envelope of invalid) {
      try { await verifier.verify(envelope, command); errors.push('accepted'); } catch (error) { errors.push(error.name); }
    }
    const valid = await verifier.verify(good, command), after = await db.pending(); db.close();
    return { errors, valid: valid.result.value, preserved: JSON.stringify(before) === JSON.stringify(after) };
  }, { trust: signing.trust, expected: context(command), invalid, good, scope });
  expect(result.errors).toHaveLength(41); expect(result.errors).toEqual(new Array(41).fill('AckError'));
  expect(result.valid).toBe(12); expect(result.preserved).toBe(true);
});

test('strikte commandcodec en opnieuw binden weigeren gewijzigd lokaal werk zonder cryptogeldigheid te verwarren', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url);
  const result = await page.evaluate(async ({ command, envelope, expected }) => {
    const verifier = await CommandAck.create(ACK_TRUST, expected), ack = await verifier.verify(envelope, command);
    const bad = [], errors = [], bindings = [];
    const add = change => { const copy = structuredClone(command); change(copy); bad.push(copy); };
    for (const key of Object.keys(command)) add(c => { delete c[key]; });
    for (const value of [NaN, Infinity, -1, 0.5, 1000000000, '12', null, true]) add(c => { c.value = value; });
    for (const key of ['tenant', 'generation', 'epoch', 'object_id']) add(c => { c[key] = 0; });
    add(c => { c.effect = 1; }); add(c => { c.extra = true; }); add(c => { c.actor = 'other'; });
    add(c => { c.workspace = 'é'; }); add(c => { c.operation = 'bad'; }); add(c => { c.schema = 'other'; });
    add(c => { c[Symbol('extra')] = true; });
    bad.push(null, [], new Map());
    for (const c of bad) { try { CommandAck.preimage(c); errors.push('accepted'); } catch (error) { errors.push(error.name); } }
    for (const change of [{ value: 15 }, { effect: false }, { tenant: 2 }, { actor: 'writer_b' }, { workspace: 'other' },
      { generation: 2 }, { epoch: 2 }, { object_id: 2 }, { base_revision: 1 }, { operation: '00000000-0000-4000-8000-000000000002' }]) {
      try { await verifier.verify(envelope, { ...command, ...change }); bindings.push('accepted'); } catch (error) { bindings.push(error.name); }
    }
    for (const [a, c] of [[{ ...ack }, command], [ack, { ...command, value: 15 }]]) {
      try { verifier.binds(a, c); bindings.push('accepted'); } catch (error) { bindings.push(error.name); }
    }
    return { errors, bindings };
  }, { ...fixture, expected: context(fixture.command) });
  expect(result.errors).toHaveLength(33); expect(result.errors).toEqual(new Array(33).fill('AckError'));
  expect(result.bindings).toEqual(new Array(12).fill('AckError'));
});

test('snapshot vóór await, eigen verifierbrand en maximale opvolgrevisie blijven exact', async ({ harness: h }) => {
  const signing = issuer(), command = { ...fixture.command, base_revision: 999999999, value: 999999999 };
  const preimage = 'command-json-ascii-v1\n' + JSON.stringify(Object.fromEntries(Object.entries(command).sort()));
  const payload = { ...JSON.parse(fixture.envelope.payload), issuer: signing.trust.issuer, kid: signing.trust.kid,
    request_hash: createHash('sha256').update(preimage).digest('hex'), result: { object_id: 1, revision: 1000000000, value: 999999999 } };
  const envelope = signing.sign(JSON.stringify(payload, null, 2)), page = await prepare(await h.open(), h.url);
  const result = await page.evaluate(async ({ trust, expected, envelope, command }) => {
    const original = structuredClone({ trust, expected, envelope, command });
    const opening = CommandAck.create(trust, expected); trust.spki = '00'; expected.actor = 'writer_b';
    const verifier = await opening, checking = verifier.verify(envelope, command);
    envelope.payload = '{}'; command.value = 15; const ack = await checking;
    const other = await CommandAck.create(original.trust, original.expected);
    let foreign; try { other.binds(ack, original.command); foreign = 'accepted'; } catch (error) { foreign = error.name; }
    return { revision: ack.result.revision, value: ack.result.value, bound: verifier.binds(ack, original.command), foreign };
  }, { trust: signing.trust, expected: context(command), envelope, command });
  expect(result).toEqual({ revision: 1000000000, value: 999999999, bound: true, foreign: 'AckError' });
});
