// Mobiele onderbalk en betaalkeuze (mobileCartDrawer in static/js/webshop/checkout-drawer.js)
// tonen hetzelfde totaal als de samenvatting: prijs plus opties plus tekst-toeslag.
// Vroeger telde de onderbalk alleen price * quantity, dus een workshop met tweede
// persoon stond daar op € 495 terwijl de klant € 745 betaalde.

const { test, expect } = require('@playwright/test');
const { loadCheckoutScripts } = require('../helpers/checkout-scripts');

async function drawer(page, items, shippingCost) {
  await page.goto('/');
  await page.evaluate(() => {
    window.__factories = {};
    window.Alpine = { data: (name, fn) => { window.__factories[name] = fn; } };
  });
  await page.addScriptTag({ url: '/static/js/webshop/checkout-payment-label.js' });
  await page.addScriptTag({ url: '/static/js/webshop/checkout-drawer.js' });
  await loadCheckoutScripts(page);
  return page.evaluate(({ items, shippingCost }) => {
    document.dispatchEvent(new Event('alpine:init'));
    const d = window.__factories.mobileCartDrawer('');
    d.items = items;
    d.shippingCost = shippingCost || 0;
    return { total: d.totalAmount, display: d.displayTotal };
  }, { items, shippingCost });
}

test('opties en tekst-toeslag tellen mee in het totaal van de onderbalk', async ({ page }) => {
  const r = await drawer(page, [
    { price: '495.00', options_total: '250.00', custom_text_fee: 0, quantity: 1 },
    { price: '4.50', options_total: 0, custom_text_fee: '1.00', quantity: 2 },
  ]);
  expect(r.total).toBeCloseTo(745 + 11, 2);
});

test('verzendkosten komen er in displayTotal bij', async ({ page }) => {
  const r = await drawer(page, [{ price: '10.00', options_total: '2.00', quantity: 1 }], 5);
  expect(r.display).toBeCloseTo(17, 2);
});

test('mandje zonder opties: ongewijzigd', async ({ page }) => {
  const r = await drawer(page, [{ price: '4.50', quantity: 3 }]);
  expect(r.total).toBeCloseTo(13.5, 2);
});
