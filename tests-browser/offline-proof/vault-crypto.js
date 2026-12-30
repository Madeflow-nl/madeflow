// Native cryptoprimitieven. Header-unwrap is nog geen volledig geverifieerde kluis of toegang.
(() => {
  const subtle = crypto.subtle, encoder = new TextEncoder(), VERSION = 'proof-vault-v1', LIMIT = 1048576;
  const KW = { name: 'AES-KW', length: 256 }, GCM = { name: 'AES-GCM', length: 256 };
  const wrapUsage = ['wrapKey', 'unwrapKey'], dataUsage = ['encrypt', 'decrypt'];
  class VaultError extends Error {
    constructor() { super('Kluisbewerking geweigerd'); this.name = 'VaultError'; }
  }
  const fail = () => { throw new VaultError(); };
  const hex = bytes => [...new Uint8Array(bytes)].map(byte => byte.toString(16).padStart(2, '0')).join('');
  const encoded = (value, size) => typeof value === 'string' && value.length === size * 2 && /^[a-f0-9]*$/.test(value);
  const decode = value => Uint8Array.from(value.match(/.{2}/g) || [], pair => parseInt(pair, 16));
  const random = size => crypto.getRandomValues(new Uint8Array(size));
  const identifier = value => typeof value === 'string' && /^[a-z0-9-]{1,80}$/.test(value);
  const exact = (value, names) => value && typeof value === 'object' && !Array.isArray(value)
    && Object.keys(value).length === names.length && names.every(name => Object.hasOwn(value, name));
  const copy = value => { try { return structuredClone(value); } catch { return fail(); } };
  function scopeValue(value) {
    if (!exact(value, ['tenant', 'actor', 'workspace']) || !Object.values(value).every(identifier)) fail();
    return { tenant: value.tenant, actor: value.actor, workspace: value.workspace };
  }
  function passBytes(value) {
    if (typeof value !== 'string' || value.length > 1024) fail();
    const points = [...value];
    if (points.length < 16 || points.some(point => { const cp = point.codePointAt(0); return cp >= 0xd800 && cp <= 0xdfff; })) fail();
    const bytes = encoder.encode(value);
    if (bytes.length > 1024) fail();
    return bytes;
  }
  function headerValue(value) {
    if (!exact(value, ['version', 'scope', 'keyVersion', 'kdf', 'hash', 'iterations', 'salt',
      'passphraseWrapper', 'recoveryWrapper']) || value.version !== VERSION || value.keyVersion !== 1
      || value.kdf !== 'PBKDF2' || value.hash !== 'SHA-256' || value.iterations !== 600000
      || !encoded(value.salt, 16) || !encoded(value.passphraseWrapper, 40) || !encoded(value.recoveryWrapper, 40)) fail();
    scopeValue(value.scope);
    return value;
  }
  function metadata(value) {
    if (!exact(value, ['kind', 'id', 'revision', 'index', 'total', 'binding'])
      || !['operation', 'blob', 'manifest'].includes(value.kind) || !identifier(value.id)
      || !Number.isSafeInteger(value.revision) || value.revision < 1
      || !Number.isSafeInteger(value.index) || !Number.isSafeInteger(value.total)
      || value.total < 1 || value.total > 256 || value.index < 0 || value.index >= value.total
      || (value.kind !== 'blob' && (value.index !== 0 || value.total !== 1))
      || (value.kind === 'manifest' ? !encoded(value.binding, 32) : value.binding !== null)) fail();
    return [value.kind, value.id, value.revision, value.index, value.total, value.binding];
  }
  function envelopeValue(value) {
    if (!exact(value, ['meta', 'wrapped', 'iv', 'ciphertext']) || !encoded(value.wrapped, 40)
      || !encoded(value.iv, 12) || typeof value.ciphertext !== 'string' || value.ciphertext.length < 32
      || value.ciphertext.length > 2 * (LIMIT + 16) || value.ciphertext.length % 2
      || !/^[a-f0-9]+$/.test(value.ciphertext)) fail();
    metadata(value.meta);
    return value;
  }
  async function passwordKey(bytes, salt) {
    try {
      const base = await subtle.importKey('raw', bytes, 'PBKDF2', false, ['deriveKey']);
      return await subtle.deriveKey({ name: 'PBKDF2', hash: 'SHA-256', iterations: 600000, salt }, base, KW, false, wrapUsage);
    } finally { bytes.fill(0); }
  }
  async function protectedKey(key) {
    try { await subtle.exportKey('raw', key); } catch (error) {
      if (error.name === 'InvalidAccessError' && key.extractable === false) return error.name;
      throw error;
    }
    return fail();
  }
  class Session {
    #key; #header; #epoch = 0; #checks;
    constructor(key, header, checks) { this.#key = key; this.#header = copy(header); this.#checks = checks; }
    lock() { this.#key = null; this.#epoch++; }
    header() { this.#snapshot(); return copy(this.#header); }
    keyChecks() { return { ...this.#checks }; }
    #snapshot() { if (!this.#key) fail(); return { key: this.#key, epoch: this.#epoch }; }
    #current(snapshot) { if (!this.#key || this.#epoch !== snapshot.epoch) fail(); }
    #aad(meta) {
      const s = this.#header.scope;
      return encoder.encode(JSON.stringify([VERSION, s.tenant, s.actor, s.workspace, this.#header.keyVersion, ...metadata(meta)]));
    }
    async encrypt(suppliedMeta, input) {
      const meta = copy(suppliedMeta), aad = this.#aad(meta), snapshot = this.#snapshot();
      if (!(input instanceof Uint8Array) || input.length > LIMIT) fail();
      const bytes = new Uint8Array(input); // Kopie voor de eerste await.
      try {
        let temporary = await subtle.generateKey(GCM, true, dataUsage);
        const wrapped = await subtle.wrapKey('raw', temporary, snapshot.key, KW); temporary = null;
        const key = await subtle.unwrapKey('raw', wrapped, snapshot.key, KW, GCM, false, dataUsage);
        this.#checks.data = await protectedKey(key);
        const iv = random(12);
        const ciphertext = await subtle.encrypt({ name: 'AES-GCM', iv, additionalData: aad, tagLength: 128 }, key, bytes);
        this.#current(snapshot);
        return { meta, wrapped: hex(wrapped), iv: hex(iv), ciphertext: hex(ciphertext) };
      } catch { return fail(); } finally { bytes.fill(0); }
    }
    async decrypt(suppliedEnvelope, suppliedExpected) {
      const envelope = envelopeValue(copy(suppliedEnvelope)), expected = copy(suppliedExpected);
      const aad = this.#aad(expected), snapshot = this.#snapshot();
      if (JSON.stringify(metadata(envelope.meta)) !== JSON.stringify(metadata(expected))) fail();
      try {
        const key = await subtle.unwrapKey('raw', decode(envelope.wrapped), snapshot.key, KW, GCM, false, dataUsage);
        this.#checks.data = await protectedKey(key);
        const bytes = new Uint8Array(await subtle.decrypt({ name: 'AES-GCM', iv: decode(envelope.iv),
          additionalData: aad, tagLength: 128 }, key, decode(envelope.ciphertext)));
        try { this.#current(snapshot); } catch { bytes.fill(0); return fail(); }
        return bytes;
      } catch { return fail(); }
    }
  }
  async function create(suppliedScope, passphrase) {
    const scope = scopeValue(copy(suppliedScope)), bytes = passBytes(passphrase);
    try {
      const salt = random(16), recoveryBytes = random(32), recovery = hex(recoveryBytes);
      const personal = await passwordKey(bytes, salt);
      const recoveryKey = await subtle.importKey('raw', recoveryBytes, KW, false, wrapUsage); recoveryBytes.fill(0);
      let temporary = await subtle.generateKey(KW, true, wrapUsage);
      const passphraseWrapper = await subtle.wrapKey('raw', temporary, personal, KW);
      const recoveryWrapper = await subtle.wrapKey('raw', temporary, recoveryKey, KW); temporary = null;
      const key = await subtle.unwrapKey('raw', passphraseWrapper, personal, KW, KW, false, wrapUsage);
      const header = { version: VERSION, scope, keyVersion: 1, kdf: 'PBKDF2', hash: 'SHA-256', iterations: 600000,
        salt: hex(salt), passphraseWrapper: hex(passphraseWrapper), recoveryWrapper: hex(recoveryWrapper) };
      return { header, recovery, session: new Session(key, header, { workspace: await protectedKey(key), data: null }) };
    } catch { return fail(); } finally { bytes.fill(0); }
  }
  async function workspaceKey(suppliedHeader, suppliedScope, suppliedCredential, extractable) {
    const header = headerValue(copy(suppliedHeader)), scope = scopeValue(copy(suppliedScope)), credential = copy(suppliedCredential);
    if (JSON.stringify(scopeValue(header.scope)) !== JSON.stringify(scope)) fail();
    const personal = exact(credential, ['passphrase']);
    if (!personal && !(exact(credential, ['recovery']) && encoded(credential.recovery, 32))) fail();
    const bytes = personal ? passBytes(credential.passphrase) : decode(credential.recovery);
    try {
      const wrapping = personal ? await passwordKey(bytes, decode(header.salt)) : await subtle.importKey('raw', bytes, KW, false, wrapUsage);
      const wrapped = personal ? header.passphraseWrapper : header.recoveryWrapper;
      const key = await subtle.unwrapKey('raw', decode(wrapped), wrapping, KW, KW, extractable, wrapUsage);
      return { key, header };
    } catch { return fail(); } finally { bytes.fill(0); }
  }
  async function unwrap(header, scope, credential) {
    const unlocked = await workspaceKey(header, scope, credential, false);
    return new Session(unlocked.key, unlocked.header, { workspace: await protectedKey(unlocked.key), data: null });
  }
  async function rewrap(header, scope, credential, newPhrase) {
    const bytes = passBytes(newPhrase);
    try {
      const unlocked = await workspaceKey(header, scope, credential, true), salt = random(16);
      const personal = await passwordKey(bytes, salt);
      const wrapped = await subtle.wrapKey('raw', unlocked.key, personal, KW); unlocked.key = null;
      const updated = { ...unlocked.header, salt: hex(salt), passphraseWrapper: hex(wrapped) };
      const key = await subtle.unwrapKey('raw', wrapped, personal, KW, KW, false, wrapUsage);
      return { header: updated, session: new Session(key, updated, { workspace: await protectedKey(key), data: null }) };
    } catch { return fail(); } finally { bytes.fill(0); }
  }
  globalThis.VaultCrypto = Object.freeze({ create, unwrap, rewrap, VaultError });
})();
