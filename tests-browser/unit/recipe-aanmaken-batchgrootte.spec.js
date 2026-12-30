// Browser-unit-test: een nieuw recept per stuk vraagt niet naar het aantal (maak.js). Wat aanmaken
// bewaart, rekent de server (plan oude invoer weg, O4/O8): het scherm bouwt geen payload meer.
//
// Draait lokaal via playwright.unit.config.js (http-server + dynamic import).
//
// Bakkerstest 5 dec 2026: 42 stuks getypt bij een nieuw recept, na aanmaken stond de
// batchgrootte op 1. De grammen waren wel op 42 stuks geschaald bewaard.

const { test, expect } = require('@playwright/test');

const STATE = {
  recipeName: 'Frans brood',
  recipeId: null,
  categoryId: null,
  finalWeight: 350,
  quantity: '42',
  productionLoss: '',
  bakeLoss: '',
  inputMode: 'gram',
  cards: [
    {
      id: 'c1',
      type: 'hoofddeeg',
      name: 'Hoofddeeg',
      depth: 0,
      linked_recipe_id: null,
      preparation_steps: [],
      ingredients: [
        { name: 'Tarwebloem', ingredient_id: 1, percentage: 100, amount_grams: 6700, is_flour: true },
        { name: 'Water', ingredient_id: 2, percentage: 67, amount_grams: 4489, is_flour: false },
      ],
    },
  ],
};

const clone = (o) => JSON.parse(JSON.stringify(o));

test('nieuw recept per stuk: geen vraag naar het aantal', async ({ page }) => {
  await page.goto('/static/js/sheets/');
  const payload = await page.evaluate(async (begin) => {
    const maak = await import('/static/js/sheets/recipe-detail/maak.js');
    const s = Object.assign({}, begin, maak.maakMixin, {
      quantity: '20', batchInvoer: false, rekenbladProducten: [],
      isVoordeegScherm: function () { return false; },
      isVerbruikBatch: function () { return false; },
    });
    return { aan: s.maakAantalAan() };
  }, clone(STATE));
  // Wat aanmaken bewaart (1 keer de batch, per stuk) zegt de server (regel "leeg vel", O4).
  expect(payload.aan).toBe(false);
});
