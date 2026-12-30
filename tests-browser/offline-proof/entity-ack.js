// Entity-ACK-verificatie: geen toegangslease, mappingwrite of afhandeling van pending.
(() => {
  const encoder = new TextEncoder(), decoder = new TextDecoder('utf-8', { fatal: true, ignoreBOM: true });
  const context = ['tenant', 'actor', 'workspace', 'generation'], profile = 'entity-json-utf8-v1';
  const fields = ['schema', ...context, 'epoch', 'operation', 'hash_profile', 'request_hash', 'code', 'result',
    'protocol_version', 'kind', 'issuer', 'kid', 'algorithm', 'audience'];
  const numeric = ['tenant', 'generation', 'epoch', 'protocol_version'];
  class EntityAckError extends Error {
    constructor() { super('Ontvangstbewijs past niet bij deze klant- of bestelopdracht'); this.name = 'EntityAckError'; }
  }
  const need = condition => { if (!condition) throw new EntityAckError(); };
  const full = (pattern, value) => typeof value === 'string' && pattern.exec(value)?.[0] === value;
  const uuid = value => full(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/, value);
  const integer = value => Number.isSafeInteger(value) && value >= 1 && value <= 999999999;
  const hex = value => Uint8Array.from(value.match(/../g), byte => parseInt(byte, 16));
  function shape(value, keys) {
    return value && typeof value === 'object' && [Object.prototype, null].includes(Object.getPrototypeOf(value))
      && Reflect.ownKeys(value).length === keys.length && keys.every(key => {
        const d = Object.getOwnPropertyDescriptor(value, key); return d?.enumerable && Object.hasOwn(d, 'value');
      });
  }
  function copy(value, keys) {
    need(shape(value, keys) && keys.every(key => typeof Object.getOwnPropertyDescriptor(value, key).value
      === (['tenant', 'generation'].includes(key) ? 'number' : 'string')));
    return structuredClone(value);
  }
  const typedArray = Object.getPrototypeOf(Uint8Array.prototype);
  const nativeLength = Object.getOwnPropertyDescriptor(typedArray, 'byteLength').get;
  const nativeBuffer = Object.getOwnPropertyDescriptor(typedArray, 'buffer').get;
  function snapshot(input) {
    need(input instanceof Uint8Array && Object.getPrototypeOf(input) === Uint8Array.prototype);
    const length = nativeLength.call(input);
    need(length > 0 && length <= 4096 && nativeBuffer.call(input) instanceof ArrayBuffer);
    const bytes = new Uint8Array(input); need(bytes.byteLength === length); return bytes;
  }
  function parse(text, keys, mapping = false) {
    const value = JSON.parse(text); need(shape(value, keys));
    if (mapping) need(shape(value.result, ['client_uuid', 'kind', 'server_id', 'server_uuid']));
    const stack = [];
    for (const token of text.matchAll(/"(?:\\.|[^"\\])*"|[{}]/g)) {
      if (token[0] === '{') stack.push(new Set());
      else if (token[0] === '}') stack.pop();
      else if (/^\s*:/.test(text.slice(token.index + token[0].length))) {
        const key = JSON.parse(token[0]), current = stack.at(-1); need(current && !current.has(key)); current.add(key);
        if (mapping && stack.length === 1 && numeric.includes(key))
          need(/^\s*:\s*(0|[1-9]\d*)(?=\s*[,}])/.test(text.slice(token.index + token[0].length)));
      }
    }
    return value;
  }
  function original(input) {
    const preimage = EntityCommand.preimage(input); need(preimage.startsWith(profile + '\n'));
    return { preimage, command: JSON.parse(preimage.slice(profile.length + 1)) };
  }
  function validate(ack, command, trust, expected) {
    need(ack.schema === 'entity-mapping-receipt-proof-v1' && ack.hash_profile === profile && ack.code === 'accepted'
      && ack.protocol_version === 1 && ack.kind === 'ack' && ack.algorithm === 'ES256' && ack.audience === 'backoffice-offline'
      && ack.issuer === trust.issuer && ack.kid === trust.kid);
    need(context.every(key => command[key] === expected[key] && ack[key] === expected[key])
      && ack.epoch === command.epoch && ack.operation === command.operation);
    const result = ack.result;
    need(result.kind === command.kind && result.client_uuid === command.client_uuid && uuid(result.server_uuid)
      && full(/^[1-9][0-9]{0,18}$/, result.server_id) && BigInt(result.server_id) <= 9223372036854775807n);
  }
  async function create(suppliedTrust, suppliedExpected) {
    try {
      const trust = copy(suppliedTrust, ['issuer', 'kid', 'spki']), expected = copy(suppliedExpected, context);
      need(trust.issuer === 'offline-proof-ack-issuer' && trust.kid === 'ack-key-1' && full(/^[a-f0-9]{182}$/, trust.spki));
      need(integer(expected.tenant) && integer(expected.generation) && ['writer_a', 'writer_b'].includes(expected.actor)
        && full(/^[a-z0-9-]{1,80}$/, expected.workspace));
      const key = await crypto.subtle.importKey('spki', hex(trust.spki), { name: 'ECDSA', namedCurve: 'P-256' }, false, ['verify']);
      const verified = new WeakMap();
      return Object.freeze({ async verify(suppliedBytes, suppliedCommand) {
        try {
          const bytes = snapshot(suppliedBytes), { command, preimage } = original(suppliedCommand);
          const envelope = parse(decoder.decode(bytes), ['alg', 'kid', 'payload', 'signature']);
          need(envelope.alg === 'ES256' && envelope.kid === trust.kid && typeof envelope.payload === 'string'
            && full(/^[a-f0-9]{128}$/, envelope.signature));
          const payloadBytes = encoder.encode(envelope.payload);
          need(payloadBytes.length <= 4096 && decoder.decode(payloadBytes) === envelope.payload);
          need(await crypto.subtle.verify({ name: 'ECDSA', hash: 'SHA-256' }, key, hex(envelope.signature), payloadBytes));
          const ack = parse(envelope.payload, fields, true); validate(ack, command, trust, expected);
          const digest = await crypto.subtle.digest('SHA-256', encoder.encode(preimage));
          need(ack.request_hash === [...new Uint8Array(digest)].map(byte => byte.toString(16).padStart(2, '0')).join(''));
          Object.freeze(ack.result); Object.freeze(ack); verified.set(ack, preimage); return ack;
        } catch { throw new EntityAckError(); }
      }, binds(ack, suppliedCommand) {
        try { need(verified.has(ack) && verified.get(ack) === original(suppliedCommand).preimage); return true; }
        catch { throw new EntityAckError(); }
      } });
    } catch { throw new EntityAckError(); }
  }
  globalThis.EntityAck = Object.freeze({ create, EntityAckError });
})();
