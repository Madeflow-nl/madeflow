// Synthetische leaseverificatie; gedeelde intrekking/klok en kluisbinding volgen apart.
(() => {
  const day = 86400000, encoder = new TextEncoder();
  const bindings = ['tenant', 'actor', 'workspace', 'installation', 'origin', 'scope_version', 'challenge'];
  const fields = [...bindings, 'protocol_version', 'kind', 'issuer', 'kid', 'algorithm', 'audience',
    'issued_at', 'reauth_at', 'session_expires_at', 'expires_at'];
  class AccessError extends Error {
    constructor() { super('Offline toegang niet geldig'); this.name = 'AccessError'; }
  }
  const require = condition => { if (!condition) throw new AccessError(); };
  const shape = (value, keys) => value && typeof value === 'object' && !Array.isArray(value)
    && Object.keys(value).length === keys.length && keys.every(key => Object.hasOwn(value, key));
  const identifier = value => typeof value === 'string' && /^[a-z0-9-]{1,80}$/.test(value);
  const time = value => Number.isSafeInteger(value) && value >= 0;
  const hex = value => Uint8Array.from(value.match(/../g), byte => parseInt(byte, 16));
  const numeric = ['protocol_version', 'scope_version', 'issued_at', 'reauth_at', 'session_expires_at', 'expires_at'];
  function parse(payload) {
    const value = JSON.parse(payload); require(shape(value, fields));
    // Tokenize alle JSON-strings, zodat een quote in een waarde geen schijnsleutel vormt.
    const keys = [...payload.matchAll(/"(?:\\.|[^"\\])*"/g)]
      .filter(match => /^\s*:/.test(payload.slice(match.index + match[0].length))).map(match => {
        const key = JSON.parse(match[0]), tail = payload.slice(match.index + match[0].length);
        if (numeric.includes(key)) require(/^\s*:\s*(0|[1-9]\d*)(?=\s*[,}])/.test(tail));
        return key;
      });
    require(keys.length === fields.length && new Set(keys).size === fields.length);
    return value;
  }
  function validate(lease, trust, expected) {
    require(lease.protocol_version === 1 && lease.kind === 'lease' && lease.algorithm === 'ES256'
      && lease.issuer === trust.issuer && lease.kid === trust.kid && lease.audience === 'backoffice-offline');
    require(bindings.every(key => lease[key] === expected[key]));
    require(['issued_at', 'reauth_at', 'session_expires_at', 'expires_at'].every(key => time(lease[key])));
    require(lease.reauth_at <= lease.issued_at && lease.reauth_at <= Number.MAX_SAFE_INTEGER - 14 * day
      && lease.expires_at === Math.min(lease.reauth_at + 14 * day, lease.session_expires_at)
      && lease.expires_at > lease.issued_at);
  }
  function remaining(lease, now) {
    require(time(now) && now >= lease.issued_at && now < lease.expires_at);
    return lease.expires_at - now;
  }
  async function create(suppliedTrust, suppliedExpected) {
    try {
      const trust = structuredClone(suppliedTrust), expected = structuredClone(suppliedExpected);
      require(shape(trust, ['issuer', 'kid', 'spki']) && identifier(trust.issuer) && identifier(trust.kid)
        && typeof trust.spki === 'string' && /^[a-f0-9]{182}$/.test(trust.spki));
      require(shape(expected, bindings) && ['tenant', 'actor', 'workspace', 'installation'].every(key => identifier(expected[key]))
        && expected.origin === location.origin && Number.isSafeInteger(expected.scope_version) && expected.scope_version > 0
        && typeof expected.challenge === 'string' && /^[a-f0-9]{64}$/.test(expected.challenge));
      const key = await crypto.subtle.importKey('spki', hex(trust.spki), { name: 'ECDSA', namedCurve: 'P-256' }, false, ['verify']);
      const verified = new WeakSet();
      return Object.freeze({ async verify(suppliedEnvelope, now) {
        try {
          const envelope = structuredClone(suppliedEnvelope);
          require(shape(envelope, ['alg', 'kid', 'payload', 'signature']) && envelope.alg === 'ES256' && envelope.kid === trust.kid
            && typeof envelope.payload === 'string' && envelope.payload.length <= 4096
            && typeof envelope.signature === 'string' && /^[a-f0-9]{128}$/.test(envelope.signature));
          const bytes = encoder.encode(envelope.payload); require(bytes.length <= 4096);
          require(await crypto.subtle.verify({ name: 'ECDSA', hash: 'SHA-256' }, key, hex(envelope.signature), bytes));
          const lease = parse(envelope.payload); validate(lease, trust, expected); remaining(lease, now);
          Object.freeze(lease); verified.add(lease); return lease;
        } catch { throw new AccessError(); }
      }, status(lease, now, complete) {
        require(verified.has(lease) && typeof complete === 'boolean');
        const left = remaining(lease, now);
        return Object.freeze({ expiresAt: lease.expires_at, remaining: left, ready: complete && left >= 7 * day });
      } });
    } catch { throw new AccessError(); }
  }
  globalThis.AccessProof = Object.freeze({ create, AccessError });
})();
