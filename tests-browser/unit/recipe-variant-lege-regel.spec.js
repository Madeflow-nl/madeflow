// Een nieuwe regel zonder ingrediënt in een variant op slot (variantslot.js, de productowner 10 dec 2026 "4a").
//
// Recepten-oranje 10 dec, punt 4 (BV Rozijnendesem 1608 op test): in het Hoofddeeg-blok van een
// proef nam het gramvak van een lege regel niets aan, het %-vak nam 25 stil aan (_lijstWacht), en
// "Proef opslaan" liet de lege regel zonder melding verdwijnen. Nu: gram en % dicht tot er een
// ingrediënt is (hint "Kies eerst een ingrediënt"), en opslaan meldt de lege regel.

const { test, expect } = require('@playwright/test');

test.beforeEach(async ({ page }) => {
  await page.goto('/static/js/sheets/');
});

// Zoals op test: het hoofddeeg van de variant (basisdeeg geërfd) met een lege nieuwe regel erachter.
async function draai(page, stap) {
  return page.evaluate(async (stap) => {
    window.__toasts = [];
    window.showToast = (soort, tekst) => { window.__toasts.push([soort, tekst]); };
    const vs = await import('/static/js/sheets/recipe-detail/variantslot.js');
    const gt = await import('/static/js/sheets/recipe-detail/getypt.js');
    const hoofd = { id: 'h', type: 'hoofddeeg', _basisChain: true, linked_recipe_id: 1607, source: { recipeId: 1607 }, ingredients: [
      { uid: 'b1', name: 'Tarwebloem', amount_grams: 1000, is_flour: true, inherited: true },
      { uid: 'w', name: 'Water', amount_grams: 700, inherited: true },
      { uid: 'e', name: 'Rozijnen', ingredient_id: 7, regel_id: 31, amount_grams: 250, percentage: 25 },
      { uid: 'n', name: '', ingredient_id: null, amount_grams: null, percentage: null, inherited: false },
    ] };
    const ctx = Object.assign({}, gt.getyptMixin, vs.variantslotMixin, {}, {
      cards: [hoofd],
      _lijst: [], _getypt: {}, _nieuwTeller: 0,
      openVersie: { id: 3, status: 'proef' },
      _hoofddeegCard() { return this.cards[0]; },
      batchOpSlot() { return true; },
      _rekenKan() { return true; },
      _bewaarStap() {},
      triggerCalculate() {},
    });
    const leeg = hoofd.ingredients[3];
    const eigen = hoofd.ingredients[2];
    const uit = {
      wacht: ctx.wachtOpIngredient(hoofd, leeg),
      gramDicht: ctx.gramOpSlot(hoofd, leeg),
      pctOpen: ctx.pctOpSlot(hoofd, leeg),
      eigenWacht: ctx.wachtOpIngredient(hoofd, eigen),
      eigenPctOpen: ctx.pctOpSlot(hoofd, eigen),
      legeRegel: (ctx.legeRegelOpSlot(hoofd) || {}).uid || null,
    };
    if (stap === 'typ') {
      // Ook als het %-veld toch een change geeft (oud scherm, sneltoets): niets wacht stil.
      ctx._lijstTyp('pct', hoofd, leeg, '25');
      uit.pct = leeg.percentage;
      uit.wachtVlag = !!leeg._wacht;
      uit.lijst = ctx._lijst.length;
    }
    if (stap === 'opslaan') {
      uit.geweigerd = ctx._meldKoppelZonderGewicht();
      uit.toasts = window.__toasts.slice();
      // Ingrediënt gekozen: de regel wacht niet meer, % is open en opslaan gaat door.
      leeg.ingredient_id = 12; leeg.name = 'Krenten';
      window.__toasts = [];
      uit.naKeuze = { wacht: ctx.wachtOpIngredient(hoofd, leeg), pctOpen: ctx.pctOpSlot(hoofd, leeg), geweigerd: ctx._meldKoppelZonderGewicht(), toasts: window.__toasts.slice() };
    }
    if (stap === 'weg') {
      hoofd.ingredients.pop();
      uit.geweigerd = ctx._meldKoppelZonderGewicht();
    }
    if (stap === 'geenSlot') {
      ctx.batchOpSlot = () => false;
      uit.wachtZonderSlot = ctx.wachtOpIngredient(hoofd, leeg);
      uit.geweigerd = ctx._meldKoppelZonderGewicht();
    }
    return uit;
  }, stap);
}

test('variant op slot: een lege nieuwe regel heeft gram en % dicht, een eigen regel houdt % open', async ({ page }) => {
  const r = await draai(page, null);
  expect(r.wacht).toBe(true);
  expect(r.gramDicht).toBe(true);
  expect(r.pctOpen).toBe(false);
  expect(r.eigenWacht).toBe(false);
  expect(r.eigenPctOpen).toBe(true);
  expect(r.legeRegel).toBe('n');
});

test('variant op slot: een % op de lege regel wacht niet stil', async ({ page }) => {
  const r = await draai(page, 'typ');
  expect(r.pct).toBe(null);
  expect(r.wachtVlag).toBe(false);
  expect(r.lijst).toBe(0);
});

test('variant op slot: opslaan met een lege regel meldt "Kies eerst een ingrediënt" en gaat niet door', async ({ page }) => {
  const r = await draai(page, 'opslaan');
  expect(r.geweigerd).toBe(true);
  expect(r.toasts).toEqual([['error', 'Kies eerst een ingrediënt voor de nieuwe regel, of haal de regel weg.']]);
  expect(r.naKeuze).toEqual({ wacht: false, pctOpen: true, geweigerd: false, toasts: [] });
});

test('variant op slot: de lege regel weggehaald, dan gaat opslaan door', async ({ page }) => {
  const r = await draai(page, 'weg');
  expect(r.geweigerd).toBe(false);
});

test('zonder slot (gewoon recept): de lege regel blijft zoals voorheen (O2b), geen melding', async ({ page }) => {
  const r = await draai(page, 'geenSlot');
  expect(r.wachtZonderSlot).toBe(false);
  expect(r.geweigerd).toBe(false);
});
