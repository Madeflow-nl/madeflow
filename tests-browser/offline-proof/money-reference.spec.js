// Echte Pythonhelpers in het geïsoleerde image; browserpariteit volgt apart.
const { test, expect } = require('./harness');
const { moneyOracle } = require('./money-oracle');
test('echte geldhelpers leveren vaste prijs-, btw-, verdelings- en coupurereferenties', () => {
  const oracle = moneyOracle();
  expect(oracle.cases).toHaveLength(30);
  expect(new Set(oracle.cases.map(item => item.id)).size).toBe(30);
  expect(oracle.cases.filter(item => item.expected.error).map(item => item.id)).toEqual([
    'allocate-cancelling-weights', 'allocate-empty',
  ]);
  const result = id => oracle.cases.find(item => item.id === id).expected;
  expect(result('positive-half')).toEqual({ value: '1.01' });
  expect(result('negative-half')).toEqual({ value: '-1.01' });
  expect(result('round-trip-nine')).toEqual({ stored: '1.834862', display: '2.00' });
  expect(result('derived-zero-discount')).toEqual({ value: '1.834862' });
  expect(result('derived-positive-micro-half')).toEqual({ value: '0.000001' });
  expect(result('derived-negative-micro-half')).toEqual({ value: '-0.000001' });
  expect(result('vat-regression').totals[1]).toBe('37.12');
  expect(result('vat-equal-rate-texts').buckets).toEqual([{ rate: '0.09', base_excl: '1.83', vat: '0.16' }]);
  expect(result('vat-group-versus-line').totals[1]).toBe('0.25');
  expect(result('vat-group-versus-line').per_line_vat).toEqual(['0.08', '0.08', '0.08']);
  expect(result('allocate-negative-last')).toEqual({ parts: ['0.01', '0.01', '0.01', '-0.01'] });
  expect(result('allocate-unrounded-single')).toEqual({ parts: ['1.234567'] });
  expect(result('cash-small-coins')).toEqual({ value: '0.15' });
  expect(result('cash-above-safe-cent-sum')).toEqual({ value: '270215977642229.73' });
});
