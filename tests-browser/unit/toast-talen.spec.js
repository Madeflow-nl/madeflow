// Browser-unit-test voor de ongedaan-melding van de toast in de paginataal (BO01T015):
// static/js/toast.js. NL blijft woordelijk gelijk (ook zonder catalogus).

const { test, expect } = require('@playwright/test');

async function ongedaanMelding(page, catalogus) {
  await page.goto('/');
  await page.evaluate((catalogus) => {
    if (catalogus) {
      window.django = { gettext: (s) => catalogus[s] || s };
    }
    window.Alpine = { store(naam, waarde) { window.__store = waarde; } };
  }, catalogus);
  await page.addScriptTag({ url: '/static/js/toast.js' });
  return page.evaluate(() => new Promise((klaar) => {
    document.dispatchEvent(new Event('alpine:init'));
    const store = window.__store;
    store.show = function (type, bericht) { klaar({ type, bericht }); };
    store.items.push({ id: 1, _undoFn: () => {} });
    store.undo(1);
  }));
}

test('BO01T015 NL zonder catalogus: Ongedaan gemaakt woordelijk gelijk', async ({ page }) => {
  expect(await ongedaanMelding(page, null)).toEqual({ type: 'success', bericht: 'Ongedaan gemaakt' });
});

test('BO01T015 EN uit de catalogus', async ({ page }) => {
  const uit = await ongedaanMelding(page, { 'Ongedaan gemaakt': 'Undone' });
  expect(uit).toEqual({ type: 'success', bericht: 'Undone' });
});

test('BO01T015 FR uit de catalogus', async ({ page }) => {
  const uit = await ongedaanMelding(page, { 'Ongedaan gemaakt': 'Annulé' });
  expect(uit.bericht).toBe('Annulé');
});
