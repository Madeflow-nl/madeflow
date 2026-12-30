// Browser-unit-test voor de sectie-helpers van het recept-detail 1-scherm
// (static/js/sheets/recipe-detail/sections.js).
//
// Draait lokaal via playwright.unit.config.js (geen server/auth): een
// http-server serveert de repo zodat de browser de ES-module via dynamic
// import kan laden.
//
// Borgt de v4-sectie-volgorde: voorbereidingen diepste-eerst (grandchild
// boven zijn parent), dan hoofddeeg, dan afwerking; en de afgeleid-vlag
// (dieper genest = read-only grijs) + via-label-passthrough.

const { test, expect } = require('@playwright/test');

// Fixture: hoofddeeg + direct voordeeg (depth 0) + grandchild desem (depth 1)
// + afwerking. Bewust in "verkeerde" volgorde aangeleverd.
const CARDS = [
  { id: 'afw', type: 'afwerking', name: 'Afwerking', display_order: 150, linked_recipe_id: 9, depth: 0 },
  { id: 'main', type: 'hoofddeeg', name: 'Desembrood', display_order: 100, linked_recipe_id: null },
  { id: 'voordeeg', type: 'voorbereiding', name: 'Voordeeg rogge', display_order: 50, linked_recipe_id: 7, depth: 0 },
  { id: 'desem', type: 'voorbereiding', name: 'Roggedesem', display_order: 60, linked_recipe_id: 8, depth: 1, via: 'Voordeeg rogge' },
];

test.beforeEach(async ({ page }) => {
  await page.goto('/static/js/sheets/');
});

test('productie-volgorde: diepste voorbereiding eerst, dan hoofddeeg, dan afwerking', async ({ page }) => {
  const order = await page.evaluate(async (cards) => {
    const mod = await import('/static/js/sheets/recipe-detail/sections.js');
    return mod.orderSections(cards).map((c) => c.id);
  }, CARDS);

  expect(order).toEqual(['desem', 'voordeeg', 'main', 'afw']);
});

test('via-label blijft op de grandchild-sectie staan', async ({ page }) => {
  const via = await page.evaluate(async (cards) => {
    const mod = await import('/static/js/sheets/recipe-detail/sections.js');
    return mod.orderSections(cards)[0].via;
  }, CARDS);

  expect(via).toBe('Voordeeg rogge');
});

test('afgeleid-vlag: alleen dieper genest dan direct is derived (read-only grijs)', async ({ page }) => {
  const flags = await page.evaluate(async (cards) => {
    const mod = await import('/static/js/sheets/recipe-detail/sections.js');
    const byId = {};
    cards.forEach((c) => { byId[c.id] = mod.isDerivedSection(c); });
    return byId;
  }, CARDS);

  expect(flags.desem).toBe(true); // grandchild: gram volgt uit Voordeeg
  expect(flags.voordeeg).toBe(false); // direct subrecept: wel bewerkbaar (later)
  expect(flags.main).toBe(false);
  expect(flags.afw).toBe(false);
});

test('subrecept-herkenning en open-link', async ({ page }) => {
  const result = await page.evaluate(async (cards) => {
    const mod = await import('/static/js/sheets/recipe-detail/sections.js');
    return {
      subMain: mod.isSubSection(cards.find((c) => c.id === 'main')),
      subVoordeeg: mod.isSubSection(cards.find((c) => c.id === 'voordeeg')),
      url: mod.openRecipeUrl(cards.find((c) => c.id === 'voordeeg')),
      urlMain: mod.openRecipeUrl(cards.find((c) => c.id === 'main')),
    };
  }, CARDS);

  expect(result.subMain).toBe(false);
  expect(result.subVoordeeg).toBe(true);
  expect(result.url).toBe('/recipes/7/');
  expect(result.urlMain).toBe(null);
});

// Sessie Film, 7 dec 2026 (bevinding 15): "Nog geen ingrediënten" bleef staan op een nieuw recept
// met ingrediënten. Een lege, nog niet ingevulde regel telt niet.
test('heeftIngredienten: een gekozen ingrediënt, koppeling of naam telt, een lege regel niet', async ({ page }) => {
  const r = await page.evaluate(async () => {
    const mod = await import('/static/js/sheets/recipe-detail/sections.js');
    const kaart = (rows, extra) => Object.assign({ id: 'k', type: 'hoofddeeg', ingredients: rows }, extra || {});
    return [
      mod.heeftIngredienten([]),
      mod.heeftIngredienten(null),
      mod.heeftIngredienten([kaart([])]),
      mod.heeftIngredienten([kaart([{ ingredient_id: null, name: '  ', childRef: null }])]),
      mod.heeftIngredienten([kaart([{ ingredient_id: 12, name: 'Tarwebloem' }])]),
      mod.heeftIngredienten([kaart([{ ingredient_id: null, name: 'Nieuw meel' }])]),
      mod.heeftIngredienten([kaart([{ ingredient_id: null, name: '', childRef: { id: 4 } }])]),
      mod.heeftIngredienten([kaart([]), kaart([], { linked_recipe_id: 7 })]),
    ];
  });
  expect(r).toEqual([false, false, false, false, true, true, true, true]);
});
