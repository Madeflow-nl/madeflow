// Mandje als bonstrook (PLAN_KASSA_ZOALS_DE_DEMO, COMMIT_06/07): static/js/kassa/bon.js.
const { test, expect } = require('@playwright/test');

const PERSONEN = { lijst_id: 1, naam: 'Personen', min: 1, max: 1, keuzes: [{ id: 11, naam: '2 personen', getal: 2, meerprijs_incl: '0.00' }] };
const SMAKEN = { lijst_id: 2, naam: 'Smaken', min: 4, max: 4, keuzes: [
  { id: 21, naam: 'Pistache', getal: null, meerprijs_incl: '0.00', kleur: '#93c47d' },
  { id: 22, naam: 'Vanille', getal: null, meerprijs_incl: '0.00' }] };
const EXTRA = { lijst_id: 3, naam: "Extra's", min: 0, max: 3, keuzes: [{ id: 31, naam: 'Slagroom', getal: null, meerprijs_incl: '1.80' }] };

test.beforeEach(async ({ page }) => {
  await page.goto('/');
  await page.addScriptTag({ url: '/static/js/kassa/bon.js' });
});

test('bonkop: plek in hoofdletters en de tijd', async ({ page }) => {
  expect(await page.evaluate(() => window.kassaBonKop('Balie 1', new Date(2026, 10, 29, 9, 5)))).toBe('BALIE 1 · 09:05');
  expect(await page.evaluate(() => window.kassaBonKop('', new Date(2026, 10, 29, 14, 30)))).toBe('14:30');
});

test('subregels in lijstvolgorde: personen, smaken met aantal, extra met meerprijs', async ({ page }) => {
  const regel = { keuzelijsten: [PERSONEN, SMAKEN, EXTRA],
    keuzes: [{ keuze_id: 11, aantal: 1 }, { keuze_id: 21, aantal: 2 }, { keuze_id: 22, aantal: 2 }, { keuze_id: 31, aantal: 1 }],
    optionNames: ['2 personen', 'Pistache 2x', 'Vanille 2x', 'Slagroom'], customText: 'in een bakje' };
  const uit = await page.evaluate((r) => window.kassaBonSubregels(r), regel);
  expect(uit).toEqual([
    { soort: 'pers', tekst: '2 personen' },
    { soort: 'keuze', tekst: 'Pistache 2×', kleur: '#93c47d' },
    { soort: 'keuze', tekst: 'Vanille 2×', kleur: '' },
    { soort: 'extra', tekst: '+ Slagroom 1,80' },
    { soort: 'tekst', tekst: '» in een bakje' },
  ]);
});

test('regel zonder keuzelijsten: variant en opties als extra', async ({ page }) => {
  const uit = await page.evaluate(() => window.kassaBonSubregels({ variantName: 'Groot', optionNames: ['Gesneden'] }));
  expect(uit).toEqual([{ soort: 'extra', tekst: 'Groot' }, { soort: 'extra', tekst: 'Gesneden' }]);
});

test('lege of ontbrekende regel geeft niets', async ({ page }) => {
  expect(await page.evaluate(() => window.kassaBonSubregels({}))).toEqual([]);
  expect(await page.evaluate(() => window.kassaBonSubregels(null))).toEqual([]);
});

test('personen: getal maal keuze-aantal maal regel-aantal, alleen uit getal-lijsten', async ({ page }) => {
  const regels = [
    { qty: 1, keuzelijsten: [PERSONEN, SMAKEN], keuzes: [{ keuze_id: 11, aantal: 1 }, { keuze_id: 21, aantal: 4 }] },
    { qty: 2, keuzelijsten: [PERSONEN], keuzes: [{ keuze_id: 11, aantal: 1 }] },
    { qty: 3, productName: 'Brood' },
  ];
  expect(await page.evaluate((r) => window.kassaBonPersonen(r), regels)).toBe(6);
  expect(await page.evaluate(() => window.kassaBonPersonen([]))).toBe(0);
});

test('personen staan bovenaan, ook als de lijst achteraan hangt', async ({ page }) => {
  const regel = { keuzelijsten: [SMAKEN, PERSONEN], keuzes: [{ keuze_id: 21, aantal: 1 }, { keuze_id: 11, aantal: 1 }] };
  const uit = await page.evaluate((r) => window.kassaBonSubregels(r).map((s) => s.soort), regel);
  expect(uit).toEqual(['pers', 'keuze']);
});
