// REGRESSIE (webshop dag-overdracht naar checkout). Boot de echte `checkout`-
// Alpine-component lokaal met gemockte /api-calls en controleert of de op de
// assortimentpagina gekozen dag betrouwbaar op de checkout landt.
//
// Besluit OPTIE A: alleen de DAG reist mee; de keuze afhalen/bezorgen blijft een
// checkout-keuze. Dus in het locatieloze pad (bezorgen/zakelijk) moet de dag
// overleven EN de afhaal/bezorg-toggle zichtbaar blijven (preselected === false).
//
// Faalt vóór de fix (2 scenario's), groen erna. Lokaal rookalarm:
// scripts/repro_date_sync.py (Python-playwright; JS-runner is lokaal afwezig).

const { test, expect } = require('@playwright/test');
const { loadCheckoutScripts } = require('../helpers/checkout-scripts');

const X = '2026-07-01'; // origineel / availableDates[0]
const Y = '2026-07-15'; // door de klant gewijzigde dag

const CONFIG = {
  available_dates: [{ date: X }, { date: '2026-07-08' }, { date: Y }],
  closed_dates: [],
  allowed_payment_methods: ['mollie'],
  payment_method_labels: { mollie: 'iDEAL' },
  vat_rates: {},
};
const ONE_LOCATION = [{ id: 5, name: 'Winkel', excluded_payment_methods: [] }];

async function bootCheckout(page, { search, preselect, locations, fulfilmentMode }) {
  await page.route('**/api/pickup-locations/**', (r) => r.fulfill({ json: locations }));
  await page.route('**/api/checkout-config/slots/**', (r) => r.fulfill({ json: [] }));
  await page.route('**/api/checkout-config/**', (r) => r.fulfill({ json: CONFIG }));

  await page.goto('/' + (search || ''));

  await page.evaluate((pre) => {
    localStorage.clear();
    localStorage.setItem('cart', JSON.stringify([{ product_id: 1, quantity: 1 }]));
    if (pre) localStorage.setItem('checkout_preselect', JSON.stringify(pre));
  }, preselect || null);

  await page.evaluate((mode) => {
    document.body.innerHTML =
      '<div id="app" x-data="checkout(\'' + mode + "', {}, false)\"></div>";
  }, fulfilmentMode || '');

  await page.addScriptTag({ url: '/static/js/webshop/calendar-utils.js' });
  await page.addScriptTag({ url: '/static/js/webshop/cart-availability.js' });
  await page.addScriptTag({ url: '/static/js/webshop/checkout-payment-label.js' });
  await page.addScriptTag({ url: '/static/js/webshop/checkout-drawer.js' });
  await loadCheckoutScripts(page);
  await page.addScriptTag({ url: '/static/vendor/alpinejs-3.14.8.min.js' });

  await page.evaluate(() => { try { if (window.Alpine) Alpine.start(); } catch (e) { /* al gestart */ } });
  await page.waitForFunction(() => window.Alpine
    && Alpine.$data(document.querySelector('#app'))
    && Alpine.$data(document.querySelector('#app'))._idempotencyKey);
  await page.waitForTimeout(300);

  return page.evaluate(() => {
    const d = Alpine.$data(document.querySelector('#app'));
    return {
      selectedDate: d.selectedDate,
      fulfilmentType: d.fulfilmentType,
      preselected: d.preselected,
      dateLocked: d.dateLocked,
      dateUnavailable: d.dateUnavailable,
    };
  });
}

test('pickup: complete overdracht (date+location+fulfilment) → dag landt, compacte samenvatting', async ({ page }) => {
  const s = await bootCheckout(page, {
    search: '?date=' + Y + '&location=5&fulfilment=pickup', locations: ONE_LOCATION, fulfilmentMode: '',
  });
  expect(s.selectedDate).toBe(Y);
  expect(s.preselected).toBe(true);
});

test('pickup: localStorage-fallback (cart-icoon, compleet) → dag landt', async ({ page }) => {
  const s = await bootCheckout(page, {
    search: '', preselect: { date: Y, location: '5', fulfilment: 'pickup' }, locations: ONE_LOCATION, fulfilmentMode: '',
  });
  expect(s.selectedDate).toBe(Y);
  expect(s.preselected).toBe(true);
});

test('delivery/zakelijk zonder afhaallocatie → dag overleeft, toggle blijft zichtbaar', async ({ page }) => {
  const s = await bootCheckout(page, {
    search: '?date=' + Y + '&fulfilment=pickup', locations: [], fulfilmentMode: '',
  });
  expect(s.selectedDate).toBe(Y);       // mag niet leeg raken
  expect(s.preselected).toBe(false);    // optie A: afhaal/bezorg-keuze vrij
});

test('pickup met dag maar zonder location in overdracht → geen stille terugval naar X', async ({ page }) => {
  const s = await bootCheckout(page, {
    search: '?date=' + Y + '&fulfilment=pickup', locations: ONE_LOCATION, fulfilmentMode: '',
  });
  expect(s.selectedDate).toBe(Y);       // niet stil terug naar availableDates[0] (X)
  expect(s.preselected).toBe(false);
});

test('pickup_and_delivery met locatie → toggle blijft zichtbaar (preselected false), dag ingeklapt (dateLocked)', async ({ page }) => {
  const s = await bootCheckout(page, {
    search: '?date=' + Y + '&location=5&fulfilment=pickup', locations: ONE_LOCATION, fulfilmentMode: 'pickup_and_delivery',
  });
  expect(s.selectedDate).toBe(Y);
  expect(s.preselected).toBe(false);    // niet de afhaal-only samenvatting -> toggle blijft zichtbaar
  expect(s.dateLocked).toBe(true);      // geldige dag -> chipje, kalender ingeklapt
});

test('pickup_and_delivery zonder locatie (zakelijk) → dag ingeklapt tot chipje, toggle zichtbaar', async ({ page }) => {
  const s = await bootCheckout(page, {
    search: '?date=' + Y + '&fulfilment=pickup', locations: [], fulfilmentMode: 'pickup_and_delivery',
  });
  expect(s.selectedDate).toBe(Y);       // dag overleeft (geen locatie-check)
  expect(s.preselected).toBe(false);    // afhalen/bezorgen blijft kiesbaar
  expect(s.dateLocked).toBe(true);      // chipje + ingeklapte kalender
});

test('pickup_and_delivery met ongeldige voorgekozen dag → niet ingeklapt, kalender open voor her-keuze', async ({ page }) => {
  const s = await bootCheckout(page, {
    search: '?date=2026-07-22&location=5&fulfilment=pickup', locations: ONE_LOCATION, fulfilmentMode: 'pickup_and_delivery',
  });
  expect(s.dateUnavailable).toBe(true); // dag niet in availableDates -> "kies opnieuw"
  expect(s.dateLocked).toBe(false);     // geen chipje met een ongeldige dag
});
