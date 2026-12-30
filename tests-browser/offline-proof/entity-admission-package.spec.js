const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const { createHash } = require('node:crypto');
const { test: base, expect, prepare, closeProcess, SCOPE } = require('./harness');
const { readSignedServer } = require('./pg-oracle');
const { issuer } = require('./access-issuer');
const scope = { tenant: 'tenant-a', actor: 'actor-a', workspace: 'workspace-a' };
const phrase = 'Afzonderlijke synthetische passphrase voor entitypakket';
const leaseTrust = issuer().trust; let fixture, foreignTicket;
const preimage = command => Buffer.from(fixture.command_hex[fixture.commands.findIndex(c => c.operation === command.operation)], 'hex').toString('utf8');
const digest = bytes => createHash('sha256').update(bytes).digest('hex');
const test = base.extend({ assets: async ({}, use) => use(Object.fromEntries([
  ...['vault-crypto', 'vault-package', 'vault-store', 'vault-lifecycle', 'access', 'access-state', 'access-vault',
    'entity-command', 'command-admission', 'admission-package'].map(name => ['/' + name + '.js', readFileSync(join(__dirname, name + '.js'), 'utf8')]),
  ['/package-trust.js', 'globalThis.ADMISSION_TRUST=' + JSON.stringify(fixture.admission_trust) + ';globalThis.ADMISSION_CONTEXT=' + JSON.stringify(fixture.context)
    + ';globalThis.LEASE_TRUST=' + JSON.stringify(leaseTrust) + ';'],
])) });
test.beforeAll(async () => { test.setTimeout(1_800_000); const result = await readSignedServer(); fixture = result.entity; foreignTicket = result.admission.tickets[0]; });
async function save(page, index = 0) {
  return page.evaluate(async ({ scope, phrase, text, ticketHex }) => {
    const made = await VaultCrypto.create(scope, phrase), adapter = await AdmissionPackage.createEntity(ADMISSION_TRUST, ADMISSION_CONTEXT);
    const records = await adapter.records(new TextEncoder().encode(text), Uint8Array.from(ticketHex.match(/../g), n => parseInt(n, 16)));
    try {
      const archive = await VaultPackage.seal(made.session, made.header, records), store = await VaultStore.open(scope);
      const revision = await store.saveInitial(archive, { recovery: made.recovery });
      const saved = JSON.stringify(await store.readEncrypted()); store.close(); return { recovery: made.recovery, revision, saved };
    } finally { made.session.lock(); for (const record of records) record.bytes.fill(0); }
  }, { scope, phrase, text: preimage(fixture.commands[index]), ticketHex: fixture.ticket });
}
function expected(now, index = 0) {
  const payload = JSON.parse(JSON.parse(Buffer.from(fixture.ticket, 'hex').toString()).payload);
  return { operation: fixture.commands[index].operation, commandHash: digest(preimage(fixture.commands[index])),
    ticketHash: digest(Buffer.from(fixture.ticket, 'hex')), status: { epoch: 1, expiresAt: payload.expires_at,
      remainingMs: Math.max(0, payload.expires_at - now), firstSubmissionAllowed: payload.issued_at <= now && now < payload.expires_at } };
}

for (let index = 0; index < 2; index++) test(`versleutelde ${index === 0 ? 'klant' : 'order'} herstelt koud met oorspronkelijke PG-bytes en blijft bij expiry behouden`, async ({ harness: h }) => {
  const warm = await h.open(), page = await prepare(warm, h.url), saved = await save(page, index);
  expect(saved.revision).toBe(1); await closeProcess(warm); await h.stop(); const requests = h.requests.length;
  const cold = await (await h.open('prepared', true)).newPage(); await cold.goto(h.url + '/orders' + SCOPE);
  const result = await cold.evaluate(async ({ scope, recovery, now }) => {
    const store = await VaultStore.open(scope), before = JSON.stringify(await store.readEncrypted());
    const restored = await store.restore({ recovery }), raw = JSON.stringify(restored.records);
    const adapter = await AdmissionPackage.createEntity(ADMISSION_TRUST, ADMISSION_CONTEXT);
    try {
      const checked = await adapter.inspect(restored.records, now);
      const expired = await adapter.inspect(restored.records, checked.status.expiresAt);
      return { checked, expired, rawPreserved: JSON.stringify(restored.records) === raw,
        stored: JSON.stringify(await store.readEncrypted()), unchanged: before === JSON.stringify(await store.readEncrypted()),
        scalarCodecAbsent: typeof CommandAck === 'undefined', frozen: Object.isFrozen(checked) && Object.isFrozen(checked.status) };
    } finally { for (const record of restored.records) record.bytes.fill(0); store.close(); }
  }, { scope, recovery: saved.recovery, now: fixture.now });
  expect(result.checked).toEqual(expected(fixture.now, index)); expect(result.expired).toEqual(expected(result.checked.status.expiresAt, index));
  expect(result.stored).toBe(saved.saved); expect(result.unchanged).toBe(true); expect(result.rawPreserved).toBe(true); expect(result.frozen).toBe(true); expect(result.scalarCodecAbsent).toBe(true);
  expect(h.requests).toHaveLength(requests);
});

test('geldig opnieuw verzegelde verkeerde koppelingen en vervangen tickets wijzigen bestaande opslag niet', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url), saved = await save(page);
  const result = await page.evaluate(async ({ scope, recovery, phrase, otherTicket, now }) => {
    const store = await VaultStore.open(scope), before = JSON.stringify(await store.readEncrypted()), restored = await store.restore({ recovery });
    const adapter = await AdmissionPackage.createEntity(ADMISSION_TRUST, ADMISSION_CONTEXT), made = await VaultCrypto.create(scope, phrase);
    const ticket = Uint8Array.from(otherTicket.match(/../g), n => parseInt(n, 16));
    const ticketId = 'admission-' + [...new Uint8Array(await crypto.subtle.digest('SHA-256', ticket))].map(n => n.toString(16).padStart(2, '0')).join('');
    const otherId = '00000000-0000-4000-8000-000000000099';
    const cases = [r => { r[0].links = []; }, r => { r.pop(); r[0].links = []; },
      r => { r[1].meta.id = 'admission-' + '0'.repeat(64); r[0].links = [r[1].meta.id]; },
      r => { r[0].meta.id = otherId; }, r => { r.push({ meta: { ...r[0].meta, id: otherId }, bytes: new Uint8Array([1]), links: [] }); },
      r => { r[1].bytes = ticket.slice(); }, r => { r[1].bytes = ticket.slice(); r[1].meta.id = ticketId; r[0].links = [ticketId]; },
      r => { r[0].bytes = new TextEncoder().encode(new TextDecoder().decode(r[0].bytes) + ' '); },
      r => { r[0].bytes[0] = 255; },
      r => { r[0].bytes = new TextEncoder().encode(new TextDecoder().decode(r[0].bytes).replace('entity-json-utf8-v1', 'command-json-ascii-v1')); }, r => { r[0].meta.revision = 2; }, r => { r[1].links = [r[0].meta.id]; },
      r => { r.reverse(); }];
    const errors = []; let opened = 0;
    try {
      for (const change of cases) {
        const candidate = structuredClone(restored.records); change(candidate);
        const archive = await VaultPackage.seal(made.session, made.header, candidate);
        const decrypted = await VaultPackage.restore(archive, scope, { recovery: made.recovery }); opened++;
        try { await adapter.inspect(decrypted.records, now); errors.push('accepted'); } catch (error) { errors.push(error.name); }
        finally { for (const record of decrypted.records) record.bytes.fill(0); for (const record of candidate) record.bytes.fill(0); }
      }
      const foreign = await AdmissionPackage.createEntity(ADMISSION_TRUST, { ...ADMISSION_CONTEXT, tenant: 2 });
      try { await foreign.inspect(restored.records, now); errors.push('accepted'); } catch (error) { errors.push(error.name); }
      return { errors, opened, unchanged: before === JSON.stringify(await store.readEncrypted()), checked: await adapter.inspect(restored.records, now) };
    } finally { made.session.lock(); for (const record of restored.records) record.bytes.fill(0); store.close(); }
  }, { scope, recovery: saved.recovery, phrase, otherTicket: foreignTicket, now: fixture.now });
  expect(result.opened).toBe(13); expect(result.errors).toEqual(new Array(14).fill('AdmissionPackageError'));
  expect(result.unchanged).toBe(true); expect(result.checked).toEqual(expected(fixture.now));
});

test('eigen snapshots vóór crypto bewaren bytes, metadata en links; de adapter wist geen callerbuffers', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url);
  const result = await page.evaluate(async ({ text, ticketHex, now }) => {
    const adapter = await AdmissionPackage.createEntity(ADMISSION_TRUST, ADMISSION_CONTEXT);
    const command = new TextEncoder().encode(text), ticket = Uint8Array.from(ticketHex.match(/../g), n => parseInt(n, 16));
    const preparing = adapter.records(command, ticket); command.fill(0); ticket.fill(0); const records = await preparing;
    const before = JSON.stringify(records), source = structuredClone(records);
    let started, resume, calls = 0; const ready = new Promise(resolve => { started = resolve; }), barrier = new Promise(resolve => { resume = resolve; });
    const native = crypto.subtle.digest.bind(crypto.subtle);
    crypto.subtle.digest = async (...args) => { if (++calls === 1) { started(); await barrier; } return native(...args); };
    let checked;
    try {
      const inspecting = adapter.inspect(source, now); await ready;
      source[0].bytes.fill(0); source[1].bytes.fill(0); source[0].links[0] = 'changed'; source[0].meta.id = 'changed';
      resume(); checked = await inspecting;
    } finally { resume(); crypto.subtle.digest = native; }
    const normal = await adapter.inspect(records, now), preserved = before === JSON.stringify(records);
    for (const record of records) record.bytes.fill(0);
    return { checked, normal, preserved, sourceStayedChanged: source.every(r => r.bytes.every(n => n === 0)) && source[0].links[0] === 'changed' };
  }, { text: preimage(fixture.commands[0]), ticketHex: fixture.ticket, now: fixture.now });
  expect(result).toEqual({ checked: expected(fixture.now), normal: expected(fixture.now), preserved: true, sourceStayedChanged: true });
});

test('geldig admissionpakket en correct herstelmiddel geven zonder lease geen AccessVault-toegang', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url), saved = await save(page);
  const result = await page.evaluate(async ({ scope, recovery, now }) => {
    const store = await VaultStore.open(scope), before = JSON.stringify(await store.readEncrypted()), restored = await store.restore({ recovery });
    const adapter = await AdmissionPackage.createEntity(ADMISSION_TRUST, ADMISSION_CONTEXT), checked = await adapter.inspect(restored.records, now);
    for (const record of restored.records) record.bytes.fill(0);
    const runtime = await AccessVault.open(LEASE_TRUST, { ...scope, scope_version: 1 },
      { wall: () => now, mono: () => 0, clear: () => {}, report: () => {}, broadcast: false });
    const unlock = await runtime.unlock({ recovery }).then(() => 'opened', error => error.name);
    const read = await runtime.read(checked.operation).then(() => 'released', error => error.name);
    runtime.close(); const unchanged = before === JSON.stringify(await store.readEncrypted()); store.close(); return { checked, unlock, read, unchanged };
  }, { scope, recovery: saved.recovery, now: fixture.now });
  expect(result).toEqual({ checked: expected(fixture.now), unlock: 'RuntimeAccessError', read: 'RuntimeAccessError', unchanged: true });
});
