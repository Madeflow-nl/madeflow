// Browser-unit-test voor de dag-quickview van de productiematrix in de paginataal (BO03T011):
// static/js/production-matrix-qv.js. NL blijft woordelijk gelijk (ook zonder catalogus).

const { test, expect } = require('@playwright/test');

const FR = {
  'De bestellers konden niet geladen worden.': 'Les clients n’ont pas pu être chargés.',
  'Opgeslagen': 'Enregistré',
  'Opslaan mislukt': 'L’enregistrement a échoué',
};

async function boot(page, catalogus) {
  await page.goto('/');
  await page.evaluate((catalogus) => {
    if (catalogus) {
      window.django = { gettext: (s) => catalogus[s] || s };
    }
    window.__toasts = [];
    window.showToast = (soort, tekst) => window.__toasts.push([soort, tekst]);
  }, catalogus);
  await page.addScriptTag({ url: '/static/js/production-matrix-qv.js' });
}

function teksten(page) {
  return page.evaluate(async () => {
    const comp = window.productionMatrixQv({
      allPids: [1],
      catProducts: { Brood: [1] },
      days: [],
      dagApiUrlTemplate: '/dag/__DATE__',
      bestellersUrlTemplate: '/b/__DATE__/product/0/',
      longDayFmt: null,
      debounceMs: 1,
    });
    comp._getCsrfToken = () => 't';
    comp._applyDayData = () => {};
    comp._bestellers = {};
    comp._stockData = { 1: { '2026-11-20': 3 } };
    comp._snapshot = {};
    window.fetch = () => Promise.reject(new Error('uit'));
    await comp._laadBestellers(1, '2026-11-20');
    const bestellers = comp._bestellers['1|2026-11-20'].fout;
    await comp._saveDay('2026-11-20');
    comp._snapshot = {};
    comp._stockData = { 1: { '2026-11-20': 3 } };
    window.fetch = () => Promise.resolve({ ok: true, json: () => Promise.resolve({}) });
    await comp._saveDay('2026-11-20');
    return [bestellers, window.__toasts];
  });
}

test('BO03T011 NL zonder catalogus: teksten woordelijk gelijk', async ({ page }) => {
  await boot(page, null);
  const [bestellers, toasts] = await teksten(page);
  expect(bestellers).toBe('De bestellers konden niet geladen worden.');
  expect(toasts).toEqual([['error', 'Opslaan mislukt'], ['success', 'Opgeslagen']]);
});

test('BO03T011 FR: foutteksten en meldingen uit de catalogus', async ({ page }) => {
  await boot(page, FR);
  const [bestellers, toasts] = await teksten(page);
  expect(bestellers).toBe('Les clients n’ont pas pu être chargés.');
  expect(toasts).toEqual([['error', 'L’enregistrement a échoué'], ['success', 'Enregistré']]);
});
