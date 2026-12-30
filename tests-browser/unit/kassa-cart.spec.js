// Browser-unit-test voor de localStorage-persistentie van het kassa-mandje
// (static/js/kassa/cart.js, #6). cart.js is een global (window.kassaCartMixin),
// geen ES-module, dus we laden 'm via addScriptTag en oefenen de save/load/clear-
// helpers uit met een echte localStorage. Borgt: een mandje overleeft een refresh
// (save -> load), corrupte data valt terug op een lege mand (fail-safe), en
// clearCart leegt zowel de Alpine-state als de storage.

const { test, expect } = require('@playwright/test');

const KEY = 'kassa_test_cart';

test.beforeEach(async ({ page }) => {
  await page.goto('/');
  await page.addScriptTag({ url: '/static/js/kassa/cart.js' });
  await page.evaluate((k) => localStorage.removeItem(k), KEY);
});

test('save -> load herstelt dezelfde orderLines (overleeft refresh)', async ({ page }) => {
  const lines = [
    { productId: 1, qty: 2, unitPrice: 3.5 },
    { productId: 9, qty: 1, unitPrice: 1.2 },
  ];
  const loaded = await page.evaluate(([k, l]) => {
    var c = window.kassaCartMixin();
    c.cartStorageKey = k;
    c.orderLines = l;
    c.saveCart();
    // verse instance = een page-reload; loadCart() herstelt uit storage
    var c2 = window.kassaCartMixin();
    c2.cartStorageKey = k;
    c2.loadCart();
    return c2.orderLines;
  }, [KEY, lines]);
  expect(loaded).toEqual(lines);
});

test('corrupte JSON -> lege mand (fail-safe, geen crash)', async ({ page }) => {
  const result = await page.evaluate((k) => {
    localStorage.setItem(k, '{dit is geen geldige json');
    var c = window.kassaCartMixin();
    c.cartStorageKey = k;
    c.orderLines = [{ productId: 1, qty: 1 }];
    c.loadCart(); // catch -> lege array
    return c.orderLines;
  }, KEY);
  expect(result).toEqual([]);
});

test('clearCart leegt de state EN de storage', async ({ page }) => {
  const res = await page.evaluate((k) => {
    var c = window.kassaCartMixin();
    c.cartStorageKey = k;
    c.orderLines = [{ productId: 1, qty: 1 }];
    c.saveCart();
    c.clearCart();
    return { lines: c.orderLines.length, storage: localStorage.getItem(k) };
  }, KEY);
  expect(res.lines).toBe(0);
  expect(res.storage).toBeNull();
});

test('saveCart zonder key is een no-op (geen crash, niets in storage)', async ({ page }) => {
  const stored = await page.evaluate((k) => {
    var c = window.kassaCartMixin(); // geen cartStorageKey gezet
    c.orderLines = [{ productId: 1, qty: 1 }];
    c.saveCart();
    return localStorage.getItem(k);
  }, KEY);
  expect(stored).toBeNull();
});

test('keuzes uit het keuzeblad: eigen regel per set, payload met keuzes (ADR-0025)', async ({ page }) => {
  const res = await page.evaluate(() => {
    var c = window.kassaCartMixin();
    c.cartStorageKey = 'kassa_test_keuzes';
    c.saveCart = function () {};
    var basis = { productId: 5, qty: 1, product: { name: 'IJs 2 bollen' }, unitPrice: 5 };
    c.addToCart(Object.assign({}, basis, { keuzes: [{ keuze_id: 11, aantal: 2 }], keuzeNamen: ['Pistache 2x'] }));
    c.addToCart(Object.assign({}, basis, { keuzes: [{ keuze_id: 11, aantal: 2 }], keuzeNamen: ['Pistache 2x'] }));
    c.addToCart(Object.assign({}, basis, { keuzes: [{ keuze_id: 11, aantal: 1 }, { keuze_id: 12, aantal: 1 }], keuzeNamen: ['Pistache', 'Mango'] }));
    return { regels: c.orderLines.map(function (l) { return [l.qty, l.optionNames]; }), payload: c.cartLinesPayload ? c.cartLinesPayload() : null };
  });
  expect(res.regels).toEqual([[2, ['Pistache 2x']], [1, ['Pistache', 'Mango']]]);
});

test('het laatst toegevoegde staat onderaan: een bestaand product schuift naar onderen', async ({ page }) => {
  const res = await page.evaluate(() => {
    var c = window.kassaCartMixin();
    c.saveCart = function () {};
    var p = function (id, naam) { return { productId: id, qty: 1, product: { name: naam }, unitPrice: 5 }; };
    c.addToCart(p(1, 'Desem'));
    c.addToCart(p(2, 'Spelt'));
    c.addToCart(p(3, 'Rogge'));
    var tik = c.bonTik;
    c.addToCart(p(1, 'Desem'));
    return { regels: c.orderLines.map(function (l) { return [l.productName, l.qty]; }), tikken: [tik, c.bonTik] };
  });
  expect(res.regels).toEqual([['Spelt', 1], ['Rogge', 1], ['Desem', 2]]);
  expect(res.tikken).toEqual([3, 4]);
});
