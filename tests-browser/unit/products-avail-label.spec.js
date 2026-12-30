// Browser-unit-test voor het korte daglabel op de productkaart
// (static/js/webshop/products-page.js, availDaysLabel).
//
// Een product dat alleen op zondag te bestellen is, las als "zo": klanten
// begrepen niet dat het uitsluitend op zondag kan. Het korte label zegt dan
// voluit "Alleen op zondag". Productdagen lopen 1 (ma) t/m 7 (zo); de naam van
// een product telt nooit mee, alleen de ingestelde dagen.

const { test, expect } = require('@playwright/test');

async function makeWebshop(page) {
  await page.goto('/');
  await page.evaluate(() => {
    window.__factories = {};
    window.Alpine = { data: (name, fn) => { window.__factories[name] = fn; } };
  });
  await page.addScriptTag({ url: '/static/js/webshop/mandje-toevoegen.js' });
  await page.addScriptTag({ url: '/static/js/webshop/products-page.js' });
  await page.evaluate(() => document.dispatchEvent(new Event('alpine:init')));
}

function label(page, product, verbose) {
  return page.evaluate(({ product, verbose }) => {
    return window.__factories.webshop().availDaysLabel(product, verbose);
  }, { product, verbose });
}

test('alleen zondag: kort label zegt het voluit', async ({ page }) => {
  await makeWebshop(page);
  expect(await label(page, { name: 'Pain Sportif', available_days: [7] })).toBe('Alleen op zondag');
  expect(await label(page, { name: 'Pain Sportif', available_days: ['7'] })).toBe('Alleen op zondag');
});

test('andere dagen en combinaties houden de afkortingen', async ({ page }) => {
  await makeWebshop(page);
  expect(await label(page, { name: 'Krentenbol', available_days: [6, 7] })).toBe('za + zo');
  expect(await label(page, { name: 'Krentenbol', available_days: [1] })).toBe('ma');
});

test('geen dagrestrictie: geen label, ook niet bij een zondagse naam', async ({ page }) => {
  await makeWebshop(page);
  expect(await label(page, { name: 'Zondagsbrood', available_days: [] })).toBe('');
  expect(await label(page, { name: 'Zondagsbrood' })).toBe('');
});

test('uitgebreide detailtekst blijft ongewijzigd', async ({ page }) => {
  await makeWebshop(page);
  expect(await label(page, { available_days: [7] }, true)).toBe('Beschikbaar op zondag');
});
