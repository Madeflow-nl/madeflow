// "Onthoud mijn gegevens" is uit de checkout verwijderd (13 sep 2026).
//
// Vroeger las checkout.js `checkout_remember` uit localStorage en vulde daarmee
// naam, e-mail, telefoon en adres. Op een gedeelde iPad of familiecomputer zag de
// volgende klant zo andermans gegevens. Borgt:
//  - oude opgeslagen gegevens vullen niets meer in en de sleutel wordt opgeruimd,
//  - mandje en dag-overdracht (`cart`, `checkout_preselect`) blijven staan,
//  - accountvoorinvulling (applyInitialData) werkt nog,
//  - een localStorage die gooit breekt de init niet.

const { test, expect } = require('@playwright/test');
const { loadCheckoutScripts } = require('../helpers/checkout-scripts');

const CONFIG = {
  available_dates: [{ date: '2026-07-15' }],
  closed_dates: [],
  allowed_payment_methods: ['mollie'],
  payment_method_labels: { mollie: 'Online betalen' },
  vat_rates: {},
};

async function boot(page, { initialData = {}, throwOnRemove = false } = {}) {
  await page.route('**/api/pickup-locations/**', (r) => r.fulfill({ json: [] }));
  await page.route('**/api/checkout-config/**', (r) => r.fulfill({ json: CONFIG }));
  await page.goto('/');
  await page.evaluate(({ throwOnRemove }) => {
    localStorage.clear();
    localStorage.setItem('cart', JSON.stringify([{ product_id: 1, quantity: 1, price: '3.95' }]));
    localStorage.setItem('checkout_preselect', JSON.stringify({ date: '2026-07-15' }));
    localStorage.setItem('checkout_remember', JSON.stringify({
      name: 'Vorige Klant', email: 'vorige@example.com', phone: '0600000000',
      address_1: 'Oude Straat 1', city: 'Elders', postcode: '9999 ZZ',
    }));
    if (throwOnRemove) {
      const orig = Storage.prototype.removeItem;
      Storage.prototype.removeItem = function (key) {
        if (key === 'checkout_remember') throw new Error('storage geblokkeerd');
        return orig.call(this, key);
      };
    }
  }, { throwOnRemove });
  await page.evaluate((initialData) => {
    document.body.innerHTML =
      '<div id="form" x-data=\'checkout("", ' + JSON.stringify(initialData) + ', false)\'></div>';
  }, initialData);
  await page.addScriptTag({ url: '/static/js/webshop/calendar-utils.js' });
  await page.addScriptTag({ url: '/static/js/webshop/cart-availability.js' });
  await page.addScriptTag({ url: '/static/js/webshop/checkout-payment-label.js' });
  await page.addScriptTag({ url: '/static/js/webshop/checkout-drawer.js' });
  await loadCheckoutScripts(page);
  await page.addScriptTag({ url: '/static/vendor/alpinejs-3.14.8.min.js' });
  await page.waitForFunction(() => window.Alpine
    && Alpine.$data(document.querySelector('#form'))
    && Alpine.$data(document.querySelector('#form'))._idempotencyKey);
  await page.waitForTimeout(200);
}

test('oude onthoud-gegevens vullen niets in en de sleutel verdwijnt', async ({ page }) => {
  await boot(page);
  const r = await page.evaluate(() => {
    const form = Alpine.$data(document.querySelector('#form'));
    return {
      name: form.customerName, email: form.customerEmail, phone: form.customerPhone,
      address: form.shippingAddress, remember: localStorage.getItem('checkout_remember'),
      cart: localStorage.getItem('cart'), hasRememberState: 'rememberMe' in form,
    };
  });
  expect(r.name).toBe('');
  expect(r.email).toBe('');
  expect(r.phone).toBe('');
  expect(r.address).toBe('');
  expect(r.remember).toBeNull();
  expect(r.cart).not.toBeNull();
  expect(r.hasRememberState).toBe(false);
});

test('nieuwe invoer wordt niet in localStorage bewaard', async ({ page }) => {
  await boot(page);
  const stored = await page.evaluate(async () => {
    const form = Alpine.$data(document.querySelector('#form'));
    form.customerName = 'Nieuwe Klant';
    form.customerEmail = 'nieuw@example.com';
    await new Promise((res) => setTimeout(res, 50));
    return localStorage.getItem('checkout_remember');
  });
  expect(stored).toBeNull();
});

test('accountvoorinvulling werkt nog', async ({ page }) => {
  await boot(page, { initialData: { customer_name: 'Anna de Vries', customer_email: 'anna@example.com' } });
  const r = await page.evaluate(() => {
    const form = Alpine.$data(document.querySelector('#form'));
    return { name: form.customerName, email: form.customerEmail };
  });
  expect(r).toEqual({ name: 'Anna de Vries', email: 'anna@example.com' });
});

test('een geblokkeerde localStorage breekt de init niet', async ({ page }) => {
  const errors = [];
  page.on('pageerror', (e) => errors.push(e.message));
  await boot(page, { throwOnRemove: true });
  const ok = await page.evaluate(() => !!Alpine.$data(document.querySelector('#form'))._idempotencyKey);
  expect(ok).toBe(true);
  expect(errors).toEqual([]);
});
