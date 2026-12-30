// Begrensde afzonderlijke entity- en scalarprofielen; oorspronkelijke bytes, geen import of bevestiging.
(() => {
  const encoder = new TextEncoder(), decoder = new TextDecoder('utf-8', { fatal: true, ignoreBOM: true });
  const typed = Object.getPrototypeOf(Uint8Array.prototype);
  const access = Object.fromEntries(['byteLength', 'byteOffset', 'buffer'].map(k => [k, Object.getOwnPropertyDescriptor(typed, k).get]));
  class WorkProfileError extends Error { constructor() { super('Lokaal werk en oorspronkelijke bewijzen passen niet bij elkaar'); this.name = 'WorkProfileError'; } }
  const need = condition => { if (!condition) throw new WorkProfileError(); };
  const canon = value => value === null || typeof value !== 'object' ? JSON.stringify(value)
    : Array.isArray(value) ? '[' + value.map(canon).join(',') + ']' : '{' + Object.keys(value).sort().map(k => JSON.stringify(k) + ':' + canon(value[k])).join(',') + '}';
  const same = (a, b) => canon(a) === canon(b);
  function copy(input) {
    let nodes = 0, chars = 0;
    function visit(v, depth) {
      need(++nodes <= 2048 && depth <= 12);
      if (v === null || typeof v === 'boolean') return v;
      if (typeof v === 'number') { need(Number.isFinite(v) && !Object.is(v, -0)); return v; }
      if (typeof v === 'string') { chars += v.length; need(chars <= 65536); return v; }
      need(v && typeof v === 'object');
      const array = Array.isArray(v), keys = Reflect.ownKeys(v);
      need(array ? Object.getPrototypeOf(v) === Array.prototype && v.length <= 32 && keys.length === v.length + 1
        : [Object.prototype, null].includes(Object.getPrototypeOf(v)) && keys.length <= 32);
      const out = array ? [] : Object.create(null), names = array ? Array.from({ length: v.length }, (_, i) => String(i)) : keys;
      for (const key of names) {
        need(typeof key === 'string' && key.length <= 128); chars += key.length; need(chars <= 65536);
        const d = Object.getOwnPropertyDescriptor(v, key); need(d?.enumerable && Object.hasOwn(d, 'value'));
        Object.defineProperty(out, key, { value: visit(d.value, depth + 1), enumerable: true, writable: true, configurable: true });
      }
      return out;
    }
    return visit(input, 0);
  }
  function bytes(input, max = 4096) {
    need(input instanceof Uint8Array && Object.getPrototypeOf(input) === Uint8Array.prototype);
    const length = access.byteLength.call(input), buffer = access.buffer.call(input);
    need(length > 0 && length <= max && buffer instanceof ArrayBuffer);
    return new Uint8Array(buffer, access.byteOffset.call(input), length).slice();
  }
  function list(input, count) {
    need(Array.isArray(input) && Object.getPrototypeOf(input) === Array.prototype && input.length === count && Reflect.ownKeys(input).length === count + 1);
    return Array.from({ length: count }, (_, i) => { const d = Object.getOwnPropertyDescriptor(input, i); need(d?.enumerable && Object.hasOwn(d, 'value')); return d.value; });
  }
  const meta = (kind, id) => ({ kind, id, revision: 1, index: 0, total: 1, binding: null });
  const record = (kind, id, data, links = []) => ({ meta: meta(kind, id), bytes: data, links });
  const hex = data => [...data].map(v => v.toString(16).padStart(2, '0')).join('');
  const freeze = value => { if (value && typeof value === 'object') { Object.values(value).forEach(freeze); Object.freeze(value); } return value; };
  function snapshotRecords(input) {
    const result = [];
    try {
      for (const [i, r] of list(input, 6).entries()) {
        need(r && [Object.prototype, null].includes(Object.getPrototypeOf(r)) && Reflect.ownKeys(r).length === 3);
        const fields = ['meta', 'links', 'bytes'].map(k => { const d = Object.getOwnPropertyDescriptor(r, k); need(d?.enumerable && Object.hasOwn(d, 'value')); return d.value; });
        result.push({ meta: copy(fields[0]), links: copy(fields[1]), bytes: bytes(fields[2], i === 5 ? 65536 : 4096) });
      }
      return result;
    } catch (e) { for (const r of result) r.bytes.fill(0); throw e; }
  }
  function expectedSnapshots(binding, commands, receipts, records) {
    const scope = JSON.stringify(['tenant', 'actor', 'workspace', 'generation'].map(k => binding.commandContext[k]));
    const [customer, order] = commands;
    need(customer.kind === 'customer' && order.kind === 'order' && customer.operation !== order.operation
      && customer.client_uuid !== order.client_uuid && order.predecessor === customer.operation && order.customer_client === customer.client_uuid);
    return commands.map((c, i) => ({
      identity: { scope, kind: c.kind, client_uuid: c.client_uuid, operation: c.operation,
        state: i ? 'pending' : 'confirmed', binding: i ? null : receipts[0].result, ...(i ? { customer: null } : {}) },
      transport: { scope, operation: c.operation, kind: c.kind, client_uuid: c.client_uuid, preimage: decoder.decode(records[i].bytes),
        status: i ? 'sent' : 'acknowledged', ack: i ? null : hex(records[3].bytes), ...(i ? { receivedAck: hex(records[4].bytes) } : {}) },
      mapping: i ? null : { ...receipts[0].result, scope, operation: c.operation, request_hash: receipts[0].request_hash },
    }));
  }
  function scalarEnvelope(input) {
    const text = decoder.decode(input), envelope = copy(JSON.parse(text)); need(text === canon(envelope)); return envelope;
  }
  function expectedScalar(binding, commands, receipts, records, supplied) {
    const scope = JSON.stringify(['tenant', 'actor', 'workspace', 'generation'].map(k => binding.commandContext[k]));
    const ids = list(supplied.chain.intents, 3).map(i => i.id), latest = supplied.chain.intents[2].value;
    const uuid = v => typeof v === 'string' && /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/.exec(v)?.[0] === v;
    need(ids.every(uuid) && new Set(ids).size === 3 && Number.isSafeInteger(latest) && latest >= 0 && latest <= 999999999);
    const [a, b] = commands;
    need(a.operation !== b.operation && a.object_id === b.object_id && a.effect === b.effect && a.epoch === b.epoch
      && b.base_revision === receipts[0].result.revision);
    const intents = ids.map((id, i) => ({ id, predecessor: i ? ids[i - 1] : null,
      value: i < 2 ? commands[i].value : latest, operation: i < 2 ? commands[i].operation : null, state: i ? 'pending' : 'acknowledged' }));
    const transports = commands.map((c, i) => ({ scope, objectId: c.object_id, intentId: ids[i], operation: c.operation,
      preimage: decoder.decode(records[i].bytes), status: i ? 'sent' : 'acknowledged', ack: i ? null : scalarEnvelope(records[3].bytes),
      issue: null, supersedes: null, supersededBy: null })).sort((a, b) => a.operation < b.operation ? -1 : 1);
    return { chain: { scope, objectId: a.object_id, localRevision: 5,
      base: { revision: receipts[0].result.revision, value: receipts[0].result.value }, deleted: false, review: null, intents },
      transports, issues: [], needsReview: false, visible: latest };
  }
  // Levenscyclus: snapshots vóór crypto; alleen de caller bezit vrijgegeven plaintextrecords.
  async function create(suppliedTrust, suppliedBinding, entity) {
    try {
      const trust = copy(suppliedTrust), binding = copy(suppliedBinding), c = binding.commandContext;
      const profileId = entity ? 'entity-work-profile' : 'scalar-work-profile', schema = profileId + '-v1', prefix = schema + '\n';
      need(same(Object.keys(trust).sort(), ['ack', 'admission']) && c && Number.isSafeInteger(c.generation) && c.generation > 0
        && same(binding, { vaultScope: { tenant: 'tenant-a', actor: 'actor-a', workspace: 'workspace-a' },
          commandContext: { tenant: 1, actor: 'writer_a', workspace: 'workspace-a', generation: c.generation } }));
      const adapter = await (entity ? AdmissionPackage.createEntity(trust.admission, c) : AdmissionPackage.create(trust.admission, c));
      const verifier = await (entity ? EntityAck.create(trust.ack, c) : CommandAck.create(trust.ack, c));
      async function inspect(input, now) {
        const records = [];
        try {
          records.push(...snapshotRecords(input));
          const text = decoder.decode(records[5].bytes); need(text.startsWith(prefix));
          const profile = copy(JSON.parse(text.slice(prefix.length)));
          need(text === prefix + canon(profile) && same(profile.binding, binding));
          const commands = records.slice(0, 2).map(r => {
            const text = decoder.decode(r.bytes), p = entity ? 'entity-json-utf8-v1\n' : 'command-json-ascii-v1\n'; need(text.startsWith(p));
            const command = JSON.parse(text.slice(p.length)); need((entity ? EntityCommand.preimage(command) : CommandAck.preimage(command)) === text); return command;
          });
          const admissions = [], receipts = [];
          for (let i = 0; i < 2; i++) {
            admissions.push(await adapter.inspect([records[i], records[2]], now));
            receipts.push(await verifier.verify(entity ? records[3 + i].bytes : scalarEnvelope(records[3 + i].bytes), commands[i]));
          }
          const ids = [commands[0].operation, commands[1].operation, 'admission-' + admissions[0].ticketHash,
            ...commands.map(c => 'receipt-' + c.operation), profileId];
          for (let i = 0; i < 6; i++) {
            need(same(records[i].meta, meta(i < 2 ? 'operation' : 'blob', ids[i])));
            need(same(records[i].links, i < 2 ? [ids[2]] : i === 2 ? [] : i < 5 ? [ids[i - 3]] : ids.slice(0, 5)));
          }
          const snapshots = entity ? expectedSnapshots(binding, commands, receipts, records) : expectedScalar(binding, commands, receipts, records, profile.snapshots);
          need(same(profile, { schema, binding, snapshots }));
          return freeze({ binding, snapshots, admissions });
        } catch { throw new WorkProfileError(); }
        finally { for (const r of records) r.bytes.fill(0); }
      }
      return Object.freeze({ inspect, async records(suppliedSnapshots, suppliedCommands, suppliedTicket, suppliedAcks, now) {
        const owned = [], records = []; let released = false;
        const own = value => { owned.push(bytes(value)); return owned.at(-1); };
        try {
          const snapshots = copy(suppliedSnapshots), commands = list(suppliedCommands, 2).map(own), ticket = own(suppliedTicket), acks = list(suppliedAcks, 2).map(own);
          const first = await adapter.records(commands[0], ticket); records.push(...first);
          const second = await adapter.records(commands[1], ticket);
          try { need(same(first[1].meta, second[1].meta) && same(first[1].links, second[1].links) && hex(first[1].bytes) === hex(second[1].bytes)); }
          catch (e) { second[0].bytes.fill(0); throw e; } finally { second[1].bytes.fill(0); }
          records.splice(1, 0, second[0]);
          for (let i = 0; i < 2; i++) records.push(record('blob', 'receipt-' + records[i].meta.id, acks[i], [records[i].meta.id]));
          records.push(record('blob', profileId, encoder.encode(prefix + canon({ schema, binding, snapshots })), records.map(r => r.meta.id)));
          await inspect(records, now); released = true; return records;
        } catch { throw new WorkProfileError(); }
        finally {
          for (const b of owned) if (!released || !records.some(r => r.bytes === b)) b.fill(0);
          if (!released) for (const r of records) r.bytes.fill(0);
        }
      } });
    } catch { throw new WorkProfileError(); }
  }
  globalThis.WorkProfile = Object.freeze({ create: (trust, binding) => create(trust, binding, true),
    createScalar: (trust, binding) => create(trust, binding, false), WorkProfileError });
})();
