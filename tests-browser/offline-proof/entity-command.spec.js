const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const { test: base, expect, prepare, closeProcess, SCOPE } = require('./harness');
const { readSignedServer } = require('./pg-oracle');
const scope = { tenant: 'tenant-a', actor: 'actor-a', workspace: 'workspace-a' };
let fixture;
const test = base.extend({ assets: async ({}, use) => use({
  '/entity-command.js': readFileSync(join(__dirname, 'entity-command.js'), 'utf8'),
  '/storage.js': readFileSync(join(__dirname, 'storage.js'), 'utf8'),
}) });
test.beforeAll(async () => { test.setTimeout(1_800_000); fixture = (await readSignedServer()).entity; });
async function seed(page) {
  await page.evaluate(async ({ scope, commands, vectors }) => {
    const db = await ProofStore.open(scope);
    await db.begin('base-1', 1, 1); await db.append('base-1', [{ id: 'order-1', data: { amount: 10 } }]);
    await db.seal('base-1'); await db.activate('base-1', null);
    await db.edit('order-1', 'base-1', 0, 'operation-1', { commands, vectors }); db.close();
  }, { scope, commands: fixture.commands, vectors: fixture.byte_vectors });
}

test('entitycodec behoudt oorspronkelijke PostgreSQL-UTF8 na koude offline start en laat pending staan', async ({ harness: h }) => {
  const warm = await h.open(), page = await prepare(warm, h.url); await seed(page);
  await closeProcess(warm); await h.stop(); const requests = h.requests.length;
  const cold = await (await h.open('prepared', true)).newPage(); await cold.goto(h.url + '/klanten' + SCOPE);
  const result = await cold.evaluate(async scope => {
    const db = await ProofStore.open(scope), before = await db.pending(), { commands, vectors } = before[0].value;
    const all = [...commands, ...vectors.map(vector => vector.command)], originals = JSON.stringify(all);
    const hexes = all.map(command => [...new TextEncoder().encode(EntityCommand.preimage(command))]
      .map(byte => byte.toString(16).padStart(2, '0')).join(''));
    const orderIndependent = all.every(command => EntityCommand.preimage(Object.fromEntries(Object.entries(command).reverse()))
      === EntityCommand.preimage(command));
    const after = await db.pending(); db.close();
    return { hexes, orderIndependent, inputsPreserved: JSON.stringify(all) === originals,
      pendingPreserved: JSON.stringify(before) === JSON.stringify(after) };
  }, scope);
  expect(result).toEqual({ hexes: [...fixture.command_hex, ...fixture.byte_vectors.map(v => v.command_hex)],
    orderIndependent: true, inputsPreserved: true, pendingPreserved: true });
  expect(result.hexes[4]).not.toBe(result.hexes[5]); expect(h.requests).toHaveLength(requests);
});

test('ongeldige entityvelden, getters, Unicode en identiteiten behouden alle native pending', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url); await seed(page);
  const result = await page.evaluate(async scope => {
    const db = await ProofStore.open(scope), before = await db.pending(), [customer, order] = before[0].value.commands;
    const bad = [], add = (label, base, change) => { const c = structuredClone(base); change(c); bad.push([label, c]); };
    for (const base of [customer, order]) for (const key of Object.keys(base)) add(`${base.kind}-missing-${key}`, base, c => { delete c[key]; });
    for (const [field, values] of Object.entries({
      name: ['', '🥐'.repeat(81), 'a\0b', '\ud800', '\udfff', new String('Name'), null],
      email: ['é@x.invalid', 'a'.repeat(255), 'a@b.invalid\0', 'a@b.invalid\nextra', '\u00a0a@b.invalid', 'bad', true],
      workspace: ['', 'a'.repeat(81), 'valid\n', 'é', null], actor: ['other', 'writer_a\n'], schema: ['other'],
    })) for (const value of values) add(`${field}-${bad.length}`, customer, c => { c[field] = value; });
    for (const field of ['tenant', 'generation', 'epoch']) for (const value of [0, -1, 1.5, 1e9, true, '1', NaN, Infinity])
      add(`${field}-${bad.length}`, customer, c => { c[field] = value; });
    for (const value of [-1, 1e9, 0.5, true, '0', null, NaN, Infinity]) add(`value-${bad.length}`, order, c => { c.value = value; });
    for (const [base, keys] of [[customer, ['operation', 'client_uuid']], [order, ['customer_client', 'predecessor']]])
      for (const field of keys) for (const value of ['bad', base[field] + '\n', base[field].replace('-4000-', '-1000-')])
        add(`${field}-${bad.length}`, base, c => { c[field] = value; });
    add('self-predecessor', order, c => { c.predecessor = c.operation; });
    add('wrong-kind', customer, c => { c.kind = 'order'; }); add('extra', order, c => { c.extra = 1; });
    add('symbol', customer, c => { c[Symbol('extra')] = true; });
    add('non-enumerable', customer, c => { Object.defineProperty(c, 'name', { value: 'Name', enumerable: false }); });
    let reads = 0;
    for (const key of ['kind', 'name']) add(`getter-${key}`, customer, c => {
      Object.defineProperty(c, key, { enumerable: true, get() { reads++; return customer[key]; } });
    });
    for (const key of ['name', 'email']) add(`nested-getter-${key}`, customer, c => {
      c[key] = { get probe() { reads++; return 'x'; } };
    });
    bad.push(['null', null], ['array', []], ['date', new Date(0)], ['inherited', Object.create(customer)],
      ['proxy', new Proxy(customer, {})]);
    const failures = bad.map(([label, command]) => {
      try { EntityCommand.preimage(command); return [label, 'accepted']; } catch (error) { return [label, error.name]; }
    });
    const after = await db.pending(); db.close();
    return { failures, reads, preserved: JSON.stringify(before) === JSON.stringify(after) };
  }, scope);
  expect(result.failures.length).toBeGreaterThan(100);
  expect(result.failures.filter(([, name]) => name !== 'EntityCommandError')).toEqual([]);
  expect(result.reads).toBe(0); expect(result.preserved).toBe(true);
});

test('getypte codec bewaart mailtekens en geeft een onafhankelijk onveranderlijk resultaat', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url);
  const result = await page.evaluate(({ command, vector }) => {
    const input = Object.assign(Object.create(null), vector.command), text = EntityCommand.preimage(input);
    input.name = 'Later'; input.email = 'changed@example.invalid';
    const clone = JSON.parse(text.slice('entity-json-utf8-v1\n'.length));
    const boundary = { ...command, tenant: 999999999, generation: 999999999, epoch: 999999999,
      actor: 'writer_b', workspace: 'a'.repeat(80), name: 'a', email: ' '.repeat(254) };
    return { name: clone.name, email: clone.email, prefix: text.startsWith('entity-json-utf8-v1\n'),
      boundary: JSON.parse(EntityCommand.preimage(boundary).split('\n')[1]), frozenAPI: Object.isFrozen(EntityCommand) };
  }, { command: fixture.commands[0], vector: fixture.byte_vectors[0] });
  expect(result.name).toBe('🥐'.repeat(80)); expect(result.email).toBe('\x1c\t MiXeD@example.invalid \x1f');
  expect(result.prefix).toBe(true); expect(result.frozenAPI).toBe(true);
  expect(result.boundary).toMatchObject({ tenant: 999999999, generation: 999999999, epoch: 999999999,
    actor: 'writer_b', workspace: 'a'.repeat(80), name: 'a', email: ' '.repeat(254) });
});
