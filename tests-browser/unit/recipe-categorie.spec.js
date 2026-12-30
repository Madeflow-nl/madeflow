// De receptcategorie kiezen op het receptscherm (static/js/sheets/recipe-detail/categorie.js;
// bakkersproef 9 en 10 dec 2026, oranje 12): bestaande categorieën, via het endpoint van de
// receptenlijst; de nieuwe opslag-tijd van het recept gaat mee, anders weigert de volgende opslag.

const fs = require('fs');
const path = require('path');
const { test, expect } = require('@playwright/test');

const MOD = '/static/js/sheets/recipe-detail/categorie.js';

test('categorie: laden, kiezen, opslag-tijd bijwerken', async ({ page }) => {
  const posts = [];
  await page.route('**/recipes/api/**', (route) => {
    const v = route.request();
    const pad = new URL(v.url()).pathname;
    if (pad === '/recipes/api/categories/') return route.fulfill({ json: [{ id: 3, name: 'Brood' }, { id: 4, name: 'Koek' }] });
    if (pad === '/recipes/api/recipes/7/category/') {
      posts.push(JSON.parse(v.postData()));
      return route.fulfill({ json: { id: 7, category_name: 'Koek', updated_at: '2026-12-10T12:00:00+00:00' } });
    }
    return route.fulfill({ status: 404, json: {} });
  });
  await page.goto('/static/js/sheets/');
  const uit = await page.evaluate(async (mod) => {
    window.showToast = (soort, tekst) => { (window.__toasts = window.__toasts || []).push([soort, tekst]); };
    const m = await import(mod);
    const s = Object.assign({ recipeId: 7, lastDetail: { category_id: 3, updated_at: '2026-12-10T08:00:00+00:00' } }, m.categorieMixin);
    m.categorieState(s);
    await s.laadCategorieen();
    const voor = s.categorieWaarde();
    await s.kiesCategorie('4');
    await s.kiesCategorie('4');
    return { lijst: s.receptCategorieen, voor, na: s.categorieWaarde(), tijd: s.lastDetail.updated_at, naam: s.lastDetail.category };
  }, MOD);
  expect(uit.lijst).toEqual([{ id: 3, naam: 'Brood' }, { id: 4, naam: 'Koek' }]);
  expect([uit.voor, uit.na, uit.tijd, uit.naam]).toEqual(['3', '4', '2026-12-10T12:00:00+00:00', 'Koek']);
  // Dezelfde keuze nog eens stuurt niets.
  expect(posts).toEqual([{ category_id: 4 }]);
  const sjabloon = fs.readFileSync(path.join(__dirname, '..', '..', 'templates', 'recipes', 'detail', '_side_over.html'), 'utf8');
  expect(sjabloon).toContain('@change="kiesCategorie($event.target.value)"');
});
