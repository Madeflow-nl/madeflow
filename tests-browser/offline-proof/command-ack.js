// Begrensd command-proof-v1-profiel; ACK is geen toegangslease of lokale opslagmutatie.
(() => {
  const encoder = new TextEncoder(), profile = 'command-json-ascii-v1';
  const context = ['tenant', 'actor', 'workspace', 'generation'];
  const commands = ['schema', ...context, 'epoch', 'operation', 'object_id', 'base_revision', 'value', 'effect'];
  const fields = ['schema', ...context, 'epoch', 'operation', 'hash_profile', 'request_hash', 'code', 'result',
    'protocol_version', 'kind', 'issuer', 'kid', 'algorithm', 'audience'];
  const numbers = ['tenant', 'generation', 'epoch', 'object_id', 'base_revision', 'value', 'revision', 'protocol_version'];
  class AckError extends Error { constructor() { super('Ontvangstbewijs past niet bij deze wijziging'); this.name = 'AckError'; } }
  const need = condition => { if (!condition) throw new AckError(); };
  function shape(value, keys) {
    return value && typeof value === 'object' && [Object.prototype, null].includes(Object.getPrototypeOf(value))
      && Reflect.ownKeys(value).length === keys.length && keys.every(key => {
        const descriptor = Object.getOwnPropertyDescriptor(value, key); return descriptor?.enumerable && Object.hasOwn(descriptor, 'value');
      });
  }
  function copy(value, keys) { need(shape(value, keys)); const cloned = structuredClone(value); need(shape(cloned, keys)); return cloned; }
  const id = value => typeof value === 'string' && /^[a-z0-9-]{1,80}$/.test(value);
  const integer = (value, minimum = 0) => Number.isSafeInteger(value) && value >= minimum && value <= 999999999;
  function validContext(value) {
    need(integer(value.tenant, 1) && integer(value.generation, 1) && ['writer_a', 'writer_b'].includes(value.actor) && id(value.workspace));
  }
  function command(input, expected) {
    const c = copy(input, commands); validContext(c);
    need(c.schema === 'command-proof-v1' && integer(c.epoch, 1) && integer(c.object_id, 1)
      && integer(c.base_revision) && integer(c.value) && typeof c.effect === 'boolean'
      && typeof c.operation === 'string' && /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/.test(c.operation));
    if (expected) need(context.every(key => c[key] === expected[key]));
    return c;
  }
  const canonical = c => profile + '\n' + JSON.stringify(Object.fromEntries(Object.entries(c).sort(([a], [b]) => a < b ? -1 : a > b ? 1 : 0)));
  const hex = text => Uint8Array.from(text.match(/../g), byte => parseInt(byte, 16));
  function parse(text) {
    const ack = JSON.parse(text); need(shape(ack, fields) && shape(ack.result, ['object_id', 'revision', 'value']));
    const keys = [...text.matchAll(/"(?:\\.|[^"\\])*"/g)].filter(match => /^\s*:/.test(text.slice(match.index + match[0].length)))
      .map(match => {
        const key = JSON.parse(match[0]);
        if (numbers.includes(key)) need(/^\s*:\s*(0|[1-9]\d*)(?=\s*[,}])/.test(text.slice(match.index + match[0].length)));
        return key;
      });
    need(keys.length === fields.length + 3 && new Set(keys).size === keys.length);
    return ack;
  }
  async function create(suppliedTrust, suppliedExpected) {
    try {
      const trust = copy(suppliedTrust, ['issuer', 'kid', 'spki']), expected = copy(suppliedExpected, context);
      validContext(expected);
      need(id(trust.issuer) && id(trust.kid) && typeof trust.spki === 'string' && /^[a-f0-9]{182}$/.test(trust.spki));
      const key = await crypto.subtle.importKey('spki', hex(trust.spki), { name: 'ECDSA', namedCurve: 'P-256' }, false, ['verify']);
      const verified = new WeakMap();
      return Object.freeze({ async verify(suppliedEnvelope, suppliedPending) {
        try {
          const envelope = copy(suppliedEnvelope, ['alg', 'kid', 'payload', 'signature']), pending = command(suppliedPending, expected);
          const preimage = canonical(pending);
          need(envelope.alg === 'ES256' && envelope.kid === trust.kid && typeof envelope.payload === 'string'
            && envelope.payload.length <= 4096 && typeof envelope.signature === 'string' && /^[a-f0-9]{128}$/.test(envelope.signature));
          const bytes = encoder.encode(envelope.payload); need(bytes.length <= 4096);
          need(await crypto.subtle.verify({ name: 'ECDSA', hash: 'SHA-256' }, key, hex(envelope.signature), bytes));
          const ack = parse(envelope.payload);
          need(ack.protocol_version === 1 && ack.kind === 'ack' && ack.algorithm === 'ES256' && ack.audience === 'backoffice-offline'
            && ack.issuer === trust.issuer && ack.kid === trust.kid && ack.schema === 'command-receipt-proof-v1'
            && ack.hash_profile === profile && ack.code === 'accepted');
          need([...context, 'epoch', 'operation'].every(field => ack[field] === pending[field]));
          need(ack.result.object_id === pending.object_id && ack.result.revision === pending.base_revision + 1 && ack.result.value === pending.value);
          const digest = await crypto.subtle.digest('SHA-256', encoder.encode(preimage));
          const hash = [...new Uint8Array(digest)].map(byte => byte.toString(16).padStart(2, '0')).join('');
          need(ack.request_hash === hash); Object.freeze(ack.result); Object.freeze(ack); verified.set(ack, preimage); return ack;
        } catch { throw new AckError(); }
      }, binds(ack, suppliedPending) {
        try { need(verified.has(ack) && verified.get(ack) === canonical(command(suppliedPending, expected))); return true; }
        catch { throw new AckError(); }
      } });
    } catch { throw new AckError(); }
  }
  globalThis.CommandAck = Object.freeze({ create, preimage(input) {
    try { return canonical(command(input)); } catch { throw new AckError(); }
  }, AckError });
})();
