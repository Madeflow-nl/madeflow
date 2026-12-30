// Browser-unit-tests voor drie fouten uit de proef als Ruben (5 dec 2026):
// 1. een leeg subrecept toonde 0 g en "1 ing." terwijl de koppeling 1842 g had;
// 2. een net aangemaakt, leeg subrecept stond op slot, dus kwam de vulling in het hoofddeeg;
// 3. hetzelfde ingrediënt twee keer kreeg twee keer het laatste getal van de rekenmotor
//    (nu per regel uit het rekenblad: recipe-rekenblad.spec.js).
//
// Draait lokaal via playwright.unit.config.js (http-server + dynamic import).

const { test, expect } = require('@playwright/test');

test.beforeEach(async ({ page }) => {
  await page.goto('/static/js/sheets/');
});

test('1: een leeg subrecept telt geen regels en weegt wat de koppeling zegt', async ({ page }) => {
  const r = await page.evaluate(async () => {
    const mod = await import('/static/js/sheets/recipe-detail/gewichtveld.js');
    const hoofd = { id: 'hd', ingredients: [
      { name: 'Bloem', amount_grams: 1000 },
      { name: 'Kaneelvulling', amount_grams: 1842.41, childRef: { cardId: 'kv', recipeId: 9 } },
    ] };
    const leeg = { id: 'kv', linked_recipe_id: 9, ingredients: [{ name: '', amount_grams: null }] };
    const gevuld = { id: 'kv', linked_recipe_id: 9, ingredients: [{ name: 'Kaneel', amount_grams: 50 }, { name: '', amount_grams: null }] };
    const ctx = Object.assign({}, mod.gewichtveldMixin, {
      _koppelRijVan: () => hoofd.ingredients[1],
      rowGrams: (card, ing) => (ing.amount_grams == null ? null : parseFloat(ing.amount_grams)),
    });
    return {
      leegGram: ctx.sectionTotalGram(leeg), leegAantal: mod.aantalRegels(leeg), leegIs: mod.leegSubrecept(leeg),
      gevuldGram: ctx.sectionTotalGram(gevuld), gevuldAantal: mod.aantalRegels(gevuld), gevuldIs: mod.leegSubrecept(gevuld),
      hoofdIs: mod.leegSubrecept({ id: 'hd', linked_recipe_id: null, ingredients: [] }),
    };
  });
  expect(r).toEqual({ leegGram: 1842.41, leegAantal: 0, leegIs: true, gevuldGram: 50, gevuldAantal: 1, gevuldIs: false, hoofdIs: false });
});

async function kies(page, resultaat, detail) {
  return page.evaluate(async ([res, det]) => {
    const picker = await import('/static/js/sheets/recipe-detail/picker.js');
    const children = await import('/static/js/sheets/recipe-detail/children.js');
    window.fetch = async () => ({ ok: true, status: 200, json: async () => det });
    const hoofd = { id: 'hd', type: 'hoofddeeg', ingredients: [] };
    const ctx = Object.assign({}, picker.pickerMixin, {
      cards: [hoofd], _hoofddeegCard: () => hoofd, closeSubrecipePicker: () => {}, isDirty: false,
    });
    const gelukt = await ctx.chooseSubrecipe(res);
    const kaart = ctx.cards[1];
    return { gelukt, mode: children.sectionEditMode(kaart), rijen: kaart.ingredients.length };
  }, [resultaat, detail]);
}

test('2: een net aangemaakt, leeg subrecept is meteen bewerkbaar', async ({ page }) => {
  const r = await kies(page, { id: 9, name: 'Kaneelvulling', used_in: 0, leeg: true }, { id: 9, ingredients: [], components: [] });
  expect(r).toEqual({ gelukt: true, mode: 'child', rijen: 1 });
});

test('2: een bestaand subrecept blijft op slot tot opslaan', async ({ page }) => {
  const r = await kies(page, { id: 9, name: 'Desem', used_in: 0 }, { id: 9, ingredients: [{ name: 'Rogge' }], components: [] });
  expect(r.mode).toBe('locked');
});

test('2: "leeg" telt alleen als de server het subrecept ook leeg geeft', async ({ page }) => {
  const r = await kies(page, { id: 9, name: 'Kaneelvulling', used_in: 0, leeg: true }, { id: 9, ingredients: [{ name: 'Kaneel' }], components: [] });
  expect(r.mode).toBe('locked');
});
