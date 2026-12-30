// REGRESSIE (checkout onderbalk "Voltooien"). De mobiele onderbalk opende bij
// >=2 betaalmethoden de betaalkeuze-sheet zonder het formulier te valideren, dus
// een klant kon een betaalmethode kiezen met een leeg formulier en werd dan pas
// teruggegooid. De fix: `openPaymentSheet` vraagt het formulier-component synchroon
// (event `checkout-attempt-complete` met proceed-callback) om eerst te valideren;
// de sheet gaat alleen open als alles is ingevuld, anders markeert het formulier de
// lege velden. Gelijk aan de desktop-knop.
//
// Faalt vóór de fix (sheet opent met leeg formulier), groen erna. Lokaal rookalarm:
// scripts/repro_submit_guard.py (Python-playwright; JS-runner is lokaal afwezig).

const { test, expect } = require('@playwright/test');
const { loadCheckoutScripts } = require('../helpers/checkout-scripts');

const CONFIG = {
  available_dates: [{ date: '2026-07-15' }],
  closed_dates: [],
  allowed_payment_methods: ['mollie', 'on_account'],
  payment_method_labels: { mollie: 'iDEAL', on_account: 'Op rekening' },
  vat_rates: {},
};
const ONE_LOCATION = [{ id: 5, name: 'Winkel', excluded_payment_methods: [] }];

async function bootCheckout(page) {
  await page.route('**/api/pickup-locations/**', (r) => r.fulfill({ json: ONE_LOCATION }));
  await page.route('**/api/checkout-config/slots/**', (r) => r.fulfill({ json: [{ start: '08:00', end: '10:00' }] }));
  await page.route('**/api/checkout-config/**', (r) => r.fulfill({ json: CONFIG }));

  await page.goto('/');
  await page.evaluate(() => {
    localStorage.clear();
    localStorage.setItem('cart', JSON.stringify([{ product_id: 1, quantity: 1, price: '3.95' }]));
  });
  await page.evaluate(() => {
    document.body.innerHTML =
      '<div id="form" x-data="checkout(\'\', {}, false)" @payment-method-changed.window="paymentMethod = $event.detail.method"></div>' +
      '<div id="bar" x-data="mobileCartDrawer(\'\')" @payment-method-changed.window="paymentMethod = $event.detail.method"' +
      ' @payment-methods-list-updated.window="paymentMethods = $event.detail.methods; paymentConfigLoaded = !!$event.detail.loaded"' +
      ' @submitting-changed.window="submitting = $event.detail.submitting"></div>';
  });
  await page.addScriptTag({ url: '/static/js/webshop/calendar-utils.js' });
  await page.addScriptTag({ url: '/static/js/webshop/cart-availability.js' });
  await page.addScriptTag({ url: '/static/js/webshop/checkout-payment-label.js' });
  await page.addScriptTag({ url: '/static/js/webshop/checkout-drawer.js' });
  await loadCheckoutScripts(page);
  await page.addScriptTag({ url: '/static/vendor/alpinejs-3.14.8.min.js' });
  await page.evaluate(() => { try { if (window.Alpine) Alpine.start(); } catch (e) { /* al gestart */ } });
  await page.waitForFunction(() => window.Alpine
    && Alpine.$data(document.querySelector('#form'))
    && Alpine.$data(document.querySelector('#form'))._idempotencyKey
    && Alpine.$data(document.querySelector('#bar')));
  await page.waitForTimeout(200);
}

// twee betaalmethoden -> onderbalk toont "Voltooien" en zou vroeger de sheet openen
const TWO_METHODS = [{ value: 'mollie', label: 'iDEAL' }, { value: 'on_account', label: 'Op rekening' }];

test('leeg formulier: onderbalk opent GEEN betaalkeuze en markeert de velden', async ({ page }) => {
  await bootCheckout(page);
  const r = await page.evaluate((methods) => {
    const bar = Alpine.$data(document.querySelector('#bar'));
    const form = Alpine.$data(document.querySelector('#form'));
    bar.paymentMethods = methods;
    form.fulfilmentType = 'pickup';
    bar.openPaymentSheet();
    return { sheetOpen: bar.paymentSheetOpen, errorCount: Object.keys(form.errors).length };
  }, TWO_METHODS);
  expect(r.sheetOpen).toBe(false);   // de kern: geen betaalkeuze met leeg formulier
  expect(r.errorCount).toBeGreaterThan(0); // formulier markeert de lege velden
});

test('compleet formulier: onderbalk opent de betaalkeuze wel', async ({ page }) => {
  await bootCheckout(page);
  const r = await page.evaluate((methods) => {
    const bar = Alpine.$data(document.querySelector('#bar'));
    const form = Alpine.$data(document.querySelector('#form'));
    bar.paymentMethods = methods;
    form.fulfilmentType = 'pickup';
    form.customerName = 'Jan de Vries';
    form.customerEmail = 'jan@example.com';
    form.customerPhone = '0612345678';
    form.selectedLocationId = 5;
    form.selectedDate = '2026-07-15';
    form.selectedSlot = '08:00';
    bar.openPaymentSheet();
    return { sheetOpen: bar.paymentSheetOpen, errorCount: Object.keys(form.errors).length };
  }, TWO_METHODS);
  expect(r.errorCount).toBe(0);     // formulier is valide
  expect(r.sheetOpen).toBe(true);   // dan mag de betaalkeuze open
});
