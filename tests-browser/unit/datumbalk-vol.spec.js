// Datumbalk op de productpagina: een dag waarop dit mandje niet past heet "vol" maar blijft
// kiesbaar (docs/features/uitverkocht-duidelijk.md). Kiezen kort dan het mandje met melding;
// de stille keuze slaat volle dagen wel over. In de checkout blijven ze dicht.
//
// Draaien: npx playwright test --config=playwright.unit.config.js tests-browser/unit/datumbalk-vol.spec.js

const { test, expect } = require('@playwright/test');

const VRIJDAG = '2026-10-09';
const ZATERDAG = '2026-10-10';

async function boot(page, antwoord) {
  await page.route('**/api/pickup-locations/**', (r) => r.fulfill({ json: [{ id: 5, name: 'Winkel' }] }));
  await page.route('**/api/checkout-config/**', (r) => r.fulfill({ json: {} }));
  await page.route('**/api/available-dates/**', (r) => r.fulfill({ json: antwoord || {
    available_dates: [{ date: VRIJDAG }, { date: ZATERDAG }], closed_dates: [],
    vol_voor_mandje: [VRIJDAG], voorstel_dag: ZATERDAG,
  } }));
  await page.goto('/');
  await page.evaluate(() => {
    localStorage.clear();
    localStorage.setItem('cart', JSON.stringify([{ product_id: 7, name: 'Pain', quantity: 3 }]));
    document.body.innerHTML = '<div id="bar" x-data="datePicker()"></div>';
    window.__dagen = [];
    window.addEventListener('date-changed', (e) => window.__dagen.push(e.detail.date));
  });
  for (const src of ['calendar-utils.js', 'cart-availability.js', 'date-picker.js']) {
    await page.addScriptTag({ url: '/static/js/webshop/' + src });
  }
  await page.addScriptTag({ url: '/static/vendor/alpinejs-3.14.8.min.js' });
  await page.evaluate(() => { try { if (window.Alpine) Alpine.start(); } catch (e) { /* al gestart */ } });
  await page.waitForFunction(() => window.Alpine && Alpine.$data(document.querySelector('#bar')).availableDates.length > 0);
}

function cel(page, dag) {
  return page.evaluate((d) => {
    const c = Alpine.$data(document.querySelector('#bar'));
    c.calMonth = 9; c.calYear = 2026;
    const x = c.calDays.find((k) => k.dateStr === d && !k.empty);
    return { vol: x.isMandjeVol, kiesbaar: x.isAvailable };
  }, dag);
}

test('volle dag heet "vol" en blijft kiesbaar', async ({ page }) => {
  await boot(page);
  expect(await cel(page, VRIJDAG)).toEqual({ vol: true, kiesbaar: true });
  expect(await cel(page, ZATERDAG)).toEqual({ vol: false, kiesbaar: true });
  await page.evaluate((d) => Alpine.$data(document.querySelector('#bar')).selectDate(d), VRIJDAG);
  expect(await page.evaluate(() => window.__dagen)).toEqual([VRIJDAG]);
});

test('stille keuze bij een locatie slaat de volle dag over', async ({ page }) => {
  await boot(page);
  const dag = await page.evaluate(async () => {
    const c = Alpine.$data(document.querySelector('#bar'));
    c.selectedDate = '2026-10-01';
    c.selectLocation('5');
    await new Promise((ok) => setTimeout(ok, 200));
    return c.selectedDate;
  });
  expect(dag).toBe(ZATERDAG);
});

test('geen voorstel (alle getoetste dagen vol): stille keuze blijft de eerste open dag', async ({ page }) => {
  // Zondag ligt buiten het getoetste venster: daar springen zou een ongetoetste dag kiezen.
  await boot(page, {
    available_dates: [{ date: VRIJDAG }, { date: ZATERDAG }, { date: '2026-10-11' }], closed_dates: [],
    vol_voor_mandje: [VRIJDAG, ZATERDAG], voorstel_dag: null,
  });
  const dag = await page.evaluate(async () => {
    const c = Alpine.$data(document.querySelector('#bar'));
    c.selectedDate = '2026-10-01';
    c.selectLocation('5');
    await new Promise((ok) => setTimeout(ok, 200));
    return c.selectedDate;
  });
  expect(dag).toBe(VRIJDAG);
});
