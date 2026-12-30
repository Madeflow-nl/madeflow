const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const { test: base, expect, prepare, closeProcess, SCOPE } = require('./harness');
const { readSignedServer } = require('./pg-oracle');
const { rows } = require('./volume-fixture');
const scope = { tenant: 'tenant-a', actor: 'actor-a', workspace: 'workspace-a' };
const phrase = 'Zelfstandige proefzin voor oorspronkelijke lokale opdrachten';
let fixture, binding;
const test = base.extend({ assets: async ({}, use) => use(Object.fromEntries([
  ...['vault-crypto', 'vault-package', 'vault-store', 'entity-command', 'entity-ack', 'entity-chain', 'command-admission',
    'admission-package', 'work-profile', 'vault-pages', 'vault-pages-writer', 'pages-fixture', 'domain-batches'].map(n => ['/' + n + '.js', readFileSync(join(__dirname, n + '.js'), 'utf8')]),
  ['/work-context.js', 'globalThis.WORK_TRUST=' + JSON.stringify({ ack: fixture.trust, admission: fixture.admission_trust }) + ';globalThis.WORK_BINDING=' + JSON.stringify(binding) + ';'],
])) });
test.beforeAll(async () => { test.setTimeout(1_800_000); fixture = (await readSignedServer()).entity; binding = { vaultScope: scope, commandContext: fixture.context }; });
async function seed(page) {
  return page.evaluate(async ({ fixture, scope, phrase }) => {
    const chain = await EntityChain.open(WORK_BINDING.commandContext, WORK_TRUST.ack);
    try {
      for (const c of fixture.commands) { await chain.start(c); await chain.markSent(c.operation); }
      await chain.stageAck(fixture.commands[1].operation, fixture.envelopes[1]);
      await chain.accept(fixture.commands[0].operation, fixture.envelopes[0]);
      const snapshots = []; for (const c of fixture.commands) snapshots.push(await chain.inspect(c.client_uuid));
      const raw = value => Uint8Array.from(value.match(/../g), h => parseInt(h, 16));
      const profile = await WorkProfile.create(WORK_TRUST, WORK_BINDING), made = await VaultCrypto.create(scope, phrase);
      let records = [], store;
      try {
        records = await profile.records(snapshots, fixture.command_hex.map(raw), raw(fixture.ticket), fixture.envelopes.map(raw), fixture.now);
        store = await VaultStore.open(scope);
        const archive = await VaultPackage.seal(made.session, made.header, records);
        await store.saveInitial(archive, { recovery: made.recovery });
        return { snapshots, credential: { recovery: made.recovery }, header: made.header, saved: JSON.stringify(await store.readEncrypted()) };
      } finally { for (const r of records) r.bytes.fill(0); made.session.lock(); store?.close(); }
    } finally { chain.close(); }
  }, { fixture, scope, phrase });
}

test('oorspronkelijk lokaal werk blijft exact behouden naast twee basisversies en na koude offline herstart', async ({ harness: h }) => {
  test.setTimeout(180_000); const warm = await h.open(), page = await prepare(warm, h.url), saved = await seed(page);
  const bases = await page.evaluate(async ({ saved, values }) => {
    const collection = '00000000-0000-4000-8000-000000000394', result = [], store = await VaultStore.open(WORK_BINDING.vaultScope);
    try {
      for (const [index, rows] of values.entries()) {
        const selected = { scope: WORK_BINDING.vaultScope, collection, generation: index + 1 }, source = await PagesFixture.open(selected);
        try {
          const plan = await DomainBatches.plan(selected, { rowCount: rows.length, documentCount: 17 }, () => rows.values());
          result.push(await VaultPagesWriter.write({ source: source.source, append: source.append }, selected, saved.header, saved.credential, plan.inventory, DomainBatches.records(plan, () => rows.values())));
          if (JSON.stringify(await store.readEncrypted()) !== saved.saved) throw new Error('Werk gewijzigd tijdens basisvoorbereiding');
        } finally { source.close(); }
      }
      return result;
    } finally { store.close(); }
  }, { saved, values: [1, 2].map(g => [...rows('S', scope.tenant, g)]) });
  expect(bases.map(b => b.recordCount)).toEqual([3, 3]);
  await closeProcess(warm); await h.stop(); const requests = h.requests.length;
  const pageCold = await (await h.open('prepared', true)).newPage(); await pageCold.goto(h.url + '/orders' + SCOPE);
  const cold = await pageCold.evaluate(async ({ credential, now }) => {
    const store = await VaultStore.open(WORK_BINDING.vaultScope), before = JSON.stringify(await store.readEncrypted());
    const restored = await store.restore(credential), adapter = await WorkProfile.create(WORK_TRUST, WORK_BINDING);
    try {
      const bytes = restored.records.map(r => [...r.bytes].map(v => v.toString(16).padStart(2, '0')).join(''));
      const checked = await adapter.inspect(restored.records, now), expired = await adapter.inspect(restored.records, checked.admissions[0].status.expiresAt);
      const summaries = [];
      for (const generation of [1, 2]) {
        const selected = { scope: WORK_BINDING.vaultScope, collection: '00000000-0000-4000-8000-000000000394', generation }, s = await PagesFixture.open(selected);
        try { summaries.push(await VaultPages.verify(s.source, selected, credential)); } finally { s.close(); }
      }
      return { bytes, checked, expired, summaries, saved: JSON.stringify(await store.readEncrypted()), unchanged: before === JSON.stringify(await store.readEncrypted()) };
    } finally { for (const r of restored.records) r.bytes.fill(0); store.close(); }
  }, { credential: saved.credential, now: fixture.now });
  expect(cold.bytes.slice(0, 5)).toEqual([...fixture.command_hex, fixture.ticket, ...fixture.envelopes]);
  expect(cold.checked.snapshots).toEqual(saved.snapshots); expect(cold.expired.snapshots).toEqual(saved.snapshots);
  expect(cold.checked.binding).toEqual(binding); expect(cold.summaries).toEqual(bases); expect(cold.saved).toBe(saved.saved); expect(cold.unchanged).toBe(true);
  expect(cold.checked.admissions.every(a => a.status.firstSubmissionAllowed)).toBe(true);
  expect(cold.expired.admissions.every(a => a.status.firstSubmissionAllowed === false && a.status.remainingMs === 0)).toBe(true);
  expect(cold.checked.snapshots.map(s => s.identity.state)).toEqual(['confirmed', 'pending']);
  expect(h.requests).toHaveLength(requests);
  console.info('WORK PROFILE COLD EVIDENCE ' + JSON.stringify({ originalBytes: 5, encryptedRecords: 6, bases: bases.map(b => b.recordCount), cold: true, requests: 0,
    customer: 'confirmed', order: 'pending', originalGeneration: fixture.context.generation, activation: false, expiredBytesRetained: true }));
});

test('geldig opnieuw versleutelde verkeerde werkrelaties worden afgewezen zonder opslagwijziging', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url), saved = await seed(page);
  const result = await page.evaluate(async ({ saved, now, phrase }) => {
    const store = await VaultStore.open(WORK_BINDING.vaultScope), restored = await store.restore(saved.credential);
    const profile = await WorkProfile.create(WORK_TRUST, WORK_BINDING), made = await VaultCrypto.create(WORK_BINDING.vaultScope, phrase);
    const prefix = 'entity-work-profile-v1\n', canon = v => v === null || typeof v !== 'object' ? JSON.stringify(v) : Array.isArray(v) ? '[' + v.map(canon).join(',') + ']' : '{' + Object.keys(v).sort().map(k => JSON.stringify(k) + ':' + canon(v[k])).join(',') + '}';
    const changeProfile = change => r => { const v = JSON.parse(new TextDecoder().decode(r[5].bytes).slice(prefix.length)); change(v); r[5].bytes.fill(0); r[5].bytes = new TextEncoder().encode(prefix + canon(v)); };
    const cases = [changeProfile(v => { v.binding.vaultScope.actor = 'actor-b'; }), changeProfile(v => { v.binding.commandContext.generation++; }),
      changeProfile(v => { v.snapshots[1].identity.state = 'confirmed'; }), changeProfile(v => { v.snapshots[0].mapping.server_id = '999'; }),
      changeProfile(v => { v.snapshots[1].transport.receivedAck = null; }), changeProfile(v => { v.snapshots.reverse(); }),
      r => { [r[3].bytes, r[4].bytes] = [r[4].bytes, r[3].bytes]; }, r => { r[1].links = [r[0].meta.id]; },
      r => { r[5].links.reverse(); }, r => { const id = r[0].meta.id; r[0].bytes.fill(0); r.splice(0, 1); for (const x of r) x.links = x.links.filter(v => v !== id); },
      r => { const b = new TextEncoder().encode(new TextDecoder().decode(r[5].bytes) + ' '); r[5].bytes.fill(0); r[5].bytes = b; },
      changeProfile(v => { v.extra = true; })];
    let opened = 0; const errors = [];
    try {
      for (const mutate of cases) {
        const candidate = structuredClone(restored.records); let decrypted;
        try {
          mutate(candidate); const archive = await VaultPackage.seal(made.session, made.header, candidate);
          decrypted = await VaultPackage.restore(archive, WORK_BINDING.vaultScope, { recovery: made.recovery }); opened++;
          try { await profile.inspect(decrypted.records, now); errors.push('accepted'); } catch (e) { errors.push(e.name); }
        } finally { for (const r of [...candidate, ...(decrypted?.records || [])]) r.bytes.fill(0); }
      }
      const foreign = structuredClone(WORK_BINDING); foreign.vaultScope.tenant = 'tenant-b';
      try { await WorkProfile.create(WORK_TRUST, foreign); errors.push('accepted'); } catch (e) { errors.push(e.name); }
      return { errors, opened, unchanged: JSON.stringify(await store.readEncrypted()) === saved.saved };
    } finally { for (const r of restored.records) r.bytes.fill(0); made.session.lock(); store?.close(); }
  }, { saved, now: fixture.now, phrase });
  expect(result).toEqual({ errors: Array(13).fill('WorkProfileError'), opened: 12, unchanged: true });
});

test('eigen snapshots bewaren bytes en pendingtoestand bij callermutatie zonder getters uit te voeren', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url), saved = await seed(page);
  const result = await page.evaluate(async ({ fixture, saved }) => {
    const raw = value => Uint8Array.from(value.match(/../g), h => parseInt(h, 16)), adapter = await WorkProfile.create(WORK_TRUST, WORK_BINDING);
    const commands = fixture.command_hex.map(raw), acks = fixture.envelopes.map(raw), ticket = raw(fixture.ticket), snapshots = structuredClone(saved.snapshots);
    const creating = adapter.records(snapshots, commands, ticket, acks, fixture.now);
    for (const b of [...commands, ...acks, ticket]) b.fill(0); snapshots[1].identity.state = 'confirmed';
    const records = await creating, source = structuredClone(records); let started, resume, calls = 0;
    const ready = new Promise(r => { started = r; }), barrier = new Promise(r => { resume = r; }), native = crypto.subtle.digest.bind(crypto.subtle);
    crypto.subtle.digest = async (...args) => { if (++calls === 1) { started(); await barrier; } return native(...args); };
    try {
      const inspecting = adapter.inspect(source, fixture.now); await ready;
      for (const r of source) r.bytes.fill(0); source[5].links = []; resume(); const checked = await inspecting;
      let getters = 0, error; const bad = structuredClone(saved.snapshots);
      Object.defineProperty(bad[1].identity, 'state', { get() { getters++; return 'pending'; } });
      try { await adapter.records(bad, fixture.command_hex.map(raw), raw(fixture.ticket), fixture.envelopes.map(raw), fixture.now); } catch (e) { error = e.name; }
      return { checked: checked.snapshots, callerStillChanged: source.every(r => r.bytes.every(b => b === 0)), getters, error,
        originals: records.slice(0, 5).map(r => [...r.bytes].map(v => v.toString(16).padStart(2, '0')).join('')) };
    } finally { resume(); crypto.subtle.digest = native; for (const r of [...records, ...source]) r.bytes.fill(0); }
  }, { fixture, saved });
  expect(result).toEqual({ checked: saved.snapshots, callerStillChanged: true, getters: 0, error: 'WorkProfileError', originals: [...fixture.command_hex, fixture.ticket, ...fixture.envelopes] });
});
