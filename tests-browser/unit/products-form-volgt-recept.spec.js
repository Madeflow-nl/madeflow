// Een product dat de receptversie volgt toont gewicht en stuks per batch alleen-lezen. Het
// formulier stuurt ze dan niet mee: stond het open terwijl een versie in gebruik ging, dan
// weigerde de server het oude gewicht en kon de bakker niets meer opslaan (koude blik
// 6 dec 2026, laag 7).
//
// Draait lokaal via playwright.unit.config.js: de echte save.js + state.js uit /static.

const { test, expect } = require('@playwright/test');

async function verstuurd(page, volgt) {
  await page.goto('/');
  return page.evaluate(async (volgtRecept) => {
    const state = await import('/static/js/products-form/state.js');
    const save = await import('/static/js/products-form/save.js');
    const component = Object.assign(state.initialProductFormState(), save.SaveMixin);
    component.$nextTick = function (fn) { if (fn) fn(); };
    component._csrfToken = function () { return 'x'; };
    component.isNew = false;
    component.showAsNew = false;
    component.product.id = 7;
    component.product.name = 'Rondbrood';
    component.product.vat_category = 1;
    component.product.weight_grams = 800;
    component.product.stuks_per_batch = 12;
    component.product.volgt_recept = volgtRecept;
    let body = null;
    window.fetch = function (url, opties) {
      if (body === null) body = JSON.parse(opties.body);
      return new Promise(function () {});
    };
    component.save();
    return body;
  }, volgt);
}

test('volgt het recept: gewicht en stuks per batch gaan niet mee', async ({ page }) => {
  const body = await verstuurd(page, true);
  expect(body.name).toBe('Rondbrood');
  expect('weight_grams' in body).toBe(false);
  expect('stuks_per_batch' in body).toBe(false);
});

test('volgt het recept niet: gewicht en stuks per batch gaan mee zoals altijd', async ({ page }) => {
  const body = await verstuurd(page, false);
  expect(body.weight_grams).toBe(800);
  expect(body.stuks_per_batch).toBe(12);
});
