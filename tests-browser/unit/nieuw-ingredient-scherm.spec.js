// Nieuw ingrediënt in het ECHTE receptscherm (recipeDetail met Alpine): een getypte naam die nog geen
// ingrediënt is opent de modal bij Enter en bij het verlaten van de regel, Annuleren maakt niets aan en
// blokkeert opslaan, Toevoegen koppelt het gemaakte ingrediënt en opent de volgende regel.
// De invoer gebruikt dezelfde bindingen als templates/recipes/detail/_structuur.html.

const fs = require('fs');
const path = require('path');
const { test, expect } = require('@playwright/test');

const INDEX = '/static/js/sheets/recipe-detail/index.js';
const ALPINE = '/static/vendor/alpinejs-3.14.8.min.js';
const MODAL = '/static/js/nieuw-ingredient-modal.js';
const detail = JSON.parse(fs.readFileSync(path.join(__dirname, '..', 'fixtures', 'recept-pariteit.json'), 'utf8')).alleen_procenten.detail;

const SOORTEN = ['bloem', 'vloeistof', 'vet', 'zout', 'gist_desem', 'overig'].map((code) => ({ code, label: code }));
const VOORSTEL = {
  name: 'Tonkabonen', bestaat: null, bedoel: null, category: 'overig', category_herkend: false,
  allergens: [], vragen: [], nevo: null, soorten: SOORTEN, allergen_opties: [{ code: 'nuts', label: 'Noten' }],
};

async function laad(page) {
  const posts = [];
  await page.route('**/recipes/api/**', async (route) => {
    const verzoek = route.request();
    const url = new URL(verzoek.url());
    if (verzoek.method() === 'POST') posts.push({ pad: url.pathname, body: verzoek.postDataJSON() });
    if (url.pathname === `/recipes/api/recipes/${detail.id}/`) return route.fulfill({ json: detail });
    if (url.pathname === '/recipes/api/ingredients/voorstel/') {
      const naam = url.searchParams.get('name');
      return route.fulfill({ json: { ...VOORSTEL, name: naam, bestaat: naam === 'Tarwebloem' ? { id: 1, name: 'Tarwebloem', category: 'bloem', allergens: ['gluten'], cost_per_kg: null } : null } });
    }
    if (url.pathname === '/recipes/api/ingredients/create/') {
      const b = verzoek.postDataJSON();
      return route.fulfill({ status: 201, json: { id: 42, name: b.name, category: b.category, allergens: b.allergens, cost_per_kg: null, allergenen_onbevestigd: !b.allergens_bevestigd } });
    }
    return route.fulfill({ status: 404, json: { error: 'niet gestubd' } });
  });
  await page.goto('/static/js/sheets/');
  await page.addStyleTag({ url: '/static/css/backoffice/bo-modal.css' });
  await page.addStyleTag({ url: '/static/css/backoffice/nieuw-ingredient-modal.css' });
  await page.addScriptTag({ url: MODAL });
  await page.evaluate(async ([config, index]) => {
    window.showToast = () => {};
    document.body.innerHTML =
      `<script id="detail-config" type="application/json">${JSON.stringify(config)}</script>` +
      '<div id="root" x-data="recipeDetail">' +
      '<template x-for="card in cards" :key="card.id"><div>' +
      '<template x-for="ing in card.ingredients" :key="ing.uid">' +
      '<input class="naam" x-model="ing.name" @input="onAnyNameInput(card, ing); ing._getypt = true" ' +
      '@blur="controleerNieuweNaam(card, ing)" @keydown.enter.prevent="naamAfrondenEnVolgende(card, ing)">' +
      '</template></div></template></div>';
    await import(index);
  }, [{ recipe_id: detail.id }, INDEX]);
  await page.addScriptTag({ url: ALPINE });
  await expect(page.locator('input.naam')).toHaveCount(3);
  return posts;
}

// Het scherm rekent zelf ook (calculate); hier telt alleen wat ingrediënten aanmaakt.
const aanmaken = (posts) => posts.filter((p) => p.pad === '/recipes/api/ingredients/create/');

const staat = (page, code) => page.evaluate((c) => {
  const d = window.Alpine.$data(document.getElementById('root'));
  // eslint-disable-next-line no-new-func
  return new Function('d', `return ${c}`)(d);
}, code);

test('Enter op een nieuwe naam: modal; Annuleren maakt niets aan; Toevoegen koppelt, daarna het gewicht', async ({ page }) => {
  const posts = await laad(page);
  const rij = page.locator('input.naam').nth(2);
  await rij.fill('Tonkabonen');
  await rij.press('Enter');
  await expect(page.locator('.nim-kaart')).toBeVisible();
  await expect(page.locator('#nim-titel')).toContainText('Tonkabonen');

  await page.getByRole('button', { name: 'Annuleren' }).click();
  await expect(page.locator('.nim-kaart')).toHaveCount(0);
  expect(aanmaken(posts)).toEqual([]);
  await expect(page.locator('input.naam')).toHaveCount(3);
  await expect(rij).toHaveValue('Tonkabonen');

  await rij.press('Enter');
  await expect(page.locator('.nim-kaart')).toBeVisible();
  await page.getByRole('button', { name: 'Toevoegen, allergenen nog open' }).click();
  await expect(page.locator('.nim-kaart')).toHaveCount(0);
  // Na het venster eerst het gewicht van deze regel, geen nieuwe regel (klikronde productowner 8 dec 2026).
  await expect(page.locator('input.naam')).toHaveCount(3);
  expect(aanmaken(posts).map((p) => p.pad)).toEqual(['/recipes/api/ingredients/create/']);
  expect(aanmaken(posts)[0].body).toMatchObject({ name: 'Tonkabonen', categorie_gekozen: true, allergens_bevestigd: false });
  expect(await staat(page, 'd.cards[0].ingredients[2].ingredient_id')).toBe(42);
  // Nog eens Enter: de naam is nu een ingrediënt, geen modal en geen tweede aanmaak; wel de volgende regel.
  await rij.press('Enter');
  await expect(page.locator('.nim-kaart')).toHaveCount(0);
  await expect(page.locator('input.naam')).toHaveCount(4);
  expect(aanmaken(posts).length).toBe(1);
});

test('een bestaande naam opent geen modal', async ({ page }) => {
  const posts = await laad(page);
  const rij = page.locator('input.naam').nth(2);
  await rij.fill('Tarwebloem');
  await rij.press('Enter');
  await page.waitForTimeout(300);
  await expect(page.locator('.nim-kaart')).toHaveCount(0);
  expect(aanmaken(posts)).toEqual([]);
  await expect(page.locator('input.naam')).toHaveCount(4);
  // de regel is aan het bestaande ingrediënt gekoppeld: soort en meel-vlag kloppen zonder opslaan
  expect(await staat(page, 'd.cards[0].ingredients[2].ingredient_id')).toBe(1);
  expect(await staat(page, 'd.cards[0].ingredients[2].is_flour')).toBe(true);
});

test('de regel verlaten opent de modal', async ({ page }) => {
  await laad(page);
  const rij = page.locator('input.naam').nth(2);
  await rij.fill('Tonkabonen');
  await page.locator('input.naam').nth(0).focus();
  await expect(page.locator('.nim-kaart')).toBeVisible();
});

test('opslaan met een niet-gekozen naam opent de modal en slaat niet op zolang het geannuleerd is', async ({ page }) => {
  const posts = await laad(page);
  await page.locator('input.naam').nth(2).fill('Tonkabonen');
  // Geen blur/Enter: alleen opslaan roept de poort aan.
  await page.evaluate(() => {
    const d = window.Alpine.$data(document.getElementById('root'));
    d.isDirty = true;
    d.saveAll();
  });
  await expect(page.locator('.nim-kaart')).toBeVisible();
  await page.getByRole('button', { name: 'Annuleren' }).click();
  await page.waitForTimeout(300);
  expect(posts.filter((p) => p.pad.includes('/opslaan/'))).toEqual([]);
  expect(await staat(page, 'd.isSaving')).toBe(false);
});
