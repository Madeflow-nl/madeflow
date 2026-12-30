const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const { test, expect, prepare, closeProcess, SCOPE } = require('./harness');
const { issuer } = require('./access-issuer');
const day = 86400000, now = Date.UTC(2026, 10, 4, 12);
const context = origin => ({ tenant: 'tenant-a', actor: 'actor-a', workspace: 'workspace-a',
  installation: 'installation-a', origin, scope_version: 1, challenge: 'ab'.repeat(32) });
test.use({ assets: { '/access.js': readFileSync(join(__dirname, 'access.js'), 'utf8') } });
async function outcomes(page, trust, expected, envelopes, clock = now) {
  return page.evaluate(async ({ trust, expected, envelopes, clock }) => {
    const access = await AccessProof.create(trust, expected), result = [];
    for (const envelope of envelopes) {
      try { result.push(await access.verify(envelope, clock)); } catch (error) { result.push(error.name); }
    }
    return result;
  }, { trust, expected, envelopes, clock });
}

test('Node raw64-handtekening opent koud op exacte bytes en echte absolute sessiegrens', async ({ harness: h }) => {
  const signing = issuer(), expected = context(h.url), envelope = signing.issue(expected, now, now, now + 10 * day);
  expect(Buffer.from(envelope.signature, 'hex')).toHaveLength(64);
  const warm = await h.open(), page = await prepare(warm, h.url);
  const spaced = signing.sign(JSON.stringify(JSON.parse(envelope.payload), null, 2));
  expect(await outcomes(page, signing.trust, expected, [envelope, spaced])).toEqual(new Array(2).fill(JSON.parse(envelope.payload)));
  await closeProcess(warm); await h.stop(); const before = h.requests.length;
  const cold = await (await h.open('prepared', true)).newPage(); await cold.goto(h.url + '/orders' + SCOPE);
  const actual = await cold.evaluate(async ({ trust, expected, envelope, now, day }) => {
    const access = await AccessProof.create(trust, expected), lease = await access.verify(envelope, now);
    const complete = access.status(lease, now, true), incomplete = access.status(lease, now, false);
    const seven = access.status(lease, now + 3 * day, true), below = access.status(lease, now + 3 * day + 1, true);
    const idle = access.status(lease, now + 16 * 60000, true), previous = envelope.payload;
    const expires = []; for (const time of [now + 10 * day, now + 10 * day + 1]) {
      try { await access.verify(envelope, time); expires.push('open'); } catch (error) { expires.push(error.name); }
    }
    let fabricated; try { access.status({ ...lease, expires_at: now + 99 * day }, now, true); fabricated = 'open'; }
    catch (error) { fabricated = error.name; }
    return { complete, incomplete, seven, below, idle, expires, fabricated, unchanged: previous === envelope.payload, frozen: Object.isFrozen(lease) };
  }, { trust: signing.trust, expected, envelope, now, day });
  const status = (remaining, ready) => ({ expiresAt: now + 10 * day, remaining, ready });
  expect(actual).toEqual({ complete: status(10 * day, true), incomplete: status(10 * day, false), seven: status(7 * day, true),
    below: status(7 * day - 1, false), idle: status(10 * day - 16 * 60000, true), expires: ['AccessError', 'AccessError'],
    fabricated: 'AccessError', unchanged: true, frozen: true });
  expect(h.requests).toHaveLength(before);
});

test('geldig ondertekende verkeerde scope, berichtsoort, tijd en schema geven geen toegang', async ({ harness: h }) => {
  const signing = issuer(), expected = context(h.url), base = signing.issue(expected, now, now, now + 30 * day);
  const payload = JSON.parse(base.payload); expect(payload.expires_at).toBe(now + 14 * day);
  const changes = [{ kind: 'admission' }, { kind: 'ack' }, { kind: 'ticket' }, { audience: 'other' }, { issuer: 'other' },
    { kid: 'other' }, { algorithm: 'HS256' }, { protocol_version: 2 }, { tenant: 'tenant-b' }, { actor: 'actor-b' },
    { workspace: 'workspace-b' }, { installation: 'installation-b' }, { origin: 'https://other.invalid' }, { scope_version: 2 },
    { challenge: 'cd'.repeat(32) }, { extra: true }, { issued_at: now + 1 }, { reauth_at: now + 1 },
    { reauth_at: null }, { session_expires_at: Number.MAX_SAFE_INTEGER + 1 }, { expires_at: payload.expires_at + 1 },
    { expires_at: payload.expires_at - 1 }, { session_expires_at: now }, { issued_at: now - 0.5 }, { scope_version: 0 },
    { expires_at: '1900000000000' }];
  const envelopes = changes.map(change => signing.sign(JSON.stringify({ ...payload, ...change })));
  const missing = { ...payload }; delete missing.reauth_at; envelopes.push(signing.sign(JSON.stringify(missing)));
  envelopes.push(signing.sign(base.payload.replace('{', '{"tenant":"tenant-a",')));
  envelopes.push(signing.sign(base.payload.replace('{', '{"\\u0074enant":"tenant-a",')));
  envelopes.push(signing.sign('null'), signing.sign('[]'), signing.sign('{'), signing.sign(' '.repeat(4097) + base.payload));
  for (const field of ['scope_version', 'issued_at', 'expires_at']) {
    envelopes.push(signing.sign(base.payload.replace(`"${field}":${payload[field]}`, `"${field}":${payload[field]}.0000000000000001`)));
  }
  const page = await prepare(await h.open(), h.url);
  expect(await outcomes(page, signing.trust, expected, envelopes)).toEqual(new Array(envelopes.length).fill('AccessError'));
  const positive = await outcomes(page, signing.trust, expected, [base]); expect(positive).toEqual([payload]);
  expect(await outcomes(page, signing.trust, expected, [base], now - 1)).toEqual(['AccessError']);
});

test('handtekening, algoritme, publieke sleutel en vertrouwenscontext zijn strikt', async ({ harness: h }) => {
  const signing = issuer(), other = issuer(), expected = context(h.url), good = signing.issue(expected, now, now, now + 14 * day);
  const invalid = [{ ...good, payload: good.payload.replace('actor-a', 'actor-b') }, { ...good, signature: '00'.repeat(64) },
    { ...good, signature: good.signature.slice(2) }, { ...good, signature: good.signature + '00' }, { ...good, alg: 'none' },
    { ...good, kid: 'unknown' }, { ...good, key: signing.trust.spki }, other.sign(good.payload), signing.sign(good.payload, 'der')];
  const page = await prepare(await h.open(), h.url);
  expect(await outcomes(page, signing.trust, expected, invalid)).toEqual(new Array(invalid.length).fill('AccessError'));
  const refused = await page.evaluate(async ({ trust, expected }) => {
    const results = [], inputs = [[{ ...trust, spki: '00' }, expected], [{ ...trust, privateKey: 'forbidden' }, expected],
      [trust, { ...expected, origin: 'https://other.invalid' }], [trust, { ...expected, challenge: '' }],
      [trust, { ...expected, extra: true }]];
    for (const args of inputs) { try { await AccessProof.create(...args); results.push('open'); } catch (error) { results.push(error.name); } }
    return results;
  }, { trust: signing.trust, expected });
  expect(refused).toEqual(new Array(5).fill('AccessError'));
  expect(h.requests.every(url => !url.includes('issuer') && !url.includes('private'))).toBe(true);
});

test('invoer wordt voor crypto gekopieerd en geldigheidsstatus accepteert alleen eigen geverifieerde leases', async ({ harness: h }) => {
  const signing = issuer(), expected = context(h.url), good = signing.issue(expected, now, now, now + 14 * day);
  const page = await prepare(await h.open(), h.url);
  const actual = await page.evaluate(async ({ trust, expected, good, now }) => {
    const original = structuredClone({ trust, expected, good }), opening = AccessProof.create(trust, expected);
    trust.spki = '00'; expected.actor = 'actor-b'; const access = await opening;
    const checking = access.verify(good, now); good.payload = '{}'; good.signature = '00'; const lease = await checking;
    const other = await AccessProof.create(original.trust, original.expected), negatives = [];
    for (const args of [[lease, now - 1, true], [lease, NaN, true], [lease, now, 1], [{ ...lease }, now, true]]) {
      try { access.status(...args); negatives.push('open'); } catch (error) { negatives.push(error.name); }
    }
    try { other.status(lease, now, true); negatives.push('open'); } catch (error) { negatives.push(error.name); }
    return { actor: lease.actor, expiry: lease.expires_at, negatives };
  }, { trust: signing.trust, expected, good, now });
  expect(actual).toEqual({ actor: 'actor-a', expiry: now + 14 * day, negatives: new Array(5).fill('AccessError') });
});


test('achtergrondheruitgifte verlengt dezelfde herauthenticatie niet en invoertijden zijn expliciet', async ({ harness: h }) => {
  const signing = issuer(), expected = context(h.url), reauth = now - 8 * day;
  const first = signing.issue(expected, now - day, reauth, now + 30 * day);
  const polled = signing.issue(expected, now, reauth, now + 30 * day);
  expect(JSON.parse(first.payload).expires_at).toBe(now + 6 * day);
  expect(JSON.parse(polled.payload).expires_at).toBe(now + 6 * day);
  for (const times of [[now, undefined, now + day], [now, now + 1, now + day], [now, now, now],
    [now, now - 15 * day, now + day], [now + 0.5, now, now + day], [now, -1, now + day],
    [Number.MAX_SAFE_INTEGER, Number.MAX_SAFE_INTEGER, Number.MAX_SAFE_INTEGER]]) {
    expect(() => signing.issue(expected, ...times)).toThrow('Ongeldige expliciete sessietijden');
  }
  const page = await prepare(await h.open(), h.url);
  const result = await page.evaluate(async ({ trust, expected, polled, now }) => {
    const access = await AccessProof.create(trust, expected), lease = await access.verify(polled, now);
    return access.status(lease, now, true);
  }, { trust: signing.trust, expected, polled, now });
  expect(result).toEqual({ expiresAt: now + 6 * day, remaining: 6 * day, ready: false });
});
