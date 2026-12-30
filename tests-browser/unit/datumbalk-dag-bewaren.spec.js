// De dag uit de URL (startpagina -> /assortiment/?date=X) reist mee naar de checkout,
// ook zonder klik in de datumbalk (docs/features/webshop-dag-overdracht.md). Vóór de
// fix schreef alleen een klik checkout_preselect, en kwam het cart-icoon of /bestellen/
// uit op de vroegste dag (E2E actiecodes, 13 okt 2026).
//
// Draaien: npx playwright test --config=playwright.unit.config.js tests-browser/unit/datumbalk-dag-bewaren.spec.js

const { test, expect } = require('@playwright/test');

const EERSTE = '2026-10-16';
const GEKOZEN = '2026-10-22';

async function boot(page, search) {
  await page.route('**/api/pickup-locations/**', (r) => r.fulfill({ json: [{ id: 1, name: 'Winkel' }] }));
  await page.route('**/api/checkout-config/**', (r) => r.fulfill({ json: {} }));
  await page.route('**/api/available-dates/**', (r) => r.fulfill({ json: {
    available_dates: [{ date: EERSTE }, { date: GEKOZEN }], closed_dates: [],
  } }));
  await page.goto('/' + search);
  await page.evaluate(() => {
    localStorage.clear();
    document.body.innerHTML = '<div id="bar" x-data="datePicker()"></div>';
  });
  for (const src of ['calendar-utils.js', 'cart-availability.js', 'date-picker.js']) {
    await page.addScriptTag({ url: '/static/js/webshop/' + src });
  }
  await page.addScriptTag({ url: '/static/vendor/alpinejs-3.14.8.min.js' });
  await page.evaluate(() => { try { if (window.Alpine) Alpine.start(); } catch (e) { /* al gestart */ } });
  await page.waitForFunction(() => window.Alpine && Alpine.$data(document.querySelector('#bar')).availableDates.length > 0);
  await page.waitForTimeout(100);
  return page.evaluate(() => JSON.parse(localStorage.getItem('checkout_preselect') || 'null'));
}

test('dag uit de URL staat zonder klik klaar voor de checkout', async ({ page }) => {
  const bewaard = await boot(page, '?date=' + GEKOZEN + '&location=1');
  expect(bewaard).toEqual({ date: GEKOZEN, location: '1', fulfilment: 'pickup' });
});

test('zonder dag in de URL wordt niets bewaard', async ({ page }) => {
  expect(await boot(page, '')).toBeNull();
});
