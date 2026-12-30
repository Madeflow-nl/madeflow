// Toeslag kleine bestelling op de afrekenpagina (static/js/webshop/checkout-toeslag.js,
// docs/features/kleine-bestelling-toeslag.md). Puur weergave: de server rekent bij bestellen
// zelf; deze tests leggen vast dat het scherm hetzelfde laat zien.

const { test, expect } = require('@playwright/test');
const { loadCheckoutScripts } = require('../helpers/checkout-scripts');

const CONFIG = { kleine_bestelling: { grens: 15, bedrag: '5.00', vat_rate: '9.00' } };

async function checkout(page, { stuks, fulfilment = 'delivery', config = CONFIG }) {
  await page.goto('/');
  await page.evaluate(() => {
    window.__factories = {};
    window.Alpine = { data: (name, fn) => { window.__factories[name] = fn; } };
  });
  await page.addScriptTag({ url: '/static/js/webshop/calendar-utils.js' });
  await page.addScriptTag({ url: '/static/js/webshop/checkout-toeslag.js' });
  await loadCheckoutScripts(page);
  return page.evaluate(({ stuks, fulfilment, config }) => {
    document.dispatchEvent(new Event('alpine:init'));
    const c = window.__factories.checkout('pickup_and_delivery', {}, false, {});
    c.items = [{ price: '3.00', quantity: stuks, vat_slug: 'laag' }];
    c.vatRates = { laag: 9 };
    c.fulfilmentType = fulfilment;
    c.shippingFeePrice = 2.5;
    c.shippingFeeVatRate = 9;
    c.applyToeslagConfig(config);
    return { toeslag: c.toeslag, hint: c.toeslagHint, totaal: c.totalAmount, btw: c.vatAmount };
  }, { stuks, fulfilment, config });
}

test('13 stuks bezorgen: toeslag 5 en de hint met nog 2 stuks', async ({ page }) => {
  const r = await checkout(page, { stuks: 13 });
  expect(r.toeslag).toBe(5);
  expect(r.hint).toBe('Nog 2 stuks, dan vervalt de toeslag.');
  expect(r.totaal).toBeCloseTo(39 + 2.5 + 5, 2);
});

test('14 stuks: enkelvoud in de hint', async ({ page }) => {
  const r = await checkout(page, { stuks: 14 });
  expect(r.hint).toBe('Nog 1 stuk, dan vervalt de toeslag.');
});

test('precies 15 stuks: geen toeslag, geen hint', async ({ page }) => {
  const r = await checkout(page, { stuks: 15 });
  expect(r.toeslag).toBe(0);
  expect(r.hint).toBe('');
  expect(r.totaal).toBeCloseTo(45 + 2.5, 2);
});

test('afhalen: geen toeslag', async ({ page }) => {
  const r = await checkout(page, { stuks: 3, fulfilment: 'pickup' });
  expect(r.toeslag).toBe(0);
});

test('zonder kleine_bestelling in de config: geen toeslag', async ({ page }) => {
  const r = await checkout(page, { stuks: 3, config: { kleine_bestelling: null } });
  expect(r.toeslag).toBe(0);
});

test('btw-indicatie telt de btw van de toeslag mee', async ({ page }) => {
  const met = await checkout(page, { stuks: 13 });
  const zonder = await checkout(page, { stuks: 13, config: {} });
  expect(met.btw - zonder.btw).toBeCloseTo(5 * 9 / 109, 4);
});

test('mobiele onderbalk telt de toeslag mee in het totaal', async ({ page }) => {
  await page.goto('/');
  await page.evaluate(() => {
    window.__factories = {};
    window.Alpine = { data: (name, fn) => { window.__factories[name] = fn; } };
  });
  await page.addScriptTag({ url: '/static/js/webshop/checkout-payment-label.js' });
  await page.addScriptTag({ url: '/static/js/webshop/checkout-drawer.js' });
  const totaal = await page.evaluate(() => {
    document.dispatchEvent(new Event('alpine:init'));
    const d = window.__factories.mobileCartDrawer('');
    d.items = [{ price: '3.00', quantity: 13 }];
    d.shippingCost = 2.5;
    d.toeslag = 5;
    return d.displayTotal;
  });
  expect(totaal).toBeCloseTo(39 + 2.5 + 5, 2);
});
