// Browser-unit-test voor de gedeelde dag-formatter in
// static/js/webshop/cart-availability.js (#19).
//
// Draait lokaal via playwright.unit.config.js (geen server/auth). cart-availability.js
// is een IIFE die window.CartAvailability zet (geen ES-module), dus we laden hem via
// addScriptTag en lezen de pure formatter uit. De formatter is de single-source voor de
// dag-stijl ("&" + volle namen) van agenda-reden, mandje-regel en productkaart-badge;
// deze test borgt dat die stijl niet stilzwijgend drift.

const { test, expect } = require('@playwright/test');

test.beforeEach(async ({ page }) => {
  await page.goto('/');
  await page.addScriptTag({ url: '/static/js/webshop/cart-availability.js' });
});

function formatDays(page, days, conjunction) {
  return page.evaluate(
    ([d, c]) => window.CartAvailability.formatDays(d, c),
    [days, conjunction]
  );
}

test('één dag -> alleen die dag', async ({ page }) => {
  expect(await formatDays(page, [3])).toBe('woensdag');
});

test('twee dagen -> "&" voor de laatste', async ({ page }) => {
  expect(await formatDays(page, [3, 5])).toBe('woensdag & vrijdag');
});

test('drie dagen -> komma\'s + "&" voor de laatste (nooit "en")', async ({ page }) => {
  expect(await formatDays(page, [3, 5, 6])).toBe('woensdag, vrijdag & zaterdag');
});

test('ongesorteerde input wordt chronologisch', async ({ page }) => {
  expect(await formatDays(page, [6, 3, 5])).toBe('woensdag, vrijdag & zaterdag');
});

test('zondag (ISO 7) mapt naar zondag', async ({ page }) => {
  expect(await formatDays(page, [7])).toBe('zondag');
});

test('"en"-conjunctie variant voor lopende zinnen', async ({ page }) => {
  expect(await formatDays(page, [3, 5], 'en')).toBe('woensdag en vrijdag');
});

test('lege input -> lege string', async ({ page }) => {
  expect(await formatDays(page, [])).toBe('');
});


test('rode dag voor de eerste besteldag: "te bestellen vanaf" (kerststol)', async ({ page }) => {
  // De testserver zet lang="en"; de reden volgt de paginataal.
  await page.evaluate(() => document.documentElement.setAttribute('lang', 'nl'));
  const reden = await page.evaluate(() => window.CartAvailability.blocksToClosedDates([
    { date: '2026-11-20', products: [{ name: 'Kerststol groot', available_days: [], available_from: '2026-12-01' }] },
    { date: '2026-12-26', products: [{ name: 'Kerststol groot', available_days: [], available_from: '2026-12-01' }] },
  ]));
  expect(reden).toEqual([
    { date: '2026-11-20', reason: 'Kerststol groot: te bestellen vanaf 1 december' },
    { date: '2026-12-26', reason: 'Kerststol groot: niet beschikbaar op deze dag' },
  ]);
});

test('nogNietBestelbaar: alleen een eerste besteldag in de toekomst', async ({ page }) => {
  const r = await page.evaluate(() => [
    window.CartAvailability.nogNietBestelbaar({ available_from: '2999-01-01' }),
    window.CartAvailability.nogNietBestelbaar({ available_from: '2000-01-01' }),
    window.CartAvailability.nogNietBestelbaar({ available_from: null }),
  ]);
  expect(r).toEqual([true, false, false]);
});

test('nogNietBestelbaar met gekozen dag: vergelijkt met die dag, niet met vandaag', async ({ page }) => {
  const kerststol = { available_from: '2999-12-01' };
  const r = await page.evaluate((p) => [
    window.CartAvailability.nogNietBestelbaar(p, '2999-11-28'),
    window.CartAvailability.nogNietBestelbaar(p, '2999-12-01'),
    window.CartAvailability.nogNietBestelbaar(p, '2999-12-02'),
    window.CartAvailability.nogNietBestelbaar(p, ''),
    window.CartAvailability.nogNietBestelbaar(p, 'onzin'),
  ], kerststol);
  expect(r).toEqual([true, false, false, true, true]);
});
