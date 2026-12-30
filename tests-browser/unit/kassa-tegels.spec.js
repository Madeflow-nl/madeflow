// Label op de kassategel (PLAN_KASSA_ZOALS_DE_DEMO, COMMIT_05): static/js/kassa/kassa_tegels.js.
const { test, expect } = require('@playwright/test');

const PERSONEN = { naam: 'Personen', min: 1, max: 1, niet_aan_balie: false, keuzes: [{ id: 1, getal: 1 }, { id: 2, getal: 2 }] };
const smaken = (n) => ({ naam: 'Smaken', min: n, max: n, niet_aan_balie: true, keuzes: [{ id: 3, getal: null }, { id: 7, getal: null }] });
const SAUS = { naam: 'Saus', min: 1, max: 1, niet_aan_balie: false, keuzes: [{ id: 4, getal: null }, { id: 6, getal: null }] };
const EXTRA = { naam: "Extra's", min: 0, max: 3, niet_aan_balie: false, keuzes: [{ id: 5, getal: null }] };

test.beforeEach(async ({ page }) => {
  await page.goto('/');
  await page.addScriptTag({ url: '/static/js/kassa/kassa_tegels.js' });
});

const label = (page, lijsten, balie) =>
  page.evaluate(([l, b]) => window.kassaTegelLabel({ keuzelijsten: l }, b), [lijsten, balie]);

test('bollen aan tafel: de naam van de smakenlijst', async ({ page }) => {
  expect(await label(page, [PERSONEN, smaken(4)], false)).toBe('Smaken');
});

test('bollen aan de balie: alleen personen, ingekort', async ({ page }) => {
  expect(await label(page, [PERSONEN, smaken(4)], true)).toBe('Pers.');
});

test('één bol aan de balie zonder personenlijst: geen label', async ({ page }) => {
  expect(await label(page, [smaken(1)], true)).toBe('');
});

test('bollen aan de balie met een vrije personenlijst (zoals Ventoso): Pers.', async ({ page }) => {
  expect(await label(page, [{ ...PERSONEN, min: 0 }, smaken(4)], true)).toBe('Pers.');
});

test('één verplichte keuze: Kies', async ({ page }) => {
  expect(await label(page, [SAUS, EXTRA], false)).toBe('Kies');
});

test('alleen vrije lijsten of geen lijsten: geen label', async ({ page }) => {
  expect(await label(page, [EXTRA], false)).toBe('');
  expect(await label(page, [], false)).toBe('');
  expect(await page.evaluate(() => window.kassaTegelLabel({}, false))).toBe('');
});

test('zonder balie-argument leest hij data-balie op de body', async ({ page }) => {
  await page.evaluate(() => document.body.setAttribute('data-balie', '1'));
  expect(await page.evaluate((l) => window.kassaTegelLabel({ keuzelijsten: l }), [PERSONEN, smaken(4)])).toBe('Pers.');
});

test('coupe met een lijst van één keuze (1 persoon): geen label', async ({ page }) => {
  const EEN = { naam: 'Coupe 1 persoon', min: 1, max: 1, niet_aan_balie: false, keuzes: [{ id: 8, getal: 1 }] };
  expect(await label(page, [EEN], false)).toBe('');
});
