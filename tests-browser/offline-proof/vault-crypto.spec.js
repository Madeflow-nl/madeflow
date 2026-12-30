const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const { test, expect, prepare, closeProcess, SCOPE } = require('./harness');
const scope = { tenant: 'tenant-a', actor: 'actor-a', workspace: 'workspace-a' };
const phrase = 'Een exacte proefzin met spaties';
const meta = { kind: 'operation', id: 'operation-a', revision: 1, index: 0, total: 1, binding: null };
test.use({ assets: { '/vault-crypto.js': readFileSync(join(__dirname, 'vault-crypto.js'), 'utf8') } });

async function fixture(page) {
  return page.evaluate(async ({ scope, phrase, meta }) => {
    const made = await VaultCrypto.create(scope, phrase);
    globalThis.cryptoSession = made.session;
    const bytes = new TextEncoder().encode('PROEFGEHEIM: operatie operation-a aantal 12');
    const encrypted = await made.session.encrypt(meta, bytes);
    const second = await made.session.encrypt(meta, bytes);
    return { header: made.header, recovery: made.recovery, encrypted, second,
      plaintext: [...bytes], checks: made.session.keyChecks() };
  }, { scope, phrase, meta });
}

test('native sleutels verpakken en dezelfde bytes na koude start met apart herstelmiddel ontsleutelen', async ({ harness: h }, info) => {
  const source = await h.open('source'), page = await prepare(source, h.url);
  const target = await h.open('target'); await prepare(target, h.url); await closeProcess(target);
  const saved = await fixture(page);
  expect(saved.checks).toEqual({ workspace: 'InvalidAccessError', data: 'InvalidAccessError' });
  expect(saved.header.passphraseWrapper).toHaveLength(80);
  expect(saved.header.recoveryWrapper).toHaveLength(80);
  expect(saved.encrypted.wrapped).toHaveLength(80);
  expect(saved.encrypted.iv).toHaveLength(24);
  expect(saved.encrypted.ciphertext.length / 2 - saved.plaintext.length).toBe(16);
  expect(saved.second.wrapped).not.toBe(saved.encrypted.wrapped);
  expect(saved.second.iv).not.toBe(saved.encrypted.iv);
  const packageText = JSON.stringify({ header: saved.header, encrypted: saved.encrypted });
  expect(packageText).not.toContain('PROEFGEHEIM');
  expect(packageText).not.toContain(saved.recovery);
  await closeProcess(source); await h.stop();
  const cold = await (await h.open('target', true)).newPage(); await cold.goto(h.url + '/orders' + SCOPE);
  expect(await cold.evaluate(() => typeof globalThis.cryptoSession)).toBe('undefined');
  const recovered = await cold.evaluate(async ({ saved, scope, meta }) => {
    const session = await VaultCrypto.unwrap(saved.header, scope, { recovery: saved.recovery });
    const bytes = await session.decrypt(saved.encrypted, meta);
    const checks = session.keyChecks(); session.lock();
    let locked; try { await session.decrypt(saved.encrypted, meta); } catch (error) { locked = error.name; }
    return { bytes: [...bytes], checks, locked };
  }, { saved: { header: saved.header, encrypted: saved.encrypted, recovery: saved.recovery }, scope, meta });
  expect(recovered).toEqual({ bytes: saved.plaintext, checks: saved.checks, locked: 'VaultError' });
  console.info('CRYPTO PRIMITIVES', JSON.stringify({ engine: info.project.name, wrapperBytes: 40, ivBytes: 12,
    tagBytes: 16, recordEnvelopeBytes: Buffer.byteLength(JSON.stringify(saved.encrypted)),
    headerBytes: Buffer.byteLength(JSON.stringify(saved.header)), completeManifest: false }));
});

test('verkeerde credentials, scope en recordmetadata veranderen geen versleutelde invoer', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url), saved = await fixture(page);
  const result = await page.evaluate(async ({ saved, scope, phrase, meta }) => {
    const before = JSON.stringify(saved), failures = [];
    const reject = async action => { try { await action(); failures.push('accepted'); } catch (error) { failures.push(error.name); } };
    await reject(() => VaultCrypto.unwrap(saved.header, scope, { passphrase: phrase + ' ' }));
    await reject(() => VaultCrypto.unwrap(saved.header, scope, { recovery: '0'.repeat(64) }));
    await reject(() => VaultCrypto.unwrap(saved.header, scope, { onlinePasswordReset: true }));
    for (const key of ['tenant', 'actor', 'workspace']) {
      await reject(() => VaultCrypto.unwrap(saved.header, { ...scope, [key]: 'different' }, { recovery: saved.recovery }));
      const forgedScope = { ...scope, [key]: 'different' };
      const forged = await VaultCrypto.unwrap({ ...saved.header, scope: forgedScope }, forgedScope, { recovery: saved.recovery });
      await reject(() => forged.decrypt(saved.encrypted, meta)); forged.lock();
    }
    const session = await VaultCrypto.unwrap(saved.header, scope, { passphrase: phrase });
    for (const change of [{ id: 'operation-b' }, { revision: 2 }, { kind: 'blob' }, { index: 1, total: 2 }]) {
      await reject(() => session.decrypt(saved.encrypted, { ...meta, ...change }));
      const changed = { ...meta, ...change };
      await reject(() => session.decrypt({ ...saved.encrypted, meta: changed }, changed));
    }
    for (const field of ['wrapped', 'iv', 'ciphertext']) {
      const corrupt = structuredClone(saved.encrypted);
      corrupt[field] = (corrupt[field][0] === '0' ? '1' : '0') + corrupt[field].slice(1);
      await reject(() => session.decrypt(corrupt, meta));
    }
    const blobMeta = { ...meta, kind: 'blob', total: 2 };
    const blob = await session.encrypt(blobMeta, new Uint8Array([1, 2]));
    const shifted = { ...blobMeta, index: 1 };
    await reject(() => session.decrypt({ ...blob, meta: shifted }, shifted));
    for (const field of ['salt', 'passphraseWrapper', 'recoveryWrapper']) {
      const header = structuredClone(saved.header);
      header[field] = (header[field][0] === '0' ? '1' : '0') + header[field].slice(1);
      await reject(() => VaultCrypto.unwrap(header, scope, field === 'recoveryWrapper'
        ? { recovery: saved.recovery } : { passphrase: phrase }));
    }
    const bytes = await session.decrypt(saved.encrypted, meta);
    session.lock();
    return { failures, unchanged: before === JSON.stringify(saved), bytes: [...bytes] };
  }, { saved: { header: saved.header, encrypted: saved.encrypted, recovery: saved.recovery }, scope, phrase, meta });
  expect(result).toEqual({ failures: new Array(24).fill('VaultError'), unchanged: true, bytes: saved.plaintext });
});

test('ongeldige schema en Unicode falen vóór sleutelafleiding; exacte tekst en een MiB-grens blijven intact', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url), saved = await fixture(page);
  const result = await page.evaluate(async ({ saved, scope, meta }) => {
    const original = crypto.subtle.deriveKey.bind(crypto.subtle); let derivations = 0;
    crypto.subtle.deriveKey = (...args) => { derivations++; return original(...args); };
    const errors = [], reject = async action => { try { await action(); errors.push('accepted'); } catch (error) { errors.push(error.name); } };
    for (const passphrase of ['short', 'a'.repeat(1025), 'é'.repeat(513), '😀'.repeat(15), 'a'.repeat(16) + '\ud800', 123]) {
      await reject(() => VaultCrypto.create(scope, passphrase));
    }
    for (const change of [{ version: 'future' }, { iterations: 1 }, { salt: '00' }, { passphraseWrapper: '0'.repeat(78) }]) {
      await reject(() => VaultCrypto.unwrap({ ...saved.header, ...change }, scope, { passphrase: 'a'.repeat(16) }));
    }
    const beforeValid = derivations;
    const boundary = await VaultCrypto.create(scope, 'é'.repeat(512)); boundary.session.lock();
    const supplementary = await VaultCrypto.create(scope, '😀'.repeat(16)); supplementary.session.lock();
    const composed = 'é'.repeat(16), made = await VaultCrypto.create(scope, composed);
    await reject(() => VaultCrypto.unwrap(made.header, scope, { passphrase: 'e\u0301'.repeat(16) }));
    const block = new Uint8Array(1048576).fill(73), suppliedMeta = { ...meta, kind: 'blob' };
    const sealing = made.session.encrypt(suppliedMeta, block);
    block.fill(74); suppliedMeta.id = 'changed-after-call';
    const encrypted = await sealing;
    const restored = await made.session.decrypt(encrypted, { ...meta, kind: 'blob' });
    await reject(() => made.session.encrypt(meta, new Uint8Array(1048577)));
    made.session.lock(); crypto.subtle.deriveKey = original;
    return { errors, beforeValid, length: restored.length, originalBytes: restored.every(byte => byte === 73) };
  }, { saved, scope, meta });
  expect(result).toEqual({ errors: new Array(12).fill('VaultError'), beforeValid: 0, length: 1048576, originalBytes: true });
});

test('vergrendelen tijdens native decrypt geeft geen late plaintext terug', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url), saved = await fixture(page);
  const result = await page.evaluate(async ({ encrypted, meta }) => {
    const original = crypto.subtle.decrypt.bind(crypto.subtle); let signal, resume;
    const started = new Promise(resolve => { signal = resolve; }), barrier = new Promise(resolve => { resume = resolve; });
    crypto.subtle.decrypt = async (...args) => { signal(); await barrier; return original(...args); };
    const decrypting = cryptoSession.decrypt(encrypted, meta).then(() => 'released', error => error.name);
    await started; cryptoSession.lock(); resume();
    const result = await decrypting; crypto.subtle.decrypt = original; return result;
  }, { encrypted: saved.encrypted, meta });
  expect(result).toBe('VaultError');
});
