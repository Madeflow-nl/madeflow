// Boekmodus van de afrekenpagina (docs/features/boeking-product.md). Boot de echte
// `checkout`-Alpine-component met gemockte /api-calls en controleert dat een
// boeking-mandje (cart_is_boeking) als afspraak oogt, en dat een gewoon mandje
// precies het oude gedrag houdt.
//
// Draaien: npx playwright test --config=playwright.unit.config.js tests-browser/unit/checkout-boeking.spec.js

const { test, expect } = require('@playwright/test');
const { loadCheckoutScripts } = require('../helpers/checkout-scripts');

const ZONDAG_1 = '2026-10-04';
const ZONDAG_2 = '2026-10-11';
const MAANDAG = '2026-10-05';

function config(isBoeking) {
  const body = {
    available_dates: [{ date: ZONDAG_1 }, { date: ZONDAG_2 }],
    closed_dates: [],
    product_blocks: [{ date: MAANDAG, products: [{ name: 'Workshop', available_days: [7] }] }],
    cart_products: [{ product_id: 1, name: 'Workshop', available_days: [7], conflicts: false }],
    allowed_payment_methods: ['mollie'],
    payment_method_labels: { mollie: 'Online betalen' },
    vat_rates: {},
  };
  if (isBoeking !== undefined) body.cart_is_boeking = isBoeking;
  return body;
}

const ONE_LOCATION = [{ id: 5, name: 'Winkel', excluded_payment_methods: [] }];

async function bootCheckout(page, { cfg, withBoekingScript = true, fulfilmentMode = '', search = '', locations = ONE_LOCATION, seen = [] }) {
  await page.route('**/api/pickup-locations/**', (r) => { seen.push(r.request().url()); r.fulfill({ json: locations }); });
  await page.route('**/api/checkout-config/slots/**', (r) => r.fulfill({ json: [] }));
  await page.route('**/api/checkout-config/**', (r) => r.fulfill({ json: cfg }));

  await page.goto('/' + search);
  await page.evaluate(() => {
    // Dagnamen volgen de paginataal (49T014); deze tests lezen de NL-zinnen.
    document.documentElement.setAttribute('lang', 'nl');
    localStorage.clear();
    localStorage.setItem('cart', JSON.stringify([{
      product_id: 1, name: 'Workshop', price: '495.00', quantity: 1,
      options_display: [{ name: 'Tweede persoon', price: '250.00' }], options_total: 250,
    }]));
  });
  await page.evaluate((mode) => {
    document.body.innerHTML = '<div id="app" x-data="checkout(\'' + mode + "', {}, false)\"></div>";
  }, fulfilmentMode);

  await page.addScriptTag({ url: '/static/js/webshop/calendar-utils.js' });
  await page.addScriptTag({ url: '/static/js/webshop/cart-availability.js' });
  if (withBoekingScript) await page.addScriptTag({ url: '/static/js/webshop/checkout-boeking.js' });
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
    d.calendarMonth = 9;
    d.calendarYear = 2026;
    const maandag = d.calendarDays.find((c) => c.dateStr === '2026-10-05');
    return {
      isBoeking: d.isBoeking,
      selectedDate: d.selectedDate,
      selectedLocationId: d.selectedLocationId,
      fulfilmentType: d.fulfilmentType,
      stepOneLabel: d.stepOneLabel,
      locationLabel: d.locationLabel,
      summaryTitle: d.summaryTitle,
      hint: d.boekingDagenHint,
      regels: d.boekingRegels ? d.boekingRegels(d.items[0]) : null,
      maandagClosed: maandag.isClosed,
      maandagAvailable: maandag.isAvailable,
      maandagReason: maandag.closedReason,
      nergens: d.boekingNergens,
    };
  });
}

test('boeking: labels Datum/Locatie, geen dag vooraf gekozen', async ({ page }) => {
  const s = await bootCheckout(page, { cfg: config(true) });
  expect(s.isBoeking).toBe(true);
  expect(s.stepOneLabel).toBe('Datum');
  expect(s.locationLabel).toBe('Locatie');
  expect(s.summaryTitle).toBe('Je boeking');
  expect(s.selectedLocationId).toBe(5);   // één locatie: die staat wel klaar
  expect(s.selectedDate).toBe('');        // de dag kiest de klant zelf
  expect(s.hint).toBe('Kies een zondag.');
});

test('boeking: niet-boekbare dag is grijs (disabled, reden in title), niet rood', async ({ page }) => {
  const s = await bootCheckout(page, { cfg: config(true) });
  expect(s.maandagAvailable).toBe(false);
  expect(s.maandagClosed).toBe(false);
  expect(s.maandagReason).toContain('alleen op zondag');
});

test('boeking: prijsregels per product en optie in plaats van /stuk', async ({ page }) => {
  const s = await bootCheckout(page, { cfg: config(true) });
  expect(s.regels).toEqual([
    { name: 'Workshop', amount: 495 },
    { name: 'Tweede persoon', amount: 250 },
  ]);
});

test('boeking bij afhalen+bezorgen: altijd afhalen (je komt langs)', async ({ page }) => {
  const s = await bootCheckout(page, { cfg: config(true), fulfilmentMode: 'pickup_and_delivery' });
  expect(s.fulfilmentType).toBe('pickup');
});

test('boeking: voorgekozen dag uit de assortimentpagina wordt genegeerd', async ({ page }) => {
  const s = await bootCheckout(page, { cfg: config(true), search: '?date=' + ZONDAG_2 + '&location=5' });
  expect(s.selectedDate).toBe('');
});

test('gewoon mandje: oude gedrag (Afhalen, eerste dag gekozen, rode dag)', async ({ page }) => {
  const s = await bootCheckout(page, { cfg: config(false) });
  expect(s.isBoeking).toBe(false);
  expect(s.stepOneLabel).toBe('Afhalen');
  expect(s.selectedDate).toBe(ZONDAG_1);
  expect(s.maandagClosed).toBe(true);
});

test('oude server zonder cart_is_boeking: gewone modus', async ({ page }) => {
  const s = await bootCheckout(page, { cfg: config(undefined) });
  expect(s.isBoeking).toBe(false);
  expect(s.selectedDate).toBe(ZONDAG_1);
});

test('zonder checkout-boeking.js: checkout werkt zoals voorheen', async ({ page }) => {
  const s = await bootCheckout(page, { cfg: config(true), withBoekingScript: false });
  expect(s.isBoeking).toBeUndefined();
  expect(s.selectedDate).toBe(ZONDAG_1);
  expect(s.maandagClosed).toBe(true);
});

test('locaties: het mandje gaat mee naar /api/pickup-locations/', async ({ page }) => {
  const seen = [];
  await bootCheckout(page, { cfg: config(true), seen });
  expect(seen.some((u) => u.indexOf('/api/pickup-locations/?products=1') >= 0)).toBe(true);
});

test('boeking die nergens kan: melding in plaats van een lege lijst', async ({ page }) => {
  const s = await bootCheckout(page, { cfg: config(true), locations: [] });
  expect(s.nergens).toBe(true);
});

test('gewoon mandje zonder locaties: geen boekingsmelding', async ({ page }) => {
  const s = await bootCheckout(page, { cfg: config(false), locations: [] });
  expect(s.nergens).toBe(false);
});

test('boeking uit een herbestelling: opties als tekst geven één optieregel', async ({ page }) => {
  await bootCheckout(page, { cfg: config(true) });
  const regels = await page.evaluate(() => {
    const d = Alpine.$data(document.querySelector('#app'));
    return d.boekingRegels({ name: 'Workshop', price: '495.00', quantity: 1, options_display: 'Tweede persoon', options_total: '250.00' });
  });
  expect(regels).toEqual([
    { name: 'Workshop', amount: 495 },
    { name: 'Tweede persoon', amount: 250 },
  ]);
});

function configMetMethoden(isBoeking) {
  const c = config(isBoeking);
  c.allowed_payment_methods = ['mollie', 'cod', 'bitcoin', 'on_account'];
  c.payment_method_labels = { mollie: 'Online betalen', cod: 'Afrekenen bij afhalen', bitcoin: 'Betalen met Bitcoin', on_account: 'Op rekening' };
  return c;
}

async function methoden(page) {
  return page.evaluate(() => Alpine.$data(document.querySelector('#app')).paymentMethods.map((m) => m.value));
}

test('boeking: alleen vooraf betalen (online of Bitcoin)', async ({ page }) => {
  await bootCheckout(page, { cfg: configMetMethoden(true) });
  expect(await methoden(page)).toEqual(['mollie', 'bitcoin']);
});

test('boeking zonder Mollie en Bitcoin: geen betaalwijze, melding', async ({ page }) => {
  const c = configMetMethoden(true);
  c.allowed_payment_methods = ['cod', 'on_account'];
  await bootCheckout(page, { cfg: c });
  expect(await methoden(page)).toEqual([]);
  expect(await page.evaluate(() => Alpine.$data(document.querySelector('#app')).noPaymentMethods)).toBe(true);
});

test('gewoon mandje: alle betaalwijzen blijven', async ({ page }) => {
  await bootCheckout(page, { cfg: configMetMethoden(false) });
  expect(await methoden(page)).toEqual(['mollie', 'cod', 'bitcoin', 'on_account']);
});

// Volle dagen (COMMIT_1 van workshop_boeken_overzicht): checkout-config geeft een
// volgeboekte dag als {date, reason: "Volgeboekt", vol: true}.
function configMetVolleDag(isBoeking, metVol = true) {
  const c = config(isBoeking);
  const regel = { date: ZONDAG_2, reason: 'Volgeboekt' };
  if (metVol) regel.vol = true;
  c.available_dates = [{ date: ZONDAG_1 }];
  c.closed_dates = [regel];
  return c;
}

async function zondag2(page) {
  return page.evaluate(() => {
    const d = Alpine.$data(document.querySelector('#app'));
    const cel = d.calendarDays.find((c) => c.dateStr === '2026-10-11');
    return {
      isAvailable: cel.isAvailable,
      isClosed: cel.isClosed,
      isVol: cel.isVol,
      reason: cel.closedReason,
      hint: d.boekingDagenHint,
    };
  });
}

test('boeking: volle dag is disabled, grijs en krijgt "vol"; hint noemt het', async ({ page }) => {
  await bootCheckout(page, { cfg: configMetVolleDag(true) });
  const cel = await zondag2(page);
  expect(cel.isAvailable).toBe(false);
  expect(cel.isClosed).toBe(false);
  expect(cel.isVol).toBe(true);
  expect(cel.reason).toBe('Volgeboekt');
  expect(cel.hint).toBe('Kies een zondag. Een zondag met "vol" is al geboekt.');
});

test('boeking zonder volle dag: hint alleen de eerste zin', async ({ page }) => {
  await bootCheckout(page, { cfg: config(true) });
  expect((await zondag2(page)).hint).toBe('Kies een zondag.');
});

test('gewoon mandje met vol-veld: geen "vol", rode gesloten dag zoals voorheen', async ({ page }) => {
  await bootCheckout(page, { cfg: configMetVolleDag(false) });
  const cel = await zondag2(page);
  expect(cel.isVol).toBe(false);
  expect(cel.isClosed).toBe(true);
  expect(cel.reason).toBe('Volgeboekt');
});

test('oude server zonder vol-veld: grijs met reden, geen "vol"', async ({ page }) => {
  await bootCheckout(page, { cfg: configMetVolleDag(true, false) });
  const cel = await zondag2(page);
  expect(cel.isAvailable).toBe(false);
  expect(cel.isVol).toBe(false);
  expect(cel.reason).toBe('Volgeboekt');
  expect(cel.hint).toBe('Kies een zondag.');
});

test('buildCalendarMonth: vol alleen uit de object-vorm, strings blijven werken', async ({ page }) => {
  await page.goto('/');
  await page.addScriptTag({ url: '/static/js/webshop/calendar-utils.js' });
  const r = await page.evaluate(() => {
    const dagen = CalendarUtils.buildCalendarMonth(2026, 9, [], '', [
      { date: '2026-10-11', reason: 'Volgeboekt', vol: true },
      '2026-10-18',
    ]);
    const vind = (s) => dagen.find((c) => c.dateStr === s && !c.empty);
    return { vol: vind('2026-10-11').isVol, string: vind('2026-10-18').isVol, stringClosed: vind('2026-10-18').isClosed };
  });
  expect(r).toEqual({ vol: true, string: false, stringClosed: true });
});

// Keuze 1 of 2 personen: de server levert beide mandje-items (boeking_keuzes), de
// pagina wisselt alleen. Prijzen komen nooit uit de browser.
const KEUZE_EEN = {
  cart_key: '1:', product_id: 1, name: 'Workshop', price: '495.00', quantity: 1,
  selected_option_ids: [], options_display: [], options_total: '0', is_boeking: true,
};
const KEUZE_TWEE = {
  cart_key: '1:7', product_id: 1, name: 'Workshop', price: '495.00', quantity: 1,
  selected_option_ids: [7], options_display: [{ name: 'Tweede persoon', price: '250.00' }],
  options_total: '250.00', is_boeking: true,
};

function configMetKeuzes(isBoeking, keuzes) {
  const body = config(isBoeking);
  body.boeking_keuzes = keuzes;
  return body;
}

async function personen(page) {
  return page.evaluate(() => {
    const d = Alpine.$data(document.querySelector('#app'));
    return {
      toon: d.heeftPersonenKeuze,
      gekozen: d.gekozenPersonen,
      label: d.stepOneLabel,
      subtotaal: d.subtotal,
      opgeslagen: JSON.parse(localStorage.getItem('cart') || '[]'),
    };
  });
}

test('personen: zonder keuzes geen blok en kop Datum', async ({ page }) => {
  await bootCheckout(page, { cfg: configMetKeuzes(true, []) });
  const p = await personen(page);
  expect(p.toon).toBe(false);
  expect(p.label).toBe('Datum');
});

test('personen: met twee keuzes blok, kop en keuze volgt het mandje', async ({ page }) => {
  await bootCheckout(page, { cfg: configMetKeuzes(true, [KEUZE_EEN, KEUZE_TWEE]) });
  const p = await personen(page);
  expect(p.toon).toBe(true);
  expect(p.label).toBe('Wanneer en met hoeveel');
  expect(p.gekozen).toBe(2); // mandje uit de fixture heeft de tweede persoon al
});

test('personen: wisselen vervangt het item door het server-item en bewaart het', async ({ page }) => {
  await bootCheckout(page, { cfg: configMetKeuzes(true, [KEUZE_EEN, KEUZE_TWEE]) });
  await page.evaluate(() => Alpine.$data(document.querySelector('#app')).kiesPersonen(0));
  let p = await personen(page);
  expect(p.gekozen).toBe(1);
  expect(p.subtotaal).toBe(495);
  expect(p.opgeslagen).toEqual([KEUZE_EEN]);

  await page.evaluate(() => Alpine.$data(document.querySelector('#app')).kiesPersonen(1));
  p = await personen(page);
  expect(p.gekozen).toBe(2);
  expect(p.subtotaal).toBe(745);
  expect(p.opgeslagen).toEqual([KEUZE_TWEE]);
});

test('personen: gewoon mandje negeert keuzes van de server', async ({ page }) => {
  await bootCheckout(page, { cfg: configMetKeuzes(false, [KEUZE_EEN, KEUZE_TWEE]) });
  const p = await personen(page);
  expect(p.toon).toBe(false);
  expect(p.label).toBe('Afhalen');
});

test('personen: keuze voor een ander product vervangt het mandje niet', async ({ page }) => {
  const vreemd = Object.assign({}, KEUZE_TWEE, { product_id: 99, cart_key: '99:7' });
  await bootCheckout(page, { cfg: configMetKeuzes(true, [KEUZE_EEN, vreemd]) });
  await page.evaluate(() => Alpine.$data(document.querySelector('#app')).kiesPersonen(1));
  const p = await personen(page);
  expect(p.opgeslagen[0].product_id).toBe(1);
});
