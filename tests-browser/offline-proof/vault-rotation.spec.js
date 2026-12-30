const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const { test, expect, prepare, closeProcess, SCOPE } = require('./harness');
const scope = { tenant: 'tenant-a', actor: 'actor-a', workspace: 'workspace-a' };
const oldPhrase = 'Oorspronkelijke exacte passphrase', newPhrase = 'Nieuwe exacte passphrase met spaties';
const operation = 'b8fbec2e-3b3d-4c74-8114-4b25dd8946c6', plaintext = 'oorspronkelijk lokaal aantal 12';
test.use({ assets: Object.fromEntries(['vault-crypto', 'vault-package'].map(name =>
  [`/${name}.js`, readFileSync(join(__dirname, `${name}.js`), 'utf8')])) });
async function fixture(page) {
  return page.evaluate(async ({ scope, oldPhrase, operation, plaintext }) => {
    const made = await VaultCrypto.create(scope, oldPhrase);
    const meta = (kind, id, index = 0, total = 1) => ({ kind, id, revision: 1, index, total, binding: null });
    const records = [{ meta: meta('operation', operation), bytes: new TextEncoder().encode(plaintext), links: ['blob-a'] },
      ...[[1, 2, 3], [4, 5]].map((part, index) => ({ meta: meta('blob', 'blob-a', index, 2), bytes: new Uint8Array(part), links: [operation] }))];
    const archive = await VaultPackage.seal(made.session, made.header, records); made.session.lock();
    return { archive, recovery: made.recovery };
  }, { scope, oldPhrase, operation, plaintext });
}

test('nieuwe passphrase verandert alleen header en manifest; oude export en apart herstel blijven geldig', async ({ harness: h }) => {
  const context = await h.open(), page = await prepare(context, h.url), saved = await fixture(page);
  const before = JSON.stringify(saved);
  const rotated = await page.evaluate(async ({ saved, scope, oldPhrase, newPhrase }) => {
    const original = crypto.subtle.encrypt.bind(crypto.subtle), kinds = [];
    crypto.subtle.encrypt = (...args) => { kinds.push(JSON.parse(new TextDecoder().decode(args[0].additionalData))[5]); return original(...args); };
    const archive = await VaultPackage.rotate(saved.archive, scope, { passphrase: oldPhrase }, newPhrase);
    crypto.subtle.encrypt = original;
    const recovery = await VaultPackage.restore(archive, scope, { recovery: saved.recovery });
    let oldCredential; try { await VaultPackage.restore(archive, scope, { passphrase: oldPhrase }); oldCredential = 'released'; }
    catch (error) { oldCredential = error.name; }
    const old = await VaultPackage.restore(saved.archive, scope, { passphrase: oldPhrase });
    const key = await VaultCrypto.unwrap(archive.header, scope, { passphrase: newPhrase });
    const checks = key.keyChecks(); key.lock();
    return { archive, kinds, oldCredential, original: new TextDecoder().decode(old.records[0].bytes),
      recovered: new TextDecoder().decode(recovery.records[0].bytes), checks };
  }, { saved, scope, oldPhrase, newPhrase });
  expect(rotated.kinds).toEqual(['manifest']);
  expect(rotated.oldCredential).toBe('PackageError');
  expect(rotated.original).toBe(plaintext); expect(rotated.recovered).toBe(plaintext);
  expect(rotated.checks.workspace).toBe('InvalidAccessError');
  expect(rotated.archive.records).toEqual(saved.archive.records);
  expect(rotated.archive.header.recoveryWrapper).toBe(saved.archive.header.recoveryWrapper);
  expect(rotated.archive.header.salt).not.toBe(saved.archive.header.salt);
  expect(rotated.archive.header.passphraseWrapper).not.toBe(saved.archive.header.passphraseWrapper);
  expect(rotated.archive.manifest).not.toEqual(saved.archive.manifest);
  expect(JSON.stringify(saved)).toBe(before);
  await closeProcess(context); await h.stop();
  const cold = await (await h.open('prepared', true)).newPage(); await cold.goto(h.url + '/orders' + SCOPE);
  const result = await cold.evaluate(async ({ archive, scope, newPhrase }) => {
    const restored = await VaultPackage.restore(archive, scope, { passphrase: newPhrase });
    return { operation: restored.records[0].meta.id, plaintext: new TextDecoder().decode(restored.records[0].bytes),
      blobs: restored.records.slice(1).map(record => [...record.bytes]) };
  }, { archive: rotated.archive, scope, newPhrase });
  expect(result).toEqual({ operation, plaintext, blobs: [[1, 2, 3], [4, 5]] });
});

test('rotatie via apart herstelmiddel behoudt invoerkopie; foutieve invoer geeft geen nieuw pakket', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url), saved = await fixture(page);
  const result = await page.evaluate(async ({ saved, scope, newPhrase }) => {
    const errors = [], before = JSON.stringify(saved), credential = { recovery: saved.recovery };
    for (const [archive, expectedScope, recovery, phrase] of [
      [saved.archive, scope, '0'.repeat(64), newPhrase], [saved.archive, scope, saved.recovery, 'kort'],
      [saved.archive, { ...scope, actor: 'other' }, saved.recovery, newPhrase],
      [{ ...saved.archive, header: { ...saved.archive.header, salt: '0'.repeat(32) } }, scope, saved.recovery, newPhrase],
    ]) {
      try { await VaultPackage.rotate(archive, expectedScope, { recovery }, phrase); errors.push('rotated'); }
      catch (error) { errors.push(error.name); }
    }
    const unchanged = before === JSON.stringify(saved), expected = JSON.stringify(saved.archive.records);
    const rotating = VaultPackage.rotate(saved.archive, scope, credential, newPhrase);
    saved.archive.records.length = 0; scope.actor = 'other'; credential.recovery = '0'.repeat(64);
    const archive = await rotating;
    return { errors, unchanged, recordsUnchanged: JSON.stringify(archive.records) === expected, actor: archive.header.scope.actor };
  }, { saved, scope, newPhrase });
  expect(result).toEqual({ errors: new Array(4).fill('PackageError'), unchanged: true, recordsUnchanged: true, actor: scope.actor });
});

test('afbreken tijdens nieuw manifest geeft geen gewijzigde export en wijzigt het oude pakket niet', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url), saved = await fixture(page);
  const result = await page.evaluate(async ({ saved, scope, newPhrase }) => {
    const before = JSON.stringify(saved), original = crypto.subtle.encrypt.bind(crypto.subtle), abort = new AbortController();
    let signal, resume; const started = new Promise(resolve => { signal = resolve; }), barrier = new Promise(resolve => { resume = resolve; });
    crypto.subtle.encrypt = async (...args) => { signal(); await barrier; return original(...args); };
    const rotating = VaultPackage.rotate(saved.archive, scope, { recovery: saved.recovery }, newPhrase, abort.signal)
      .then(() => 'rotated', error => error.name);
    await started; abort.abort(); resume(); const outcome = await rotating; crypto.subtle.encrypt = original;
    const restored = await VaultPackage.restore(saved.archive, scope, { recovery: saved.recovery });
    return { outcome, unchanged: before === JSON.stringify(saved), operation: restored.records[0].meta.id };
  }, { saved, scope, newPhrase });
  expect(result).toEqual({ outcome: 'PackageError', unchanged: true, operation });
});

test('gemengde manifesten en native fouten na herverpakken geven niets vrij en wissen tijdelijke buffers', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url), saved = await fixture(page);
  const result = await page.evaluate(async ({ saved, scope, newPhrase }) => {
    const before = JSON.stringify(saved), credential = { recovery: saved.recovery };
    const rotated = await VaultPackage.rotate(saved.archive, scope, credential, newPhrase); let mixed;
    try { await VaultPackage.restore({ ...rotated, manifest: saved.archive.manifest }, scope, { passphrase: newPhrase }); mixed = 'released'; }
    catch (error) { mixed = error.name; }
    const outcomes = [];
    for (const mode of ['encrypt', 'unwrap']) {
      const decrypt = crypto.subtle.decrypt.bind(crypto.subtle), encrypt = crypto.subtle.encrypt.bind(crypto.subtle);
      const unwrap = crypto.subtle.unwrapKey.bind(crypto.subtle), buffers = []; let normalWorkspace = 0;
      crypto.subtle.decrypt = async (...args) => { const bytes = await decrypt(...args); buffers.push(new Uint8Array(bytes)); return bytes; };
      crypto.subtle.encrypt = (...args) => {
        if (mode === 'encrypt') { buffers.push(args[2]); throw new DOMException('Proeffout', 'OperationError'); }
        return encrypt(...args);
      };
      crypto.subtle.unwrapKey = (...args) => {
        if (mode === 'unwrap' && args[4].name === 'AES-KW' && args[5] === false && ++normalWorkspace === 2) {
          throw new DOMException('Proeffout', 'OperationError');
        }
        return unwrap(...args);
      };
      let error;
      try { await VaultPackage.rotate(saved.archive, scope, credential, newPhrase); error = 'rotated'; }
      catch (failure) { error = failure.name; }
      finally { crypto.subtle.decrypt = decrypt; crypto.subtle.encrypt = encrypt; crypto.subtle.unwrapKey = unwrap; }
      outcomes.push({ mode, error, buffers: buffers.length, wiped: buffers.every(bytes => bytes.every(v => v === 0)) });
    }
    const original = await VaultPackage.restore(saved.archive, scope, credential);
    return { mixed, outcomes, unchanged: before === JSON.stringify(saved), operation: original.records[0].meta.id };
  }, { saved, scope, newPhrase });
  expect(result).toEqual({ mixed: 'PackageError', unchanged: true, operation, outcomes: [
    { mode: 'encrypt', error: 'PackageError', buffers: 5, wiped: true },
    { mode: 'unwrap', error: 'PackageError', buffers: 4, wiped: true },
  ] });
});
