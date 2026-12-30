// Browser-unit-test voor het wijzigscherm van Mijn bestellingen (static/js/webshop/order_edit.js).
//
// Object.assign roept getters aan en kopieert hun waarde: sinds 04e6f3c51 (17 mei 2026)
// bleven "Totaal", de opslaan-status en de kalenderkop op hun beginstand staan
// (koude blik 30 sep 2026). De getters moeten als getter op het object staan.

const { test, expect } = require('@playwright/test');

async function laad(page) {
  await page.goto('/');
  // De kalenderkop volgt de paginataal (49T001); dit is een NL-scherm.
  await page.evaluate(() => document.documentElement.setAttribute('lang', 'nl'));
  await page.addScriptTag({ url: '/static/js/webshop/calendar-utils.js' });
  await page.addScriptTag({ url: '/static/js/webshop/_add_product_mixin.js' });
  await page.addScriptTag({ url: '/static/js/webshop/order_edit.js' });
}

test('totaal en wijzig-status volgen de regels', async ({ page }) => {
  await laad(page);
  const uit = await page.evaluate(() => {
    const m = window.orderEdit(1, '2026-10-07', 1,
      [{ product_id: 1, name: 'Desem', quantity: 2, unit_price_eur: '5.00' }], 'on_account');
    m.initialLinesSnap = [[1, 2]];
    const begin = [m.linesTotal, m.linesDirty];
    m.lines[0].quantity = 3;
    const na = [m.linesTotal, m.linesDirty];
    return { begin, na };
  });
  expect(uit.begin).toEqual(['10.00', false]);
  expect(uit.na).toEqual(['15.00', true]);
});

test('kalenderkop volgt de gekozen maand', async ({ page }) => {
  await laad(page);
  const titels = await page.evaluate(() => {
    const m = window.orderEdit(1, '2026-10-07', 1, [], 'on_account');
    m.calendarMonth = 9; m.calendarYear = 2026;
    const oktober = m.calendarTitle;
    m.calendarMonth = 10;
    return [oktober, m.calendarTitle];
  });
  expect(titels[0].toLowerCase()).toContain('oktober');
  expect(titels[1].toLowerCase()).toContain('november');
});
