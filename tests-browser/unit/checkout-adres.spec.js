// Adres bij post: eerst postcode en huisnummer (docs/features/checkout-post.md, punt 6).
// Boot de echte `checkout`-component met gemockte /api-calls; /api/postcode/ antwoordt per vraag.
//
// Draaien: npx playwright test --config=playwright.unit.config.js tests-browser/unit/checkout-adres.spec.js

const { test, expect } = require('@playwright/test');
const { loadCheckoutScripts } = require('../helpers/checkout-scripts');

const CONFIG = {
  available_dates: [], closed_dates: [], allowed_payment_methods: ['mollie'],
  payment_method_labels: { mollie: 'Online betalen' }, vat_rates: { laag: '9.00' },
  shipping_fee: null, free_shipping_threshold: null, dag_kiezen: false, ship_date: '2026-10-15',
};

async function boot(page, { antwoord, dagKiezen = false, vragen = [], initial = {} }) {
  await page.route('**/api/pickup-locations/**', (r) => r.fulfill({ json: [] }));
  await page.route('**/api/checkout-config/**', (r) => r.fulfill({ json: Object.assign({}, CONFIG, { dag_kiezen: dagKiezen }) }));
  await page.route('**/api/verzendquote/**', (r) => r.fulfill({ json: { soort: 'pakket', prijs: '8.95', gratis: false, reden: '', past_door_brievenbus: false, nog_tot_gratis: null } }));
  await page.route('**/api/postcode/**', async (r) => {
    const url = new URL(r.request().url());
    vragen.push(url.searchParams.get('postcode') + ' ' + url.searchParams.get('huisnummer'));
    const res = await antwoord(url, vragen.length);
    if (res && res.status) return r.fulfill({ status: res.status, json: {} });
    if (res && res.delay) await new Promise((ok) => setTimeout(ok, res.delay));
    return r.fulfill({ json: res && res.json ? res.json : res });
  });
  await page.goto('/');
  await page.evaluate((init) => {
    localStorage.clear();
    localStorage.setItem('cart', JSON.stringify([{ product_id: 1, name: 'Linzen', price: '4.95', quantity: 1, vat_slug: 'laag' }]));
    localStorage.setItem('cart_saved_at', String(Date.now()));
    document.body.innerHTML = '<div id="app" x-data=\'checkout("delivery_only", ' + JSON.stringify(init) + ', false)\'></div>';
  }, initial);
  for (const src of ['calendar-utils.js', 'cart-availability.js', 'checkout-verzenden.js', 'checkout-adres.js',
    'checkout-payment-label.js', 'checkout-drawer.js']) {
    await page.addScriptTag({ url: '/static/js/webshop/' + src });
  }
  await loadCheckoutScripts(page);
  await page.addScriptTag({ url: '/static/vendor/alpinejs-3.14.8.min.js' });
  await page.evaluate(() => { try { if (window.Alpine) Alpine.start(); } catch (e) { /* al gestart */ } });
  await page.waitForFunction(() => window.Alpine && Alpine.$data(document.querySelector('#app'))
    && Alpine.$data(document.querySelector('#app')).verzendConfigGeladen);
}

function typ(page, velden) {
  return page.evaluate((v) => {
    const d = Alpine.$data(document.querySelector('#app'));
    Object.keys(v).forEach((k) => { d[k] = v[k]; });
    d.zoekAdres();
  }, velden);
}

function staat(page) {
  return page.evaluate(() => {
    const d = Alpine.$data(document.querySelector('#app'));
    const payload = {};
    d.vulBezorgPayload(payload);
    d.validateField('shippingHouseNumber');
    return {
      straat: d.shippingAddress, plaats: d.shippingCity, zoek: d.adresZoek, tekst: d.adresZoekTekst,
      fout: d.errors.shippingHouseNumber || '', payload: payload,
    };
  });
}

const BENNEKOM = { gevonden: true, straat: 'Mariënhoven', plaats: 'Bennekom' };

test('postcode + huisnummer: straat en plaats vullen zich in, payload met losse delen', async ({ page }) => {
  await boot(page, { antwoord: () => BENNEKOM });
  await typ(page, { shippingPostcode: '6721 sv', shippingHouseNumber: '6', shippingHouseSuffix: 'a' });
  await expect.poll(async () => (await staat(page)).straat).toBe('Mariënhoven');
  const s = await staat(page);
  expect(s.plaats).toBe('Bennekom');
  expect(s.tekst).toContain('Klopt het niet?');
  expect(s.payload.shipping_address_1).toBe('Mariënhoven');
  expect(s.payload.shipping_house_number).toBe('6');
  expect(s.payload.shipping_house_number_suffix).toBe('a');
  expect(await page.evaluate(() => Alpine.$data(document.querySelector('#app')).adresRegel)).toBe('Mariënhoven 6 a');
});

test('snel typen: één vraag, en een oud antwoord overschrijft geen nieuw', async ({ page }) => {
  const vragen = [];
  await boot(page, {
    vragen,
    antwoord: (url, nr) => (nr === 1
      ? { delay: 600, json: { gevonden: true, straat: 'Oudestraat', plaats: 'Oud' } }
      : BENNEKOM),
  });
  await typ(page, { shippingPostcode: '6721SV', shippingHouseNumber: '1' });
  await page.waitForTimeout(350);
  await typ(page, { shippingHouseNumber: '6' });
  await typ(page, { shippingHouseNumber: '6' });
  await expect.poll(async () => (await staat(page)).straat).toBe('Mariënhoven');
  await page.waitForTimeout(700);
  expect((await staat(page)).straat).toBe('Mariënhoven');
  expect(vragen).toEqual(['6721SV 1', '6721SV 6']);
});

test('autofill of oude straat vóór de opzoeking: vervangen door het gevonden adres', async ({ page }) => {
  await boot(page, { antwoord: () => BENNEKOM });
  await typ(page, { shippingAddress: 'Dorpsstraat 12', shippingCity: 'Ede', shippingPostcode: '6721SV', shippingHouseNumber: '6' });
  await expect.poll(async () => (await staat(page)).zoek).toBe('gevonden');
  const s = await staat(page);
  expect(s.straat).toBe('Mariënhoven');
  expect(s.plaats).toBe('Bennekom');
});

test('na de opzoeking zelf aangepast: blijft staan, met de gevonden straat erbij', async ({ page }) => {
  await boot(page, {
    antwoord: (url) => (url.searchParams.get('huisnummer') === '6'
      ? BENNEKOM : { gevonden: true, straat: 'Mariënhoven', plaats: 'Bennekom' }),
  });
  await typ(page, { shippingPostcode: '6721SV', shippingHouseNumber: '6' });
  await expect.poll(async () => (await staat(page)).zoek).toBe('gevonden');
  await typ(page, { shippingAddress: 'Achterom', shippingCity: 'Wageningen', shippingHouseNumber: '8' });
  await expect.poll(async () => (await staat(page)).zoek).toBe('afwijkend');
  const s = await staat(page);
  expect(s.straat).toBe('Achterom');
  expect(s.plaats).toBe('Wageningen');
  expect(s.tekst).toBe('Bij deze postcode vonden we Mariënhoven in Bennekom. Wat je zelf aanpaste, lieten we staan. Klopt het adres?');
});

test('alleen de plaats zelf aangepast: straat volgt het nieuwe huisnummer', async ({ page }) => {
  await boot(page, {
    antwoord: (url) => (url.searchParams.get('huisnummer') === '6'
      ? BENNEKOM : { gevonden: true, straat: 'Kerkweg', plaats: 'Bennekom' }),
  });
  await typ(page, { shippingPostcode: '6721SV', shippingHouseNumber: '6' });
  await expect.poll(async () => (await staat(page)).zoek).toBe('gevonden');
  await typ(page, { shippingCity: 'Ede', shippingHouseNumber: '8' });
  await expect.poll(async () => (await staat(page)).straat).toBe('Kerkweg');
  const s = await staat(page);
  expect(s.plaats).toBe('Ede');
  expect(s.zoek).toBe('afwijkend');
  expect(s.tekst).toContain('Kerkweg in Bennekom');
});

test('niet gevonden of dienst weg: zelf invullen, huisnummer blijft verplicht', async ({ page }) => {
  await boot(page, { antwoord: (url, nr) => (nr === 1 ? { gevonden: false, straat: '', plaats: '' } : { status: 503 }) });
  await typ(page, { shippingPostcode: '9999ZZ', shippingHouseNumber: '1' });
  await expect.poll(async () => (await staat(page)).zoek).toBe('niet');
  expect((await staat(page)).tekst).toBe('We vonden dit adres niet. Vul straat en plaats zelf in.');
  await typ(page, { shippingHouseNumber: '2' });
  await page.waitForTimeout(500);
  expect((await staat(page)).zoek).toBe('niet');
  await typ(page, { shippingHouseNumber: '' });
  expect((await staat(page)).fout).toBe('Vul je huisnummer in');
  await typ(page, { shippingHouseNumber: '12a' });
  expect((await staat(page)).fout).toBe('Vul alleen het huisnummer in, bijvoorbeeld 12');
});

test('ongeldige postcode: geen vraag naar de server', async ({ page }) => {
  const vragen = [];
  await boot(page, { antwoord: () => BENNEKOM, vragen });
  await typ(page, { shippingPostcode: '6721', shippingHouseNumber: '6' });
  await page.waitForTimeout(500);
  expect(vragen).toEqual([]);
});

test('eigen bezorging met dag: geen opzoeking, geen huisnummer-eis, oude payload', async ({ page }) => {
  const vragen = [];
  await boot(page, { antwoord: () => BENNEKOM, dagKiezen: true, vragen });
  await typ(page, { shippingPostcode: '6721SV', shippingHouseNumber: '6' });
  await page.waitForTimeout(500);
  const s = await staat(page);
  expect(vragen).toEqual([]);
  expect(s.fout).toBe('');
  expect(s.payload.shipping_house_number).toBeUndefined();
});

test('samenvatting zoals het label: huisnummer uit het straatveld niet dubbel', async ({ page }) => {
  await boot(page, { antwoord: () => ({ gevonden: false, straat: '', plaats: '' }) });
  const regels = await page.evaluate(() => {
    const d = Alpine.$data(document.querySelector('#app'));
    const uit = [];
    for (const [straat, nr, toev] of [['Dorpsstraat 12', '12', ''], ['Dorpsstraat 12a', '12', ''], ['Plein 1944', '3', '']]) {
      d.shippingAddress = straat; d.shippingHouseNumber = nr; d.shippingHouseSuffix = toev;
      uit.push(d.adresRegel);
    }
    return uit;
  });
  expect(regels).toEqual(['Dorpsstraat 12', 'Dorpsstraat 12 a', 'Plein 1944 3']);
});

test('voorinvulling uit het account met losse delen', async ({ page }) => {
  await boot(page, {
    antwoord: () => BENNEKOM,
    initial: { shipping_address_1: 'Mariënhoven', shipping_house_number: '6', shipping_postcode: '6721SV', shipping_city: 'Bennekom' },
  });
  const s = await staat(page);
  expect(s.straat).toBe('Mariënhoven');
  expect(s.payload.shipping_house_number).toBe('6');
});
