// Browser-unit-test: de bereidingsstappen hebben een sleutel zodra ze in beeld komen
// (proef als Ruben 6 dec 2026, L7; Sentry 128274376).
//
// Na het laden rendert Alpine de stappen al voordat _postLoadSetup de sleutels zet. Zonder
// sleutel uit het laden zelf ziet x-for "(step, sIdx) in mainSteps()" :key="step._uid" eerst
// lege en dubbele sleutels en faalt met "Cannot read properties of undefined (reading 'after')".
// Hier draaien de echte module en de echte Alpine met dezelfde x-for als detail/_bereiding.html.

const { test, expect } = require('@playwright/test');

const INDEX = '/static/js/sheets/recipe-detail/index.js';
const ALPINE = '/static/vendor/alpinejs-3.14.8.min.js';
const XFOR = '<template x-for="(step, sIdx) in mainSteps()" :key="step._uid">';

const DETAIL = {
  id: 5, name: 'Proefbrood', final_weight: null, input_mode: 'pct', ingredients: [], components: [],
  nested_compositions: [], aggregated_allergens: [], allergen_missing_ingredients: [],
  used_in: { recipes: [], products: [] }, cost_summary: null,
  preparation_steps: [
    { instruction: 'Kneden', duration_minutes: 10, display_order: 0, temperature: null },
    { instruction: 'Rijzen', duration_minutes: 60, display_order: 1, temperature: 24 },
    { instruction: 'Bakken', duration_minutes: 35, display_order: 2, temperature: 230 },
  ],
};

function scherm() {
  return `
    <script id="detail-config" type="application/json">${JSON.stringify({ recipe_id: 5 })}</script>
    <div id="root" x-data="recipeDetail">
      <ol id="stappen">
        ${XFOR}
          <li class="stap" x-text="step.instruction"></li>
        </template>
      </ol>
    </div>`;
}

test('stappen renderen zonder Alpine-waarschuwing over sleutels of fout', async ({ page }) => {
  const meldingen = [];
  page.on('console', (m) => { if (m.type() === 'warning' || m.type() === 'error') meldingen.push(m.text()); });
  page.on('pageerror', (e) => meldingen.push(e.message));
  await page.route('**/recipes/api/**', (route) => {
    const pad = new URL(route.request().url()).pathname;
    if (pad === '/recipes/api/recipes/5/') return route.fulfill({ json: DETAIL });
    return route.fulfill({ status: 404, json: {} });
  });

  await page.goto('/static/js/sheets/');
  await page.evaluate(async ([html, index]) => {
    window.showToast = () => {};
    document.body.innerHTML = html;
    await import(index);
  }, [scherm(), INDEX]);
  await page.addScriptTag({ url: ALPINE });

  await expect(page.locator('#stappen .stap')).toHaveText(['Kneden', 'Rijzen', 'Bakken']);
  const sleutels = await page.evaluate(() => Alpine.$data(document.getElementById('root')).mainSteps().map((s) => s._uid));
  expect(new Set(sleutels).size).toBe(3);
  expect(sleutels.every(Boolean)).toBe(true);
  expect(meldingen.filter((t) => /Alpine|after/.test(t))).toEqual([]);
});

test('de template gebruikt dezelfde x-for als deze test', async ({ page }) => {
  await page.goto('/static/js/sheets/');
  const bereiding = await page.evaluate(() => fetch('/templates/recipes/detail/_bereiding.html').then((r) => r.text()));
  expect(bereiding).toContain(XFOR);
});
