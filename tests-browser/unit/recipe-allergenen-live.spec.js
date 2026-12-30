// Browser-unit-test met de echte recept-module en de echte Alpine: het zijpaneel Allergenen loopt
// mee met de regels in het scherm, niet pas na opslaan.
// Klikproef 11 dec 2026, punt 6: nieuw recept met 1000 g Speltbloem CDM; de kostprijs rekende meteen
// mee, Allergenen zei "geen allergenen afgeleid uit de ingrediënten" tot na opslaan.
//
// Draaien: npx playwright test --config=playwright.unit.config.js tests-browser/unit/recipe-allergenen-live.spec.js

const { test, expect } = require('@playwright/test');

const INDEX = '/static/js/sheets/recipe-detail/index.js';
const ALPINE = '/static/vendor/alpinejs-3.14.8.min.js';

// Dezelfde uitdrukkingen als templates/recipes/detail/_side_allergenen.html.
function scherm(config) {
  return `
    <style>[x-cloak] { display: none !important; }</style>
    <script id="detail-config" type="application/json">${JSON.stringify(config)}</script>
    <div id="root" x-data="recipeDetail">
      <span id="chips"><template x-for="allergen in sideAllergens()" :key="allergen.code">
        <span class="rd-chip" :title="allergen.sources.join(', ')" x-text="allergen.label"></span>
      </template></span>
      <p id="leeg" x-show="!sideAllergens().length">geen allergenen afgeleid uit de ingrediënten</p>
    </div>`;
}

async function open(page, config) {
  await page.route('**/recipes/api/**', (route) => route.fulfill({ status: 404, json: {} }));
  await page.goto('/static/js/sheets/');
  await page.evaluate(async ([html, index]) => {
    window.showToast = () => {};
    document.body.innerHTML = html;
    await import(index);
  }, [scherm(config), INDEX]);
  await page.addScriptTag({ url: ALPINE });
  await expect(page.locator('#root')).toBeAttached();
}

// Zoals aanvullen.js een gekozen ingrediënt op de regel zet (id, naam, allergenen).
async function typRegel(page, naam, allergenen) {
  await page.evaluate(([n, a]) => {
    const zelf = window.Alpine.$data(document.getElementById('root'));
    const kaart = zelf.cards[0];
    kaart.ingredients.push({ uid: 'nieuw-' + n, name: n, allergens: a, amount_grams: '1000' });
  }, [naam, allergenen]);
}

test('nieuw recept: Speltbloem erin, Gluten staat meteen in het paneel', async ({ page }) => {
  await open(page, { allergeen_namen: { gluten: 'Gluten', milk: 'Melk' } });
  await expect(page.locator('#leeg')).toBeVisible();

  await typRegel(page, 'Speltbloem CDM', ['gluten']);

  await expect(page.locator('#leeg')).toBeHidden();
  await expect(page.locator('#chips .rd-chip')).toHaveText(['Gluten']);
  await expect(page.locator('#chips .rd-chip')).toHaveAttribute('title', 'Speltbloem CDM');
});

test('de lijst van de server blijft staan en krijgt de nieuwe regel erbij', async ({ page }) => {
  await page.goto('/static/js/sheets/');
  const r = await page.evaluate(async () => {
    const { allergenenMetRegels } = await import('/static/js/sheets/recipe-detail/gevolg.js');
    const server = [{ code: 'milk', label: 'Melk', sources: ['Roomboter'] }];
    const cards = [
      { ingredients: [
        { name: 'Tarwebloem', allergens: ['gluten'] },
        { name: 'Roomboter', allergens: ['milk'] },
        { name: 'Desem', childRef: 9, allergens: ['gluten'] },
      ] },
      { ingredients: [{ name: 'Roggemeel', allergens: ['gluten'] }] },
    ];
    return [allergenenMetRegels(server, cards, { gluten: 'Gluten' }), allergenenMetRegels(server, [], {})];
  });
  expect(r[0]).toEqual([
    { code: 'milk', label: 'Melk', sources: ['Roomboter'] },
    { code: 'gluten', label: 'Gluten', sources: ['Tarwebloem', 'Roggemeel'] },
  ]);
  // Regel weg maar nog niet opgeslagen: het paneel houdt wat de server zei (nooit minder).
  expect(r[1]).toEqual([{ code: 'milk', label: 'Melk', sources: ['Roomboter'] }]);
});
