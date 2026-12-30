// Bevindingen van de proef als Ruben (6 dec 2026) op het echte receptscherm: modules en Alpine
// draaien echt, het detail-antwoord is een kopie van Rubens recepten op test.
// H1: een recept zonder stuksgewicht (Kaneelvulling, getypte grammen) werd bij openen naar de
// invulwaarde 750 g geschaald: 1619 g Rietsuiker werd 739 g. Getypte grammen blijven staan
// (besluit 25 nov 2026).

const fs = require('fs');
const path = require('path');
const { test, expect } = require('@playwright/test');

const INDEX = '/static/js/sheets/recipe-detail/index.js';
const ALPINE = '/static/vendor/alpinejs-3.14.8.min.js';
const gevallen = JSON.parse(fs.readFileSync(path.join(__dirname, '..', 'fixtures', 'recept-pariteit.json'), 'utf8'));

function regel(id, naam, gram, extra) {
  return Object.assign({
    allergen_free: false, allergens: [], amount_grams: String(gram), category: null, cost_per_kg: null,
    ingredient_id: id, input_mode: 'gram', is_flour: false, is_weekwater: false, name: naam,
    percentage: null, regel_id: 900 + id,
  }, extra || {});
}

// Ruben-kopie Kaneelvulling (889 op test): geen stuksgewicht, 1 stuk, invoer in gram.
function kaneelvulling(extra) {
  return Object.assign({}, gevallen.alleen_procenten.detail, {
    id: 889, name: 'Ruben-kopie Kaneelvulling', final_weight: null, default_quantity: 1,
    production_loss: null, bake_loss: null, input_mode: 'gram',
    ingredients: [regel(624, 'Rietsuiker', '1619.00'), regel(993, 'Kardemom', '270.00')],
  }, extra || {});
}

async function open(page, detail) {
  await page.route('**/recipes/api/**', async (route) => {
    const pad = new URL(route.request().url()).pathname;
    if (pad === `/recipes/api/recipes/${detail.id}/`) return route.fulfill({ json: detail });
    return route.fulfill({ status: 400, json: { error: 'test: geen antwoord nodig' } });
  });
  await page.goto('/static/js/sheets/');
  await page.evaluate(async ([config, index]) => {
    window.showToast = () => {};
    document.body.innerHTML =
      `<script id="detail-config" type="application/json">${JSON.stringify(config)}</script>` +
      '<div id="root" x-data="recipeDetail"></div>';
    await import(index);
  }, [{ recipe_id: detail.id }, INDEX]);
  await page.addScriptTag({ url: ALPINE });
  await expect.poll(() => page.evaluate(() => {
    const s = window.Alpine.$data(document.getElementById('root'));
    return !!(s && s.geladen && s.cards && s.cards.length);
  }), { timeout: 5000 }).toBe(true);
}

async function stand(page) {
  return page.evaluate(() => {
    const s = window.Alpine.$data(document.getElementById('root'));
    const kaart = s.cards.find((c) => c.type === 'hoofddeeg');
    const gram = {};
    kaart.ingredients.filter((r) => r.name).forEach((r) => { gram[r.name] = Math.round(parseFloat(r.amount_grams) * 100) / 100; });
    return {
      gram,
      // Geen invulwaarde: zonder stuksgewicht is het veld leeg (bakkersregel 7).
      stuk: s.finalWeight,
      kop: s.kopZin(),
    };
  });
}

test('H1: recept zonder stuksgewicht houdt zijn getypte grammen bij openen; de motor rekent met hun som', async ({ page }) => {
  await open(page, kaneelvulling());
  const r = await stand(page);
  expect(r.gram).toEqual({ Rietsuiker: 1619, Kardemom: 270 });
  expect(r.stuk).toBeNull();
  // Geen 750 g als feit (het vak en de afweegzin zijn weg sinds R16b).
  // De kop toont alleen het deeg van het rekenblad (productowner 9 dec 2026); deze proef heeft er geen.
  expect(r.kop).toBe('');
});

test('H1: ook met verlies van de bakkerij blijft het deeg de som van de getypte grammen', async ({ page }) => {
  await open(page, kaneelvulling({ production_loss: '10', bake_loss: '5' }));
  const r = await stand(page);
  expect(r.gram).toEqual({ Rietsuiker: 1619, Kardemom: 270 });
  expect(r.stuk).toBeNull();
});

test('H1: invoer in gram met meel en zonder stuksgewicht schaalt evenmin', async ({ page }) => {
  await open(page, kaneelvulling({
    ingredients: [
      regel(1, 'Tarwebloem', '1000.00', { is_flour: true, percentage: 100 }),
      regel(8, 'Water', '650.00', { percentage: 65 }),
    ],
  }));
  const r = await stand(page);
  expect(r.gram).toEqual({ Tarwebloem: 1000, Water: 650 });
});

test('met een echt stuksgewicht schaalt het scherm bij openen niet: de getypte grammen blijven', async ({ page }) => {
  await open(page, kaneelvulling({ final_weight: '100', default_quantity: 10 }));
  const r = await stand(page);
  expect(r.gram).toEqual({ Rietsuiker: 1619, Kardemom: 270 });
  expect(r.stuk).toBe(100);
});
