// Klikproef 9 dec: "Product koppelen" op het receptscherm opent een nieuw product met ?recept=<id>.
// De server zet het recept (alleen eigen bakkerij) in de config als recept_vooraf; het formulier
// kiest het dan zoals de bakker het zelf in "Recept zoeken" kiest (dezelfde zoek-API en dialoog).

const { test, expect } = require('@playwright/test');

async function vooraf(page, antwoord) {
  await page.goto('/');
  return page.evaluate(async (antw) => {
    const state = await import('/static/js/products-form/state.js');
    const recipe = await import('/static/js/products-form/recipe.js');
    const dialogs = await import('/static/js/products-form/dialogs.js');
    const c = Object.assign(state.initialProductFormState(), recipe.RecipeMixin, dialogs.DialogsMixin);
    c.checkAllergenHints = function () {};
    const urls = [];
    window.fetch = function (url) {
      urls.push(url);
      if (url.indexOf('/recipes/api/recipes/') === 0) {
        return Promise.resolve({ ok: true, json: () => Promise.resolve(antw) });
      }
      return new Promise(function () {});
    };
    await c.kiesReceptVooraf({ id: 25, name: 'Klikproef stuk B' });
    return { recept: c.product.recipe, naam: c.product.recipe_name, tekst: c.syncData.ingredients_text, dialoog: c.showSyncDialog, zoek: urls[0] };
  }, antwoord);
}

test('recept vooraf: gekozen via de zoek-API, met de dialoog', async ({ page }) => {
  const uit = await vooraf(page, [
    { id: 24, name: 'Klikproef stuk', ingredients_text: 'x' },
    { id: 25, name: 'Klikproef stuk B', ingredients_text: 'Tarwebloem, water', allergens: [] },
  ]);
  expect(uit).toEqual({ recept: 25, naam: 'Klikproef stuk B', tekst: 'Tarwebloem, water', dialoog: true, zoek: '/recipes/api/recipes/?q=Klikproef%20stuk%20B' });
});

test('recept vooraf: niet in de zoekresultaten, dan toch id en naam', async ({ page }) => {
  const uit = await vooraf(page, []);
  expect([uit.recept, uit.naam, uit.dialoog]).toEqual([25, 'Klikproef stuk B', true]);
});
