// Browser-unit-tests voor terug in het receptscherm
// (static/js/sheets/recipe-detail/terug.js, commitplan recept_versies R4).

const { test, expect } = require('@playwright/test');

const MOD = '/static/js/sheets/recipe-detail/terug.js';

test.beforeEach(async ({ page }) => {
  await page.goto('/static/js/sheets/');
});

function staat(m) {
  return Object.assign(m.terugState({}), m.terugMixin, {
    recipeId: 396, finalWeight: '817', quantity: '1', isDirty: false, prodDirty: false, berekend: 0,
    cards: [{ id: 'h', ingredients: [{ uid: 'w', name: 'Water', amount_grams: 207 }, { uid: 'z', name: 'Zout', amount_grams: 11.5 }] }],
    triggerCalculate() { this.berekend += 1; },
  });
}

test('was ... g per regel, nieuw, en geen melding zonder verschil op het scherm', async ({ page }) => {
  const r = await page.evaluate(async (mod) => {
    const m = await import(mod);
    const begin = { w: 207, z: 11.5 };
    return {
      gelijk: m.wasVan(begin, { uid: 'w', amount_grams: 207.3 }),
      anders: m.wasVan(begin, { uid: 'w', amount_grams: 228 }),
      nieuw: m.wasVan(begin, { uid: 's', amount_grams: 20 }),
      geenBegin: m.wasVan(null, { uid: 'w', amount_grams: 228 }),
    };
  }, MOD);
  expect(r).toEqual({ gelijk: null, anders: { gram: 207, tekst: '207 g', exact: 207 }, nieuw: { nieuw: true }, geenBegin: null });
});

test('stap terug en alles terug zetten kaarten en productievelden terug', async ({ page }) => {
  const r = await page.evaluate(async ([mod, bron]) => {
    const m = await import(mod);
    const s = eval('(' + bron + ')')(m);
    s._bewaarStap(); s.cards[0].ingredients[0].amount_grams = 228; s.isDirty = true;
    s._bewaarStap(); s._bewaarStap(); // dubbele stand telt niet
    s.finalWeight = '750'; s.cards[0].ingredients.push({ uid: 's', name: 'Sesam', amount_grams: 20 });
    const was = { water: s.wasRij(s.cards[0].ingredients[0]), sesam: s.wasRij(s.cards[0].ingredients[2]) };
    const stappen = s._historie.length;
    s.stapTerug();
    const naStap = { fw: s.finalWeight, rijen: s.cards[0].ingredients.length, water: s.cards[0].ingredients[0].amount_grams };
    s.allesTerug();
    return { was, stappen, naStap, naAlles: { water: s.cards[0].ingredients[0].amount_grams, dirty: s.isDirty, kan: s.kanTerug() }, berekend: s.berekend };
  }, [MOD, staat.toString()]);
  expect(r).toEqual({
    was: { water: { gram: 207, tekst: '207 g', exact: 207 }, sesam: { nieuw: true } },
    stappen: 2,
    naStap: { fw: '817', rijen: 2, water: 228 },
    naAlles: { water: 207, dirty: false, kan: false },
    berekend: 2,
  });
});

test('hooguit 50 stappen, het begin blijft', async ({ page }) => {
  const r = await page.evaluate(async ([mod, bron]) => {
    const m = await import(mod);
    const s = eval('(' + bron + ')')(m);
    for (let i = 0; i < 60; i++) { s._bewaarStap(); s.cards[0].ingredients[0].amount_grams = 300 + i; }
    const lengte = s._historie.length;
    s.allesTerug();
    return { lengte, water: s.cards[0].ingredients[0].amount_grams };
  }, [MOD, staat.toString()]);
  expect(r).toEqual({ lengte: 50, water: 207 });
});

test('stap terug laat bereiding en voorraad staan en meldt ze als niet opgeslagen; ↺ zet de echte grammen terug', async ({ page }) => {
  const r = await page.evaluate(async ([mod, bron]) => {
    const m = await import(mod);
    const s = eval('(' + bron + ')')(m);
    s.cards[0].ingredients[0].amount_grams = 207.38;
    s.houdVoorraad = false;
    s._bewaarStap();
    s.cards[0].ingredients[0].amount_grams = 228;
    s.cards[0].preparation_steps = [{ instruction: 'kneden' }];
    s.houdVoorraad = true;
    const was = s.wasRij(s.cards[0].ingredients[0]);
    s.stapTerug();
    return { was, water: s.cards[0].ingredients[0].amount_grams, stappen: s.cards[0].preparation_steps, voorraad: s.houdVoorraad, dirty: s.isDirty, prodDirty: s.prodDirty };
  }, [MOD, staat.toString()]);
  expect(r).toEqual({
    was: { gram: 207, tekst: '207 g', exact: 207.38 },
    water: 207.38, stappen: [{ instruction: 'kneden' }], voorraad: true, dirty: true, prodDirty: true,
  });
});

test('wat je typte blijft onthouden na opslaan van dezelfde proef, niet bij een andere', async ({ page }) => {
  const r = await page.evaluate(async ([mod, bron]) => {
    const m = await import(mod);
    const s = eval('(' + bron + ')')(m);
    s.nieuweProefNaam = 'meer water'; s.openVersie = null;
    s._terugLeeg();
    s._getypt = { w: 'gram' };
    s.nieuweProefNaam = ''; s.openVersie = { id: 9, naam: 'meer water' };
    s._terugLeeg();
    const zelfde = Object.assign({}, s._getypt);
    s.openVersie = { id: 10, naam: 'andere' };
    s._terugLeeg();
    return { zelfde, ander: s._getypt };
  }, [MOD, staat.toString()]);
  expect(r).toEqual({ zelfde: { w: 'gram' }, ander: {} });
});

test('was en ↺ op het gewicht van een subrecept (testbakkerij R7, A)', async ({ page }) => {
  const r = await page.evaluate(async ([mod, bron]) => {
    const m = await import(mod);
    const s = eval('(' + bron + ')')(m);
    const koppel = { uid: 'k', name: 'AmandelSpijs', childRef: { cardId: 'a' }, amount_grams: 155 };
    s.cards[0].ingredients.push(koppel);
    s.cards.push({ id: 'a', ingredients: [] });
    s._koppelRijVan = (card) => (card.id === 'a' ? s.cards[0].ingredients[2] : null);
    s.getypt = [];
    s.onCompositionInput = (card, waarde) => { s.getypt.push([card.id, waarde]); };
    const voor = s.wasKoppel(s.cards[1]);
    s._bewaarStap();
    s.cards[0].ingredients[2].amount_grams = 175;
    const was = s.wasKoppel(s.cards[1]);
    s.terugKoppel(s.cards[1]);
    return { voor, was, getypt: s.getypt };
  }, [MOD, staat.toString()]);
  expect(r).toEqual({ voor: null, was: { gram: 155, tekst: '155 g', exact: 155 }, getypt: [['a', '155']] });
});
