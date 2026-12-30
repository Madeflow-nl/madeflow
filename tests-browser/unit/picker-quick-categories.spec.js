// Browser-unit-test voor de quick-categorie-getter van de product-picker
// (static/js/product-picker.js, A4). De picker is een global (window.productPicker),
// geen ES-module, dus we laden 'm via addScriptTag en oefenen de `quickCategories`-
// getter uit. Borgt: de rij volgt de serverorde van de meest-verkochte slugs, een
// onbekende slug valt weg (fail-safe), en zonder slugs is de rij leeg (backoffice).

const { test, expect } = require('@playwright/test');

test.beforeEach(async ({ page }) => {
  await page.goto('/');
  await page.addScriptTag({ url: '/static/js/product-picker.js' });
});

function quickSlugs(page, categories, slugs) {
  return page.evaluate(([cats, qs]) => {
    var p = window.productPicker({ quickCategorySlugs: qs });
    p.categories = cats;
    return p.quickCategories.map(function (c) { return c.slug; });
  }, [categories, slugs]);
}

test('quickCategories volgt de serverorde van de slugs', async ({ page }) => {
  const cats = [
    { slug: 'brood', name: 'Brood' },
    { slug: 'zoet', name: 'Zoet' },
    { slug: 'koffie', name: 'Koffie' },
  ];
  expect(await quickSlugs(page, cats, ['koffie', 'brood'])).toEqual(['koffie', 'brood']);
});

test('onbekende slug wordt weggefilterd (fail-safe)', async ({ page }) => {
  const cats = [{ slug: 'brood', name: 'Brood' }];
  expect(await quickSlugs(page, cats, ['brood', 'bestaatniet'])).toEqual(['brood']);
});

test('lege slugs -> geen quick-categorieen (backoffice)', async ({ page }) => {
  const cats = [{ slug: 'brood', name: 'Brood' }];
  expect(await quickSlugs(page, cats, [])).toEqual([]);
});

function startCategory(page, categories, slugs, opts) {
  return page.evaluate(([cats, qs, o]) => {
    var p = window.productPicker(Object.assign({ quickCategorySlugs: qs }, o));
    if (o.preselect) p.activeCategory = o.preselect;
    p.categories = cats;
    p._applyStartCategory();
    return p.activeCategory;
  }, [categories, slugs, opts]);
}

test('kassa start op de eerste quick-categorie', async ({ page }) => {
  const cats = [{ slug: 'brood', name: 'Brood' }, { slug: 'koffie', name: 'Koffie' }];
  expect(await startCategory(page, cats, ['koffie', 'brood'], { startOnFirstCategory: true })).toBe('koffie');
});

test('zonder quick-slugs start de kassa op de eerste categorie uit de lijst', async ({ page }) => {
  const cats = [{ slug: 'brood', name: 'Brood' }, { slug: 'koffie', name: 'Koffie' }];
  expect(await startCategory(page, cats, [], { startOnFirstCategory: true })).toBe('brood');
});

test('eigen keuze voor het laden blijft staan', async ({ page }) => {
  const cats = [{ slug: 'brood', name: 'Brood' }];
  expect(await startCategory(page, cats, [], { startOnFirstCategory: true, preselect: 'zoet' })).toBe('zoet');
});

test('backoffice (optie uit) blijft op Alles', async ({ page }) => {
  const cats = [{ slug: 'brood', name: 'Brood' }];
  expect(await startCategory(page, cats, ['brood'], {})).toBe('all');
});

function outsideQuick(page, categories, slugs, active) {
  return page.evaluate(([cats, qs, act]) => {
    var p = window.productPicker({ quickCategorySlugs: qs });
    p.categories = cats;
    p.activeCategory = act;
    return p.activeOutsideQuick;
  }, [categories, slugs, active]);
}

test('activeOutsideQuick: alleen waar als de actieve categorie niet in de rij staat', async ({ page }) => {
  const cats = [
    { slug: 'brood', name: 'Brood' },
    { slug: 'zoet', name: 'Zoet' },
  ];
  expect(await outsideQuick(page, cats, ['brood'], 'zoet')).toBe(true);
  expect(await outsideQuick(page, cats, ['brood'], 'brood')).toBe(false);
  expect(await outsideQuick(page, cats, ['brood'], 'all')).toBe(false);
});
