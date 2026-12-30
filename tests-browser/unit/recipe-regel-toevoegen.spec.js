// "+ Ingrediënt" en Enter op het receptscherm (proef als Ruben 6 dec 2026, L5): de cursor staat
// daarna in het naamveld, een tweede klik maakt geen tweede lege regel en de keuzelijst van de
// vorige regel sluit. De echte modules en Alpine draaien; de kaarten komen uit de pariteitsfixture.

const fs = require('fs');
const path = require('path');
const { test, expect } = require('@playwright/test');

const INDEX = '/static/js/sheets/recipe-detail/index.js';
const ALPINE = '/static/vendor/alpinejs-3.14.8.min.js';
const gevallen = JSON.parse(fs.readFileSync(path.join(__dirname, '..', 'fixtures', 'recept-pariteit.json'), 'utf8'));
const DETAIL = gevallen.met_grammen.detail;

const SCHERM = `
  <div id="root" x-data="recipeDetail">
    <template x-for="card in cards" :key="card.id">
      <div class="kaart" :data-type="card.type">
        <template x-for="ing in card.ingredients" :key="ing.uid">
          <div class="rij" :data-card-id="card.id" :data-ing-uid="ing.uid">
            <input class="rd-name__in" x-model="ing.name" @keydown.enter.prevent="naamAfrondenEnVolgende(card, ing)">
          </div>
        </template>
        <button type="button" class="rd-add" @click="addRowAny(card, null)">+ Ingrediënt</button>
      </div>
    </template>
  </div>`;

async function open(page) {
  await page.route('**/recipes/api/**', (route) => {
    const pad = new URL(route.request().url()).pathname;
    if (pad === `/recipes/api/recipes/${DETAIL.id}/`) return route.fulfill({ json: DETAIL });
    if (pad === `/recipes/api/recipes/${DETAIL.id}/rekenblad/`) return route.fulfill({ json: gevallen.met_grammen.rekenblad });
    return route.fulfill({ status: 400, json: { error: 'test: geen antwoord nodig' } });
  });
  await page.goto('/static/js/sheets/');
  await page.evaluate(async ([config, html, index]) => {
    window.showToast = () => {};
    document.body.innerHTML =
      `<script id="detail-config" type="application/json">${JSON.stringify(config)}</script>` + html;
    await import(index);
  }, [{ recipe_id: DETAIL.id }, SCHERM, INDEX]);
  await page.addScriptTag({ url: ALPINE });
  await expect.poll(() => page.evaluate(() => {
    const s = window.Alpine.$data(document.getElementById('root'));
    return !!(s && s.geladen && s.cards && s.cards.length);
  }), { timeout: 5000 }).toBe(true);
}

const hoofddeeg = '.kaart[data-type="hoofddeeg"]';
const namen = (page) => page.locator(`${hoofddeeg} .rd-name__in`).evaluateAll((xs) => xs.map((x) => x.value));

test('+ Ingrediënt: cursor in de nieuwe naam, een tweede klik maakt geen tweede lege regel', async ({ page }) => {
  await open(page);
  const voor = await namen(page);

  await page.click(`${hoofddeeg} .rd-add`);
  await expect(page.locator(`${hoofddeeg} .rd-name__in`).last()).toBeFocused();
  expect(await namen(page)).toEqual([...voor, '']);

  await page.locator(`${hoofddeeg} .rd-name__in`).first().focus();
  await page.click(`${hoofddeeg} .rd-add`);
  expect(await namen(page)).toEqual([...voor, '']);
  await expect(page.locator(`${hoofddeeg} .rd-name__in`).last()).toBeFocused();
});

test('Enter in een lege naam zet er geen lege regel bij', async ({ page }) => {
  await open(page);
  const voor = await namen(page);
  await page.click(`${hoofddeeg} .rd-add`);
  await page.keyboard.press('Enter');
  expect(await namen(page)).toEqual([...voor, '']);
});

test('nieuwe regel sluit de keuzelijst van de vorige regel', async ({ page }) => {
  await open(page);
  const open_ = await page.evaluate(() => {
    const s = window.Alpine.$data(document.getElementById('root'));
    const kaart = s.cards.find((c) => c.type === 'hoofddeeg');
    s.activeIngredientCardId = kaart.id;
    s.activeIngredientUid = kaart.ingredients[0].uid;
    s.ingredientSearchResults = [{ id: 1, name: 'Spelt' }];
    s.addRowAny(kaart, kaart.ingredients[0]);
    return s.ingredientSearchResults.length;
  });
  expect(open_).toBe(0);
});
