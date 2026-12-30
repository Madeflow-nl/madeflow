// Browser-unit-tests voor de subrecept-regels van het recept-detail 1-scherm
// (static/js/sheets/recipe-detail/children.js).
//
// Slot-regel: direct subrecept in 1 recept = inline bewerkbaar ('child'),
// in 2+ recepten = read-only met slot ('locked'), dieper genest = afgeleid
// ('derived'), eigen hoofddeeg = 'own' (ook bij een basisdeeg-wrapper).
// Opslaan stuurt de lijst getypte wijzigingen (getypt.js); het scherm bouwt geen payload meer.

const { test, expect } = require('@playwright/test');

const CARDS = () => ([
  {
    id: 'main', type: 'hoofddeeg', name: 'Hoofddeeg', display_order: 100,
    linked_recipe_id: null, depth: 0,
    ingredients: [
      { uid: 'm1', name: 'Bloem', ingredient_id: 1, is_flour: true, amount_grams: 1000, percentage: 100 },
      { uid: 'm2', name: 'Voordeeg', ingredient_id: null, amount_grams: 400, percentage: 40, childRef: { cardId: 'uniek', recipeId: 7, type: 'existing' } },
    ],
  },
  {
    id: 'uniek', type: 'voorbereiding', name: 'Voordeeg', display_order: 50,
    linked_recipe_id: 7, is_linked: true, used_in_count: 1, depth: 0,
    ingredients: [
      { uid: 'u1', name: 'Bloem', ingredient_id: 1, is_flour: true, amount_grams: 200, percentage: 100 },
      { uid: 'u2', name: 'Water', ingredient_id: 2, is_flour: false, amount_grams: 200, percentage: 100 },
    ],
  },
  {
    id: 'gedeeld', type: 'voorbereiding', name: 'Desem', display_order: 51,
    linked_recipe_id: 8, is_linked: true, used_in_count: 3, depth: 0,
    ingredients: [
      { uid: 'g1', name: 'Roggemeel', ingredient_id: 3, is_flour: true, amount_grams: 50, percentage: 100 },
    ],
  },
  {
    id: 'diep', type: 'voorbereiding', name: 'Starter', display_order: 49,
    linked_recipe_id: 9, is_linked: true, isNested: true, depth: 1, via: 'Desem',
    ingredients: [
      { uid: 'd1', name: 'Roggemeel', ingredient_id: 3, is_flour: true, amount_grams: 25, percentage: 100 },
    ],
  },
  {
    id: 'wrapper-basis', type: 'basisdeeg', name: 'Basisdeeg wit', display_order: 90,
    linked_recipe_id: 12, is_linked: true, used_in_count: 1, depth: 0,
    ingredients: [{ uid: 'b1', name: 'Bloem', ingredient_id: 1, is_flour: true, amount_grams: 500, percentage: 100 }],
  },
]);

test.beforeEach(async ({ page }) => {
  await page.goto('/static/js/sheets/');
});

test('slot-regel: own / child / locked / derived per kaart-soort', async ({ page }) => {
  const modes = await page.evaluate(async (cards) => {
    const mod = await import('/static/js/sheets/recipe-detail/children.js');
    const byId = {};
    cards.forEach((c) => { byId[c.id] = mod.sectionEditMode(c); });
    return byId;
  }, CARDS());

  expect(modes.main).toBe('own');
  expect(modes.uniek).toBe('child'); // used_in_count 1: inline bewerkbaar
  expect(modes.gedeeld).toBe('locked'); // used_in_count 3: slot
  expect(modes.diep).toBe('derived'); // grandchild: afgeleid
  expect(modes['wrapper-basis']).toBe('locked'); // basisdeeg heeft eigen flows
});
