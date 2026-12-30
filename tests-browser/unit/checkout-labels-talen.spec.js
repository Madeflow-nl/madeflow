// Browser-unit-test voor batch 49T004: stap- en samenvattingslabels van de checkout in de
// paginataal (static/js/webshop/checkout-boeking.js). NL blijft woordelijk gelijk, ook
// zonder catalogus; met een catalogus komt elk label uit die catalogus.
//
// Draaien: npx playwright test --config=playwright.unit.config.js tests-browser/unit/checkout-labels-talen.spec.js

const { test, expect } = require('@playwright/test');
const { loadCheckoutScripts } = require('../helpers/checkout-scripts');

const FR = {
  'Wanneer en met hoeveel': 'Quand et combien de personnes',
  Datum: 'Date',
  Bezorgen: 'Livraison',
  Afhalen: 'Retrait',
  Locatie: 'Lieu',
  Afhaallocatie: 'Point de retrait',
  'Kies een datum': 'Choisissez une date',
  Afhaaldatum: 'Date de retrait',
  'Je boeking': 'Votre réservation',
  'Je bestelling': 'Votre commande',
  'Je afspraak': 'Votre rendez-vous',
};

function config(isBoeking) {
  return {
    available_dates: [{ date: '2026-10-04' }],
    closed_dates: [],
    product_blocks: [],
    cart_products: [{ product_id: 1, name: 'Desembrood', available_days: [7], conflicts: false }],
    allowed_payment_methods: ['mollie'],
    payment_method_labels: { mollie: 'Online betalen' },
    vat_rates: {},
    cart_is_boeking: isBoeking,
  };
}

async function labels(page, { taal, catalogus, isBoeking }) {
  await page.route('**/api/pickup-locations/**', (r) => r.fulfill({ json: [{ id: 5, name: 'Winkel', excluded_payment_methods: [] }] }));
  await page.route('**/api/checkout-config/slots/**', (r) => r.fulfill({ json: [] }));
  await page.route('**/api/checkout-config/**', (r) => r.fulfill({ json: config(isBoeking) }));
  await page.goto('/');
  await page.evaluate(([taal, catalogus]) => {
    localStorage.clear();
    localStorage.setItem('cart', JSON.stringify([{ product_id: 1, name: 'Desembrood', price: '4.50', quantity: 1 }]));
    document.documentElement.setAttribute('lang', taal);
    if (catalogus) window.django = { gettext: (s) => catalogus[s] || s };
    document.body.innerHTML = '<div id="app" x-data="checkout(\'\', {}, false)"></div>';
  }, [taal, catalogus]);
  for (const src of ['calendar-utils.js', 'cart-availability.js', 'checkout-boeking.js', 'checkout-payment-label.js', 'checkout-drawer.js']) {
    await page.addScriptTag({ url: '/static/js/webshop/' + src });
  }
  await loadCheckoutScripts(page);
  await page.addScriptTag({ url: '/static/vendor/alpinejs-3.14.8.min.js' });
  await page.evaluate(() => { try { if (window.Alpine) Alpine.start(); } catch (e) { /* al gestart */ } });
  await page.waitForFunction(() => window.Alpine
    && Alpine.$data(document.querySelector('#app'))
    && Alpine.$data(document.querySelector('#app'))._idempotencyKey);
  await page.waitForTimeout(300);
  return page.evaluate(() => {
    const d = Alpine.$data(document.querySelector('#app'));
    const uit = [d.stepOneLabel, d.locationLabel, d.dateLabel, d.summaryTitle, d.fulfilmentSummaryLabel];
    d.fulfilmentType = 'delivery';
    uit.push(d.stepOneLabel);
    return uit;
  });
}

test('NL zonder catalogus: woordelijk de bestaande labels', async ({ page }) => {
  expect(await labels(page, { taal: 'nl', catalogus: null, isBoeking: false })).toEqual(
    ['Afhalen', 'Afhaallocatie', 'Afhaaldatum', 'Je bestelling', 'Afhalen', 'Bezorgen'],
  );
});

test('Frans: gewone checkout uit de catalogus', async ({ page }) => {
  expect(await labels(page, { taal: 'fr', catalogus: FR, isBoeking: false })).toEqual(
    ['Retrait', 'Point de retrait', 'Date de retrait', 'Votre commande', 'Retrait', 'Livraison'],
  );
});

test('Frans: boeking uit de catalogus', async ({ page }) => {
  const uit = await labels(page, { taal: 'fr', catalogus: FR, isBoeking: true });
  expect(uit.slice(0, 5)).toEqual(['Date', 'Lieu', 'Choisissez une date', 'Votre réservation', 'Votre rendez-vous']);
});
