// Het hoofddeeg van een variant toont het basisdeeg; de eigen extra staat alleen in haar eigen blok
// (static/js/sheets/recipe-detail/gewichtveld.js, variantExtraRij en blokTotaalGram).
//
// Sessie Film, 7 dec 2026, variant 937 "Desembrood met rozijnen": Rozijnen geweld (150 g, 30% van de
// bloem) stond ook als regel in het Hoofddeeg-blok, met "Subtotaal Hoofddeeg 1,070 kg" in plaats
// van het basisdeeg van 920 g. De data klopt (de koppeling hoort bij de variant); alleen weergave.

const { test, expect } = require('@playwright/test');

test.beforeEach(async ({ page }) => {
  await page.goto('/static/js/sheets/');
});

// Zoals load.js de variant opbouwt: de kaart van het basisdeeg (geërfd) met de koppelregel van de
// eigen extra erachter, en de extra als eigen blok.
function kaarten937() {
  const hoofd = { id: 'h', type: 'hoofddeeg', _basisChain: true, linked_recipe_id: 899, source: { recipeId: 899 }, ingredients: [
    { uid: 'b1', name: 'Tarwebloem', amount_grams: 400, inherited: true },
    { uid: 'b2', name: 'Tarwemeel', amount_grams: 100, inherited: true },
    { uid: 'w', name: 'Water', amount_grams: 350, inherited: true },
    { uid: 'z', name: 'Zeezout', amount_grams: 10, inherited: true },
    { uid: 'd', name: 'Tarwedesem', amount_grams: 60, inherited: true, childRef: { cardId: 'desem' } },
    { uid: 'r', name: 'Rozijnen geweld', amount_grams: 150, percentage: 30, isAfwerking: true, childRef: { cardId: 'roz' } },
  ] };
  const rozijnen = { id: 'roz', type: 'voorbereiding', linked_recipe_id: 936, ingredients: [
    { uid: 'r1', name: 'Rozijnen', amount_grams: 115.38 }, { uid: 'r2', name: 'Water', amount_grams: 34.62 },
  ] };
  return [hoofd, rozijnen];
}

async function meet(page, kaarten) {
  return page.evaluate(async (kaarten) => {
    const m = await import('/static/js/sheets/recipe-detail/gewichtveld.js');
    const ctx = Object.assign({}, m.gewichtveldMixin, {
      cards: kaarten,
      wg: (g) => g,
      rowGrams: (c, i) => (i.amount_grams == null ? null : i.amount_grams),
      _hoofddeegCard() { return this.cards[0]; },
      _koppelRijVan() { return null; },
    });
    const hoofd = kaarten[0];
    return {
      zichtbaar: hoofd.ingredients.filter((i) => !m.variantExtraRij(hoofd, i)).map((i) => i.name),
      regels: m.aantalRegels(hoofd),
      blok: ctx.blokTotaalGram(hoofd),
      tekst: ctx.sectionTotal(hoofd),
      eenheid: ctx.sectieEenheid(hoofd),
      // Rekenen (weergave, gevolg) houdt het hele deeg.
      deeg: ctx.sectionTotalGram(hoofd),
      extraBlok: ctx.blokTotaalGram(kaarten[1]),
    };
  }, kaarten);
}

test('variant: het hoofddeeg toont het basisdeeg, de extra alleen in haar eigen blok', async ({ page }) => {
  const r = await meet(page, kaarten937());
  expect(r.zichtbaar).toEqual(['Tarwebloem', 'Tarwemeel', 'Water', 'Zeezout', 'Tarwedesem']);
  expect(r.regels).toBe(5);
  expect(r.blok).toBe(920);
  expect(r.tekst).toBe('920');
  expect(r.eenheid).toBe('g');
  expect(r.deeg).toBe(1070);
  expect(r.extraBlok).toBe(150);
});

test('gewoon recept: een voorbereiding blijft een regel in het hoofddeeg', async ({ page }) => {
  const kaarten = kaarten937();
  delete kaarten[0]._basisChain;
  kaarten[0].ingredients.forEach((i) => { i.inherited = false; });
  const r = await meet(page, kaarten);
  expect(r.zichtbaar.length).toBe(6);
  expect(r.regels).toBe(6);
  expect(r.blok).toBe(1070);
});
