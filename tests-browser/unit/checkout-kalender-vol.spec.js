// Kalender "vol" voor dit mandje en de stille dagkeuze (docs/features/uitverkocht-duidelijk.md).
// Boot de echte `checkout`-component; /api/checkout-config/ geeft `vol_voor_mandje` zoals
// de server (COMMIT_3). Volle dagen zijn niet kiesbaar en de stille keuze slaat ze over.
//
// Draaien: npx playwright test --config=playwright.unit.config.js tests-browser/unit/checkout-kalender-vol.spec.js

const { test, expect } = require('@playwright/test');
const { loadCheckoutScripts } = require('../helpers/checkout-scripts');

const VRIJDAG = '2026-10-09';
const ZATERDAG = '2026-10-10';
const LOCATIE = { id: 5, name: 'Winkel', open_days: [], excluded_payment_methods: [] };

function config(extra) {
  return Object.assign({
    available_dates: [{ date: VRIJDAG, day: 'Friday' }, { date: ZATERDAG, day: 'Saturday' }],
    closed_dates: [], allowed_payment_methods: ['mollie'],
    payment_method_labels: { mollie: 'Online betalen' }, vat_rates: { laag: '9.00' },
  }, extra || {});
}

async function boot(page, cfg, opties) {
  const o = opties || {};
  const seen = [];
  await page.route('**/api/pickup-locations/**', (r) => r.fulfill({ json: [LOCATIE] }));
  await page.route('**/api/checkout-config/**', (r) => { seen.push(r.request().url()); return r.fulfill({ json: cfg }); });
  await page.route('**/api/available-dates/**', (r) => r.fulfill({ json: { capacity_problems: [], voorstel_dag: null } }));
  await page.goto('/' + (o.query || ''));
  await page.evaluate(() => {
    localStorage.clear();
    localStorage.setItem('cart', JSON.stringify([
      { product_id: 7, cart_key: '7', name: 'Pain', price: '5.00', quantity: 2, vat_slug: 'laag' },
      { product_id: 7, cart_key: '7-x', name: 'Pain', price: '5.00', quantity: 1, vat_slug: 'laag' },
    ]));
    document.body.innerHTML = '<div id="app" x-data="checkout(\'pickup_only\', {}, false)"></div>';
  });
  for (const src of ['calendar-utils.js', 'cart-availability.js', 'checkout-uitverkocht.js',
    'checkout-payment-label.js', 'checkout-drawer.js']) {
    await page.addScriptTag({ url: '/static/js/webshop/' + src });
  }
  await loadCheckoutScripts(page);
  await page.addScriptTag({ url: '/static/vendor/alpinejs-3.14.8.min.js' });
  await page.evaluate(() => { try { if (window.Alpine) Alpine.start(); } catch (e) { /* al gestart */ } });
  await page.waitForFunction(() => {
    const c = window.Alpine && Alpine.$data(document.querySelector('#app'));
    return c && c.selectedLocationId === 5;
  });
  return { seen: seen };
}

function staat(page) {
  return page.evaluate(([vr]) => {
    const c = Alpine.$data(document.querySelector('#app'));
    const cel = c.calendarDays.find((d) => d.dateStr === vr && !d.empty);
    return {
      gekozen: c.selectedDate,
      groen: c.availableDates.map((d) => d.date),
      vrijdag: cel ? { vol: cel.isMandjeVol, kiesbaar: cel.isAvailable } : null,
    };
  }, [VRIJDAG]);
}

test('volle vrijdag: niet kiesbaar, "vol" in de kalender, stille keuze wordt zaterdag', async ({ page }) => {
  const r = await boot(page, config({ vol_voor_mandje: [VRIJDAG], voorstel_dag: ZATERDAG }));
  await page.evaluate(() => { const c = Alpine.$data(document.querySelector('#app')); c.calendarMonth = 9; c.calendarYear = 2026; });
  const s = await staat(page);
  expect(s.groen).toEqual([ZATERDAG]);
  expect(s.gekozen).toBe(ZATERDAG);
  expect(s.vrijdag).toEqual({ vol: true, kiesbaar: false });
  expect(r.seen.some((u) => u.indexOf('aantallen=7%3A3') >= 0)).toBe(true);
});

test('geen passende dag (geen voorstel): niets valt weg, geen sprong naar een ongetoetste dag', async ({ page }) => {
  // Vrijdag en zaterdag getoetst en vol, zondag ligt buiten het getoetste venster.
  await boot(page, config({
    available_dates: [{ date: VRIJDAG }, { date: ZATERDAG }, { date: '2026-10-11' }],
    vol_voor_mandje: [VRIJDAG, ZATERDAG], voorstel_dag: null,
  }));
  const s = await staat(page);
  expect(s.groen).toEqual([VRIJDAG, ZATERDAG, '2026-10-11']);
  expect(s.gekozen).toBe(VRIJDAG);
});

test('oude respons zonder vol_voor_mandje: kalender zoals voorheen', async ({ page }) => {
  await boot(page, config());
  await page.evaluate(() => { const c = Alpine.$data(document.querySelector('#app')); c.calendarMonth = 9; c.calendarYear = 2026; });
  const s = await staat(page);
  expect(s.groen).toEqual([VRIJDAG, ZATERDAG]);
  expect(s.gekozen).toBe(VRIJDAG);
  expect(s.vrijdag).toEqual({ vol: false, kiesbaar: true });
});

test('zelf gekozen volle dag blijft staan, zodat de kaart hem kan uitleggen', async ({ page }) => {
  await boot(page, config({ vol_voor_mandje: [VRIJDAG], voorstel_dag: ZATERDAG }),
    { query: '?date=' + VRIJDAG + '&location=5' });
  // De url-voorselectie roept selectLocation een tweede keer aan; wacht tot die klaar is.
  await page.waitForFunction((d) => {
    const c = Alpine.$data(document.querySelector('#app'));
    return c.selectedDate === d && c.availableDates.some((x) => x.date === d);
  }, VRIJDAG);
  const s = await staat(page);
  expect(s.gekozen).toBe(VRIJDAG);
  expect(s.groen).toContain(VRIJDAG);
});

test('klikken in het mandje: de kalender herlaadt een keer als het klikken stopt', async ({ page }) => {
  const r = await boot(page, config({ vol_voor_mandje: [], voorstel_dag: VRIJDAG }));
  await page.waitForTimeout(300);
  // Alleen de config zelf; de deeg-hold (`/dough-hold/`) en tijdsblokken hebben eigen regels.
  const configVragen = () => r.seen.filter((u) => new URL(u).pathname === '/api/checkout-config/').length;
  const voor = configVragen();
  await page.evaluate(async () => {
    for (let i = 0; i < 4; i++) {
      window.dispatchEvent(new CustomEvent('cart-updated'));
      await new Promise((ok) => setTimeout(ok, 50));
    }
  });
  await page.waitForTimeout(800);
  expect(configVragen() - voor).toBe(1);
});
