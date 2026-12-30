const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const { test: base, expect, prepare, closeProcess, SCOPE } = require('./harness');
const { readSignedServer } = require('./pg-oracle');
const scope = { tenant: 'tenant-a', actor: 'actor-a', workspace: 'workspace-a' };
const ids = [101, 102, 103].map(n => '00000000-0000-4000-8000-' + String(n).padStart(12, '0'));
const phrase = 'Afzonderlijke herstelzin voor lokale opvolgende aantallen';
let fixture, binding;
const test = base.extend({ assets: async ({}, use) => use(Object.fromEntries([
  ...['vault-crypto', 'vault-package', 'vault-store', 'command-ack', 'operation-chain', 'command-admission', 'admission-package', 'work-profile']
    .map(n => ['/' + n + '.js', readFileSync(join(__dirname, n + '.js'), 'utf8')]),
  ['/scalar-work-context.js', 'globalThis.WORK_TRUST=' + JSON.stringify({ ack: fixture.trust, admission: fixture.admission_trust }) + ';globalThis.WORK_BINDING=' + JSON.stringify(binding) + ';'],
])) });
test.beforeAll(async () => { test.setTimeout(1_800_000); fixture = (await readSignedServer()).chain; binding = { vaultScope: scope, commandContext: fixture.context }; });
async function seed(page) {
  return page.evaluate(async ({ fixture, ids, phrase }) => {
    const chain = await OperationChain.open(WORK_BINDING.commandContext, WORK_TRUST.ack);
    const raw = value => Uint8Array.from(value.match(/../g), h => parseInt(h, 16));
    try {
      const [a, b] = fixture.commands;
      await chain.start(a, 10, ids[0]); await chain.markSent(a.operation); await chain.append(a.object_id, 1, ids[1], 15);
      await chain.accept(a.operation, JSON.parse(new TextDecoder().decode(raw(fixture.envelopes[0]))));
      await chain.prepare(a.object_id, 3, ids[1], b.operation); await chain.markSent(b.operation); await chain.append(a.object_id, 4, ids[2], 18);
      const snapshot = await chain.inspect(a.object_id), source = structuredClone(snapshot);
      const adapter = await WorkProfile.createScalar(WORK_TRUST, WORK_BINDING), made = await VaultCrypto.create(WORK_BINDING.vaultScope, phrase);
      let records = [], store;
      try {
        const commands = fixture.command_hex.map(raw), ticket = raw(fixture.ticket), acks = fixture.envelopes.map(raw);
        const creating = adapter.records(source, commands, ticket, acks, fixture.now);
        source.chain.intents[2].value = 99; for (const b of [...commands, ticket, ...acks]) b.fill(0);
        records = await creating; store = await VaultStore.open(WORK_BINDING.vaultScope);
        await store.saveInitial(await VaultPackage.seal(made.session, made.header, records), { recovery: made.recovery });
        return { snapshot, credential: { recovery: made.recovery }, saved: JSON.stringify(await store.readEncrypted()) };
      } finally { for (const r of records) r.bytes.fill(0); made.session.lock(); store?.close(); }
    } finally { chain.close(); }
  }, { fixture, ids, phrase });
}

test('A12 bevestigd, B15 verzonden en nieuwere18 blijven met originele scalarbewijzen koud behouden', async ({ harness: h }) => {
  const warm = await h.open(), page = await prepare(warm, h.url), saved = await seed(page);
  expect(saved.snapshot.chain.base).toEqual({ revision: 1, value: 12 }); expect(saved.snapshot.visible).toBe(18);
  await closeProcess(warm); await h.stop(); const requests = h.requests.length;
  const cold = await (await h.open('prepared', true)).newPage(); await cold.goto(h.url + '/orders' + SCOPE);
  const result = await cold.evaluate(async ({ credential, now }) => {
    const store = await VaultStore.open(WORK_BINDING.vaultScope), restored = await store.restore(credential);
    try {
      const adapter = await WorkProfile.createScalar(WORK_TRUST, WORK_BINDING), raw = JSON.stringify(restored.records);
      const checked = await adapter.inspect(restored.records, now), expired = await adapter.inspect(restored.records, checked.admissions[0].status.expiresAt);
      const originalBytes = restored.records.slice(0, 5).map(r => [...r.bytes].map(v => v.toString(16).padStart(2, '0')).join(''));
      return { checked, expired, originalBytes, untouched: JSON.stringify(restored.records) === raw,
        saved: JSON.stringify(await store.readEncrypted()), entityModuleAbsent: typeof EntityAck === 'undefined' };
    } finally { for (const r of restored.records) r.bytes.fill(0); store.close(); }
  }, { credential: saved.credential, now: fixture.now });
  expect(result.checked.snapshots).toEqual(saved.snapshot); expect(result.expired.snapshots).toEqual(saved.snapshot);
  expect(result.checked.binding).toEqual(binding); expect(result.originalBytes).toEqual([...fixture.command_hex, fixture.ticket, ...fixture.envelopes]);
  expect(result.saved).toBe(saved.saved); expect(result.untouched).toBe(true); expect(result.entityModuleAbsent).toBe(true);
  expect(result.checked.admissions.every(a => a.status.firstSubmissionAllowed)).toBe(true);
  expect(result.expired.admissions.every(a => a.status.firstSubmissionAllowed === false && a.status.remainingMs === 0)).toBe(true);
  expect(result.checked.snapshots.chain.intents.map(i => [i.value, i.state])).toEqual([[12, 'acknowledged'], [15, 'pending'], [18, 'pending']]);
  expect(result.checked.snapshots.chain.intents[2].operation).toBeNull(); expect(h.requests).toHaveLength(requests);
  console.info('SCALAR WORK COLD EVIDENCE ' + JSON.stringify({ originalBytes: 5, encryptedRecords: 6, cold: true, requests: 0, base: 12, visible: 18,
    intents: ['acknowledged', 'pending', 'pending'], generatedNewCommand: false, originalGeneration: fixture.context.generation, expiredBytesRetained: true }));
});

test('geldig opnieuw verzegelde verkeerde scalarrelaties of voortijdige bevestiging wijzigen bestaande kluis niet', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url), saved = await seed(page);
  const result = await page.evaluate(async ({ saved, now, phrase }) => {
    const store = await VaultStore.open(WORK_BINDING.vaultScope), restored = await store.restore(saved.credential);
    const made = await VaultCrypto.create(WORK_BINDING.vaultScope, phrase);
    try {
      const adapter = await WorkProfile.createScalar(WORK_TRUST, WORK_BINDING), prefix = 'scalar-work-profile-v1\n';
      const canon = v => v === null || typeof v !== 'object' ? JSON.stringify(v) : Array.isArray(v) ? '[' + v.map(canon).join(',') + ']' : '{' + Object.keys(v).sort().map(k => JSON.stringify(k) + ':' + canon(v[k])).join(',') + '}';
      const changeProfile = change => r => {
        const profile = JSON.parse(new TextDecoder().decode(r[5].bytes).slice(prefix.length)); change(profile);
        r[5].bytes.fill(0); r[5].bytes = new TextEncoder().encode(prefix + canon(profile));
      };
      const mutations = [changeProfile(v => { v.snapshots.chain.intents[1].state = 'acknowledged'; }),
        changeProfile(v => { v.snapshots.chain.intents[2].predecessor = v.snapshots.chain.intents[0].id; }),
        changeProfile(v => { v.snapshots.chain.intents[2].operation = v.snapshots.chain.intents[1].operation; }),
        changeProfile(v => { v.snapshots.chain.base = { revision: 2, value: 15 }; }),
        changeProfile(v => { v.snapshots.visible = 17; }), changeProfile(v => { v.snapshots.chain.localRevision = 4; }),
        changeProfile(v => { v.snapshots.transports[1].ack = v.snapshots.transports[0].ack; }),
        changeProfile(v => { v.snapshots.chain.intents[2].id = v.snapshots.chain.intents[1].id; }),
        changeProfile(v => { v.snapshots.chain.deleted = true; }), changeProfile(v => { v.binding.commandContext.generation++; }),
        changeProfile(v => { v.schema = 'entity-work-profile-v1'; }),
        r => { [r[3].bytes, r[4].bytes] = [r[4].bytes, r[3].bytes]; }, r => { r[1].links = [r[0].meta.id]; },
        r => { const b = new TextEncoder().encode(new TextDecoder().decode(r[3].bytes) + ' '); r[3].bytes.fill(0); r[3].bytes = b; }];
      const errors = []; let decryptedCount = 0;
      for (const change of mutations) {
        const candidate = structuredClone(restored.records); let decrypted;
        try {
          change(candidate); const archive = await VaultPackage.seal(made.session, made.header, candidate);
          decrypted = await VaultPackage.restore(archive, WORK_BINDING.vaultScope, { recovery: made.recovery }); decryptedCount++;
          try { await adapter.inspect(decrypted.records, now); errors.push('accepted'); } catch (e) { errors.push(e.name); }
        } finally { for (const r of [...candidate, ...(decrypted?.records || [])]) r.bytes.fill(0); }
      }
      return { errors, decryptedCount, saved: JSON.stringify(await store.readEncrypted()), checked: (await adapter.inspect(restored.records, now)).snapshots };
    } finally { for (const r of restored.records) r.bytes.fill(0); made.session.lock(); store.close(); }
  }, { saved, now: fixture.now, phrase });
  expect(result.errors).toEqual(Array(14).fill('WorkProfileError')); expect(result.decryptedCount).toBe(14);
  expect(result.saved).toBe(saved.saved); expect(result.checked).toEqual(saved.snapshot);
});
