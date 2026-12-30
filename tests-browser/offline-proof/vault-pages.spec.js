const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const { test, expect, prepare, closeProcess, SCOPE } = require('./harness');
const selection = { scope: { tenant: 'tenant-a', actor: 'actor-a', workspace: 'workspace-a' }, collection: '00000000-0000-4000-8000-000000000109', generation: 1 };
const phrase = 'Een afzonderlijke proefzin voor alle cryptopaginas';
test.use({ assets: Object.fromEntries(['vault-crypto', 'vault-pages', 'pages-fixture'].map(name =>
  ['/' + name + '.js', readFileSync(join(__dirname, name + '.js'), 'utf8')])) });
async function make(h) {
  const browser = await h.open(), page = await prepare(browser, h.url);
  const saved = await page.evaluate(({ selection, phrase }) => PagesFixture.create(selection, phrase), { selection, phrase });
  return { browser, page, saved };
}
test('257 cryptorecords worden koud volledig geverifieerd met één gewiste plaintextbuffer', async ({ harness: h }) => {
  test.setTimeout(120_000); const { browser, saved } = await make(h); await closeProcess(browser); await h.stop(); const requests = h.requests.length;
  const page = await (await h.open('prepared', true)).newPage(); await page.goto(h.url + '/orders' + SCOPE);
  const actual = await page.evaluate(async ({ selection, saved }) => {
    const store = await PagesFixture.open(selection), original = crypto.subtle.decrypt.bind(crypto.subtle);
    let previous, count = 0, wipedBeforeNext = true, result;
    crypto.subtle.decrypt = async (...args) => {
      if (previous && !previous.every(v => v === 0)) wipedBeforeNext = false;
      const bytes = await original(...args); previous = new Uint8Array(bytes); count++; return bytes;
    };
    try {
      result = await VaultPages.verify(store.source, selection, saved.credential);
      const audit = await store.audit(), before = await store.source.count();
      await store.put('control', 0, { plaintext: PagesFixture.canary }); const positive = await store.audit(); await store.put('control', 0, null);
      return { result, frozen: Object.isFrozen(result), count, wipedBeforeNext, lastWiped: previous.every(v => v === 0), audit, positive, before };
    } finally { crypto.subtle.decrypt = original; store.close(); }
  }, { selection, saved });
  expect(actual.result).toEqual({ collection: selection.collection, generation: 1, revision: 260, rootHash: saved.rootHash, recordCount: 257, byteCount: 10526720 });
  expect(actual).toMatchObject({ frozen: true, count: 260, wipedBeforeNext: true, lastWiped: true, audit: { rows: 260, hits: 0 }, positive: { rows: 261, hits: 1 }, before: { revision: 260, count: 260 } });
  expect(h.requests).toHaveLength(requests); console.info('PAGED VAULT EVIDENCE ' + JSON.stringify(actual));
});
test('ontbrekende, extra, verwisselde en geldig hertekende foutieve pagina geeft nooit een resultaat', async ({ harness: h }) => {
  test.setTimeout(180_000); const { page, saved } = await make(h);
  const modes = ['missing-record', 'missing-leaf-balanced', 'extra', 'corrupt', 'swapped', 'ordinal', 'size', 'digest', 'total', 'noncanonical', 'bom', 'duplicate-key', 'header-binding'];
  const actual = await page.evaluate(async ({ selection, saved, modes }) => {
    const store = await PagesFixture.open(selection), outcomes = [], native = crypto.subtle.decrypt.bind(crypto.subtle); let previous, wiped = true;
    crypto.subtle.decrypt = async (...args) => { if (previous && !previous.every(v => v === 0)) wiped = false; const raw = await native(...args); previous = new Uint8Array(raw); return raw; };
    try {
      for (const mode of modes) {
        const undo = await PagesFixture.fault(store, selection, saved.credential, mode);
        try { await VaultPages.verify(store.source, selection, saved.credential); outcomes.push('released'); }
        catch (e) { outcomes.push(e.name); } finally { await undo(); }
      }
      for (const expected of [{ ...selection, generation: 2 }, { ...selection, scope: { ...selection.scope, actor: 'other' } }, { ...selection, collection: '00000000-0000-4000-8000-000000000110' }]) {
        try { await VaultPages.verify(store.source, expected, saved.credential); outcomes.push('released'); } catch (e) { outcomes.push(e.name); }
      }
      const result = await VaultPages.verify(store.source, selection, saved.credential); return { outcomes, result, audit: await store.audit(), wiped: wiped && previous.every(v => v === 0) };
    } finally { crypto.subtle.decrypt = native; store.close(); }
  }, { selection, saved, modes });
  expect(actual.wiped).toBe(true); expect(actual.outcomes).toEqual(new Array(modes.length + 3).fill('PagesError'));
  expect(actual.result).toMatchObject({ rootHash: saved.rootHash, recordCount: 257, byteCount: 10526720 }); expect(actual.audit).toEqual({ rows: 260, hits: 0 });
});
test('laatste decrypt-abort en vervanging van een al gelezen rij met gelijk aantal blijven gesloten', async ({ harness: h }) => {
  test.setTimeout(120_000); const { page, saved } = await make(h);
  const actual = await page.evaluate(async ({ selection, saved }) => {
    const store = await PagesFixture.open(selection), original = crypto.subtle.decrypt.bind(crypto.subtle), outcomes = [];
    try {
      for (const mode of ['abort', 'replace', 'replace-early']) {
        const abort = new AbortController(), before = await store.source.count(), first = await store.source.get('record', 0, before.revision);
        let count = 0, previous, wiped = true, outcome;
        crypto.subtle.decrypt = async (...args) => {
          if (previous && !previous.every(v => v === 0)) wiped = false;
          const raw = await original(...args); previous = new Uint8Array(raw);
          if (++count === (mode === 'replace-early' ? 4 : 260)) {
            if (mode === 'abort') abort.abort();
            else await store.put('record', 0, { envelope: { ...first.envelope, ciphertext: (first.envelope.ciphertext[0] === '0' ? '1' : '0') + first.envelope.ciphertext.slice(1) } });
          }
          return raw;
        };
        try { await VaultPages.verify(store.source, selection, saved.credential, abort.signal); outcome = 'released'; } catch (e) { outcome = e.name; }
        crypto.subtle.decrypt = original; const after = await store.source.count();
        outcomes.push({ mode, outcome, count, wiped, lastWiped: previous.every(v => v === 0), sameCount: before.count === after.count, revisionDelta: after.revision - before.revision });
        if (mode !== 'abort') await store.put('record', 0, first);
      }
      return outcomes;
    } finally { crypto.subtle.decrypt = original; store.close(); }
  }, { selection, saved });
  expect(actual).toEqual(['abort', 'replace', 'replace-early'].map(mode => ({ mode, outcome: 'PagesError', count: mode === 'replace-early' ? 4 : 260, wiped: true, lastWiped: true, sameCount: true, revisionDelta: mode === 'abort' ? 0 : 1 })));
});
test('invoer en bronmethoden zijn vastgelegd vóór wachten; vooraf abort leest niets', async ({ harness: h }) => {
  test.setTimeout(120_000); const { page, saved } = await make(h);
  const actual = await page.evaluate(async ({ selection, saved }) => {
    const store = await PagesFixture.open(selection), expected = structuredClone(selection), credential = structuredClone(saved.credential);
    const source = { ...store.source }; let reads = 0;
    try {
      const checking = VaultPages.verify(source, expected, credential); expected.scope.actor = 'other'; credential.recovery = '0'.repeat(64);
      source.get = () => { throw new Error('Nieuwe methode mag niet gebruikt worden'); };
      const result = await checking, abort = new AbortController(); abort.abort(); let outcome;
      try { await VaultPages.verify({ count: () => { reads++; }, get: () => { reads++; } }, selection, saved.credential, abort.signal); outcome = 'released'; }
      catch (e) { outcome = e.name; }
      return { result, reads, outcome };
    } finally { store.close(); }
  }, { selection, saved });
  expect(actual.result).toMatchObject({ rootHash: saved.rootHash, recordCount: 257 }); expect(actual).toMatchObject({ reads: 0, outcome: 'PagesError' });
});

test('getters en buitensporig gedeelde invoer falen vóór bronlezing', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url);
  const result = await page.evaluate(async selection => {
    let reads = 0, getters = 0; const outcomes = [], source = { count: () => { reads++; }, get: () => { reads++; } }, credential = { recovery: '0'.repeat(64) };
    for (const mode of ['selection', 'credential', 'source', 'expanded']) {
      const expected = structuredClone(selection), key = { ...credential }, origin = { ...source };
      const target = mode === 'selection' ? expected.scope : mode === 'credential' ? key : origin;
      if (mode === 'expanded') expected.extra = Array(256).fill(Array(256).fill(Array(256).fill(0)));
      else Object.defineProperty(target, mode === 'selection' ? 'actor' : mode === 'credential' ? 'recovery' : 'count', { enumerable: true, get() { getters++; return null; } });
      try { await VaultPages.verify(origin, expected, key); outcomes.push('released'); } catch (e) { outcomes.push(e.name); }
    }
    return { reads, getters, outcomes };
  }, selection);
  expect(result).toEqual({ reads: 0, getters: 0, outcomes: new Array(4).fill('PagesError') });
});
