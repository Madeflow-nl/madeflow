// Zonder btw-categorie is een product niet te bestellen (order_create kapt
// fail-closed af), dus save() komt niet eens bij de fetch: de bakker ziet de
// melding bij het veld in plaats van de klant in de kassa (een klant,
// 12 recept-pdf's, 23 oktober 2026).
//
// Draait lokaal via playwright.unit.config.js: geen server/auth, de echte
// save.js + state.js uit /static worden geimporteerd.

const { test, expect } = require('@playwright/test');

test('opslaan zonder btw-categorie stopt bij het veld, zonder request', async ({ page }) => {
  await page.goto('/');
  const uitkomst = await page.evaluate(async () => {
    const state = await import('/static/js/products-form/state.js');
    const save = await import('/static/js/products-form/save.js');
    const component = Object.assign(state.initialProductFormState(), save.SaveMixin);
    component.$nextTick = function (fn) { if (fn) fn(); };
    component.product.name = 'Desembrood, recept';
    component.product.vat_category = 0;
    let gevraagd = false;
    window.fetch = function () {
      gevraagd = true;
      return Promise.resolve({ ok: true, json: () => Promise.resolve({}) });
    };
    component.save();
    return {
      fout: component.errors.vat_category || '',
      gevraagd: gevraagd,
      saving: component.saving,
    };
  });
  expect(uitkomst.fout).toContain('btw-categorie');
  expect(uitkomst.gevraagd).toBe(false);
  expect(uitkomst.saving).toBe(false);
});
