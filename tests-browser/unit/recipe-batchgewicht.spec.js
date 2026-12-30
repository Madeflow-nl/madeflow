// Browser-unit-tests voor de batch van het receptscherm (recipe-detail/gevolg.js heleStuks).
// Het scherm schaalt niet zelf (plan oude invoer weg, O7).
// De kuip (een vast batchgewicht bij per stuk) is weg: PLAN_RECEPT_STUK_OF_BATCH, besluit 1c.

const { test, expect } = require('@playwright/test');

const GEVOLG = '/static/js/sheets/recipe-detail/gevolg.js';

test.beforeEach(async ({ page }) => {
  await page.goto('/static/js/sheets/');
});

// Koude blik op 11c41afbf: 42 stuks uit een batch met een op de cent afgerond stuksgewicht.
test('hele stuks tellen met een marge voor de afronding van het stuksgewicht', async ({ page }) => {
  const r = await page.evaluate(async (mod) => {
    const m = await import(mod);
    return [m.heleStuks(6310, 150.2381), m.heleStuks(6310, 150.25), m.heleStuks(50000, 404.25), m.heleStuks(9310, 93.1047), m.heleStuks(100, 0), m.heleStuks(790, 400)];
  }, GEVOLG);
  // 41,9997 en 99,995 zijn 42 en 100 stuks; 123,7 blijft 123 en 1,975 blijft 1.
  expect(r).toEqual([42, 42, 123, 100, null, 1]);
});
