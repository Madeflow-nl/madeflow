// Betaalkeuze op één plek, één eindactie (13 sep 2026).
//
// Vroeger stond er in de desktop-zijbalk een eigen methodelijst plus eindknop, en
// bevestigde de mobiele sheet door die verborgen knop via een brede selector aan te
// klikken. Nu openen alle "Kies betaalwijze"-knoppen dezelfde keuze in
// mobileCartDrawer(); alleen confirmPayment() vraagt via `checkout-confirm` om de
// bestelling. Borgt:
//  - bevestigen plaatst precies één bestelling, ook bij dubbelklik,
//  - nul methoden opent niets en plaatst niets (fail-closed),
//  - één methode gaat direct naar de eindactie,
//  - de in de keuze gekozen methode staat in de payload,
//  - een knop in het formulier opent dezelfde keuze.
// De eventbrug-attributen hieronder spiegelen checkout.html en _sticky_bar.html;
// shop/tests_checkout_flow.py borgt dat de templates ze echt bevatten.

const { test, expect } = require('@playwright/test');
const { loadCheckoutScripts } = require('../helpers/checkout-scripts');

const LOCATION = [{ id: 5, name: 'Winkel', excluded_payment_methods: [] }];

function config(methods) {
  const labels = { mollie: 'Online betalen', cod: 'Afrekenen bij afhalen', on_account: 'Op rekening' };
  return {
    available_dates: [{ date: '2026-07-15' }],
    closed_dates: [],
    allowed_payment_methods: methods,
    payment_method_labels: Object.fromEntries(methods.map((m) => [m, labels[m]])),
    vat_rates: {},
  };
}

async function boot(page, methods) {
  const posted = [];
  await page.route('**/api/pickup-locations/**', (r) => r.fulfill({ json: LOCATION }));
  await page.route('**/api/checkout-config/slots/**', (r) => r.fulfill({ json: [] }));
  await page.route('**/api/checkout-config/**', (r) => r.fulfill({ json: config(methods) }));
  await page.route('**/api/orders/', async (r) => {
    posted.push(JSON.parse(r.request().postData()));
    await new Promise((res) => setTimeout(res, 150));
    await r.fulfill({ json: { tracking_token: '' } });
  });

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
      ' @submitting-changed.window="submitting = $event.detail.submitting"></div>' +
      '<button id="checkout-submit"></button>';
  });
  await page.addScriptTag({ url: '/static/js/webshop/calendar-utils.js' });
  await page.addScriptTag({ url: '/static/js/webshop/cart-availability.js' });
  await page.addScriptTag({ url: '/static/js/webshop/checkout-payment-label.js' });
  await page.addScriptTag({ url: '/static/js/webshop/checkout-drawer.js' });
  await loadCheckoutScripts(page);
  await page.addScriptTag({ url: '/static/vendor/alpinejs-3.14.8.min.js' });
  await page.waitForFunction(() => window.Alpine
    && Alpine.$data(document.querySelector('#form'))
    && Alpine.$data(document.querySelector('#form')).paymentConfigLoaded
    && Alpine.$data(document.querySelector('#bar')));
  await page.evaluate(() => {
    const form = Alpine.$data(document.querySelector('#form'));
    form.fulfilmentType = 'pickup';
    form.customerName = 'Jan de Vries';
    form.customerEmail = 'jan@example.com';
    form.customerPhone = '0612345678';
    form.selectedLocationId = 5;
    form.selectedDate = '2026-07-15';
  });
  await page.waitForTimeout(150);
  return posted;
}

test('meerdere methoden: gekozen methode komt in de payload, precies één order', async ({ page }) => {
  const posted = await boot(page, ['mollie', 'cod']);
  const open = await page.evaluate(() => {
    const bar = Alpine.$data(document.querySelector('#bar'));
    bar.openPaymentSheet();
    return bar.paymentSheetOpen;
  });
  expect(open).toBe(true);
  await page.evaluate(async () => {
    const bar = Alpine.$data(document.querySelector('#bar'));
    bar.selectPaymentMethod('cod');
    await new Promise((res) => setTimeout(res, 50));
    bar.confirmPayment();
    bar.confirmPayment();
  });
  await page.waitForTimeout(400);
  expect(posted.length).toBe(1);
  expect(posted[0].payment_method).toBe('cod');
});

test('tijdens verzenden doet een tweede bevestiging niets', async ({ page }) => {
  const posted = await boot(page, ['mollie', 'cod']);
  await page.evaluate(async () => {
    const bar = Alpine.$data(document.querySelector('#bar'));
    bar.confirmPayment();
    await new Promise((res) => setTimeout(res, 30));
    bar.confirmPayment();
  });
  await page.waitForTimeout(400);
  expect(posted.length).toBe(1);
});

test('één methode: direct naar de eindactie zonder keuze', async ({ page }) => {
  const posted = await boot(page, ['mollie']);
  const r = await page.evaluate(() => {
    const bar = Alpine.$data(document.querySelector('#bar'));
    const form = Alpine.$data(document.querySelector('#form'));
    bar.openPaymentSheet();
    return { open: bar.paymentSheetOpen, label: form.payButtonLabel };
  });
  await page.waitForTimeout(300);
  expect(r.open).toBe(false);
  expect(r.label).toBe('Online betalen');
  expect(posted.length).toBe(1);
  expect(posted[0].payment_method).toBe('mollie');
});

test('nul methoden: geen keuze, geen order, melding in het formulier', async ({ page }) => {
  const posted = await boot(page, []);
  const r = await page.evaluate(() => {
    const bar = Alpine.$data(document.querySelector('#bar'));
    const form = Alpine.$data(document.querySelector('#form'));
    bar.openPaymentSheet();
    bar.confirmPayment();
    form.submitOrder();
    return { open: bar.paymentSheetOpen, blocked: form.noPaymentMethods, barBlocked: bar.noPaymentMethods };
  });
  await page.waitForTimeout(300);
  expect(r.open).toBe(false);
  expect(r.blocked).toBe(true);
  expect(r.barBlocked).toBe(true);
  expect(posted.length).toBe(0);
});

test('bezorgen: betalen bij afhalen staat niet in de keuze, afhalen weer wel', async ({ page }) => {
  // 17 nov 2026: bij bezorgen of post is er geen moment om te innen; de server weigert het ook.
  await boot(page, ['mollie', 'cod']);
  const waarden = async (soort) => page.evaluate(async (s) => {
    const form = Alpine.$data(document.querySelector('#form'));
    form.fulfilmentType = s;
    await new Promise((res) => setTimeout(res, 50));
    return { methoden: form.paymentMethods.map((m) => m.value), gekozen: form.paymentMethod };
  }, soort);
  const bezorgen = await waarden('delivery');
  expect(bezorgen.methoden).toEqual(['mollie']);
  expect(bezorgen.gekozen).toBe('mollie');
  const afhalen = await waarden('pickup');
  expect(afhalen.methoden).toEqual(['mollie', 'cod']);
});

test('knop in het formulier opent dezelfde keuze', async ({ page }) => {
  const posted = await boot(page, ['mollie', 'cod']);
  const r = await page.evaluate(() => {
    const bar = Alpine.$data(document.querySelector('#bar'));
    const form = Alpine.$data(document.querySelector('#form'));
    form.requestPayment();
    return { open: bar.paymentSheetOpen, label: form.payButtonLabel };
  });
  expect(r).toEqual({ open: true, label: 'Kies betaalwijze' });
  expect(posted.length).toBe(0);
});

// Eén gedeelde knoptekst (checkout-payment-label.js) voor formulier en onderbalk.
test('knoptekst: formulier en onderbalk noemen dezelfde vervolgstap', async ({ page }) => {
  await boot(page, ['mollie', 'cod', 'on_account']);
  const labels = await page.evaluate(() => {
    const form = Alpine.$data(document.querySelector('#form'));
    const bar = Alpine.$data(document.querySelector('#bar'));
    const methods = [
      { value: 'mollie', label: 'Online betalen' },
      { value: 'cod', label: 'Afrekenen bij afhalen' },
      { value: 'on_account', label: 'Op rekening' },
      { value: 'bitcoin', label: 'Bitcoin' },
    ];
    const out = {};
    for (const method of ['mollie', 'cod', 'on_account', 'bitcoin', 'onbekend']) {
      form.paymentMethods = [methods.find((m) => m.value === method) || { value: 'x', label: 'X' }];
      form.paymentMethod = method;
      bar.paymentMethods = form.paymentMethods;
      bar.paymentMethod = method;
      out[method] = [form.payButtonLabel, bar.ctaLabel];
    }
    return out;
  });
  expect(labels.mollie).toEqual(['Online betalen', 'Online betalen']);
  expect(labels.cod).toEqual(['Bestelling plaatsen', 'Bestelling plaatsen']);
  expect(labels.on_account).toEqual(['Bestelling plaatsen', 'Bestelling plaatsen']);
  expect(labels.bitcoin).toEqual(['Betaal met Bitcoin', 'Betaal met Bitcoin']);
  expect(labels.onbekend).toEqual(['Betalen', 'Betalen']);
});
