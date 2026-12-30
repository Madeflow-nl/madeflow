// Browser-unit-test: de auto-reset van het 'betaald'-scherm wist nooit werk dat
// na de betaling begon (static/js/kassa/verkoop.js).
//
// Incident 5 sep 2026: verkoop afgerond om 12:05:40, een opgeslagen tafel
// teruggeladen om 12:06:03, en de 30-seconden auto-reset veegde daarna het
// mandje leeg. Het kladje was toen al verwijderd (delete-on-resume), dus de
// tafel was onherstelbaar weg.
//
// Sinds zaal v4 bestaat dat kladje-pad niet meer: een tafel is een echte order
// op de server, "Tafel opslaan" leegt het mandje en er valt niets terug te
// laden. Wat blijft is de regel eronder, en die bewaakt deze spec: de
// auto-reset raakt nooit een mandje met inhoud, hoe dat mandje er ook kwam.
//
// De kassa-scripts zijn globals (geen ES-modules), dus we laden ze via
// addScriptTag en stubben fetch. Draait lokaal via playwright.unit.config.js.

const { test, expect } = require('@playwright/test');

const KEY = 'kassa_test_verkoop_cart';

test.beforeEach(async ({ page }) => {
  await page.goto('/');
  await page.addScriptTag({ url: '/static/js/kassa/cart.js' });
  // verkoop.js gebruikt de mixin uit verkoop_losse_bon.js; shell.html laadt die ook eerst.
  await page.addScriptTag({ url: '/static/js/kassa/verkoop_losse_bon.js' });
  await page.addScriptTag({ url: '/static/js/kassa/pin_feedback.js' });
  await page.addScriptTag({ url: '/static/js/kassa/verkoop_betalen.js' });
  await page.addScriptTag({ url: '/static/js/kassa/verkoop.js' });
  await page.evaluate((k) => {
    localStorage.removeItem(k);
    window.fetch = function () {
      return Promise.resolve({ ok: true, json: function () { return Promise.resolve({}); } });
    };
    window.__kassa = window.kassaVerkoop();
    window.__kassa.cartStorageKey = k;
    window.__kassa._paidAutoResetMs = 40; // 30 s in productie; hier kort
  }, KEY);
});

function wachtOpReset(page) {
  // Ruim langer dan _paidAutoResetMs, zodat de timer zeker gevuurd heeft.
  return page.waitForTimeout(200);
}

test('werk dat na de betaling begint overleeft de auto-reset', async ({ page }) => {
  const res = await page.evaluate(async (k) => {
    var kassa = window.__kassa;
    kassa._completeSale({ total: '5.50', method: 'cash' });
    // De kassier begint alweer aan de volgende klant.
    kassa.addToCart({ productId: 7, qty: 1, product: { name: 'Brood' }, unitPrice: 3 });
    await new Promise(function (r) { setTimeout(r, 200); });
    return {
      lines: kassa.orderLines.length,
      step: kassa.checkoutStep,
      storage: localStorage.getItem(k),
    };
  }, KEY);

  expect(res.lines).toBe(1);
  expect(res.step).toBe('cart');
  expect(res.storage).not.toBeNull();
});

test('een leeg betaald-scherm valt wel gewoon terug', async ({ page }) => {
  await page.evaluate(() => {
    window.__kassa._completeSale({ total: '5.50', method: 'cash' });
  });
  await wachtOpReset(page);

  const res = await page.evaluate(() => ({
    step: window.__kassa.checkoutStep,
    result: window.__kassa.result,
  }));

  expect(res.step).toBe('cart');
  expect(res.result).toBeNull();
});

test('een product aanslaan op het betaald-scherm start een schone verkoop', async ({ page }) => {
  const res = await page.evaluate(() => {
    var kassa = window.__kassa;
    kassa._completeSale({ total: '5.50', method: 'cash' });
    kassa.addToCart({ productId: 7, qty: 1, product: { name: 'Brood' }, unitPrice: 3 });
    return { step: kassa.checkoutStep, lines: kassa.orderLines.length, result: kassa.result };
  });

  expect(res.step).toBe('cart');
  expect(res.lines).toBe(1);
  expect(res.result).toBeNull();
});
