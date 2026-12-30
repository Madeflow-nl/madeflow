// Aandacht nodig op de ingrediëntenlijst (proef als Ruben 6 dec 2026, M5; de productowner 7 dec, keuze b):
// het teken en de tab gelden voor allergenen (leeg of onbevestigd) en prijs; voedingswaarden
// staan alleen als grijze tekst in de rij. Zelfde regel als recipes/views/list_detail.py.

const { test, expect } = require('@playwright/test');

async function boot(page) {
  await page.goto('/');
  await page.evaluate(() => { window.loadWeetje = () => Promise.resolve(null); });
  await page.addScriptTag({ url: '/static/js/backoffice/bedrag.js' });
  await page.addScriptTag({ url: '/static/js/ingredient-manager.js' });
}

const basis = { usage_count: 2, allergens: ['gluten'], allergen_free: false, allergens_unconfirmed: false, cost_per_kg: '1.50', nutrition_complete: true };

test('teken en tab: allergenen of prijs, niet voedingswaarden', async ({ page }) => {
  await boot(page);
  const r = await page.evaluate((basis) => {
    const c = window.ingredientManager();
    const ing = (extra) => Object.assign({}, basis, extra);
    const gevallen = {
      compleet: ing({}),
      zonderVoeding: ing({ nutrition_complete: false }),
      zonderAllergenen: ing({ allergens: [] }),
      allergeenvrij: ing({ allergens: [], allergen_free: true }),
      onbevestigd: ing({ allergens_unconfirmed: true }),
      zonderPrijs: ing({ cost_per_kg: null }),
      gratis: ing({ cost_per_kg: '0' }),
      ongebruikt: ing({ usage_count: 0, cost_per_kg: null, nutrition_complete: false }),
    };
    const uit = {};
    Object.keys(gevallen).forEach((k) => { uit[k] = [c.needsAttention(gevallen[k]), c.voedingOntbreekt(gevallen[k])]; });
    c.ingredients = Object.keys(gevallen).map((k, n) => Object.assign({ id: n + 1, name: k }, gevallen[k]));
    c.activeTab = 'attention';
    uit.telling = c.needsAttentionCount;
    uit.tab = c.filteredIngredients.map((i) => i.name).sort();
    uit.reden = c.attentionReason(ing({ allergens: [], cost_per_kg: null, nutrition_complete: false }));
    return uit;
  }, basis);
  expect(r.compleet).toEqual([false, false]);
  expect(r.zonderVoeding).toEqual([false, true]);
  expect(r.zonderAllergenen).toEqual([true, false]);
  expect(r.allergeenvrij).toEqual([false, false]);
  expect(r.onbevestigd).toEqual([true, false]);
  expect(r.zonderPrijs).toEqual([true, false]);
  expect(r.gratis).toEqual([false, false]);
  expect(r.ongebruikt).toEqual([false, false]);
  expect(r.telling).toBe(3);
  expect(r.tab).toEqual(['onbevestigd', 'zonderAllergenen', 'zonderPrijs']);
  expect(r.reden).toBe('Aandacht nodig: allergenen, prijs ontbreekt');
});

test('de template toont het MadeFlow-teken en de grijze voedingsregel', async ({ page }) => {
  await page.goto('/');
  const t = await page.evaluate(() => fetch('/templates/recipes/ingredient_list.html').then((r) => r.text()));
  expect(t).not.toContain('&#9888;');
  expect((t.match(/img\/email\/status-warning\.png/g) || []).length).toBe(2);
  expect((t.match(/x-show="voedingOntbreekt\(ing\)"/g) || []).length).toBe(2);
});

// Koude blik d89dfcc32 L1: na opslaan in QuickView bleef "Nog bevestigen" staan tot herladen, en een
// nieuw ingrediënt kreeg de stand niet mee. Nu volgen lijst en paneel het antwoord van de server.
test('na opslaan en aanmaken volgen lijst en paneel de bevestigstand van de server', async ({ page }) => {
  await boot(page);
  const r = await page.evaluate(async (basis) => {
    window.showToast = () => {};
    const antwoorden = {
      '/recipes/api/ingredients/7/update/': { status: 200, body: { id: 7, name: 'Spelt', category: 'bloem', allergens: ['gluten'], cost_per_kg: '1.50', allergen_free: false, allergenen_onbevestigd: false } },
      '/recipes/api/ingredients/create/': { status: 201, body: { id: 8, name: 'Speltbloem', category: 'bloem', allergens: ['gluten'], cost_per_kg: null, allergen_free: false, allergenen_onbevestigd: true } },
    };
    window.fetch = (url) => {
      const a = antwoorden[url];
      return Promise.resolve({ ok: a.status < 300, status: a.status, json: () => Promise.resolve(a.body) });
    };
    const c = window.ingredientManager();
    c._csrf = () => 'x';
    c.ingredients = [Object.assign({ id: 7, name: 'Spelt' }, basis, { allergens: [], allergens_unconfirmed: true })];
    c.qvMode = 'edit';
    c.qvData = { id: 7, name: 'Spelt', category: 'bloem', allergens: ['gluten'], allergen_free: false, allergenen_onbevestigd: true };
    c.saveIngredient();
    await new Promise((k) => setTimeout(k, 20));
    const naOpslaan = [c.ingredients[0].allergens_unconfirmed, c.qvData.allergenen_onbevestigd];
    c.qvMode = 'create';
    c.createForm = { name: 'Speltbloem', category: 'bloem', allergens: [], cost_per_kg: '' };
    c.saveIngredient();
    await new Promise((k) => setTimeout(k, 20));
    const nieuw = c.ingredients.find((i) => i.id === 8);
    return { naOpslaan, nieuw: nieuw && nieuw.allergens_unconfirmed };
  }, basis);
  expect(r.naOpslaan).toEqual([false, false]);
  expect(r.nieuw).toBe(true);
});

// Bakkersproef 9 dec 2026: de teller "Allergenen x/y" telde een ingrediënt met "Nog bevestigen" als klaar.
test('allergenenteller telt alleen bevestigde allergenen', async ({ page }) => {
  await boot(page);
  const r = await page.evaluate((basis) => {
    const c = window.ingredientManager();
    c.ingredients = [
      Object.assign({ id: 1, name: 'bevestigd' }, basis),
      Object.assign({ id: 2, name: 'nog bevestigen' }, basis, { allergens_unconfirmed: true }),
      Object.assign({ id: 3, name: 'vrij' }, basis, { allergens: [], allergen_free: true }),
      Object.assign({ id: 4, name: 'leeg' }, basis, { allergens: [] }),
    ];
    return [c.allergenCompleteCount, c.totalCount];
  }, basis);
  expect(r).toEqual([2, 4]);
});

test('onbevestigd nieuw ingrediënt telt mee, ook zonder recept (oranje 10 dec, 8)', async ({ page }) => {
  await boot(page);
  const r = await page.evaluate((basis) => {
    const c = window.ingredientManager();
    const nieuw = Object.assign({}, basis, { usage_count: 0, allergens_unconfirmed: true });
    const ongebruiktZonderPrijs = Object.assign({}, basis, { usage_count: 0, cost_per_kg: null });
    return [c.needsAttention(nieuw), c.needsAttention(ongebruiktZonderPrijs)];
  }, basis);
  expect(r).toEqual([true, false]);
});
