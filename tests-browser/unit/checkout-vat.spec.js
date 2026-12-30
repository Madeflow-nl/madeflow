// Browser-unit-test voor de btw-INDICATIE in de webshop-mand
// (static/js/webshop/checkout.js, COMMIT_7 van het btw-afronding-plan).
//
// checkout.js registreert Alpine.data('checkout', factory) op alpine:init. We
// stubben Alpine.data om die factory op te vangen, instantiëren 'm met test-items
// en lezen de getters. Borgt dat:
//  - vatAmount een (niet-crashende) indicatie is,
//  - het eindtotaal = subtotal + verzendkosten (= de som van de incl-prijzen =
//    het servergetal; de mand herrekent het eindbedrag niet op een nieuwe manier),
//  - 0%/gemengde tarieven en een lege mand geen JS-fout geven (Safari 14 baseline:
//    geen moderne JS in dit pad).

const { test, expect } = require('@playwright/test');
const { loadCheckoutScripts } = require('../helpers/checkout-scripts');

async function makeCheckout(page, { items, vatRates }) {
  await page.goto('/');
  await page.evaluate(() => {
    window.__factories = {};
    window.Alpine = { data: (name, fn) => { window.__factories[name] = fn; } };
  });
  // checkout.js leest CalendarUtils al bij het opbouwen van de state (monthNames).
  await page.addScriptTag({ url: '/static/js/webshop/calendar-utils.js' });
  await page.addScriptTag({ url: '/static/js/webshop/checkout-payment-label.js' });
  await page.addScriptTag({ url: '/static/js/webshop/checkout-drawer.js' });
  await loadCheckoutScripts(page);
  await page.evaluate(() => document.dispatchEvent(new Event('alpine:init')));
  return page.evaluate(({ items, vatRates }) => {
    const obj = window.__factories.checkout('pickup', {}, false);
    obj.items = items;
    obj.vatRates = vatRates;
    obj.fulfilmentType = 'pickup'; // verzendkosten = 0
    return { subtotal: obj.subtotal, vatAmount: obj.vatAmount, totalAmount: obj.totalAmount };
  }, { items, vatRates });
}

test('1 tarief (9%): btw is een indicatie, totaal = subtotal', async ({ page }) => {
  const r = await makeCheckout(page, {
    items: [{ price: '2.00', quantity: 3, vat_slug: 'laag' }],
    vatRates: { laag: 9 },
  });
  expect(r.subtotal).toBeCloseTo(6.0, 2);
  expect(r.totalAmount).toBeCloseTo(6.0, 2); // = som incl-prijzen = servergetal
  expect(r.vatAmount).toBeGreaterThan(0); // indicatie, niet 0
  expect(r.vatAmount).toBeLessThan(r.subtotal);
});

test('gemengde tarieven (9% + 21%): geen crash, btw telt op', async ({ page }) => {
  const r = await makeCheckout(page, {
    items: [
      { price: '2.00', quantity: 1, vat_slug: 'laag' },
      { price: '5.00', quantity: 1, vat_slug: 'hoog' },
    ],
    vatRates: { laag: 9, hoog: 21 },
  });
  expect(r.subtotal).toBeCloseTo(7.0, 2);
  expect(r.totalAmount).toBeCloseTo(7.0, 2);
  expect(r.vatAmount).toBeGreaterThan(0);
});

test('0%-product: geen deling door nul, btw 0', async ({ page }) => {
  const r = await makeCheckout(page, {
    items: [{ price: '3.00', quantity: 2, vat_slug: 'nul' }],
    vatRates: { nul: 0 },
  });
  expect(r.vatAmount).toBe(0);
  expect(r.totalAmount).toBeCloseTo(6.0, 2);
});

test('0%-product valt NIET terug op 9% als laag bestaat (?? niet ||)', async ({ page }) => {
  // Regressie: 0 is falsy, dus `vatRates[slug] || vatRates['laag']` pakte 9%.
  const r = await makeCheckout(page, {
    items: [{ price: '3.00', quantity: 2, vat_slug: 'nul' }],
    vatRates: { nul: 0, laag: 9 },
  });
  expect(r.vatAmount).toBe(0); // niet 0,50 (9% van 6,00 incl)
});

test('lege mand: geen crash, alles 0', async ({ page }) => {
  const r = await makeCheckout(page, { items: [], vatRates: { laag: 9 } });
  expect(r.subtotal).toBe(0);
  expect(r.vatAmount).toBe(0);
  expect(r.totalAmount).toBe(0);
});
