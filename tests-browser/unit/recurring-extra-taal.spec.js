// Browser-unit-test voor batch 61T027: de verbindingsmelding van "Eenmalig erbij" volgt de
// paginataal; zonder catalogus blijft hij woordelijk NL.
//
// Draaien: npx playwright test --config=playwright.unit.config.js tests-browser/unit/recurring-extra-taal.spec.js

const { test, expect } = require('@playwright/test');

async function melding(page, catalogus) {
  await page.goto('/');
  await page.evaluate((c) => {
    if (c) window.django = { gettext: (s) => c[s] || s };
    window.addProductMixin = () => ({});
    window.recurringApiCall = () => Promise.reject(new Error('offline'));
  }, catalogus);
  await page.addScriptTag({ url: '/static/js/webshop/recurring_extra.js' });
  return page.evaluate(async () => {
    const extra = window.recurringExtra(7);
    extra.addProductToLines('3');
    await new Promise((r) => setTimeout(r, 20));
    return extra.extraError;
  });
}

test('NL: melding ongewijzigd zonder catalogus', async ({ page }) => {
  expect(await melding(page, null)).toBe('Geen verbinding met server. Check je internet.');
});

test('met catalogus: melding in de paginataal', async ({ page }) => {
  const de = {
    'Geen verbinding met server. Check je internet.':
      'Keine Verbindung zum Server. Prüfe deine Internetverbindung.',
  };
  expect(await melding(page, de)).toBe('Keine Verbindung zum Server. Prüfe deine Internetverbindung.');
});
