const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const { test: base, expect, prepare, closeProcess, SCOPE } = require('./harness');
const { readSignedServer } = require('./pg-oracle');
const A = '00000000-0000-4000-8000-000000000101', B = '00000000-0000-4000-8000-000000000102';
const C = '00000000-0000-4000-8000-000000000103';
let fixture, context;
const test = base.extend({ assets: async ({}, use) => use(Object.fromEntries([
  ...['command-ack', 'operation-chain'].map(name => ['/' + name + '.js', readFileSync(join(__dirname, name + '.js'), 'utf8')]),
  ['/chain-context.js', 'globalThis.CHAIN_CONTEXT=' + JSON.stringify(context) + ';'],
])) });
test.beforeAll(async () => {
  test.setTimeout(1_800_000); fixture = (await readSignedServer()).fixture;
  context = Object.fromEntries(['tenant', 'actor', 'workspace', 'generation'].map(key => [key, fixture.command[key]]));
});
async function start(page) {
  return page.evaluate(async ({ command, intent }) => {
    const store = await OperationChain.open(CHAIN_CONTEXT), opening = store.start(command, 10, intent);
    command.value = 99; await opening; const result = await store.inspect(1); store.close(); return result;
  }, { command: fixture.command, intent: A });
}
const inspect = page => page.evaluate(async () => { const store = await OperationChain.open(CHAIN_CONTEXT); try { return await store.inspect(1); } finally { store.close(); } });

test('12 blijft onveranderlijk transport terwijl15 als opvolgende intentie koud bewaard blijft', async ({ harness: h }) => {
  const warm = await h.open(), page = await prepare(warm, h.url), initial = await start(page);
  expect(initial.chain.base).toEqual({ revision: 0, value: 10 }); expect(initial.visible).toBe(12);
  expect(initial.transports[0].status).toBe('queued');
  const result = await page.evaluate(async ({ command, next }) => {
    const store = await OperationChain.open(CHAIN_CONTEXT), sent = await store.markSent(command.operation);
    await store.append(1, 1, next, 15); const state = await store.inspect(1);
    const repeated = await store.markSent(command.operation); store.close(); return { sent, repeated, state };
  }, { command: fixture.command, next: B });
  expect(result.sent).toBe(initial.transports[0].preimage); expect(result.repeated).toBe(result.sent);
  expect(result.state.chain.localRevision).toBe(2); expect(result.state.visible).toBe(15);
  expect(result.state.chain.base).toEqual(initial.chain.base);
  expect(result.state.chain.intents).toEqual([
    { id: A, predecessor: null, value: 12, operation: fixture.command.operation, state: 'pending' },
    { id: B, predecessor: A, value: 15, operation: null, state: 'pending' },
  ]);
  expect(result.state.transports).toEqual([{ ...initial.transports[0], status: 'sent' }]);
  await closeProcess(warm); await h.stop(); const requests = h.requests.length;
  const cold = await (await h.open('prepared', true)).newPage(); await cold.goto(h.url + '/orders' + SCOPE);
  expect(await inspect(cold)).toEqual(result.state); expect(h.requests).toHaveLength(requests);
});

test('twee tabs gebruiken lokale CAS zodat precies één opvolger wint en ander werk niet verdwijnt', async ({ harness: h }) => {
  const browser = await h.open(), one = await prepare(browser, h.url); await start(one);
  const two = await browser.newPage(); await two.goto(h.url + '/orders' + SCOPE);
  const append = (page, id, value) => page.evaluate(async ({ id, value }) => {
    const store = await OperationChain.open(CHAIN_CONTEXT);
    try { return await store.append(1, 1, id, value); } finally { store.close(); }
  }, { id, value });
  const outcomes = await Promise.allSettled([append(one, B, 15), append(two, C, 18)]);
  expect(outcomes.filter(r => r.status === 'fulfilled')).toEqual([{ status: 'fulfilled', value: 2 }]);
  expect(outcomes.filter(r => r.status === 'rejected')).toHaveLength(1);
  expect(outcomes.find(r => r.status === 'rejected').reason.message).toContain('ChainError');
  const state = await inspect(one); expect(state.chain.intents).toHaveLength(2);
  expect(state.chain.intents[1].predecessor).toBe(A);
  expect(state.visible).toBe(outcomes[0].status === 'fulfilled' ? 15 : 18);
  expect(state.transports[0].preimage).toContain('"value":12'); expect(state.transports[0].status).toBe('queued');
  expect(await inspect(two)).toEqual(state);
});

test('late unieke transportfout rolt de nieuwe keten terug; foutieve invoer en scope behouden bestaande intenties', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url), before = await start(page);
  const result = await page.evaluate(async ({ command, intent }) => {
    const store = await OperationChain.open(CHAIN_CONTEXT), errors = []; let reads = 0;
    try {
      for (const c of [command, { ...command, object_id: 2 }]) {
        try { await store.start(c, 10, intent); errors.push('accepted'); } catch (error) { errors.push(error.name); }
      }
      const inputs = [{ ...command, schema: 'other' }, { ...command, operation: command.operation + '\n' },
        { ...command, tenant: 2 }, { ...command, generation: 2 }, { ...command, object_id: 0 },
        { ...command, effect: 'true' }, { ...command, value: { get probe() { reads++; return 12; } } }];
      for (const input of inputs) { try { await store.start(input, 10, intent); errors.push('accepted'); } catch (error) { errors.push(error.name); } }
      for (const args of [[1, 0, intent, 15], [1, 2, intent, 15], [1, 1, intent, 15], [1, 1, command.operation, NaN]]) {
        try { await store.append(...args); errors.push('accepted'); } catch (error) { errors.push(error.name); }
      }
      const foreign = await OperationChain.open({ ...CHAIN_CONTEXT, tenant: 2 });
      const hidden = await foreign.inspect(1);
      try { await foreign.markSent(command.operation); errors.push('accepted'); } catch (error) { errors.push(error.name); }
      foreign.close(); const changedGeneration = await OperationChain.open({ ...CHAIN_CONTEXT, generation: 2 });
      const generationHidden = await changedGeneration.inspect(1); changedGeneration.close();
      return { errors, reads, hidden, generationHidden, state: await store.inspect(1), rolledBack: await store.inspect(2) };
    } finally { store.close(); }
  }, { command: fixture.command, intent: A });
  expect(result.errors).toEqual(['ConstraintError', 'ConstraintError', ...new Array(12).fill('ChainError')]);
  expect(result.reads).toBe(0); expect(result.hidden).toBeNull(); expect(result.generationHidden).toBeNull();
  expect(result.rolledBack).toBeNull(); expect(result.state).toEqual(before);
});

test('de begrensde keten weigert een65ste intentie en callerwijzigingen veranderen opgeslagen bytes niet', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url); await start(page);
  const result = await page.evaluate(async operation => {
    const original = { ...CHAIN_CONTEXT }, opening = OperationChain.open(original); original.tenant = 2;
    const store = await opening;
    try {
      for (let revision = 1; revision < 64; revision++)
        await store.append(1, revision, '00000000-0000-4000-8000-' + String(revision).padStart(12, '0'), revision);
      const before = await store.inspect(1); let rejected;
      try { await store.append(1, 64, '00000000-0000-4000-8000-000000000099', 999999999); rejected = 'accepted'; }
      catch (error) { rejected = error.name; }
      const copy = await store.inspect(1); copy.chain.intents[0].value = 99; copy.transports[0].preimage = 'changed';
      const same = JSON.stringify(before) === JSON.stringify(await store.inspect(1));
      const sent = await store.markSent(operation); return { rejected, same, count: before.chain.intents.length, sent, expected: before.transports[0].preimage };
    } finally { store.close(); }
  }, fixture.command.operation);
  expect(result.rejected).toBe('ChainError'); expect(result.count).toBe(64); expect(result.same).toBe(true); expect(result.sent).toBe(result.expected);
});

test('transportidentiteit blijft tenantbreed uniek over generatie, actor en workspace', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url); await start(page);
  const result = await page.evaluate(async ({ command, intent }) => {
    const original = await OperationChain.open(CHAIN_CONTEXT); await original.markSent(command.operation);
    const before = await original.inspect(1), results = [];
    for (const change of [{ generation: 2 }, { actor: 'writer_b' }, { workspace: 'workspace-new' }]) {
      const other = await OperationChain.open({ ...CHAIN_CONTEXT, ...change }); let error, sent;
      try { await other.start({ ...command, ...change, value: 15 }, 10, intent); error = 'accepted'; } catch (e) { error = e.name; }
      try { await other.markSent(command.operation); sent = 'accepted'; } catch (e) { sent = e.name; }
      results.push({ error, sent, state: await other.inspect(1) }); other.close();
    }
    const foreignContext = { ...CHAIN_CONTEXT, tenant: 2, actor: 'writer_b', workspace: 'workspace-b' };
    const foreign = await OperationChain.open(foreignContext);
    await foreign.start({ ...command, ...foreignContext, object_id: 2, value: 18 }, 10, intent);
    await foreign.markSent(command.operation); const separate = await foreign.inspect(2); foreign.close();
    const unchanged = JSON.stringify(before) === JSON.stringify(await original.inspect(1)); original.close();
    return { results, unchanged, separate: { visible: separate.visible, operation: separate.transports[0].operation, status: separate.transports[0].status } };
  }, { command: fixture.command, intent: B });
  expect(result.results).toEqual(new Array(3).fill({ error: 'ConstraintError', sent: 'ChainError', state: null }));
  expect(result.unchanged).toBe(true);
  expect(result.separate).toEqual({ visible: 18, operation: fixture.command.operation, status: 'sent' });
});
