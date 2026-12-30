const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const { createHash } = require('node:crypto');
const { test, expect, prepare, closeProcess, SCOPE } = require('./harness');
const { png } = require('./document-fixture');
const scope = { tenant: 'tenant-a', actor: 'actor-a', workspace: 'workspace-a' };
const phrase = 'Een exacte proefzin voor volledig herstel';
const operation = 'b8fbec2e-3b3d-4c74-8114-4b25dd8946c6';
const document = png(1048613, 42), hash = bytes => createHash('sha256').update(bytes).digest('hex');
const plaintext = JSON.stringify({ operation, quantity: 12, note: 'ALLEEN-LOKAAL-GEHEIM', document: 'document-a' });
test.use({ assets: Object.fromEntries(['vault-crypto', 'vault-package'].map(name =>
  [`/${name}.js`, readFileSync(join(__dirname, `${name}.js`), 'utf8')])) });

async function fixture(page) {
  return page.evaluate(async ({ scope, phrase, operation, plaintext, base64 }) => {
    const made = await VaultCrypto.create(scope, phrase), all = Uint8Array.from(atob(base64), ch => ch.charCodeAt(0));
    const meta = (kind, id, index = 0, total = 1) => ({ kind, id, revision: 1, index, total, binding: null });
    const records = [{ meta: meta('operation', operation), bytes: new TextEncoder().encode(plaintext), links: ['document-a'] },
      ...[all.slice(0, 1048576), all.slice(1048576)].map((bytes, index) =>
        ({ meta: meta('blob', 'document-a', index, 2), bytes, links: [operation] }))];
    const archive = await VaultPackage.seal(made.session, made.header, records); made.session.lock();
    return { archive, recovery: made.recovery };
  }, { scope, phrase, operation, plaintext, base64: document.toString('base64') });
}

test('volledig pakket herstelt originele opdracht en echte PNG na koude offline start in tweede profiel', async ({ harness: h }, info) => {
  const source = await h.open('source'), page = await prepare(source, h.url), saved = await fixture(page);
  const target = await h.open('target'); await prepare(target, h.url); await closeProcess(target);
  const encoded = JSON.stringify(saved.archive);
  expect(encoded).not.toContain('ALLEEN-LOKAAL-GEHEIM'); expect(encoded).not.toContain(saved.recovery);
  await closeProcess(source); await h.stop();
  const cold = await (await h.open('target', true)).newPage(); await cold.goto(h.url + '/orders' + SCOPE);
  const actual = await cold.evaluate(async ({ saved, scope }) => {
    const restored = await VaultPackage.restore(saved.archive, scope, { recovery: saved.recovery });
    const blob = new Blob(restored.records.filter(r => r.meta.kind === 'blob').map(r => r.bytes), { type: 'image/png' });
    const bitmap = await createImageBitmap(blob), width = bitmap.width; bitmap.close();
    const digest = [...new Uint8Array(await crypto.subtle.digest('SHA-256', await blob.arrayBuffer()))]
      .map(v => v.toString(16).padStart(2, '0')).join('');
    return { operation: restored.records[0].meta.id, plaintext: new TextDecoder().decode(restored.records[0].bytes),
      links: restored.records.map(r => r.links), width, bytes: blob.size, digest };
  }, { saved, scope });
  expect(actual).toEqual({ operation, plaintext, links: [['document-a'], [operation], [operation]], width: 1,
    bytes: document.length, digest: hash(document) });
  console.info('VERIFIED PACKAGE', JSON.stringify({ engine: info.project.name, encryptedBytes: Buffer.byteLength(encoded),
    plaintextBytes: document.length + Buffer.byteLength(plaintext), records: 3, durableImport: false }));
});

test('beschadiging, ontbrekende delen en ongebruikte headerwrapper geven geen gedeeltelijk herstel', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url), saved = await fixture(page);
  const actual = await page.evaluate(async ({ saved, scope, phrase }) => {
    const before = JSON.stringify(saved), outcomes = [];
    const reject = async (archive, credential = { recovery: saved.recovery }, expectedScope = scope) => {
      try { await VaultPackage.restore(archive, expectedScope, credential); outcomes.push('released'); }
      catch (error) { outcomes.push(error.name); }
    };
    const flip = value => (value[0] === '0' ? '1' : '0') + value.slice(1);
    const mutations = [a => { a.records.pop(); }, a => { a.records.push(a.records[0]); },
      a => { a.records.reverse(); }, a => { a.records[2] = a.records[1]; },
      a => { a.records[0].ciphertext = flip(a.records[0].ciphertext); },
      a => { a.records[2].meta.index = 0; }, a => { a.manifest.ciphertext = flip(a.manifest.ciphertext); },
      a => { a.header.salt = flip(a.header.salt); }, a => { a.header.passphraseWrapper = flip(a.header.passphraseWrapper); },
      a => { a.version = 'future'; }, a => { a.extra = true; }];
    for (const mutation of mutations) { const copy = structuredClone(saved.archive); mutation(copy); await reject(copy); }
    const wrongRecoveryWrapper = structuredClone(saved.archive);
    wrongRecoveryWrapper.header.recoveryWrapper = flip(wrongRecoveryWrapper.header.recoveryWrapper);
    await reject(wrongRecoveryWrapper, { passphrase: phrase });
    await reject(saved.archive, { recovery: '0'.repeat(64) });
    await reject(saved.archive, { passphrase: phrase + ' ' });
    for (const key of ['tenant', 'actor', 'workspace']) await reject(saved.archive, undefined, { ...scope, [key]: 'other' });
    const valid = await VaultPackage.restore(saved.archive, scope, { passphrase: phrase });
    return { outcomes, unchanged: before === JSON.stringify(saved), count: valid.records.length };
  }, { saved, scope, phrase });
  expect(actual).toEqual({ outcomes: new Array(17).fill('PackageError'), unchanged: true, count: 3 });
});

test('ook geauthenticeerde onvolledige relaties en blobhashes falen voor vrijgave', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url), saved = await fixture(page);
  const actual = await page.evaluate(async ({ saved, scope }) => {
    const session = await VaultCrypto.unwrap(saved.archive.header, scope, { recovery: saved.recovery });
    const original = await session.decrypt(saved.archive.manifest, saved.archive.manifest.meta), outcomes = [];
    const canonical = value => JSON.stringify(value, function(key, v) {
      return v && typeof v === 'object' && !Array.isArray(v) ? Object.fromEntries(Object.keys(v).sort().map(k => [k, v[k]])) : v;
    });
    for (const change of [m => { m.records[0].links = ['missing']; }, m => { m.records[0].size++; },
      m => { m.blobs[0].sha256 = '0'.repeat(64); }, m => { m.records[0].sha256 = '0'.repeat(64); },
      m => { m.records[0].extra = true; }, m => { m.records[0].links.push(m.records[0].links[0]); }]) {
      const value = JSON.parse(new TextDecoder().decode(original)); change(value);
      const archive = structuredClone(saved.archive);
      archive.manifest = await session.encrypt(archive.manifest.meta, new TextEncoder().encode(canonical(value)));
      try { await VaultPackage.restore(archive, scope, { recovery: saved.recovery }); outcomes.push('released'); }
      catch (error) { outcomes.push(error.name); }
    }
    session.lock(); original.fill(0); return outcomes;
  }, { saved, scope });
  expect(actual).toEqual(new Array(6).fill('PackageError'));
});

test('afbreken tijdens laatste decrypt geeft geen plaintext vrij en bewaart de invoer', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url), saved = await fixture(page);
  const actual = await page.evaluate(async ({ saved, scope }) => {
    const original = crypto.subtle.decrypt.bind(crypto.subtle), abort = new AbortController(); let count = 0; const buffers = [];
    crypto.subtle.decrypt = async (...args) => { const result = await original(...args); buffers.push(new Uint8Array(result)); if (++count === 4) abort.abort(); return result; };
    const before = JSON.stringify(saved);
    const opening = VaultPackage.restore(saved.archive, scope, { recovery: saved.recovery }, abort.signal);
    let outcome; try { await opening; outcome = 'released'; } catch (error) { outcome = error.name; }
    crypto.subtle.decrypt = original;
    return { outcome, count, unchanged: before === JSON.stringify(saved), wiped: buffers.every(bytes => bytes.every(v => v === 0)) };
  }, { saved, scope });
  expect(actual).toEqual({ outcome: 'PackageError', count: 4, unchanged: true, wiped: true });
});

test('geldige crypto kan onvolledige blobgroepen en gewijzigde enveloppen niet verbergen', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url), saved = await fixture(page);
  const actual = await page.evaluate(async ({ saved, scope }) => {
    const session = await VaultCrypto.unwrap(saved.archive.header, scope, { recovery: saved.recovery });
    const raw = await session.decrypt(saved.archive.manifest, saved.archive.manifest.meta);
    const canonical = value => JSON.stringify(value, function(key, v) {
      return v && typeof v === 'object' && !Array.isArray(v) ? Object.fromEntries(Object.keys(v).sort().map(k => [k, v[k]])) : v;
    });
    const hashValue = async value => [...new Uint8Array(await crypto.subtle.digest('SHA-256', new TextEncoder().encode(canonical(value))))]
      .map(v => v.toString(16).padStart(2, '0')).join('');
    const outcomes = [];
    for (const mode of ['missing', 'duplicate', 'revision', 'total', 'links', 'operation', 'substitute', 'header-binding']) {
      const archive = structuredClone(saved.archive), manifest = JSON.parse(new TextDecoder().decode(raw));
      if (mode === 'missing') { archive.records.pop(); manifest.records.pop(); }
      if (mode === 'duplicate') { archive.records[2] = archive.records[1]; manifest.records[2] = manifest.records[1]; }
      if (mode === 'links') manifest.records[2].links = [];
      if (mode === 'operation') { archive.records.push(archive.records[0]); manifest.records.push(manifest.records[0]); }
      if (mode === 'revision' || mode === 'total') {
        const bytes = await session.decrypt(archive.records[2], archive.records[2].meta), meta = { ...archive.records[2].meta };
        meta[mode]++;
        archive.records[2] = await session.encrypt(meta, bytes); bytes.fill(0);
        manifest.records[2].meta = meta; manifest.records[2].envelopeHash = await hashValue(archive.records[2]);
      }
      if (mode === 'substitute') archive.records[0] = await session.encrypt(archive.records[0].meta, new Uint8Array([99]));
      if (mode === 'header-binding') {
        archive.header.salt = '0'.repeat(32);
        archive.manifest.meta.binding = await hashValue(archive.header);
      } else {
        archive.manifest = await session.encrypt(archive.manifest.meta, new TextEncoder().encode(canonical(manifest)));
      }
      try { await VaultPackage.restore(archive, scope, { recovery: saved.recovery }); outcomes.push('released'); }
      catch (error) { outcomes.push(error.name); }
    }
    raw.fill(0); session.lock(); return outcomes;
  }, { saved, scope });
  expect(actual).toEqual(new Array(8).fill('PackageError'));
});

test('eigenschapsvolgorde en mutatie bij de aanroeper veranderen de gecontroleerde kopie niet', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url), saved = await fixture(page);
  const actual = await page.evaluate(async ({ saved, scope }) => {
    const reverse = value => value && typeof value === 'object' && !Array.isArray(value)
      ? Object.fromEntries(Object.keys(value).reverse().map(key => [key, reverse(value[key])])) : value;
    saved.archive.header = reverse(saved.archive.header);
    const credential = { recovery: saved.recovery }, opening = VaultPackage.restore(saved.archive, scope, credential);
    saved.archive.records.length = 0; scope.actor = 'other'; credential.recovery = '0'.repeat(64);
    const result = await opening;
    return { count: result.records.length, actor: result.header.scope.actor, plaintext: new TextDecoder().decode(result.records[0].bytes) };
  }, { saved, scope });
  expect(actual).toEqual({ count: 3, actor: scope.actor, plaintext });
});

test('export weigert een header van een andere sessie voordat versleuteling begint', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url);
  const actual = await page.evaluate(async ({ scope, phrase, operation }) => {
    const first = await VaultCrypto.create(scope, phrase), second = await VaultCrypto.create(scope, phrase);
    const records = [{ meta: { kind: 'operation', id: operation, revision: 1, index: 0, total: 1, binding: null },
      bytes: new Uint8Array([12]), links: [] }], outcomes = [];
    const changed = structuredClone(first.header); changed.salt = '0'.repeat(32);
    let encryptions = 0; const original = first.session.encrypt.bind(first.session);
    first.session.encrypt = (...args) => { encryptions++; return original(...args); };
    for (const header of [second.header, changed, { ...first.header, extra: true }]) {
      try { await VaultPackage.seal(first.session, header, records); outcomes.push('exported'); }
      catch (error) { outcomes.push(error.name); }
    }
    first.session.lock(); second.session.lock();
    return { outcomes, encryptions, input: [...records[0].bytes] };
  }, { scope, phrase, operation });
  expect(actual).toEqual({ outcomes: new Array(3).fill('PackageError'), encryptions: 0, input: [12] });
});

test('proefgrens van 32 delen en 8 MiB slaagt; extra deel of byte wordt voor encryptie geweigerd', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url);
  const actual = await page.evaluate(async ({ scope, phrase }) => {
    const made = await VaultCrypto.create(scope, phrase);
    const records = Array.from({ length: 32 }, (_, index) => ({
      meta: { kind: 'blob', id: 'document-boundary', revision: 1, index, total: 32, binding: null },
      bytes: new Uint8Array(262144).fill(index + 1), links: [],
    }));
    const headerCopy = made.session.header(); headerCopy.salt = '0'.repeat(32);
    const archive = await VaultPackage.seal(made.session, made.header, records);
    const restored = await VaultPackage.restore(archive, scope, { recovery: made.recovery });
    const complete = restored.records.every((record, index) => record.bytes.every(v => v === index + 1));
    const outcomes = []; let encryptions = 0;
    made.session.encrypt = () => { encryptions++; throw new Error('Mag niet beginnen'); };
    for (const tooLarge of [[...records, records[0]], records.map((record, i) => i ? record : { ...record, bytes: new Uint8Array(262145) })]) {
      try { await VaultPackage.seal(made.session, made.header, tooLarge); outcomes.push('exported'); }
      catch (error) { outcomes.push(error.name); }
    }
    made.session.lock();
    return { complete, size: restored.records.reduce((sum, record) => sum + record.bytes.length, 0), outcomes, encryptions };
  }, { scope, phrase });
  expect(actual).toEqual({ complete: true, size: 8388608, outcomes: ['PackageError', 'PackageError'], encryptions: 0 });
});

test('ongeldige bytes en gaten in recordlijsten behouden de foutgrens', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url);
  const actual = await page.evaluate(async ({ scope, phrase, operation }) => {
    const made = await VaultCrypto.create(scope, phrase), outcomes = [];
    const record = { meta: { kind: 'operation', id: operation, revision: 1, index: 0, total: 1, binding: null }, links: [] };
    for (const bytes of [{ fill: 1 }, null, [], new Uint8Array(), new Uint8Array(1048577)]) {
      try { await VaultPackage.seal(made.session, made.header, [{ ...record, bytes }]); outcomes.push('exported'); }
      catch (error) { outcomes.push(error.name); }
    }
    try { await VaultPackage.seal(made.session, made.header, new Array(1)); outcomes.push('exported'); }
    catch (error) { outcomes.push(error.name); }
    made.session.lock(); return outcomes;
  }, { scope, phrase, operation });
  expect(actual).toEqual(new Array(6).fill('PackageError'));
});
