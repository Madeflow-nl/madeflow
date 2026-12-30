const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const { test, expect, prepare, closeProcess, SCOPE } = require('./harness');
const { moneyOracle } = require('./money-oracle');
const { discountOracle, DISCOUNT_SOURCE } = require('./oracle');
const scope = { tenant: 'tenant-a', actor: 'actor-a', workspace: 'workspace-a' };
const rules = {
  'pricing/utils.py': '3e61454e2d68f147056e829e5103b951c2b3f6cc71eb33e7c6c128e67a3020bf',
  'pricing/vat.py': '882b878f6d6584cc4db878d27814488e4c8a4ba1093136a8c3330f68646817cf',
  'kassa/services/kastelling_bedragen.py': '9f99a9c90da132ee489fc00648e54370337b08a295295e5ff15da217dfb5fcd0',
  [DISCOUNT_SOURCE.path]: DISCOUNT_SOURCE.sha256,
};
const envelope = (op, payload) => ({ schema: 'money-input-proof-v1', scope, rules, currency: 'EUR', complete: true, op, payload });
let cases;
test.use({ assets: Object.fromEntries(['decimal', 'money-calculation', 'account-discount', 'money-contract', 'storage']
  .map(name => [`/${name}.js`, readFileSync(join(__dirname, `${name}.js`), 'utf8')])) });
test.beforeAll(() => {
  cases = [...moneyOracle().cases, ...discountOracle().cases.map(item => ({ ...item, op: 'account_discount' }))];
  expect(cases).toHaveLength(46);
});

test('43 complete geld- en kortingsreferenties blijven na koude offline start exact gelijk', async ({ harness: h }) => {
  const context = await h.open(); await prepare(context, h.url); await closeProcess(context); await h.stop();
  const page = await (await h.open('prepared', true)).newPage(); await page.goto(h.url + '/orders' + SCOPE);
  const good = cases.filter(item => !item.expected.error); expect(good).toHaveLength(43);
  const inputs = good.map(item => envelope(item.op, item.input));
  const result = await page.evaluate(({ inputs, scope }) => {
    const before = JSON.stringify(inputs), actual = inputs.map(input => MoneyProof.calculate(input, scope));
    return { actual, unchanged: before === JSON.stringify(inputs) };
  }, { inputs, scope });
  expect(result.actual).toEqual(good.map(item => ({ rules, currency: 'EUR', result: item.expected })));
  expect(result.unchanged).toBe(true); expect(h.requests.some(request => request.includes('/orders'))).toBe(false);
});

test('vreemde scope, incomplete regels, ongeldige getallen en rekenfouten bewaren echte pending en overlay', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url);
  const failures = cases.filter(item => item.expected.error).map(item => envelope(item.op, item.input));
  expect(failures).toHaveLength(3);
  const result = await page.evaluate(async ({ input, scope, failures }) => {
    const store = await ProofStore.open(scope);
    await store.begin('base-1', 1, 1); await store.append('base-1', [{ id: 'order-1', data: { amount: '10.00' } }]);
    await store.seal('base-1'); await store.activate('base-1', null);
    await store.edit('order-1', 'base-1', 0, 'operation-1', { amount: '12.00' });
    const before = await store.pending(), attempts = [], errors = [];
    const add = change => { const item = structuredClone(input); change(item); attempts.push([item, scope]); };
    for (const key of ['tenant', 'actor', 'workspace']) add(e => { e.scope[key] += '-other'; });
    for (const key of Object.keys(input)) add(e => { delete e[key]; });
    for (const key of Object.keys(input.rules)) add(e => { e.rules[key] = '0'.repeat(64); });
    add(e => { e.rules.extra = '0'.repeat(64); }); add(e => { delete e.rules['pricing/services.py']; });
    add(e => { e.extra = true; }); add(e => { e.scope.extra = true; }); add(e => { e.schema = 'unknown'; });
    add(e => { e.currency = 'USD'; }); add(e => { e.complete = 'true'; }); add(e => { e.complete = false; });
    add(e => { e.op = 'constructor'; }); add(e => { e.op = ['display']; });
    for (const value of [1.005, NaN, Infinity, null, true, '', 'NaN', 'Infinity', ' 1', '1 ', '1e257', '1e-257']) {
      add(e => { e.payload = [value]; });
    }
    add(e => { e.payload = ['1', '2']; }); add(e => { e.payload = new Array(1); e.payload.extra = '1'; });
    add(e => { e.payload.extra = 'ignored'; }); add(e => { e.payload = { 0: '1', length: 1 }; });
    for (const payload of [{ lines: [['1', '0.09']], incl: 'false' }, { lines: [['1']], incl: false },
      { lines: new Array(1), incl: false }, { lines: [['1', 0.09]], incl: false },
      { lines: [['1', '0.09']], incl: false, extra: true }]) add(e => { e.op = 'vat'; e.payload = payload; });
    for (const payload of [{ total: 1, weights: ['1'] }, { total: '1', weights: new Array(1) },
      { total: '1', weights: ['1'], extra: true }]) add(e => { e.op = 'allocate'; e.payload = payload; });
    for (const payload of [[], new Date(0), new Map(), new Set(), new Uint8Array(0), { '1': 1.5 }, { '1': Number.MAX_SAFE_INTEGER + 1 },
      { '1': '2' }, { '1.5': 2 }, { bad: 1 }, { ['1'.repeat(129)]: 1 }]) add(e => { e.op = 'cash'; e.payload = payload; });
    for (const payload of [{ amount: '1' }, { amount: 1, account: null },
      { amount: null, account: { discount_percentage: 'Infinity' } },
      { amount: '1', account: { discount_percentage: '5', extra: true } }]) add(e => { e.op = 'account_discount'; e.payload = payload; });
    attempts.push([input, undefined], [input, { ...scope, extra: true }], [input, null], [null, scope]);
    attempts.push(...failures.map(item => [item, scope]));
    for (const [item, expected] of attempts) {
      try {
        MoneyProof.calculate(item, expected);
        await store.edit('order-1', 'base-1', 1, 'must-not-save', { amount: '99.00' }); errors.push('accepted');
      } catch (error) { errors.push(error.name); }
    }
    const after = await store.pending(), current = await store.read('order-1'); store.close();
    return { errors, unchanged: JSON.stringify(before) === JSON.stringify(after), current,
      validAfter: MoneyProof.calculate(input, scope).result };
  }, { input: envelope('display', ['1.005']), scope, failures });
  expect(result.errors).toHaveLength(70); expect(result.errors).toEqual(new Array(70).fill('MoneyInputError'));
  expect(result.unchanged).toBe(true); expect(result.current.value).toEqual({ amount: '12.00' });
  expect(result.current.localRevision).toBe(1); expect(result.validAfter).toEqual({ value: '1.01' });
});

test('batchgrens, signed cash en resultaatkopieën veranderen de vastgepinde rekenregels niet', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url);
  const result = await page.evaluate(({ input, scope }) => {
    const run = (op, payload) => MoneyProof.calculate({ ...input, op, payload }, scope);
    const lines = Array.from({ length: 64 }, () => ['1', '0']);
    const weights = new Array(64).fill('1'), counts = Object.fromEntries(weights.map((_, i) => [String(i), 0]));
    const accepted = [run('vat', { incl: true, lines }).result.totals,
      run('allocate', { total: '64', weights }).result.parts.length, run('cash', counts).result,
      run('cash', { '-5': -3, '+1': 2 }).result];
    const rejected = [['vat', { incl: true, lines: [...lines, ['1', '0']] }],
      ['allocate', { total: '1', weights: [...weights, '1'] }], ['cash', { ...counts, '64': 0 }]];
    const errors = rejected.map(([op, payload]) => {
      try { run(op, payload); return 'accepted'; } catch (error) { return error.name; }
    });
    const first = run('display', ['1']); first.rules['pricing/utils.py'] = 'changed';
    let unclonable;
    try { run('cash', { '1': () => 1 }); } catch (error) { unclonable = error.name; }
    return { accepted, errors, unclonable, next: run('display', ['1']) };
  }, { input: envelope('display', ['1']), scope });
  expect(result).toEqual({ accepted: [['64', '0.00', '64'], 64, { value: '0.00' }, { value: '0.17' }],
    errors: new Array(3).fill('MoneyInputError'), unclonable: 'MoneyInputError',
    next: { rules, currency: 'EUR', result: { value: '1.00' } } });
});
