// Product koppelen of aanmaken op een variant: het formulier stelt het stuksgewicht van de
// variant voor (basisdeeg + extra's, besluit productowner 7 dec 2026). Aangevinkt als het product
// nog geen gewicht heeft; een getypt productgewicht blijft staan tot de bakker kiest.
//
// Draait lokaal via playwright.unit.config.js: de echte state.js, recipe.js en dialogs.js.

const { test, expect } = require('@playwright/test');

async function koppel(page, { gewicht, voorstel, aanvinken }) {
  await page.goto('/');
  return page.evaluate(async (a) => {
    const state = await import('/static/js/products-form/state.js');
    const recipe = await import('/static/js/products-form/recipe.js');
    const dialogs = await import('/static/js/products-form/dialogs.js');
    const component = Object.assign(
      state.initialProductFormState(), recipe.RecipeMixin, dialogs.DialogsMixin
    );
    component.checkAllergenHints = function () {};
    component.product.weight_grams = a.gewicht;
    window.fetch = function () { return new Promise(function () {}); };
    component.selectRecipe({
      id: 954, name: 'Broodje aap met noten', ingredients_text: '', allergens: [],
      allergen_labels: [], voorstel_gewicht: a.voorstel, voorstel_afwegen: a.voorstel ? 1020 : null,
    });
    const getoond = component.gewichtVoorstelTonen();
    const aan = component.syncGewicht;
    if (a.aanvinken !== undefined) component.syncGewicht = a.aanvinken;
    component.confirmSync();
    return { getoond, aan, gewicht: component.product.weight_grams };
  }, { gewicht, voorstel, aanvinken });
}

test('variant, product zonder gewicht: voorstel aangevinkt en overgenomen', async ({ page }) => {
  const uit = await koppel(page, { gewicht: null, voorstel: 887 });
  expect(uit).toEqual({ getoond: true, aan: true, gewicht: 887 });
});

test('variant, product met eigen gewicht: niet aangevinkt, gewicht blijft', async ({ page }) => {
  const uit = await koppel(page, { gewicht: 800, voorstel: 887 });
  expect(uit).toEqual({ getoond: true, aan: false, gewicht: 800 });
});

test('variant, bakker vinkt aan: voorstel overgenomen', async ({ page }) => {
  const uit = await koppel(page, { gewicht: 800, voorstel: 887, aanvinken: true });
  expect(uit.gewicht).toBe(887);
});

test('geen variant: geen voorstel, gewicht blijft', async ({ page }) => {
  const uit = await koppel(page, { gewicht: null, voorstel: null });
  expect(uit).toEqual({ getoond: false, aan: false, gewicht: null });
});
