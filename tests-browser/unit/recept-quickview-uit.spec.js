// Browser-unit-test: de recept-quickview staat tijdelijk uit (7 dec 2026).
//
// Een klik op een recept in de lijst roept openQuickView aan; die moet nu meteen naar het
// receptscherm gaan en geen quickview-data ophalen. Zet RECEPT_QUICKVIEW_AAN in
// static/js/recipe-list.js terug op true, dan hoort deze test mee terug te gaan.

const { test, expect } = require('@playwright/test');

test('klik op recept gaat naar het receptscherm, geen quickview', async ({ page }) => {
  await page.goto('/');
  await page.evaluate(() => {
    window.Alpine = { data: (naam, fn) => { window.__lijst = fn; } };
  });
  await page.addScriptTag({ url: '/static/js/recipe-list.js' });
  await page.evaluate(() => document.dispatchEvent(new Event('alpine:init')));

  const uit = await page.evaluate(async () => {
    const c = window.__lijst();
    const opgehaald = [];
    const naar = [];
    window.fetch = (url) => { opgehaald.push(url); return Promise.resolve({ ok: false }); };
    c.closeMenu = () => {};
    c.goTo = (id) => naar.push(id);
    c.recipes = [{ id: 7, name: 'Desem' }];
    Object.defineProperty(c, 'filteredRecipes', { get: () => c.recipes });
    await c.openQuickView(7);
    return { naar, opgehaald, qvOpen: c.qvOpen };
  });

  expect(uit.naar).toEqual([7]);
  expect(uit.opgehaald).toEqual([]);
  expect(uit.qvOpen).toBe(false);
});
