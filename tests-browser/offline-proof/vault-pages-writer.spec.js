const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const { test, expect, prepare, closeProcess, SCOPE } = require('./harness');
const selection = { scope: { tenant: 'tenant-a', actor: 'actor-a', workspace: 'workspace-a' }, collection: '00000000-0000-4000-8000-000000000209', generation: 1 };
test.use({ assets: Object.fromEntries(['vault-crypto', 'vault-pages', 'vault-pages-writer', 'pages-fixture'].map(name =>
  ['/' + name + '.js', readFileSync(join(__dirname, name + '.js'), 'utf8')])) });
async function setup(h) {
  const browser = await h.open(), page = await prepare(browser, h.url);
  const key = await page.evaluate(async scope => {
    const made = await VaultCrypto.create(scope, 'Een afzonderlijke proefzin voor streaming schrijvers'); made.session.lock();
    return { header: made.header, credential: { recovery: made.recovery } };
  }, selection.scope);
  return { browser, page, key };
}
async function build(page, key, generation, mode = 'ok') {
  return page.evaluate(async ({ selection, key, generation, mode }) => {
    const selected = { ...selection, generation }, store = await PagesFixture.open(selected), abort = new AbortController();
    const native = crypto.subtle.encrypt.bind(crypto.subtle), nativeDigest = crypto.subtle.digest.bind(crypto.subtle); let unchanged = true, seen, own, wiped = true, ownWiped = true, result, error;
    crypto.subtle.digest = async (...args) => { if (args[1] instanceof Uint8Array && args[1].byteLength === 40960) { if (own && !own.every(v => v === 0)) ownWiped = false; own = args[1]; } return nativeDigest(...args); };
    crypto.subtle.encrypt = async (...args) => { if (seen && !seen.every(v => v === 0)) wiped = false; seen = args[2]; const raw = await native(...args); if (mode === 'abort') abort.abort(); return raw; };
    async function* records() {
      for (let i = 0; i < (mode === 'early' ? 2 : 257); i++) {
        if (mode === 'producer' && i === 256) throw new Error('Producent viel weg na eerste leaf');
        const bytes = new Uint8Array(mode === 'oversized' ? 1048577 : 40960).fill((generation + i) % 251 + 1);
        try { yield bytes; unchanged &&= bytes.every(v => v === (generation + i) % 251 + 1); } finally { bytes.fill(0); }
      }
    }
    const append = async (...args) => {
      const revision = await store.append(...args);
      if (mode === 'after-root' && args[0] === 'root') {
        const row = await store.source.get('record', 0, revision); await store.put('record', 0, row);
      }
      return revision;
    };
    try {
      try { result = await VaultPagesWriter.write({ source: store.source, append }, selected, key.header, key.credential,
        { recordCount: 257, byteCount: 10526720 + (mode === 'bytes' ? 1 : 0) }, records(), abort.signal); } catch (e) { error = e.name; }
      const counts = await store.source.count(), root = counts.count ? await store.source.get('root', 0, counts.revision) : null;
      return { result, error, unchanged, wiped: wiped && (!seen || seen.every(v => v === 0)), counts, hasRoot: root !== null, ownWiped: ownWiped && (!own || own.every(v => v === 0)) };
    } finally { crypto.subtle.encrypt = native; crypto.subtle.digest = nativeDigest; store.close(); }
  }, { selection, key, generation, mode });
}
test('twee volledige cryptogeneraties blijven koud leesbaar; mislukte derde kandidaat laat beide intact', async ({ harness: h }) => {
  test.setTimeout(120_000); const { browser, page, key } = await setup(h);
  const first = await build(page, key, 1), second = await build(page, key, 2), failed = await build(page, key, 3, 'producer');
  for (const [index, value] of [first, second].entries()) expect(value).toMatchObject({ error: undefined, unchanged: true, wiped: true, ownWiped: true,
    counts: { revision: 260, count: 260 }, hasRoot: true, result: { generation: index + 1, revision: 260, recordCount: 257, byteCount: 10526720 } });
  expect(first.result.rootHash).not.toBe(second.result.rootHash);
  expect(failed).toMatchObject({ error: 'PagesWriterError', result: undefined, counts: { revision: 257, count: 257 }, hasRoot: false, unchanged: true, wiped: true, ownWiped: true });
  await closeProcess(browser); await h.stop(); const requests = h.requests.length;
  const cold = await (await h.open('prepared', true)).newPage(); await cold.goto(h.url + '/orders' + SCOPE);
  const restored = await cold.evaluate(async ({ selection, key }) => {
    const results = [];
    for (const generation of [1, 2, 3]) {
      const selected = { ...selection, generation }, store = await PagesFixture.open(selected);
      try { results.push(await VaultPages.verify(store.source, selected, key.credential)); } catch (e) { results.push({ error: e.name }); } finally { store.close(); }
    }
    return results;
  }, { selection, key });
  expect(restored).toEqual([first.result, second.result, { error: 'PagesError' }]); expect(h.requests).toHaveLength(requests);
  console.info('PAGED WRITER EVIDENCE ' + JSON.stringify({ generations: restored.slice(0, 2), failed: failed.counts, cold: true }));
});
for (const mode of ['early', 'bytes', 'oversized', 'abort', 'after-root']) test(`${mode} geeft geen volledige schrijfbevestiging`, async ({ harness: h }) => {
  test.setTimeout(60_000); const { page, key } = await setup(h), result = await build(page, key, 1, mode);
  expect(result).toMatchObject({ error: 'PagesWriterError', result: undefined, unchanged: true, wiped: true, ownWiped: true, hasRoot: mode === 'after-root' });
  expect(result.counts).toEqual(mode === 'early' ? { revision: 2, count: 2 } : mode === 'bytes' ? { revision: 258, count: 258 } : mode === 'after-root' ? { revision: 261, count: 260 } : { revision: 0, count: 0 });
});
test('twee schrijvers op dezelfde lege revision hebben exact één complete winnaar zonder mengen', async ({ harness: h }) => {
  test.setTimeout(60_000); const { page, key } = await setup(h);
  const actual = await page.evaluate(async ({ selection, key }) => {
    const store = await PagesFixture.open(selection); let arrivals = 0, release;
    const barrier = new Promise(resolve => { release = resolve; });
    const count = async () => { const value = await store.source.count(); if (++arrivals <= 2) { if (arrivals === 2) release(); await barrier; } return value; };
    const source = { count, get: store.source.get }, sink = { source, append: store.append };
    const run = async value => {
      async function* records() { for (let i = 0; i < 2; i++) yield new Uint8Array(16).fill(value); }
      try { return { value, result: await VaultPagesWriter.write(sink, selection, key.header, key.credential, { recordCount: 2, byteCount: 32 }, records()) }; }
      catch (e) { return { value, error: e.name }; }
    };
    try {
      const outcomes = await Promise.all([run(12), run(15)]), counts = await store.source.count(), session = await VaultCrypto.unwrap(key.header, selection.scope, key.credential), values = [];
      try { for (let i = 0; i < 2; i++) { const row = await store.source.get('record', i, counts.revision), bytes = await session.decrypt(row.envelope, row.envelope.meta); try { values.push([...bytes]); } finally { bytes.fill(0); } } } finally { session.lock(); }
      return { outcomes, counts, values };
    } finally { store.close(); }
  }, { selection, key });
  const winners = actual.outcomes.filter(x => x.result); expect(winners).toHaveLength(1);
  expect(actual.outcomes.filter(x => x.error).map(x => x.error)).toEqual(['PagesWriterError']); expect(actual.counts).toEqual({ revision: 4, count: 4 });
  expect(actual.values).toEqual([new Array(16).fill(winners[0].value), new Array(16).fill(winners[0].value)]);
});
test('late abort rolt append en revision samen terug; typed-array-schaduwen veranderen oorspronkelijke bytes niet', async ({ harness: h }) => {
  test.setTimeout(60_000); const { page, key } = await setup(h);
  const actual = await page.evaluate(async ({ selection, key }) => {
    const store = await PagesFixture.open(selection), add = IDBObjectStore.prototype.add; let calls = 0, getters = 0;
    IDBObjectStore.prototype.add = function(...args) { const r = add.apply(this, args); if (this.transaction.db.name === 'offline-pages-proof-v1' && this.name === 'rows') r.addEventListener('success', () => { calls++; this.transaction.abort(); }, { once: true }); return r; };
    async function* records() {
      const bytes = new Uint8Array(new ArrayBuffer(30), 7, 16).fill(19);
      for (const name of ['length', 'byteLength', 'byteOffset', 'buffer']) Object.defineProperty(bytes, name, { get() { getters++; throw new Error('Schaduwget mag niet gebruikt worden'); } });
      yield bytes;
    }
    try {
      let error; try { await VaultPagesWriter.write({ source: store.source, append: store.append }, selection, key.header, key.credential, { recordCount: 1, byteCount: 16 }, records()); } catch (e) { error = e.name; }
      IDBObjectStore.prototype.add = add; const before = await store.source.count();
      const result = await VaultPagesWriter.write({ source: store.source, append: store.append }, selection, key.header, key.credential, { recordCount: 1, byteCount: 16 }, records());
      const row = await store.source.get('record', 0, result.revision), session = await VaultCrypto.unwrap(key.header, selection.scope, key.credential);
      let values; try { const bytes = await session.decrypt(row.envelope, row.envelope.meta); try { values = [...bytes]; } finally { bytes.fill(0); } } finally { session.lock(); }
      return { error, calls, getters, before, result, values };
    } finally { IDBObjectStore.prototype.add = add; store.close(); }
  }, { selection, key });
  expect(actual.values).toEqual(new Array(16).fill(19)); expect(actual).toMatchObject({ error: 'PagesWriterError', calls: 1, getters: 0, before: { revision: 0, count: 0 }, result: { revision: 3, recordCount: 1, byteCount: 16 } });
});

test('verkeerd gekoppelde native generatie wordt vóór de eerste write geweigerd', async ({ harness: h }) => {
  const { page, key } = await setup(h);
  const result = await page.evaluate(async ({ selection, key }) => {
    const wrong = await PagesFixture.open({ ...selection, generation: 2 }), right = await PagesFixture.open(selection); let outcome;
    async function* records() { yield new Uint8Array(16).fill(19); }
    try {
      try { await VaultPagesWriter.write({ source: wrong.source, append: wrong.append }, selection, key.header, key.credential, { recordCount: 1, byteCount: 16 }, records()); outcome = 'released'; }
      catch (e) { outcome = e.name; }
      return { outcome, wrong: await wrong.source.count(), right: await right.source.count() };
    } finally { wrong.close(); right.close(); }
  }, { selection, key });
  expect(result).toEqual({ outcome: 'PagesWriterError', wrong: { revision: 0, count: 0 }, right: { revision: 0, count: 0 } });
});
test('abort tijdens hangende next sluit de sessie zonder op hangende return te wachten', async ({ harness: h }) => {
  test.setTimeout(30_000); const { page, key } = await setup(h);
  const result = await page.evaluate(async ({ selection, key }) => {
    const store = await PagesFixture.open(selection), api = VaultCrypto, abort = new AbortController();
    let session, nextCalls = 0, returns = 0, resolveNext, resolveReturn, notifyNext, notifyReturn;
    const pendingNext = new Promise(resolve => { notifyNext = resolve; }), pendingReturn = new Promise(resolve => { notifyReturn = resolve; });
    globalThis.VaultCrypto = { ...api, unwrap: async (...args) => { session = await api.unwrap(...args); return session; } };
    const records = { [Symbol.asyncIterator]: () => ({
      next: () => ++nextCalls === 1 ? Promise.resolve({ done: false, value: new Uint8Array(16).fill(19) }) : new Promise(resolve => { resolveNext = resolve; notifyNext(); }),
      return: () => new Promise(resolve => { returns++; resolveReturn = resolve; notifyReturn(); }),
    }) };
    const writing = VaultPagesWriter.write({ source: store.source, append: store.append }, selection, key.header, key.credential, { recordCount: 2, byteCount: 32 }, records, abort.signal).then(() => 'released', e => e.name);
    let timer;
    try {
      await pendingNext; abort.abort();
      const outcome = await Promise.race([writing, new Promise(resolve => { timer = setTimeout(() => resolve('timed-out'), 500); })]);
      let locked = false; try { session.header(); } catch (e) { locked = e.name === 'VaultError'; }
      const observed = { outcome, locked, returns, nextCalls, counts: await store.source.count() };
      resolveNext({ done: true, value: undefined }); await pendingReturn; resolveReturn({ done: true, value: undefined }); await writing;
      return observed;
    } finally { clearTimeout(timer); globalThis.VaultCrypto = api; store.close(); }
  }, { selection, key });
  expect(result).toEqual({ outcome: 'PagesWriterError', locked: true, returns: 1, nextCalls: 2, counts: { revision: 1, count: 1 } });
});

test('invoer en sinkfuncties blijven vast; caller-mutatie tijdens encryptie wijzigt de huidige kopie niet', async ({ harness: h }) => {
  test.setTimeout(30_000); const { page, key } = await setup(h);
  const actual = await page.evaluate(async ({ selection, key }) => {
    const store = await PagesFixture.open(selection), selected = structuredClone(selection), header = structuredClone(key.header), credential = structuredClone(key.credential);
    const inventory = { recordCount: 1, byteCount: 16 }, caller = new Uint8Array(16).fill(19), native = crypto.subtle.encrypt.bind(crypto.subtle);
    let releaseCount, releaseEncrypt, notify; const countGate = new Promise(resolve => { releaseCount = resolve; }), encryptGate = new Promise(resolve => { releaseEncrypt = resolve; }), entered = new Promise(resolve => { notify = resolve; });
    const source = { get: store.source.get, count: async () => { await countGate; return store.source.count(); } }, sink = { source, append: store.append };
    crypto.subtle.encrypt = async (...args) => { notify(); await encryptGate; return native(...args); };
    async function* records() { yield caller; }
    const writing = VaultPagesWriter.write(sink, selected, header, credential, inventory, records());
    selected.scope.actor = 'other'; header.salt = '0'.repeat(32); credential.recovery = '0'.repeat(64); inventory.recordCount = 2;
    source.get = sink.append = () => { throw new Error('Nieuwe sinkfunctie mag niet worden gebruikt'); };
    try {
      releaseCount(); await Promise.race([entered, writing.then(() => { throw new Error('Geen encryptiebarrière'); })]); caller.fill(99); releaseEncrypt();
      const result = await writing, row = await store.source.get('record', 0, result.revision), session = await VaultCrypto.unwrap(key.header, selection.scope, key.credential);
      let values; try { const bytes = await session.decrypt(row.envelope, row.envelope.meta); try { values = [...bytes]; } finally { bytes.fill(0); } } finally { session.lock(); }
      return { result, values, caller: [...caller] };
    } finally { releaseCount(); releaseEncrypt(); crypto.subtle.encrypt = native; store.close(); }
  }, { selection, key });
  expect(actual.result).toMatchObject({ generation: 1, recordCount: 1, byteCount: 16, revision: 3 });
  expect(actual.values).toEqual(new Array(16).fill(19)); expect(actual.caller).toEqual(new Array(16).fill(99));
});
