// Eén oorspronkelijke scalar- of entityopdracht plus admissionblob; geen toegang of outboxtransport.
(() => {
  const prefix = 'command-json-ascii-v1\n', decoder = new TextDecoder('utf-8', { fatal: true, ignoreBOM: true });
  const metaFields = ['kind', 'id', 'revision', 'index', 'total', 'binding'];
  const typed = Object.getPrototypeOf(Uint8Array.prototype);
  const nativeLength = Object.getOwnPropertyDescriptor(typed, 'byteLength').get;
  const nativeBuffer = Object.getOwnPropertyDescriptor(typed, 'buffer').get;
  class AdmissionPackageError extends Error {
    constructor() { super('Opdracht en synchronisatiebewijs horen niet bij elkaar'); this.name = 'AdmissionPackageError'; }
  }
  const need = condition => { if (!condition) throw new AdmissionPackageError(); };
  const shape = (value, keys) => value && typeof value === 'object' && [Object.prototype, null].includes(Object.getPrototypeOf(value))
    && Reflect.ownKeys(value).length === keys.length && keys.every(key => {
      const descriptor = Object.getOwnPropertyDescriptor(value, key); return descriptor?.enumerable && Object.hasOwn(descriptor, 'value');
    });
  function array(value, count) {
    return Array.isArray(value) && Object.getPrototypeOf(value) === Array.prototype && value.length === count
      && Reflect.ownKeys(value).length === count + 1 && Array.from({ length: count }, (_, index) => {
        const descriptor = Object.getOwnPropertyDescriptor(value, index); return descriptor?.enumerable && Object.hasOwn(descriptor, 'value');
      }).every(Boolean);
  }
  function bytes(input) {
    need(input instanceof Uint8Array && Object.getPrototypeOf(input) === Uint8Array.prototype);
    const length = nativeLength.call(input);
    need(length > 0 && length <= 4096 && nativeBuffer.call(input) instanceof ArrayBuffer);
    const result = new Uint8Array(input); need(result.byteLength === length); return result;
  }
  function record(input, kind) {
    need(shape(input, ['meta', 'bytes', 'links'])); const m = input.meta, links = input.links;
    need(shape(m, metaFields) && m.kind === kind && typeof m.id === 'string' && m.id.length > 0 && m.id.length <= 80
      && m.revision === 1 && m.index === 0 && m.total === 1 && m.binding === null);
    need(array(links, kind === 'operation' ? 1 : 0));
    if (kind === 'operation') need(typeof links[0] === 'string' && links[0].length > 0 && links[0].length <= 80);
    return { meta: { ...m }, links: [...links], bytes: bytes(input.bytes) };
  }
  const meta = (kind, id) => ({ kind, id, revision: 1, index: 0, total: 1, binding: null });
  const hash = async buffer => [...new Uint8Array(await crypto.subtle.digest('SHA-256', buffer))]
    .map(value => value.toString(16).padStart(2, '0')).join('');
  async function createProfile(trust, expected, entity) {
    try {
      const verifier = await (entity ? CommandAdmission.createEntity(trust, expected) : CommandAdmission.create(trust, expected));
      const selectedPrefix = entity ? 'entity-json-utf8-v1\n' : prefix;
      async function checked(commandBytes, ticketBytes) {
        const text = decoder.decode(commandBytes); need(text.startsWith(selectedPrefix));
        const command = JSON.parse(text.slice(selectedPrefix.length)); need((entity ? EntityCommand.preimage(command) : CommandAck.preimage(command)) === text);
        const [admission, commandHash, ticketHash] = await Promise.all([
          verifier.verify(ticketBytes, command), hash(commandBytes), hash(ticketBytes),
        ]);
        verifier.binds(admission, command); return { command, admission, commandHash, ticketHash };
      }
      return Object.freeze({ async records(commandBytes, ticketBytes) {
        const copies = []; let released = false;
        try {
          copies.push(bytes(commandBytes)); copies.push(bytes(ticketBytes));
          const result = await checked(...copies), id = 'admission-' + result.ticketHash;
          const records = [{ meta: meta('operation', result.command.operation), bytes: copies[0], links: [id] },
            { meta: meta('blob', id), bytes: copies[1], links: [] }];
          released = true; return records;
        } catch { throw new AdmissionPackageError(); }
        finally { if (!released) for (const copy of copies) copy.fill(0); }
      }, async inspect(suppliedRecords, now) {
        const records = [];
        try {
          need(array(suppliedRecords, 2)); records.push(record(suppliedRecords[0], 'operation')); records.push(record(suppliedRecords[1], 'blob'));
          const result = await checked(records[0].bytes, records[1].bytes), id = 'admission-' + result.ticketHash;
          need(records[0].meta.id === result.command.operation && records[0].links[0] === id && records[1].meta.id === id);
          return Object.freeze({ operation: result.command.operation, commandHash: result.commandHash, ticketHash: result.ticketHash,
            status: verifier.status(result.admission, result.command, now) });
        } catch { throw new AdmissionPackageError(); }
        finally { for (const item of records) item.bytes.fill(0); }
      } });
    } catch { throw new AdmissionPackageError(); }
  }
  globalThis.AdmissionPackage = Object.freeze({ create: (trust, expected) => createProfile(trust, expected, false),
    createEntity: (trust, expected) => createProfile(trust, expected, true), AdmissionPackageError });
})();
