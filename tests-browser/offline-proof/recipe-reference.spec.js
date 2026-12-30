// Alleen referentiecontrole in Node/Docker; browserpariteit volgt afzonderlijk.
const { test, expect } = require('./harness');
const { recipeOracle } = require('./recipe-oracle');
test('echte Python-receptengine levert vaste niet-lege scenario-uitkomsten en weigert cycli', () => {
  const oracle = recipeOracle();
  expect(oracle.cases).toHaveLength(36);
  expect(new Set(oracle.cases.map(item => item.id)).size).toBe(36);
  expect(oracle.cases.filter(item => item.expected.error).map(item => item.id)).toEqual([
    'cycle-direct-q1', 'cycle-direct-q7', 'cycle-deep-q1', 'cycle-deep-q7',
  ]);
  const result = id => oracle.cases.find(item => item.id === id).expected.components;
  const weights = id => result(id).map(component => component.ingredients.map(item => item.grams));
  expect(weights('losses-q1')).toEqual([['770.00', '385.00']]);
  expect(weights('losses-q7')).toEqual([['5390.00', '2695.00']]);
  expect(weights('half-cent-grams-q1')).toEqual([['1.01', '1.01']]);
  expect(weights('gram-q1')).toEqual([['600.00', '400.00']]);
  expect(weights('pct-zero-q20')).toEqual([['1000.00', '650.00', '20.00', '0.00']]);
  expect(weights('equal-rest-components-q1')).toEqual([[], ['78.57'], ['1047.62', '523.81'], []]);
  expect(result('shared-sibling-q1').filter(item => item.recipe_id === 200)).toHaveLength(2);
  expect(result('natural-unscaled-q1').at(-1).ingredients[0].grams).toBe('200.00');
  expect(result('natural-unscaled-q7').at(-1).ingredients[0].grams).toBe('200.00');
  for (const item of oracle.cases) {
    expect(item.input.tenant_slug).toBe('tenant-a');
    if (item.expected.components) expect(item.expected.components.length).toBeGreaterThan(0);
    else expect(item.expected.error).toBe('CalculationError');
  }
});
