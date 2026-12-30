// Getypte proefopdracht; dit verleent geen toegang en wijzigt geen lokale opslag.
(() => {
  const common = ['schema', 'tenant', 'actor', 'workspace', 'generation', 'epoch', 'operation', 'kind', 'client_uuid'];
  const profile = 'entity-json-utf8-v1\n';
  class EntityCommandError extends Error {
    constructor() { super('Klant- of bestelopdracht is ongeldig'); this.name = 'EntityCommandError'; }
  }
  const need = condition => { if (!condition) throw new EntityCommandError(); };
  const full = (pattern, value) => typeof value === 'string' && pattern.exec(value)?.[0] === value;
  const uuid = value => full(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/, value);
  const integer = (value, low = 0) => Number.isSafeInteger(value) && value >= low && value <= 999999999;
  function copy(input) {
    need(input && typeof input === 'object' && [Object.prototype, null].includes(Object.getPrototypeOf(input)));
    const kind = Object.getOwnPropertyDescriptor(input, 'kind')?.value;
    need(kind === 'customer' || kind === 'order');
    const fields = [...common, ...(kind === 'customer' ? ['name', 'email'] : ['customer_client', 'predecessor', 'value'])];
    need(Reflect.ownKeys(input).length === fields.length && fields.every(key => {
      const descriptor = Object.getOwnPropertyDescriptor(input, key);
      return descriptor?.enumerable && Object.hasOwn(descriptor, 'value')
        && typeof descriptor.value === (['tenant', 'generation', 'epoch', 'value'].includes(key) ? 'number' : 'string');
    }));
    return structuredClone(input);
  }
  function customer(command) {
    need(typeof command.name === 'string'); const points = [...command.name];
    need(points.length >= 1 && points.length <= 80 && points.every(point => {
      const code = point.codePointAt(0); return code !== 0 && !(code >= 0xd800 && code <= 0xdfff);
    }));
    need(typeof command.email === 'string' && command.email.length <= 254 && full(/^[\x01-\x7f]*$/, command.email));
    const mail = command.email.replace(/^[\x09-\x0d\x1c-\x20]+|[\x09-\x0d\x1c-\x20]+$/g, '');
    need(mail === '' || full(/^[A-Za-z0-9._+%-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$/, mail));
  }
  function preimage(input) {
    try {
      const command = copy(input);
      need(command.schema === 'entity-command-proof-v1' && integer(command.tenant, 1)
        && integer(command.generation, 1) && integer(command.epoch, 1) && ['writer_a', 'writer_b'].includes(command.actor)
        && full(/^[a-z0-9-]{1,80}$/, command.workspace) && uuid(command.operation) && uuid(command.client_uuid));
      if (command.kind === 'customer') customer(command);
      else need(integer(command.value) && uuid(command.customer_client) && uuid(command.predecessor)
        && command.predecessor !== command.operation);
      return profile + JSON.stringify(Object.fromEntries(Object.entries(command).sort(([a], [b]) => a < b ? -1 : a > b ? 1 : 0)));
    } catch { throw new EntityCommandError(); }
  }
  globalThis.EntityCommand = Object.freeze({ preimage, EntityCommandError });
})();
