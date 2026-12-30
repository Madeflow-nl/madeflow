// "Variant maken" vanaf het basisrecept (besluit productowner 7 dec 2026): de knop maakt een nieuw recept
// met dit recept als basisdeeg en opent het meteen om te wijzigen (?variant=nieuw).

const { test, expect } = require('@playwright/test');

const BINNENKOMST = '/static/js/sheets/recipe-detail/binnenkomst.js';
const BASISDEEG = '/static/js/sheets/common/basisdeeg_actions.js';

test('een verse variant is niet alleen-lezen, een gewoon recept met versies wel', async ({ page }) => {
  await page.goto('/static/js/sheets/');
  const r = await page.evaluate(async (pad) => {
    const m = await import(pad);
    return [
      m.isLeesStand({ versiesAan: true, recipeId: 5 }),
      m.isLeesStand({ versiesAan: true, recipeId: 5, verseVariant: true }),
    ];
  }, BINNENKOMST);
  expect(r).toEqual([true, false]);
});

test('Variant maken: POST naar variant-maken en door naar de nieuwe variant', async ({ page }) => {
  let gepost = null;
  await page.route('**/recipes/api/recipes/7/variant-maken/', async (route) => {
    gepost = route.request().method();
    await route.fulfill({ json: { id: 8, name: 'Desembrood variant', redirect_url: '/static/js/sheets/?variant=nieuw' } });
  });
  await page.goto('/static/js/sheets/');
  await page.evaluate(async (pad) => {
    window.showToast = () => {};
    const m = await import(pad);
    const s = Object.assign({ recipeId: 7, isDirty: false, prodDirty: false }, m.basisdeegActionsMixin);
    s.maakVariant();
  }, BASISDEEG);
  await page.waitForURL('**/static/js/sheets/?variant=nieuw');
  expect(gepost).toBe('POST');
});

test('Variant maken met niet-opgeslagen wijzigingen: melding, geen nieuw recept', async ({ page }) => {
  let gepost = false;
  await page.route('**/variant-maken/', async (route) => { gepost = true; await route.fulfill({ json: {} }); });
  await page.goto('/static/js/sheets/');
  const meldingen = await page.evaluate(async (pad) => {
    const uit = [];
    window.showToast = (soort, tekst) => uit.push(tekst);
    const m = await import(pad);
    const s = Object.assign({ recipeId: 7, isDirty: true, prodDirty: false }, m.basisdeegActionsMixin);
    await s.maakVariant();
    return uit;
  }, BASISDEEG);
  expect(meldingen).toEqual(['Sla eerst je wijzigingen op of stop, dan maak je de variant.']);
  expect(gepost).toBe(false);
});
