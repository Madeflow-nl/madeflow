// Vaste scalar- en entityadmissionprofielen; geen toegang, receipt of opslagmutatie.
(() => {
  const duration = 30 * 86400000, encoder = new TextEncoder();
  const decoder = new TextDecoder('utf-8', { fatal: true, ignoreBOM: true });
  const contextFields = ['tenant', 'actor', 'workspace', 'generation'];
  const fields = [...contextFields, 'schema', 'protocol_version', 'kind', 'issuer', 'kid', 'algorithm',
    'audience', 'epoch', 'command_schema', 'issued_at', 'expires_at'];
  const numeric = ['tenant', 'generation', 'protocol_version', 'epoch', 'issued_at', 'expires_at'];
  const profile = 'command-json-ascii-v1\n';
  class AdmissionError extends Error {
    constructor() { super('Synchronisatiebewijs past niet bij deze opdracht'); this.name = 'AdmissionError'; }
  }
  const need = condition => { if (!condition) throw new AdmissionError(); };
  const full = (pattern, value) => typeof value === 'string' && pattern.exec(value)?.[0] === value;
  const integer = (value, low = 0, high = Number.MAX_SAFE_INTEGER) => Number.isSafeInteger(value) && value >= low && value <= high;
  const hex = value => Uint8Array.from(value.match(/../g), byte => parseInt(byte, 16));
  function shape(value, keys) {
    return value && typeof value === 'object' && [Object.prototype, null].includes(Object.getPrototypeOf(value))
      && Reflect.ownKeys(value).length === keys.length && keys.every(key => {
        const descriptor = Object.getOwnPropertyDescriptor(value, key); return descriptor?.enumerable && Object.hasOwn(descriptor, 'value');
      });
  }
  function copy(value, keys) {
    need(shape(value, keys) && keys.every(key => typeof Object.getOwnPropertyDescriptor(value, key).value
      === (['tenant', 'generation'].includes(key) ? 'number' : 'string')));
    const result = structuredClone(value); need(shape(result, keys)); return result;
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
  function parse(text, expectedKeys, numbers = []) {
    const value = JSON.parse(text); need(shape(value, expectedKeys));
    const keys = [...text.matchAll(/"(?:\\.|[^"\\])*"/g)].filter(match => /^\s*:/.test(text.slice(match.index + match[0].length)))
      .map(match => {
        const key = JSON.parse(match[0]);
        if (numbers.includes(key)) need(/^\s*:\s*(0|[1-9]\d*)(?=\s*[,}])/.test(text.slice(match.index + match[0].length)));
        return key;
      });
    need(keys.length === expectedKeys.length && new Set(keys).size === keys.length); return value;
  }
  function original(input, entity) {
    const prefix = entity ? 'entity-json-utf8-v1\n' : profile;
    const preimage = entity ? EntityCommand.preimage(input) : CommandAck.preimage(input); need(preimage.startsWith(prefix));
    const command = JSON.parse(preimage.slice(prefix.length));
    need(full(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/, command.operation));
    return { command, preimage };
  }
  function validate(value, trust, expected, command, entity) {
    need(value.schema === 'admission-proof-v1' && value.protocol_version === 1 && value.kind === 'admission'
      && value.algorithm === 'ES256' && value.audience === 'backoffice-offline'
      && value.issuer === trust.issuer && value.kid === trust.kid && value.command_schema === (entity ? 'entity-command-proof-v1' : 'command-proof-v1'));
    need(contextFields.every(key => value[key] === expected[key] && value[key] === command[key])
      && value.command_schema === command.schema && integer(value.epoch, 1, 999999999) && value.epoch === command.epoch);
    need(integer(value.issued_at, 0, Number.MAX_SAFE_INTEGER - duration) && integer(value.expires_at)
      && value.expires_at === value.issued_at + duration);
  }
  async function createProfile(suppliedTrust, suppliedExpected, entity) {
    try {
      const trust = copy(suppliedTrust, ['issuer', 'kid', 'spki']), expected = copy(suppliedExpected, contextFields);
      need(trust.issuer === 'offline-proof-admission-issuer' && trust.kid === 'admission-key-1' && full(/^[a-f0-9]{182}$/, trust.spki));
      need(integer(expected.tenant, 1, 999999999) && integer(expected.generation, 1, 999999999)
        && ['writer_a', 'writer_b'].includes(expected.actor) && full(/^[a-z0-9-]{1,80}$/, expected.workspace));
      const key = await crypto.subtle.importKey('spki', hex(trust.spki), { name: 'ECDSA', namedCurve: 'P-256' }, false, ['verify']);
      const verified = new WeakMap();
      function binds(proof, suppliedCommand) {
        try { need(verified.has(proof) && verified.get(proof) === original(suppliedCommand, entity).preimage); return true; }
        catch { throw new AdmissionError(); }
      }
      return Object.freeze({ async verify(suppliedBytes, suppliedCommand) {
        try {
          const bytes = snapshot(suppliedBytes), { command, preimage } = original(suppliedCommand, entity);
          const envelope = parse(decoder.decode(bytes), ['alg', 'kid', 'payload', 'signature']);
          need(envelope.alg === 'ES256' && envelope.kid === trust.kid && typeof envelope.payload === 'string'
            && full(/^[a-f0-9]{128}$/, envelope.signature));
          const payloadBytes = encoder.encode(envelope.payload);
          need(payloadBytes.length <= 4096 && decoder.decode(payloadBytes) === envelope.payload);
          need(await crypto.subtle.verify({ name: 'ECDSA', hash: 'SHA-256' }, key, hex(envelope.signature), payloadBytes));
          const proof = parse(envelope.payload, fields, numeric); validate(proof, trust, expected, command, entity);
          Object.freeze(proof); verified.set(proof, preimage); return proof;
        } catch { throw new AdmissionError(); }
      }, binds, status(proof, suppliedCommand, now) {
        binds(proof, suppliedCommand); need(integer(now));
        return Object.freeze({ epoch: proof.epoch, expiresAt: proof.expires_at, remainingMs: Math.max(0, proof.expires_at - now),
          firstSubmissionAllowed: proof.issued_at <= now && now < proof.expires_at });
      } });
    } catch { throw new AdmissionError(); }
  }
  globalThis.CommandAdmission = Object.freeze({ create: (trust, expected) => createProfile(trust, expected, false),
    createEntity: (trust, expected) => createProfile(trust, expected, true), AdmissionError });
})();
