// Terug uit Mollie (docs/features/checkout-post.md, punt 5): het mandje blijft en de
// klant kiest. Boot de echte `checkout`-component met gemockte /api-calls.
//
// Draaien: npx playwright test --config=playwright.unit.config.js tests-browser/unit/checkout-open-order.spec.js

const { test, expect } = require('@playwright/test');
const { loadCheckoutScripts } = require('../helpers/checkout-scripts');

const TOKEN = '11111111-2222-4333-8444-555555555555';
const CONFIG = {
  available_dates: [], closed_dates: [], allowed_payment_methods: ['mollie'],
  payment_method_labels: { mollie: 'Online betalen' }, vat_rates: { laag: '9.00' },
  shipping_fee: null, free_shipping_threshold: null, dag_kiezen: false, ship_date: '2026-10-15',
};
const OPEN = {
  toestand: 'open', bestelnummer: 'PP-1', totaal: '13.90', regels: [{ naam: 'Rode linzen', aantal: 1 }],
  checkout_url: 'https://mollie.test/checkout/tr_1', opnieuw_url: '/betaling/opnieuw/' + TOKEN + '/',
  bevestiging_url: '/bevestiging/' + TOKEN + '/',
};
const MANDJE = [{ product_id: 1, name: 'Rode linzen', price: '4.95', quantity: 1, vat_slug: 'laag' }];

async function boot(page, { stand, aanpassen, opgeslagen = true, calls = [], lade = false, bevestiging = false }) {
  await page.route('**/api/pickup-locations/**', (r) => r.fulfill({ json: [] }));
  await page.route('**/api/checkout-config/**', (r) => r.fulfill({ json: CONFIG }));
  await page.route('**/api/verzendquote/**', (r) => r.fulfill({ json: { soort: 'pakket', prijs: '8.95', gratis: false, reden: '', past_door_brievenbus: false, nog_tot_gratis: null } }));
  await page.route('**/api/orders/**', (r) => { calls.push('orders'); return r.fulfill({ status: 500, json: {} }); });
  await page.route('**/api/open-order/**', (r) => {
    const aan = r.request().url().indexOf('/aanpassen/') !== -1;
    calls.push(aan ? 'aanpassen' : 'stand');
    const res = aan ? aanpassen : stand;
    if (res && res.status) return r.fulfill({ status: res.status, json: res.json || {} });
    return r.fulfill({ json: res });
  });
  await page.route('**/bevestiging/**', (r) => r.fulfill({ contentType: 'text/html', body: '<p>bevestiging</p>' }));
  await page.goto('/');
  await page.evaluate(({ m, o, t, l }) => {
    localStorage.clear();
    localStorage.setItem('cart', JSON.stringify(m));
    localStorage.setItem('cart_saved_at', String(Date.now()));
    if (o) localStorage.setItem('open_order', JSON.stringify({ token: t, tijd: Date.now(), mandje: JSON.stringify(m) }));
    document.body.innerHTML = '<div id="app" x-data="checkout(\'delivery_only\', {}, false)"><div id="open-order-kaart" tabindex="-1"></div></div>'
      + (l ? '<div id="lade" x-data="mobileCartDrawer(\'delivery_only\')"></div>' : '');
  }, { m: MANDJE, o: opgeslagen, t: TOKEN, l: lade });
  for (const src of ['cart-expiry.js', 'calendar-utils.js', 'cart-availability.js', 'checkout-verzenden.js', 'checkout-uitverkocht.js', 'checkout-open-order.js',
    'checkout-payment-label.js', 'checkout-drawer.js']) {
    await page.addScriptTag({ url: '/static/js/webshop/' + src });
  }
  await loadCheckoutScripts(page);
  await page.addScriptTag({ url: '/static/vendor/alpinejs-3.14.8.min.js' });
  if (bevestiging) {
    await page.waitForURL('**/bevestiging/**');
    return;
  }
  await page.evaluate(() => { try { if (window.Alpine) Alpine.start(); } catch (e) { /* al gestart */ } });
  await page.waitForFunction(() => window.Alpine && Alpine.$data(document.querySelector('#app'))
    && Alpine.$data(document.querySelector('#app'))._idempotencyKey);
}

function staat(page) {
  return page.evaluate(() => {
    const d = Alpine.$data(document.querySelector('#app'));
    return {
      open: d.openOrder ? d.openOrder.toestand : null, fout: d.openOrderFout, key: d._idempotencyKey,
      cart: localStorage.getItem('cart'), opgeslagen: localStorage.getItem('open_order'),
    };
  });
}

test('open order: kaart, mandje blijft, geen nieuwe order', async ({ page }) => {
  const calls = [];
  await page.addInitScript(() => {
    window.__stand = [];
    window.addEventListener('open-order-stand', (e) => window.__stand.push(e.detail.open));
  });
  await boot(page, { stand: OPEN, calls });
  // De mobiele lade hoort het ook (mandjesknoppen uit).
  await expect.poll(() => page.evaluate(() => window.__stand[window.__stand.length - 1])).toBe(true);
  await expect.poll(async () => (await staat(page)).open).toBe('open');
  const s = await staat(page);
  expect(s.cart).toContain('Rode linzen');
  const welke = await page.evaluate(() => Alpine.$data(document.querySelector('#app')).openOrderWelke);
  expect(welke.replace(/\s/g, ' ')).toBe('Bestelling PP-1, totaal € 13,90');
  // Mandje vast zolang de kaart staat: +1 en verwijderen doen niets.
  const aantallen = await page.evaluate(() => {
    const d = Alpine.$data(document.querySelector('#app'));
    const sleutel = d.items[0].cart_key || String(d.items[0].product_id);
    d.updateQuantity(sleutel, 1);
    d.removeItem(sleutel);
    if (d.haalEruit) d.haalEruit();
    return [d.items.length, d.items[0].quantity, typeof d.haalEruit];
  });
  expect(aantallen).toEqual([1, 1, 'function']);
  await page.evaluate(() => Alpine.$data(document.querySelector('#app')).submitOrder());
  await page.waitForTimeout(300);
  expect(calls).not.toContain('orders');
});

test('betaalknop bij een open order: verder met die order, geen nieuwe', async ({ page }) => {
  const calls = [];
  await boot(page, { stand: OPEN, calls, lade: true });
  await expect.poll(async () => (await staat(page)).open).toBe('open');
  await expect.poll(() => page.evaluate(() => Alpine.$data(document.querySelector('#lade')).openOrder)).toBe(true);
  const geklikt = await page.evaluate(() => {
    const knop = document.createElement('button');
    knop.className = 'open-order-verder';
    window.__verder = 0;
    knop.addEventListener('click', () => { window.__verder += 1; });
    document.getElementById('open-order-kaart').appendChild(knop);
    // Zoals de knop in blok 3 en de onderbalk: via de betaalkeuze van de lade.
    window.dispatchEvent(new CustomEvent('open-payment-choice'));
    Alpine.$data(document.querySelector('#app')).submitOrder();
    return window.__verder;
  });
  expect(geklikt).toBe(2);
  await page.waitForTimeout(300);
  expect(calls).not.toContain('orders');
});

test('betaalknop bij een voorbije datum: alleen de kaart, niet betalen', async ({ page }) => {
  const calls = [];
  await boot(page, { stand: Object.assign({}, OPEN, { datum_voorbij: true, checkout_url: null, opnieuw_url: null }), calls, lade: true });
  await expect.poll(async () => (await staat(page)).open).toBe('open');
  await expect.poll(() => page.evaluate(() => Alpine.$data(document.querySelector('#lade')).openOrder)).toBe(true);
  const geklikt = await page.evaluate(() => {
    const knop = document.createElement('button');
    knop.className = 'open-order-verder';
    window.__verder = 0;
    knop.addEventListener('click', () => { window.__verder += 1; });
    document.getElementById('open-order-kaart').appendChild(knop);
    window.dispatchEvent(new CustomEvent('open-payment-choice'));
    return window.__verder;
  });
  expect(geklikt).toBe(0);
  await page.waitForTimeout(300);
  expect(calls).not.toContain('orders');
});

test('betaald: mandje leeg en door naar de bevestiging', async ({ page }) => {
  // De navigatie naar de bevestiging kan al tijdens het opstarten gebeuren.
  await boot(page, { stand: Object.assign({}, OPEN, { toestand: 'betaald' }), bevestiging: true });
  // Controleer na navigatie zowel de bestemming als de opgeruimde opslag.
  await expect.poll(() => page.url()).toContain('/bevestiging/');
  await page.waitForLoadState();
  const rest = await page.evaluate(() => [localStorage.getItem('cart'), localStorage.getItem('open_order')]);
  expect(rest).toEqual([null, null]);
});

test('oude datum: kaart blijft, alleen aanpassen, niets automatisch geannuleerd', async ({ page }) => {
  const calls = [];
  await boot(page, { stand: Object.assign({}, OPEN, { datum_voorbij: true, checkout_url: null, opnieuw_url: null }), calls });
  await expect.poll(async () => (await staat(page)).open).toBe('open');
  const waarom = await page.evaluate(() => Alpine.$data(document.querySelector('#app')).openOrderWaarom);
  expect(waarom).toBe('Voor deze dag kun je niet meer bestellen. Pas je bestelling aan om hem opnieuw te plaatsen.');
  await page.waitForTimeout(200);
  expect(calls).not.toContain('aanpassen');
  expect((await staat(page)).opgeslagen).not.toBeNull();
});

test('betaald buiten deze browser, er kwam iets bij: betaalde eraf, de rest blijft, geen redirect', async ({ page }) => {
  await boot(page, { stand: OPEN, opgeslagen: false });
  await page.evaluate((t) => {
    const nu = JSON.parse(localStorage.getItem('cart'));
    localStorage.setItem('open_order', JSON.stringify({ token: t, tijd: Date.now(), mandje: '[{"product_id":9,"quantity":1}]' }));
    localStorage.setItem('cart', JSON.stringify(nu.concat([{ product_id: 9, name: 'Oud brood', price: '3.00', quantity: 1, vat_slug: 'laag' }])));
  }, TOKEN);
  await page.route('**/api/open-order/**', (r) => r.fulfill({ json: Object.assign({}, OPEN, { toestand: 'betaald' }) }));
  await page.evaluate(() => Alpine.$data(document.querySelector('#app')).checkOpenOrder());
  const s = await staat(page);
  expect(s.cart).toContain('Rode linzen');
  expect(s.cart).not.toContain('Oud brood');
  expect(s.opgeslagen).toBeNull();
  expect(page.url()).not.toContain('/bevestiging/');
});

test('niet gevonden: opslag weg, gewone checkout, mandje blijft', async ({ page }) => {
  await boot(page, { stand: { status: 404 } });
  await expect.poll(async () => (await staat(page)).opgeslagen).toBeNull();
  const s = await staat(page);
  expect(s.open).toBeNull();
  expect(s.cart).toContain('Rode linzen');
});

test('iets aanpassen: order vervalt, nieuwe key, mandje blijft, bestellen weer open', async ({ page }) => {
  const calls = [];
  await boot(page, { stand: OPEN, aanpassen: { toestand: 'vervallen', bevestiging_url: OPEN.bevestiging_url }, calls });
  await expect.poll(async () => (await staat(page)).open).toBe('open');
  const voor = (await staat(page)).key;
  await page.evaluate(() => Alpine.$data(document.querySelector('#app')).pasOpenOrderAan());
  const s = await staat(page);
  expect(calls).toContain('aanpassen');
  expect(s.open).toBeNull();
  expect(s.opgeslagen).toBeNull();
  expect(s.key).not.toBe(voor);
  expect(s.cart).toContain('Rode linzen');
});

test('iets aanpassen mislukt: kaart blijft met een nette melding', async ({ page }) => {
  await boot(page, { stand: OPEN, aanpassen: { status: 503, json: { error: 'We konden je bestelling nu niet aanpassen.' } } });
  await expect.poll(async () => (await staat(page)).open).toBe('open');
  await page.evaluate(() => Alpine.$data(document.querySelector('#app')).pasOpenOrderAan());
  const s = await staat(page);
  expect(s.open).toBe('open');
  expect(s.fout).toBe('We konden je bestelling nu niet aanpassen.');
});

test('terugcache (pageshow persisted): opnieuw checken met een verse key', async ({ page }) => {
  const calls = [];
  await boot(page, { stand: OPEN, opgeslagen: false, calls });
  const voor = (await staat(page)).key;
  await page.evaluate((t) => {
    localStorage.setItem('open_order', JSON.stringify({ token: t, tijd: Date.now() }));
    window.dispatchEvent(new PageTransitionEvent('pageshow', { persisted: true }));
  }, TOKEN);
  await expect.poll(async () => (await staat(page)).open).toBe('open');
  expect(calls.filter((c) => c === 'stand').length).toBe(1);
  expect((await staat(page)).key).not.toBe(voor);
});

test('na bestellen: online betalen bewaart de order en laat het mandje staan, rembours wist', async ({ page }) => {
  await boot(page, { stand: OPEN, opgeslagen: false });
  const r = await page.evaluate((t) => {
    const d = Alpine.$data(document.querySelector('#app'));
    d.paymentMethod = 'mollie';
    CheckoutOpenOrder.naBestelling(d, { checkout_url: 'https://mollie.test/x', tracking_token: t });
    const bewaard = JSON.parse(localStorage.getItem('open_order'));
    const mollie = [localStorage.getItem('cart'), bewaard.token];
    if (bewaard.mandje !== localStorage.getItem('cart')) mollie[1] = 'mandje niet bewaard';
    d.paymentMethod = 'cod';
    CheckoutOpenOrder.naBestelling(d, { tracking_token: t });
    return mollie.concat([localStorage.getItem('cart')]);
  }, TOKEN);
  expect(r[0]).toContain('Rode linzen');
  expect(r[1]).toBe(TOKEN);
  expect(r[2]).toBeNull();
});

test('opslag met onzin-token: genegeerd, geen request', async ({ page }) => {
  const calls = [];
  await boot(page, { stand: OPEN, opgeslagen: false, calls });
  await page.evaluate(() => {
    localStorage.setItem('open_order', '{"token":"../../admin"}');
    return Alpine.$data(document.querySelector('#app')).checkOpenOrder();
  });
  expect(calls).not.toContain('stand');
  expect((await staat(page)).open).toBeNull();
});
