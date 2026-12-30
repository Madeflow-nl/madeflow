const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const { test: base, expect, prepare, closeProcess, SCOPE } = require('./harness');
const { issuer } = require('./access-issuer');
const { readSignedServer } = require('./pg-oracle');
const scope = { tenant: 'tenant-a', actor: 'actor-a', workspace: 'workspace-a' };
const bytes = envelope => Array.from(Buffer.from(JSON.stringify(envelope)));
let fixture;
const test = base.extend({ assets: async ({}, use) => use(Object.fromEntries([
  ...['entity-command', 'entity-ack', 'storage'].map(name => ['/' + name + '.js', readFileSync(join(__dirname, name + '.js'), 'utf8')]),
  ['/entity-trust.js', 'globalThis.ENTITY_TRUST=' + JSON.stringify(fixture.trust) + ';globalThis.ENTITY_CONTEXT=' + JSON.stringify(fixture.context) + ';'],
])) });
test.beforeAll(async () => { test.setTimeout(1_800_000); fixture = (await readSignedServer()).entity; });
async function seed(page) {
  await page.evaluate(async ({ scope, fixture }) => {
    const db = await ProofStore.open(scope);
    await db.begin('base-1', 1, 1); await db.append('base-1', [{ id: 'order-1', data: { amount: 10 } }]);
    await db.seal('base-1'); await db.activate('base-1', null);
    for (let i = 0; i < 2; i++) await db.edit('order-1', 'base-1', i, fixture.commands[i].operation,
      { command: fixture.commands[i], ackHex: fixture.envelopes[i] });
    db.close();
  }, { scope, fixture });
}

test('echte klant/orderACKs verifiëren na koude offline start zonder mappingwrite of pendingverlies', async ({ harness: h }) => {
  const warm = await h.open(), page = await prepare(warm, h.url); await seed(page);
  await closeProcess(warm); await h.stop(); const requests = h.requests.length;
  const cold = await (await h.open('prepared', true)).newPage(); await cold.goto(h.url + '/orders' + SCOPE);
  const result = await cold.evaluate(async scope => {
    const db = await ProofStore.open(scope), before = await db.pending(), verifier = await EntityAck.create(ENTITY_TRUST, ENTITY_CONTEXT);
    const checks = [];
    for (const { value: { command, ackHex } } of before) {
      const ack = await verifier.verify(Uint8Array.from(ackHex.match(/../g), h => parseInt(h, 16)), command);
      checks.push({ ack, frozen: Object.isFrozen(ack) && Object.isFrozen(ack.result),
        bound: verifier.binds(ack, Object.fromEntries(Object.entries(command).reverse())) });
    }
    const after = await db.pending(); db.close();
    return { checks, preserved: JSON.stringify(before) === JSON.stringify(after) };
  }, scope);
  expect(result).toEqual({ checks: fixture.envelopes.map(hex => ({ ack: JSON.parse(JSON.parse(Buffer.from(hex, 'hex')).payload),
    frozen: true, bound: true })), preserved: true });
  expect(h.requests).toHaveLength(requests);
});

test('verkeerd getekende betekenis, bigintwaarden en duplicaten per object behouden alle pending', async ({ harness: h }) => {
  const signing = issuer(), trust = { ...signing.trust, issuer: fixture.trust.issuer, kid: fixture.trust.kid };
  const payload = JSON.parse(JSON.parse(Buffer.from(fixture.envelopes[0], 'hex')).payload);
  const signed = (text, coding) => ({ ...signing.sign(text, coding), kid: trust.kid });
  const text = JSON.stringify(payload), good = signed(text);
  const changes = [{ schema: 'other' }, { hash_profile: 'other' }, { code: 'rejected' }, { protocol_version: true },
    { protocol_version: 2 }, { kind: 'admission' }, { algorithm: 'none' }, { audience: 'other' }, { issuer: 'other' },
    { kid: 'other' }, { tenant: 2 }, { actor: 'writer_b' }, { workspace: 'other' }, { generation: 2 }, { epoch: 2 },
    { operation: fixture.commands[0].client_uuid }, { request_hash: '0'.repeat(64) }, { extra: true }];
  for (const change of [{ kind: 'order' }, { client_uuid: fixture.commands[0].operation }, { server_uuid: payload.result.server_uuid + '\n' },
    { server_uuid: 'invalid' }, { extra: true }, ...[0, 1, true, null, '0', '01', '-1', '+1', '1.0', '1e1', '1\n',
      '9223372036854775808', '9'.repeat(30)].map(server_id => ({ server_id }))]) changes.push({ result: { ...payload.result, ...change } });
  const invalid = changes.map(change => bytes(signed(JSON.stringify({ ...payload, ...change }))));
  for (const key of Object.keys(payload)) { const value = { ...payload }; delete value[key]; invalid.push(bytes(signed(JSON.stringify(value)))); }
  for (const key of Object.keys(payload.result)) {
    const value = { ...payload, result: { ...payload.result } }; delete value.result[key]; invalid.push(bytes(signed(JSON.stringify(value))));
  }
  for (const altered of ['null', '[]', '{', text.replace('{', '{"kind":"ack",'), text.replace('{', '{"\\u006bind":"ack",'),
    text.replace('"result":{', '"result":{"kind":"customer",'), text.replace('"result":{', '"result":{"\\u006bind":"customer",'),
    text.replace('"result":{', '"result":{"server_id":"9007199254740993",'),
    text.replace('"tenant":1', '"tenant":1e0'), text.replace('"generation":1', '"generation":1.0000000000000001'),
    text.replace('"protocol_version":1', '"protocol_version":1.0')]) invalid.push(bytes(signed(altered)));
  for (const envelope of [{ ...good, alg: 'none' }, { ...good, kid: 'unknown' }, { ...good, extra: true },
    { ...good, signature: '00'.repeat(64) }, { ...good, signature: good.signature.slice(2) }, { ...good, signature: good.signature + '00' },
    { ...good, payload: good.payload + ' ' }, signed(text, 'der'), { ...good, signature: issuer().sign(text).signature }]) invalid.push(bytes(envelope));
  const outer = JSON.stringify(good);
  for (const altered of [outer.replace('{', '{"alg":"ES256",'), outer.replace('{', '{"\\u0061lg":"ES256",'), 'null', '[]', '{'])
    invalid.push(Array.from(Buffer.from(altered)));
  invalid.push([255], [0xc0, 0xaf], [], new Array(4097).fill(32));
  const page = await prepare(await h.open(), h.url); await seed(page);
  const result = await page.evaluate(async ({ trust, context, command, invalid, good, scope }) => {
    const db = await ProofStore.open(scope), before = await db.pending(), verifier = await EntityAck.create(trust, context), errors = [];
    for (const raw of invalid) { try { await verifier.verify(Uint8Array.from(raw), command); errors.push('accepted'); } catch (e) { errors.push(e.name); } }
    const ack = await verifier.verify(Uint8Array.from(good), command), after = await db.pending(); db.close();
    return { errors, bound: verifier.binds(ack, command), preserved: JSON.stringify(before) === JSON.stringify(after) };
  }, { trust, context: fixture.context, command: fixture.commands[0], invalid, good: bytes(good), scope });
  expect(result.errors).toEqual(new Array(invalid.length).fill('EntityAckError'));
  expect(result.bound).toBe(true); expect(result.preserved).toBe(true);
});

test('ACK bindt de exacte opdracht en bewaart toegestane bigintstrings zonder Number-conversie', async ({ harness: h }) => {
  const signing = issuer(), trust = { ...signing.trust, issuer: fixture.trust.issuer, kid: fixture.trust.kid };
  const payload = JSON.parse(JSON.parse(Buffer.from(fixture.envelopes[0], 'hex')).payload);
  const ids = ['1', '2147483648', '9007199254740993', '9223372036854775807'];
  const envelopes = ids.map(id => bytes({ ...signing.sign(JSON.stringify({ ...payload, result: { ...payload.result, server_id: id } })), kid: trust.kid }));
  const page = await prepare(await h.open(), h.url);
  const result = await page.evaluate(async ({ trust, fixture, envelopes }) => {
    const verifier = await EntityAck.create(trust, fixture.context), command = fixture.commands[0], values = [];
    for (const raw of envelopes) values.push((await verifier.verify(Uint8Array.from(raw), command)).result.server_id);
    const actual = await EntityAck.create(fixture.trust, fixture.context), raw = Uint8Array.from(fixture.envelopes[0].match(/../g), h => parseInt(h, 16));
    const ack = await actual.verify(raw, command), errors = [];
    for (const change of [{ name: command.name + '!' }, { email: command.email.trim() }, { tenant: 2 }, { actor: 'writer_b' },
      { workspace: 'other' }, { generation: 2 }, { epoch: 2 }, { operation: command.client_uuid }, { client_uuid: command.operation }]) {
      try { await actual.verify(raw, { ...command, ...change }); errors.push('accepted'); } catch (e) { errors.push(e.name); }
    }
    try { await actual.verify(Uint8Array.from(fixture.envelopes[1].match(/../g), h => parseInt(h, 16)), command); errors.push('accepted'); }
    catch (e) { errors.push(e.name); }
    for (const [owner, proof, original] of [[verifier, ack, command], [actual, { ...ack }, command], [actual, ack, { ...command, name: 'Later' }]]) {
      try { owner.binds(proof, original); errors.push('accepted'); } catch (e) { errors.push(e.name); }
    }
    return { values, errors };
  }, { trust, fixture, envelopes });
  expect(result.values).toEqual(ids); expect(result.errors).toEqual(new Array(13).fill('EntityAckError'));
});

test('raw snapshot vóór await gebruikt werkelijke lengte en offset; trustgetters worden niet uitgevoerd', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url);
  const result = await page.evaluate(async fixture => {
    const original = structuredClone(fixture), opening = EntityAck.create(fixture.trust, fixture.context);
    fixture.trust.spki = '00'; fixture.context.actor = 'writer_b'; const verifier = await opening;
    const raw = Uint8Array.from(original.envelopes[0].match(/../g), h => parseInt(h, 16));
    const backing = new Uint8Array(4098).fill(255), view = backing.subarray(1, 4097);
    view.fill(32); view.set(raw, 4096 - raw.length);
    const pending = structuredClone(original.commands[0]), checking = verifier.verify(view, pending);
    view.fill(0); pending.name = 'Later'; const ack = await checking;
    const oversized = new Uint8Array(4097).fill(32); Object.defineProperty(oversized, 'byteLength', { value: 1 });
    let rejected; try { await verifier.verify(oversized, original.commands[0]); rejected = 'accepted'; } catch (e) { rejected = e.name; }
    let reads = 0; const badTrust = { ...original.trust, spki: { get value() { reads++; return 'x'; } } };
    let trustError; try { await EntityAck.create(badTrust, original.context); trustError = 'accepted'; } catch (e) { trustError = e.name; }
    return { id: ack.result.server_id, bound: verifier.binds(ack, original.commands[0]), rejected, reads, trustError };
  }, fixture);
  expect(result).toEqual({ id: '9007199254740993', bound: true, rejected: 'EntityAckError', reads: 0, trustError: 'EntityAckError' });
});
