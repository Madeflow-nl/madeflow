// Synthetische versheid: alleen een native geverifieerde snapshotverklaring voor exact de actieve basis.
(() => {
  const FIELDS = ['kind', 'tenant', 'actor', 'workspace', 'generation', 'cursor', 'as_of'], encoder = new TextEncoder();
  class FreshnessError extends Error { constructor() { super('Gegevensouderdom niet bevestigd'); this.name = 'FreshnessError'; } }
  const must = c => { if (!c) throw new FreshnessError(); };
  const exact = (v, keys) => v && typeof v === 'object' && !Array.isArray(v) && Object.keys(v).length === keys.length && keys.every(k => Object.hasOwn(v, k));
  const hex = s => Uint8Array.from(s.match(/../g), b => parseInt(b, 16));
  async function create(suppliedTrust, suppliedScope) {
    try {
      const trust = structuredClone(suppliedTrust), scope = structuredClone(suppliedScope);
      must(exact(trust, ['issuer', 'kid', 'spki']) && /^[a-f0-9]{182}$/.test(trust.spki) && exact(scope, ['tenant', 'actor', 'workspace'])
        && Object.values(scope).every(v => typeof v === 'string' && /^[a-z0-9-]{1,80}$/.test(v)));
      const key = await crypto.subtle.importKey('spki', hex(trust.spki), { name: 'ECDSA', namedCurve: 'P-256' }, false, ['verify']);
      return Object.freeze({ async verify(suppliedEnvelope, suppliedHead, now) {
        try {
          const envelope = structuredClone(suppliedEnvelope), head = structuredClone(suppliedHead);
          must(exact(envelope, ['alg', 'kid', 'payload', 'signature']) && envelope.alg === 'ES256' && envelope.kid === trust.kid
            && typeof envelope.payload === 'string' && envelope.payload.length <= 1024 && /^[a-f0-9]{128}$/.test(envelope.signature));
          must(await crypto.subtle.verify({ name: 'ECDSA', hash: 'SHA-256' }, key, hex(envelope.signature), encoder.encode(envelope.payload)));
          const value = JSON.parse(envelope.payload);
          must(exact(value, FIELDS) && JSON.stringify(value) === envelope.payload && value.kind === 'base-snapshot'
            && ['tenant', 'actor', 'workspace'].every(k => value[k] === scope[k]));
          must(exact(head, ['generation', 'cursor']) && value.generation === head.generation && value.cursor === head.cursor);
          must([value.as_of, now].every(t => Number.isSafeInteger(t) && t >= 0) && value.as_of <= now);
          return Object.freeze({ asOf: value.as_of, age: now - value.as_of });
        } catch { throw new FreshnessError(); }
      } });
    } catch { throw new FreshnessError(); }
  }
  globalThis.FreshnessProof = Object.freeze({ create, FreshnessError });
})();
