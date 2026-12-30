// Browser-unit-test voor batch 61T017: de twee meldingen van static/js/webshop/levering_lade.js
// volgen de paginataal; zonder catalogus woordelijk NL.
//
// Draaien: npx playwright test --config=playwright.unit.config.js tests-browser/unit/levering-lade-taal.spec.js

const { test, expect } = require('@playwright/test');

async function meldingen(page, catalogus) {
  await page.goto('/');
  await page.evaluate((c) => {
    if (c) window.django = { gettext: (s) => c[s] || s };
    window.addProductMixin = () => ({});
    window.recurringApiCall = () => Promise.reject(new Error('geen net'));
  }, catalogus);
  await page.addScriptTag({ url: '/static/js/webshop/levering_lade.js' });
  return page.evaluate(async () => {
    const lade = window.leveringLade();
    lade.data = { toon_scope: false, run_date: '2026-05-15', schedule_id: 1, melding_alleen: '' };
    lade.lines = [{ product_id: 1, quantity: 0 }];
    lade.opslaan();
    const leeg = lade.fout;
    lade.lines = [{ product_id: 1, quantity: 2 }];
    lade.opslaan();
    await new Promise((r) => setTimeout(r, 50));
    return [leeg, lade.fout];
  });
}

test('NL: meldingen ongewijzigd zonder catalogus', async ({ page }) => {
  expect(await meldingen(page, null)).toEqual([
    'Kies minstens één product. Wil je deze levering niet, kies dan Sla deze over.',
    'Er ging iets mis. Probeer het opnieuw.',
  ]);
});

test('met catalogus: meldingen in de paginataal', async ({ page }) => {
  const en = {
    'Kies minstens één product. Wil je deze levering niet, kies dan Sla deze over.':
      'Choose at least one product. Don’t want this delivery? Then choose Skip this one.',
    'Er ging iets mis. Probeer het opnieuw.': 'Something went wrong. Please try again.',
  };
  expect(await meldingen(page, en)).toEqual([
    'Choose at least one product. Don’t want this delivery? Then choose Skip this one.',
    'Something went wrong. Please try again.',
  ]);
});
