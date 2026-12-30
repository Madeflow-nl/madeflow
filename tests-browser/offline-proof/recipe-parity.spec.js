const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const { test, expect, prepare, closeProcess, SCOPE } = require('./harness');
const { recipeOracle } = require('./recipe-oracle');
let oracle;
test.use({ assets: Object.fromEntries(['decimal', 'recipe-calculation'].map(name =>
  [`/${name}.js`, readFileSync(join(__dirname, `${name}.js`), 'utf8')])) });
test.beforeAll(() => {
  oracle = recipeOracle();
  expect(oracle.cases).toHaveLength(36);
});

test('geneste recepten en gewijzigde hoeveelheden rekenen na koude offline start gelijk aan de echte Python-engine', async ({ harness: h }) => {
  const context = await h.open();
  await prepare(context, h.url);
  await closeProcess(context);
  await h.stop();
  const page = await (await h.open('prepared', true)).newPage();
  await page.goto(h.url + '/orders' + SCOPE);
  const result = await page.evaluate(cases => {
    const before = JSON.stringify(cases);
    const actual = cases.map(({ id, input }) => {
      try { return { id, components: ProofRecipe.calculateComponents(input) }; }
      catch (error) { return { id, error: error.name }; }
    });
    return { actual, unchanged: JSON.stringify(cases) === before, sourceHash: ProofRecipe.sourceHash };
  }, oracle.cases.map(({ id, input }) => ({ id, input })));
  expect(result.sourceHash).toBe('d4352c6cdadc961dff417e6b189941c9aa02a4532880c85124a3aa14456afab0');
  expect(result.actual).toEqual(oracle.cases.map(({ id, expected }) => ({ id, ...expected })));
  expect(result.unchanged).toBe(true);
  expect(h.requests.some(request => request.includes('/orders'))).toBe(false);
});
