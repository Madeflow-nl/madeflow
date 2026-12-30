// Browser-unit-test voor Wijzig in Mijn herhalingen (static/js/webshop/recurring_edit.js,
// PLAN_HERHALING_WIJZIGEN_BAKKER COMMIT_06): opslaan is één POST naar /wijzig/ met
// alleen de gewijzigde onderdelen, en nooit `mail_klant` (de server beslist: mail).

const { test, expect } = require('@playwright/test');

async function maak(page) {
  await page.goto('/');
  await page.addScriptTag({ url: '/static/js/webshop/calendar-utils.js' });
  await page.addScriptTag({ url: '/static/js/webshop/_add_product_mixin.js' });
  await page.addScriptTag({ url: '/static/js/webshop/recurring_edit.js' });
  await page.evaluate(() => {
    window.calls = [];
    window.fetch = function (url, opts) {
      window.calls.push({ url: url, method: opts && opts.method, body: opts && opts.body });
      return Promise.resolve(new Response(JSON.stringify({ klaarstaande: null }), { status: 200 }));
    };
    window.setTimeout = function () {};
    window.e = window.recurringEdit(
      7,
      [{ line_id: 41, product_id: 1, name: 'Brood', quantity: 2, unit_price_eur: '5.00', extra: 'Gesneden' }],
      false,
      {
        currentNextRunDate: '2026-10-09', currentLocationId: 10,
        locations: [{ id: 10, name: 'Bakkerij', open_days: [] }, { id: 11, name: 'Winkel', open_days: [] }],
        currentFrequency: 'weekly', currentWeekdayMask: [],
        leveringMelding: true, leveringOrder: 'KRS-1',
      }
    );
  });
}

test('aantal en afhaalpunt gewijzigd: één POST naar /wijzig/ met alleen die twee', async ({ page }) => {
  await maak(page);
  const calls = await page.evaluate(async () => {
    window.e.lines[0].quantity = 3;
    window.e.selectedLocationId = 11;
    window.e.saveAll();
    await new Promise((r) => Promise.resolve().then(r));
    await new Promise((r) => requestAnimationFrame(r));
    return window.calls;
  });
  expect(calls.length).toBe(1);
  expect(calls[0].url).toBe('/api/order-schedules/7/wijzig/');
  expect(calls[0].method).toBe('POST');
  const body = JSON.parse(calls[0].body);
  expect(body).toEqual({
    pickup_location_id: 11,
    lines: [{ product_id: 1, quantity: 3, line_id: 41 }],
    klaarstaande_order: 'KRS-1',
  });
  expect('mail_klant' in body).toBe(false);
});

test('alleen ritme: ritme genest, geen regels of datum', async ({ page }) => {
  await maak(page);
  const body = await page.evaluate(() => {
    window.e.selectedFrequency = 'specific_weekdays';
    window.e.selectedWeekdayMask = [0, 4];
    return window.e.wijzigPayload();
  });
  expect(body).toEqual({
    ritme: { frequency: 'specific_weekdays', weekday_mask: [0, 4] },
    klaarstaande_order: 'KRS-1',
  });
});
