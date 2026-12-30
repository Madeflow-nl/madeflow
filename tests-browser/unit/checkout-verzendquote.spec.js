// Post zonder klantdag: de checkout toont de verzending die de server noemt
// (docs/features/verzenden-per-post.md, COMMIT_15a). Boot de echte `checkout`-
// component met gemockte /api-calls; /api/verzendquote/ antwoordt per mand.
//
// Draaien: npx playwright test --config=playwright.unit.config.js tests-browser/unit/checkout-verzendquote.spec.js

const { test, expect } = require('@playwright/test');
const { loadCheckoutScripts } = require('../helpers/checkout-scripts');

const CONFIG = {
  available_dates: [], closed_dates: [], allowed_payment_methods: ['mollie'],
  payment_method_labels: { mollie: 'Online betalen' }, vat_rates: { laag: '9.00' },
  shipping_fee: { price: '2.50', vat_rate: '9.00' }, free_shipping_threshold: '75.00',
  dag_kiezen: false, ship_date: '2026-10-08',
};

function quote(soort, prijs, reden, extra) {
  return Object.assign({
    soort: soort, prijs: prijs, gratis: false, reden: reden,
    past_door_brievenbus: soort === 'brievenbuspakje', nog_tot_gratis: '50.00',
  }, extra || {});
}

async function boot(page, { cart, antwoord, mode = 'delivery_only', dagKiezen = false, requests = [], config = {}, initial = {} }) {
  await page.route('**/api/pickup-locations/**', (r) => r.fulfill({ json: [] }));
  await page.route('**/api/checkout-config/**', (r) => r.fulfill({ json: Object.assign({}, CONFIG, { dag_kiezen: dagKiezen }, config) }));
  await page.route('**/api/verzendquote/**', async (r) => {
    const body = r.request().postDataJSON();
    requests.push(body);
    const res = await antwoord(body, requests.length);
    if (res && res.status) return r.fulfill({ status: res.status, json: {} });
    if (res && res.delay) await new Promise((ok) => setTimeout(ok, res.delay));
    return r.fulfill({ json: res && res.json ? res.json : res });
  });
  await page.goto('/');
  await page.evaluate((c) => { localStorage.clear(); localStorage.setItem('cart', JSON.stringify(c)); }, cart);
  await page.evaluate(({ m, init }) => {
    document.body.innerHTML = '<div id="app" x-data=\'checkout("' + m + '", ' + JSON.stringify(init) + ", false)'></div>";
  }, { m: mode, init: initial });
  for (const src of ['calendar-utils.js', 'cart-availability.js', 'checkout-verzenden.js',
    'checkout-payment-label.js', 'checkout-drawer.js']) {
    await page.addScriptTag({ url: '/static/js/webshop/' + src });
  }
  await loadCheckoutScripts(page);
  await page.addScriptTag({ url: '/static/vendor/alpinejs-3.14.8.min.js' });
  await page.evaluate(() => { try { if (window.Alpine) Alpine.start(); } catch (e) { /* al gestart */ } });
  await page.waitForFunction(() => window.Alpine && Alpine.$data(document.querySelector('#app'))
    && Alpine.$data(document.querySelector('#app'))._idempotencyKey);
}

function staat(page) {
  return page.evaluate(() => {
    const d = Alpine.$data(document.querySelector('#app'));
    return {
      zin: d.verzendSoortZin, reden: d.verzendQuote ? d.verzendQuote.reden : '',
      kosten: d.shippingCost, gratis: d.freeShipping, fout: d.quoteFout, onbekend: d.verzendkostenOnbekend,
      totaal: d.totalAmount,
    };
  });
}

const KOFFIE = (n) => ({ product_id: 1, name: 'Koffie', price: '10.75', quantity: n, vat_slug: 'laag' });
const MEEL = { product_id: 2, name: 'Meel 1 kg', price: '4.95', quantity: 1, vat_slug: 'laag' };

function perMand(body) {
  const koffie = body.lines.filter((l) => l.product_id === 1).reduce((s, l) => s + l.quantity, 0);
  if (body.lines.some((l) => l.product_id === 2)) return quote('pakket', '7.95', 'Met Meel 1 kg wordt het een pakket');
  if (koffie <= 2) return quote('brievenbuspakje', '3.95', 'Past door de brievenbus');
  return quote('pakket', '7.95', 'Te veel voor de brievenbus');
}

test('twee koffie: past door de brievenbus, 3,95', async ({ page }) => {
  await boot(page, { cart: [KOFFIE(2)], antwoord: perMand });
  await expect.poll(async () => (await staat(page)).zin).toContain('brievenbuspakje');
  const s = await staat(page);
  expect(s.reden).toBe('Past door de brievenbus');
  expect(s.kosten).toBe(3.95);
  expect(s.totaal).toBeCloseTo(21.5 + 3.95, 5);
});

test('derde koffie: te veel voor de brievenbus, pakketprijs', async ({ page }) => {
  await boot(page, { cart: [KOFFIE(3)], antwoord: perMand });
  await expect.poll(async () => (await staat(page)).reden).toBe('Te veel voor de brievenbus');
  expect((await staat(page)).kosten).toBe(7.95);
});

test('meel: met Meel 1 kg wordt het een pakket', async ({ page }) => {
  await boot(page, { cart: [KOFFIE(1), MEEL], antwoord: perMand });
  await expect.poll(async () => (await staat(page)).reden).toBe('Met Meel 1 kg wordt het een pakket');
});

test('boven de drempel: gratis', async ({ page }) => {
  await boot(page, { cart: [KOFFIE(8)], antwoord: () => quote('pakket', null, 'Te veel voor de brievenbus', { gratis: true, nog_tot_gratis: null }) });
  await expect.poll(async () => (await staat(page)).gratis).toBe(true);
  expect((await staat(page)).kosten).toBe(0);
});

test('snelle wijzigingen: één request, oud antwoord overschrijft nieuw niet', async ({ page }) => {
  const requests = [];
  await boot(page, {
    cart: [KOFFIE(1)], requests,
    antwoord: (body, nr) => (nr === 1 ? { delay: 800, json: quote('brievenbuspakje', '3.95', 'Past door de brievenbus') } : perMand(body)),
  });
  await expect.poll(() => requests.length).toBe(1);
  await page.evaluate(() => {
    const d = Alpine.$data(document.querySelector('#app'));
    d.items = [{ product_id: 1, name: 'Koffie', price: '10.75', quantity: 2, vat_slug: 'laag' }];
    d.items = [{ product_id: 1, name: 'Koffie', price: '10.75', quantity: 3, vat_slug: 'laag' }];
  });
  await expect.poll(async () => (await staat(page)).reden).toBe('Te veel voor de brievenbus');
  expect(requests.length).toBe(2);
  await page.waitForTimeout(900);
  expect((await staat(page)).reden).toBe('Te veel voor de brievenbus');
});

test('quote faalt: neutrale tekst, geen oud bedrag', async ({ page }) => {
  await boot(page, { cart: [KOFFIE(2)], antwoord: () => ({ status: 403 }) });
  await expect.poll(async () => (await staat(page)).fout).toBe(true);
  const s = await staat(page);
  expect(s.onbekend).toBe(true);
  expect(s.kosten).toBe(0);
});

test('dag kiezen (horeca): geen quote, oude bezorgprijs', async ({ page }) => {
  const requests = [];
  await boot(page, { cart: [KOFFIE(2)], antwoord: perMand, dagKiezen: true, requests });
  await page.waitForTimeout(500);
  expect(requests.length).toBe(0);
  expect((await staat(page)).kosten).toBe(2.5);
});

test('ophalen: geen verzendregel en geen quote', async ({ page }) => {
  const requests = [];
  await boot(page, { cart: [KOFFIE(2)], antwoord: perMand, mode: 'pickup_only', requests });
  await page.waitForTimeout(500);
  expect(requests.length).toBe(0);
  expect((await staat(page)).kosten).toBe(0);
});

// Tegel Bezorgen (docs/features/checkout-post.md): hetzelfde bedrag als de quote, of "vanaf".
function tegel(page) {
  return page.evaluate(() => {
    const d = Alpine.$data(document.querySelector('#app'));
    return { tekst: d.bezorgTegelTekst.replace(/\s/g, ' '), type: d.fulfilmentType };
  });
}
const ZONDER_DREMPEL = { free_shipping_threshold: null, post_vanaf: '3.95' };

test('tegel bij post: bezorgen voorgekozen, bedrag uit de quote', async ({ page }) => {
  await boot(page, {
    cart: [KOFFIE(3)], antwoord: perMand, mode: 'pickup_and_delivery',
    config: ZONDER_DREMPEL, initial: { bezorgen_eerst: true },
  });
  await expect.poll(async () => (await tegel(page)).tekst).toBe('Per post, € 7,95');
  expect((await tegel(page)).type).toBe('delivery');
});

test('tegel bij post zonder quote: vanaf het laagste tarief', async ({ page }) => {
  await boot(page, { cart: [KOFFIE(3)], antwoord: perMand, mode: 'pickup_and_delivery', config: ZONDER_DREMPEL });
  await expect.poll(async () => (await tegel(page)).tekst).toBe('Per post, vanaf € 3,95');
  expect((await tegel(page)).type).toBe('pickup');
});

test('tegel bij dag kiezen: de vaste bezorgkosten zoals altijd', async ({ page }) => {
  await boot(page, {
    cart: [KOFFIE(2)], antwoord: perMand, mode: 'pickup_and_delivery', dagKiezen: true,
    config: { free_shipping_threshold: null },
  });
  await expect.poll(async () => (await tegel(page)).tekst).toBe('€ 2,50 bezorgkosten');
});

test('tegel met gratis-drempel: de drempel-hint blijft', async ({ page }) => {
  await boot(page, { cart: [KOFFIE(2)], antwoord: perMand, mode: 'pickup_and_delivery', config: { post_vanaf: '3.95' } });
  await expect.poll(async () => (await tegel(page)).tekst).toContain('tot gratis verzending');
});

test('vijftig kilo: drie pakketten, totaal uit de quote', async ({ page }) => {
  const drie = () => quote('pakket', '26.85', 'Met Meel 25 kg wordt het een pakket',
    { pakketten: 3, prijs_per_pakket: '8.95', nog_tot_gratis: null });
  await boot(page, { cart: [Object.assign({}, MEEL, { quantity: 2 })], antwoord: drie });
  await expect.poll(async () => (await staat(page)).zin).toContain('pakketten');
  const s = await staat(page);
  expect(s.zin.replace(/\u00a0/g, ' ')).toBe('Per post in 3 pakketten: 3 × € 8,95 = € 26,85');
  expect(s.kosten).toBe(26.85);
});
