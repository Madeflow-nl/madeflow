// Browser-unit-tests: een subrecept uit een recept halen met het kruisje in de hoek
// (klikronde productowner 8 dec 2026, "net zoals in de kassa bij het artikel in het mandje").
//
// Draait lokaal via playwright.unit.config.js (http-server + dynamic import).

const { test, expect } = require('@playwright/test');

test.beforeEach(async ({ page }) => {
  await page.goto('/static/js/sheets/');
});

function boom() {
  return [
    { id: 'hd', type: 'hoofddeeg', ingredients: [
      { name: 'Bloem', amount_grams: 1000, percentage: 100, is_flour: true },
      { name: 'Voordeeg', amount_grams: 400, koppel_id: 70, childRef: { cardId: 'vd', recipeId: 5 } },
      { name: 'Kaneelvulling', amount_grams: 300, koppel_id: 71, childRef: { cardId: 'kv', recipeId: 9 } },
    ] },
    { id: 'vd', type: 'voorbereiding', linked_recipe_id: 5, used_in_count: 1, ingredients: [{ name: 'Water', amount_grams: 200 }] },
    // Genest onder het voordeeg (uit het opgeslagen voordeeg zelf).
    { id: 'zd', type: 'voorbereiding', linked_recipe_id: 7, ouder_recept_id: 5, isNested: true, depth: 1, ingredients: [] },
    { id: 'kv', type: 'voorbereiding', linked_recipe_id: 9, used_in_count: 1, ingredients: [{ name: 'Kaneel', amount_grams: 20 }] },
  ];
}

test('het kruisje haalt het subrecept met alles eronder weg, de rest blijft', async ({ page }) => {
  const r = await page.evaluate(async (cards) => {
    const m = await import('/static/js/sheets/recipe-detail/picker.js');
    const g = await import('/static/js/sheets/recipe-detail/getypt.js');
    const c = await import('/static/js/sheets/recipe-detail/children.js');
    let gerekend = 0;
    const ctx = Object.assign(g.getyptState({}), g.getyptMixin, c.childrenMixin, m.pickerMixin, {
      cards,
      recipeId: 3,
      _lijstKan: true,
      _hoofddeegCard() { return this.cards[0]; },
      inLeesStand() { return false; },
      _bewaarStap() {},
      triggerCalculate() { gerekend += 1; },
    });
    const mag = ctx.cards.map((k) => ctx.kanSubreceptWeg(k));
    ctx.subreceptWeg(ctx.cards[1]);
    ctx._wachtKlaar();
    return {
      mag,
      kaarten: ctx.cards.map((k) => k.id),
      regels: ctx.cards[0].ingredients.map((i) => i.name),
      lijst: g.lijstBody(ctx._lijst),
      vuil: ctx.isDirty,
      gerekend,
    };
  }, boom());
  // Hoofddeeg en genest subrecept: geen kruisje; de directe subrecepten wel.
  expect(r.mag).toEqual([false, true, false, true]);
  expect(r.kaarten).toEqual(['hd', 'kv']);
  expect(r.regels).toEqual(['Bloem', 'Kaneelvulling']);
  // De server rekent het recept zonder (O3b); het scherm rekent niets.
  expect(r.lijst).toEqual([{ veld: 'verwijder_koppel', sleutel: '70', waarde: null, eenheid: '' }]);
  expect(r.vuil).toBe(true);
  expect(r.gerekend).toBe(1);
});

test('in de bekijkstand geen kruisje', async ({ page }) => {
  const mag = await page.evaluate(async (cards) => {
    const m = await import('/static/js/sheets/recipe-detail/picker.js');
    const ctx = Object.assign({}, m.pickerMixin, {
      cards,
      _hoofddeegCard() { return this.cards[0]; },
      inLeesStand() { return true; },
    });
    return ctx.kanSubreceptWeg(ctx.cards[1]);
  }, boom());
  expect(mag).toBe(false);
});

// Klikronde de productowner 8 dec 2026 (punt 7): een subrecept met een subrecept erin toont de hele boom
// meteen bij toevoegen, niet pas na opslaan.
test('genesteVanDetail: eigen componenten op diepte 1 via de naam, dieper een stap verder', async ({ page }) => {
  const lijst = await page.evaluate(async () => {
    const m = await import('/static/js/sheets/recipe-detail/picker.js');
    return m.genesteVanDetail({
      components: [{ child_recipe_id: 31, child_recipe_name: 'Poolish', percentage: '30', ingredients: [{ ingredient_id: 1, name: 'Bloem' }] }],
      nested_compositions: [{ recipe_id: 40, recipe_name: 'Starter', parent_recipe_id: 31, depth: 1, via: 'Poolish', ingredients: [] }],
    }, 22, 'Pain de campagne');
  });
  expect(lijst.map((n) => [n.recipe_id, n.parent_recipe_id, n.depth, n.via])).toEqual([
    [31, 22, 1, 'Pain de campagne'],
    [40, 31, 2, 'Poolish'],
  ]);
});

// Sinds O3b geen terugval meer: in de lijst wordt het kruisje een wijziging (getypt.js
// `_lijstSubreceptWeg`, `verwijder_koppel`) met de kaarten die weg moeten; de oude invoer doet dan niets.
test('in de lijst: het kruisje gaat als wijziging, niet via de oude invoer', async ({ page }) => {
  const r = await page.evaluate(async (cards) => {
    const m = await import('/static/js/sheets/recipe-detail/picker.js');
    const momenten = [];
    const ctx = Object.assign({}, m.pickerMixin, {
      cards,
      _hoofddeegCard() { return this.cards[0]; },
      inLeesStand() { return false; },
      _lijstSubreceptWeg(card, weg) { momenten.push(['lijst', card.id, Object.keys(weg)]); return true; },
      markDirty() { momenten.push(['vuil', this.cards.length]); },
      triggerCalculate() {},
    });
    ctx.subreceptWeg(ctx.cards[3]);
    return [momenten, ctx.cards.length];
  }, boom());
  expect(r).toEqual([[['lijst', 'kv', ['kv']]], 4]);
});

// Koude blik 7f7b4953d, M6: water in het voordeeg 200 -> 220 g, dan het kruisje op het voordeeg.
// De kindregel bleef in de lijst: het voordeeg werd losgekoppeld én gewijzigd (ook voor anderen).
test('M6: het kruisje haalt eerdere wijzigingen in dat subrecept uit de lijst', async ({ page }) => {
  const r = await page.evaluate(async (cards) => {
    const m = await import('/static/js/sheets/recipe-detail/picker.js');
    const g = await import('/static/js/sheets/recipe-detail/getypt.js');
    const c = await import('/static/js/sheets/recipe-detail/children.js');
    const ctx = Object.assign(g.getyptState({}), g.getyptMixin, c.childrenMixin, m.pickerMixin, {
      cards,
      recipeId: 3,
      _lijstKan: true,
      _hoofddeegCard() { return this.cards[0]; },
      inLeesStand() { return false; },
      _bewaarStap() {},
      triggerCalculate() {},
    });
    ctx._lijst = [
      { veld: 'kindregel', sleutel: '11', waarde: 220, eenheid: 'g', kind: 5 },
      { veld: 'kindregel', sleutel: '12', waarde: 25, eenheid: 'g', kind: 9 },
    ];
    ctx.subreceptWeg(ctx.cards[1]);
    ctx._wachtKlaar();
    return g.lijstBody(ctx._lijst);
  }, boom());
  expect(r).toEqual([
    { veld: 'kindregel', sleutel: '12', waarde: 25, eenheid: 'g', kind: 9 },
    { veld: 'verwijder_koppel', sleutel: '70', waarde: null, eenheid: '' },
  ]);
});
