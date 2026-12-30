const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const { runOracle } = require('./oracle');
const { test, expect, prepare, closeProcess, SCOPE } = require('./harness');
let oracle;
test.use({ assets: { '/decimal.js': readFileSync(join(__dirname, 'decimal.js'), 'utf8') } });

test.beforeAll(() => {
  oracle = runOracle({ entry: 'tests/offline_proof/decimal_examples.py', schema: 'decimal-proof-v1' });
  expect(oracle.python).toBe('3.12.16');
  expect(oracle.precision).toBe(28);
  expect(oracle.rounding).toBe('HALF_EVEN');
  expect(oracle.cases.find(c => c.id === 'sixth-times-three').expected.value).toBe('0.5000000000000000000000000001');
  expect(oracle.cases.find(c => c.id === 'tie--2.675-HALF_UP').expected.value).toBe('-2.68');
});

test('berekent na koude offline start exact dezelfde decimalen als de gepinde Python-referentie', async ({ harness: h }) => {
  const context = await h.open();
  await prepare(context, h.url);
  await closeProcess(context);
  await h.stop();
  const page = await (await h.open('prepared', true)).newPage();
  await page.goto(h.url + '/orders' + SCOPE);
  const inputs = oracle.cases.map(({ expected, ...input }) => input); // Verwachtingen gaan nooit naar de browser.
  const actual = await page.evaluate(inputs => inputs.map(input => {
    try {
      let value = ProofDecimal.D(input.start);
      for (const step of input.steps) value = step.op === 'quantize'
        ? value.quantize(step.scale, step.mode) : value[step.op](step.value);
      return { id: input.id, value: input.format === undefined ? value.toString() : value.toFixed(input.format) };
    } catch (error) { return { id: input.id, error: error.code || error.message }; }
  }), inputs);
  expect(actual).toEqual(oracle.cases.map(({ id, expected }) => ({ id, ...expected })));
  expect(h.requests.some(request => request.includes('/orders'))).toBe(false);
});

test('weigert ongeldige proefdecimalen en verandert bestaande waarden niet', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url);
  const result = await page.evaluate(() => {
    const { D } = ProofDecimal;
    const saved = D('123.45');
    const errors = [() => D(NaN), () => D('NaN'), () => D('Infinity'), () => D(' 1'),
      () => D('1e999'), () => D('1'.repeat(129)), () => saved.div('0'),
      () => saved.quantize(2, 'UNKNOWN'), () => saved.quantize(999), () => D('1.001').toFixed(2),
      () => D('1e-256').div('10')]
      .map(action => { try { action(); return 'accepted'; } catch (error) { return error.code; } });
    return { errors, saved: saved.toString(), same: saved.cmp('123.4500'), lower: D('-2').cmp('-1'),
      greater: D('1e-100').cmp('0'), zero: D('-0.00').toString(), fixed: D('-0').toFixed(2),
      frozen: Object.isFrozen(saved) };
  });
  expect(result).toEqual({ errors: ['INPUT', 'INPUT', 'INPUT', 'INPUT', 'RANGE', 'RANGE',
    'DIVISION_BY_ZERO', 'ROUNDING_MODE', 'RANGE', 'INEXACT_FORMAT', 'RANGE'], saved: '123.45', same: 0,
    lower: -1, greater: 1, zero: '0', fixed: '0.00', frozen: true });
});

test('oracle weigert bronwijziging en bron buiten de werkplek vóór uitvoering', () => {
  const entry = 'tests/offline_proof/decimal_examples.py', schema = 'decimal-proof-v1';
  expect(() => runOracle({ entry, schema, modules: [{ name: 'recipes.services.calc.engine',
    path: 'recipes/services/calc/engine.py', sha256: '0'.repeat(64) }] })).toThrow('Oraclebron gewijzigd');
  expect(() => runOracle({ entry: '/etc/hosts', schema })).toThrow('Oraclebron buiten repository');
  expect(() => runOracle({ entry, schema: 'wrong-schema' })).toThrow('Ongeldig oraclebewijs');
});
