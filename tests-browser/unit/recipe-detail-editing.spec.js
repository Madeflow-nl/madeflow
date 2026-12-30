// Browser-unit-tests voor de bewerk-laag van het recept-detail 1-scherm
// (static/js/sheets/recipe-detail/editing.js): de meel-hint en unieke sleutels. Het scherm
// rekent en bouwt geen opslag-payload meer (plan oude invoer weg, O7/O8).
//
// Draait lokaal via playwright.unit.config.js (http-server + dynamic import).

const { test, expect } = require('@playwright/test');

// Hoofddeeg-kaart: bloem = meel-anker (1000g), water pct-bron, zout gram-bron.
const CARD = {
  id: 'c1',
  type: 'hoofddeeg',
  ingredients: [
    { uid: 'i1', name: 'Bloem', ingredient_id: 1, is_flour: true, amount_grams: 1000, percentage: 100, lastTyped: 'gram' },
    { uid: 'i2', name: 'Water', ingredient_id: 2, is_flour: false, amount_grams: 650, percentage: 65, lastTyped: 'pct' },
    { uid: 'i3', name: 'Zout', ingredient_id: 3, is_flour: false, amount_grams: 20, percentage: 2, lastTyped: 'gram' },
  ],
};

function clone(obj) {
  return JSON.parse(JSON.stringify(obj));
}

test.beforeEach(async ({ page }) => {
  await page.goto('/static/js/sheets/');
});

test('meel-vangnet: som meel-pct 100 is groen, afwijking is rood', async ({ page }) => {
  const checks = await page.evaluate(async (card) => {
    const mod = await import('/static/js/sheets/recipe-detail/editing.js');
    const ok = mod.meelCheck(card);
    card.ingredients[0].percentage = 90;
    const fout = mod.meelCheck(card);
    return { ok, fout };
  }, clone(CARD));

  expect(checks.ok.ok).toBe(true);
  expect(checks.fout.ok).toBe(false);
  expect(checks.fout.sum).toBe(90);
});

test('sleutels van kaarten en regels zijn altijd uniek, ook binnen één milliseconde', async ({ page }) => {
  // 26 nov 2026: tijd + willekeurig getal gaf af en toe een dubbele x-for-sleutel bij het laden.
  const r = await page.evaluate(async () => {
    const st = await import('/static/js/sheets/common/state.js');
    const keys = new Set();
    for (let i = 0; i < 5000; i++) {
      keys.add(st.createIngredient({}).uid);
      keys.add(st.createCard({}).id);
    }
    return keys.size;
  });
  expect(r).toBe(10000);
});

// COMMIT_3 (PLAN_RECEPT_BATCHGEWICHT): percentages met vier decimalen, zodat een
// getypt gewicht op kuipschaal exact terugkomt (600 g zout op 50 kg werd 601 g).
// Een verhouding die alleen door gramafronding lijkt te verschuiven blijft staan.

test('meelOntbreekt: gewicht zonder meel geeft de uitleg "typ eerst het meel" (oranje 10 dec, 6)', async ({ page }) => {
  const r = await page.evaluate(async (mod) => {
    const m = await import(mod);
    const water = { name: 'Water', ingredient_id: 2, is_flour: false, amount_grams: 650 };
    const bloemLeeg = { name: 'Bloem', ingredient_id: 1, is_flour: true, amount_grams: null };
    const bloem = { name: 'Bloem', ingredient_id: 1, is_flour: true, amount_grams: 1000 };
    return [
      m.meelOntbreekt({ ingredients: [water] }),
      m.meelOntbreekt({ ingredients: [bloemLeeg, water] }),
      m.meelOntbreekt({ ingredients: [bloem, water] }),
      m.meelOntbreekt({ ingredients: [{ name: '', amount_grams: null }] }),
      m.meelOntbreekt({ ingredients: [{ ...water, childRef: 5 }] }),
    ];
  }, '/static/js/sheets/recipe-detail/editing.js');
  expect(r).toEqual([true, true, false, false, false]);
});
