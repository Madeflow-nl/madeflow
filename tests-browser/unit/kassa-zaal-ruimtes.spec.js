// Ruimtes als knoppen in de zaal (PLAN_KASSA_ZOALS_DE_DEMO COMMIT_16): static/js/kassa/zaal_ruimtes.js.
const { test, expect } = require('@playwright/test');

const TAFELS = [
  { naam: '1', ruimte: 'Salon', bezet: false },
  { naam: '2', ruimte: 'Salon', bezet: true },
  { naam: '15', ruimte: 'Salon', bezet: true },
  { naam: '16', ruimte: 'Terras', bezet: false },
  { naam: 'Bar', ruimte: 'Terras', bezet: true },
  { naam: '30', ruimte: '', bezet: true },
];

test.beforeEach(async ({ page }) => {
  await page.goto('/');
  await page.addScriptTag({ url: '/static/js/kassa/zaal_ruimtes.js' });
});

test('ruimtes in volgorde met nummers en bezet', async ({ page }) => {
  expect(await page.evaluate((t) => window.kassaZaalRuimtes(t), TAFELS)).toEqual([
    { naam: 'Salon', nummers: '1-15', bezet: 2 },
    { naam: 'Terras', nummers: '', bezet: 1 },
  ]);
});

test('zaak zonder ruimtes: geen knoppen', async ({ page }) => {
  expect(await page.evaluate(() => window.kassaZaalRuimtes([{ naam: '1' }, { naam: '2', ruimte: ' ' }]))).toEqual([]);
});

test('filter per ruimte (tafel zonder ruimte staat overal), zonder ruimte alles', async ({ page }) => {
  const namen = (r) => page.evaluate(([t, x]) => window.kassaZaalFilter(t, x).map((y) => y.naam), [TAFELS, r]);
  expect(await namen('Terras')).toEqual(['16', 'Bar', '30']);
  expect(await namen(null)).toEqual(['1', '2', '15', '16', 'Bar', '30']);
});
