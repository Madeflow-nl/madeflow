// Originele geselecteerde functie, geen model-/ORM-nabootsing of browserport.
const { test, expect } = require('./harness');
const { runOracle, discountOracle, DISCOUNT_SOURCE } = require('./oracle');
test('geselecteerde originele kortingsfunctie bewaart no-opprecisie en rekent HALF_EVEN', () => {
  const oracle = discountOracle(); expect(oracle.cases).toHaveLength(16);
  expect(new Set(oracle.cases.map(item => item.id)).size).toBe(16);
  expect(oracle.selection).toEqual({ module: 'proof_pricing_discount', file: '/proof/pricing/services.py', line: 101,
    globals: ['Decimal', 'TWO_PLACES', 'annotations', 'apply_account_discount'], forbiddenModules: [] });
  const value = id => oracle.cases.find(item => item.id === id).expected;
  expect(value('zero-discount')).toEqual({ value: '1.005' });
  expect(value('negative-zero')).toEqual({ value: '1.005' });
  expect(value('negative-clamp')).toEqual({ value: '1' });
  expect(value('half-even-down')).toEqual({ value: '0.02' });
  expect(value('half-even-up')).toEqual({ value: '0.04' });
  expect(value('negative-half')).toEqual({ value: '-0.02' });
  expect(value('no-account')).toEqual({ value: '1.234567' });
  expect(value('no-percentage')).toEqual({ value: '1.234567' });
  expect(value('no-amount')).toEqual({ value: null });
  expect(value('effective-group-price')).toEqual({ value: '8.08' });
  expect(value('quantize-overflow')).toEqual({ error: 'INVALID_OPERATION' });
});

test('AST-selectie weigert onbekende profielen, paden, namen en bronpins vóór containerstart', () => {
  for (const changed of [{ selection: 'anything' }, { name: 'pricing.services' }, { path: 'pricing/utils.py' },
    { sha256: '0'.repeat(64) }, { selection: undefined }]) {
    expect(() => runOracle({ entry: 'tests/offline_proof/discount_examples.py', schema: 'account-discount-proof-v1',
      modules: [{ ...DISCOUNT_SOURCE, ...changed }] })).toThrow('Onbekende oraclebronselectie');
  }
});
