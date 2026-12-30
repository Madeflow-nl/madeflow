// Zoeken in de productkiezer gaat door alle categorieën (productowner 30 nov: "jam" vond niets
// omdat de kassa op Brood stond); letterlijke treffers bovenaan, zonder accenten.
const { test, expect } = require('@playwright/test');

const PRODUCTEN = [
  { id: 1, name: 'Desembrood', categories: ['brood'] },
  { id: 2, name: 'Rabarberjam', categories: ['zoetwaren'] },
  { id: 3, name: 'Rode bessenjam', categories: ['zoetwaren'] },
  { id: 4, name: 'Pain aux Céréales', categories: ['brood'] },
  { id: 5, name: 'Jachtgranaat met amandel', categories: ['zoetwaren'] },
];

async function zoek(page, woord, categorie) {
  return page.evaluate(([p, w, c]) => {
    var picker = window.productPicker({});
    picker.products = p;
    picker.activeCategory = c;
    picker.productSearch = w;
    return picker.filteredProducts.map(function (x) { return x.name; });
  }, [PRODUCTEN, woord, categorie]);
}

test.beforeEach(async ({ page }) => {
  await page.goto('/');
  await page.addScriptTag({ url: '/static/js/product-picker.js' });
});

test('zoeken vindt jam ook als Brood openstaat, letterlijk eerst', async ({ page }) => {
  expect(await zoek(page, 'jam', 'brood')).toEqual(['Rabarberjam', 'Rode bessenjam', 'Jachtgranaat met amandel']);
});

test('zoeken zonder accenten', async ({ page }) => {
  expect(await zoek(page, 'cereales', 'zoetwaren')).toEqual(['Pain aux Céréales']);
});

test('zonder zoekwoord blijft de categorie het filter', async ({ page }) => {
  expect(await zoek(page, '', 'brood')).toEqual(['Desembrood', 'Pain aux Céréales']);
});

// Klikproef 11 dec 2026, punt 5: 'KG Busbrood' bij Nieuwe bestelling toonde alleen A; B en C (zonder
// prijs) ontbraken zonder melding. De kiezer bewaart de namen uit het antwoord en wist ze bij een fout.
test('producten zonder prijs komen uit het antwoord in de kiezer, en weer weg bij een fout', async ({ page }) => {
  const r = await page.evaluate(async () => {
    var picker = window.productPicker({});
    var antwoord = { products: [{ id: 1890, name: 'KG Busbrood A' }], page: 1, total_pages: 1, has_more: false, zonder_prijs: ['KG Busbrood B', 'KG Busbrood C leeg'] };
    var urls = [];
    window.fetch = function (url) {
      urls.push(url);
      return Promise.resolve({ ok: true, json: function () { return Promise.resolve(antwoord); } });
    };
    picker.loadProducts('KG Busbrood', 1);
    await new Promise(function (k) { setTimeout(k, 20); });
    var na = picker.zonderPrijs.slice();
    window.fetch = function () { return Promise.resolve({ ok: false, status: 500 }); };
    picker.loadProducts('KG Busbrood', 1);
    await new Promise(function (k) { setTimeout(k, 20); });
    return { url: urls[0], na: na, fout: picker.zonderPrijs };
  });
  expect(r.url).toContain('search=KG%20Busbrood');
  expect(r.na).toEqual(['KG Busbrood B', 'KG Busbrood C leeg']);
  expect(r.fout).toEqual([]);
});
