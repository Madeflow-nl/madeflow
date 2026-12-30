const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const { test, expect, prepare, closeProcess, SCOPE } = require('./harness');
const { discountOracle, DISCOUNT_SOURCE } = require('./oracle');
let oracle;
test.use({ assets: Object.fromEntries(['decimal', 'account-discount'].map(name =>
  [`/${name}.js`, readFileSync(join(__dirname, `${name}.js`), 'utf8')])) });
test.beforeAll(() => { oracle = discountOracle(); expect(oracle.cases).toHaveLength(16); });

test('persoonlijke korting rekent na procesexit zonder server exact gelijk aan de oorspronkelijke Pythonfunctie', async ({ harness: h }) => {
  const context = await h.open(); await prepare(context, h.url); await closeProcess(context); await h.stop();
  const page = await (await h.open('prepared', true)).newPage(); await page.goto(h.url + '/orders' + SCOPE);
  const result = await page.evaluate(cases => {
    const before = JSON.stringify(cases), actual = cases.map(({ id, input }) => {
      try { return { id, ...AccountDiscountProof.calculate(input) }; }
      catch (error) { return { id, error: error.code || error.name }; }
    });
    return { actual, unchanged: JSON.stringify(cases) === before, sourceHash: AccountDiscountProof.sourceHash };
  }, oracle.cases.map(({ id, input }) => ({ id, input })));
  expect(result.actual).toEqual(oracle.cases.map(({ id, expected }) => ({ id, ...expected })));
  expect(result.sourceHash).toBe(DISCOUNT_SOURCE.sha256); expect(result.unchanged).toBe(true);
  expect(h.requests.some(request => request.includes('/orders'))).toBe(false);
});

test('private kortingsinvoer weigert floats, ontbrekende velden en onbekende decimalen zonder volgende uitkomst te veranderen', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url);
  const result = await page.evaluate(() => {
    const good = { amount: '1.005', account: { discount_percentage: '-1' } }, invalid = [
      null, [], {}, { amount: '1' }, { account: null }, { ...good, extra: true },
      ...[1.005, false, 'NaN', 'Infinity', '', ' 1', '1 ', '1e257', '1e-257', '1'.repeat(129), '0'.repeat(257)]
        .map(amount => ({ amount, account: null })),
      ...[[], {}, 50, { discount_percentage: 50 }, { discount_percentage: 'NaN' }, { discount_percentage: ' 5' },
        { discount_percentage: '5', extra: true }].map(account => ({ amount: '1', account })),
      { amount: null, account: { discount_percentage: 'Infinity' } },
    ];
    const outcomes = invalid.map(input => {
      try { AccountDiscountProof.calculate(input); return 'accepted'; } catch (error) { return error.code || error.name; }
    });
    return { outcomes, after: AccountDiscountProof.calculate(good), unchanged: JSON.stringify(good) === '{"amount":"1.005","account":{"discount_percentage":"-1"}}' };
  });
  expect(result.outcomes).toHaveLength(25); expect(result.outcomes).not.toContain('accepted');
  expect(result.after).toEqual({ value: '1' }); expect(result.unchanged).toBe(true);
});
