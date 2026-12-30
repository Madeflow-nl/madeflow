// Browser-unit-test voor de cap-tekort-rekenaar in
// static/js/webshop/cart-availability.js.
//
// `cartShortfall` bepaalt of de mand binnen de productie-limiet van de gekozen
// dag past. Dat getal stuurt de modal bij datumkeuze, dus het mag niet stil
// driften: te streng = onnodige modal, te soepel = de klant loopt alsnog tegen
// de server-muur bij het afrekenen.
//
// Draait lokaal via playwright.unit.config.js (geen server/auth).
// cart-availability.js is een IIFE die window.CartAvailability zet.

const { test, expect } = require('@playwright/test');

test.beforeEach(async ({ page }) => {
  await page.goto('/');
  await page.addScriptTag({ url: '/static/js/webshop/cart-availability.js' });
});

function shortfall(page, cart, cartCapacity) {
  return page.evaluate(
    ([c, cap]) => {
      localStorage.setItem('cart', JSON.stringify(c));
      return window.CartAvailability.cartShortfall(cap);
    },
    [cart, cartCapacity]
  );
}

const CAP_3 = { date: '2026-08-20', products: [
  { product_id: 1, name: 'Desembrood', available: 3, capacity: 10, sold_out: false }
] };

test('mand past -> geen tekort', async ({ page }) => {
  const rows = await shortfall(page, [{ product_id: 1, name: 'Desembrood', quantity: 3 }], CAP_3);
  expect(rows).toEqual([]);
});

test('meer dan het restant -> tekort met gevraagd en beschikbaar', async ({ page }) => {
  const rows = await shortfall(page, [{ product_id: 1, name: 'Desembrood', quantity: 5 }], CAP_3);
  expect(rows).toEqual([
    { product_id: 1, name: 'Desembrood', wanted: 5, available: 3 }
  ]);
});

test('varianten van hetzelfde product tellen op tot één regel', async ({ page }) => {
  const rows = await shortfall(page, [
    { product_id: 1, name: 'Desembrood', quantity: 2 },
    { product_id: 1, name: 'Desembrood half', quantity: 2 }
  ], CAP_3);
  expect(rows).toHaveLength(1);
  expect(rows[0].wanted).toBe(4);
});

test('product zonder cap in de payload wordt overgeslagen', async ({ page }) => {
  const rows = await shortfall(page, [{ product_id: 99, name: 'Croissant', quantity: 50 }], CAP_3);
  expect(rows).toEqual([]);
});

test('uitverkocht (restant 0) geeft een tekort', async ({ page }) => {
  const cap = { date: '2026-08-20', products: [
    { product_id: 1, name: 'Desembrood', available: 0, capacity: 10, sold_out: true }
  ] };
  const rows = await shortfall(page, [{ product_id: 1, name: 'Desembrood', quantity: 1 }], cap);
  expect(rows[0].available).toBe(0);
});

test('geen payload (fail-open) -> geen tekort', async ({ page }) => {
  const rows = await shortfall(page, [{ product_id: 1, name: 'Desembrood', quantity: 9 }], null);
  expect(rows).toEqual([]);
});

test('lege mand -> geen tekort', async ({ page }) => {
  const rows = await shortfall(page, [], CAP_3);
  expect(rows).toEqual([]);
});
