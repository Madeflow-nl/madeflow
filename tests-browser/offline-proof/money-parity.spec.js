const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const { test, expect, prepare, closeProcess, SCOPE } = require('./harness');
const { moneyOracle } = require('./money-oracle');
let oracle;
test.use({ assets: Object.fromEntries(['decimal', 'money-calculation'].map(name =>
  [`/${name}.js`, readFileSync(join(__dirname, `${name}.js`), 'utf8')])) });
test.beforeAll(() => { oracle = moneyOracle(); expect(oracle.cases).toHaveLength(30); });

test('prijzen, btw, verdeelrestanten en cash rekenen koud offline exact gelijk aan de echte Pythonhelpers', async ({ harness: h }) => {
  const context = await h.open(); await prepare(context, h.url); await closeProcess(context); await h.stop();
  const page = await (await h.open('prepared', true)).newPage(); await page.goto(h.url + '/orders' + SCOPE);
  const result = await page.evaluate(cases => {
    const before = JSON.stringify(cases);
    const actual = cases.map(({ id, op, input }) => {
      try { return { id, ...ProofMoney.calculate({ op, input }) }; }
      catch (error) { return { id, error: error.name }; }
    });
    return { actual, unchanged: JSON.stringify(cases) === before, sourceHashes: ProofMoney.sourceHashes };
  }, oracle.cases.map(({ id, op, input }) => ({ id, op, input })));
  expect(result.actual).toEqual(oracle.cases.map(({ id, expected }) => ({ id, ...expected })));
  expect(result.sourceHashes).toEqual({
    'pricing/utils.py': '3e61454e2d68f147056e829e5103b951c2b3f6cc71eb33e7c6c128e67a3020bf',
    'pricing/vat.py': '882b878f6d6584cc4db878d27814488e4c8a4ba1093136a8c3330f68646817cf',
    'kassa/services/kastelling_bedragen.py': '9f99a9c90da132ee489fc00648e54370337b08a295295e5ff15da217dfb5fcd0',
  });
  expect(result.unchanged).toBe(true);
  expect(h.requests.some(request => request.includes('/orders'))).toBe(false);
  const failures = await page.evaluate(() => [
    { op: 'unknown', input: [] }, { op: 'cash', input: { '1': 9007199254740992 } },
    { op: 'cash', input: { '1': 1.5 } }, { op: 'cash', input: { '1.5': 2 } },
  ].map(input => { try { ProofMoney.calculate(input); return 'accepted'; } catch (error) { return error.name; } }));
  expect(failures).toEqual(new Array(4).fill('TypeError'));
});
