// Browser-unit-tests voor de laadtoestand van het recept-detail-scherm
// (vlag "geladen" in static/js/sheets/common/state.js, gezet in common/load.js en
// recipe-detail/index.js; commitplan backoffice_nalooplijst COMMIT_12).
//
// De echte modules draaien hier met de echte Alpine op een klein stukje scherm dat dezelfde
// x-show-uitdrukkingen gebruikt als templates/recipes/detail.html en detail/_page_header.html.
// De laatste test bewaakt dat die uitdrukkingen ook echt in de templates staan.

const { test, expect } = require('@playwright/test');

const INDEX = '/static/js/sheets/recipe-detail/index.js';
const ALPINE = '/static/vendor/alpinejs-3.14.8.min.js';
const KOP_TONEN = '(geladen && kopZin()) || $el.dataset.server';

const DETAIL = {
  id: 5, name: 'Proefbrood', final_weight: null, input_mode: 'pct', ingredients: [], components: [],
  nested_compositions: [], aggregated_allergens: [], allergen_missing_ingredients: [],
  used_in: { recipes: [], products: [] }, cost_summary: null,
};

function scherm(config) {
  return `
    <style>[x-cloak] { display: none !important; }</style>
    <script id="detail-config" type="application/json">${JSON.stringify(config)}</script>
    <div id="root" x-data="recipeDetail">
      <span id="kop" x-show="${KOP_TONEN}" x-text="'· ' + (${KOP_TONEN})" data-server=""></span>
      <div id="laad" x-show="!geladen">Even laden...</div>
      <div id="inhoud" x-show="geladen" x-cloak>
        <p id="leeg" x-show="!sideAllergens().length">geen allergenen afgeleid uit de ingrediënten</p>
      </div>
    </div>`;
}

// Zet het schermpje neer, laadt de echte module en start daarna pas Alpine.
async function start(page, config) {
  await page.goto('/static/js/sheets/');
  await page.evaluate(async ([html, index]) => {
    window.meldingen = [];
    window.showToast = (type, tekst) => window.meldingen.push([type, tekst]);
    document.body.innerHTML = html;
    await import(index);
  }, [scherm(config), INDEX]);
}

async function startAlpine(page) {
  await page.addScriptTag({ url: ALPINE });
}

// Alles onder /recipes/api/ beantwoorden; het detail-verzoek pas als de test het vrijgeeft.
async function api(page, antwoord) {
  let vrijgeven;
  const wacht = new Promise((klaar) => { vrijgeven = klaar; });
  const verzoeken = [];
  await page.route('**/recipes/api/**', async (route) => {
    const pad = new URL(route.request().url()).pathname;
    verzoeken.push(pad);
    if (pad !== '/recipes/api/recipes/5/') return route.fulfill({ status: 404, json: {} });
    await wacht;
    return antwoord(route);
  });
  return { vrijgeven, verzoeken };
}

test('voor en tijdens het laden een laadregel, daarna de inhoud', async ({ page }) => {
  const net = await api(page, (route) => route.fulfill({ json: DETAIL }));
  await start(page, { recipe_id: 5 });

  // Voor Alpine start: de laadregel staat er al, de inhoud niet.
  await expect(page.locator('#laad')).toBeVisible();
  await expect(page.locator('#inhoud')).toBeHidden();

  await startAlpine(page);
  await expect.poll(() => net.verzoeken.includes('/recipes/api/recipes/5/')).toBe(true);
  // Tijdens het laden: geen lege teksten en geen melding over het stuksgewicht in de kop.
  await expect(page.locator('#laad')).toBeVisible();
  await expect(page.locator('#leeg')).toBeHidden();
  await expect(page.locator('#kop')).toBeHidden();

  net.vrijgeven();
  await expect(page.locator('#laad')).toBeHidden();
  await expect(page.locator('#leeg')).toBeVisible();
  // De kop toont alleen het deeg (productowner 9 dec 2026); zonder rekenblad in deze proef staat er niets.
  await expect(page.locator('#kop')).toBeHidden();
  // Geen extra verzoek voor de laadtoestand: het detail wordt precies een keer gehaald.
  expect(net.verzoeken.filter((pad) => pad === '/recipes/api/recipes/5/')).toHaveLength(1);
});

test('laadfout: de laadregel verdwijnt en de bestaande foutmelding blijft', async ({ page }) => {
  const net = await api(page, (route) => route.fulfill({ status: 500, json: {} }));
  await start(page, { recipe_id: 5 });
  await startAlpine(page);
  await expect(page.locator('#laad')).toBeVisible();

  net.vrijgeven();
  await expect(page.locator('#laad')).toBeHidden();
  expect(await page.evaluate(() => window.meldingen)).toEqual([['error', 'Recept kon niet geladen worden']]);
});

test('netwerkfout: zelfde melding, de laadregel blijft niet hangen', async ({ page }) => {
  const net = await api(page, (route) => route.abort());
  await start(page, { recipe_id: 5 });
  await startAlpine(page);

  net.vrijgeven();
  await expect(page.locator('#laad')).toBeHidden();
  expect(await page.evaluate(() => window.meldingen)).toEqual([['error', 'Recept kon niet geladen worden']]);
});

test('nieuw recept: niets te laden, de inhoud staat er meteen', async ({ page }) => {
  const net = await api(page, (route) => route.fulfill({ json: DETAIL }));
  await start(page, {});
  await startAlpine(page);

  await expect(page.locator('#inhoud')).toBeVisible();
  await expect(page.locator('#laad')).toBeHidden();
  expect(net.verzoeken).toEqual([]);
});

test('de templates gebruiken de vlag: laadregel, inhoud en kopzin', async ({ page }) => {
  await page.goto('/static/js/sheets/');
  const [detail, kop] = await page.evaluate(async () => Promise.all([
    fetch('/templates/recipes/detail.html').then((r) => r.text()),
    fetch('/templates/recipes/detail/_page_header.html').then((r) => r.text()),
  ]));
  expect(detail).toContain('<div class="rd-laden" x-show="!geladen" role="status">');
  expect(detail).toContain('<div class="rd-grid" x-show="geladen" x-cloak>');
  expect(kop).toContain(`x-show="${KOP_TONEN}"`);
  expect(kop).toContain(`x-text="'· ' + (${KOP_TONEN})"`);
});

// R9a: na laden staat op elke regel precies het gram en procent van het rekenblad van de server,
// ook als het detail-antwoord andere getallen had; het scherm leidt niets af uit het meel.
const fs = require('fs');
const path = require('path');
const gevallen = JSON.parse(fs.readFileSync(path.join(__dirname, '..', 'fixtures', 'recept-pariteit.json'), 'utf8'));

async function openMetRekenblad(page, geval) {
  const detail = JSON.parse(JSON.stringify(geval.detail));
  // Andere getallen in het detail-antwoord dan op de server: die mogen nergens blijven staan.
  (detail.ingredients || []).forEach((r) => { r.amount_grams = '1.00'; r.percentage = null; });
  await page.route('**/recipes/api/**', async (route) => {
    const pad = new URL(route.request().url()).pathname;
    if (pad === `/recipes/api/recipes/${detail.id}/`) return route.fulfill({ json: detail });
    if (pad === `/recipes/api/recipes/${detail.id}/rekenblad/`) return route.fulfill({ json: geval.rekenblad });
    return route.fulfill({ status: 404, json: {} });
  });
  await start(page, { recipe_id: detail.id });
  await startAlpine(page);
  await expect.poll(() => page.evaluate(() => {
    const s = window.Alpine.$data(document.getElementById('root'));
    return !!(s && s.geladen && s.calculationResult);
  }), { timeout: 5000 }).toBe(true);
  return page.evaluate(() => {
    const s = window.Alpine.$data(document.getElementById('root'));
    return s.cards.map((c) => ({
      recept: c.linked_recipe_id || s.recipeId,
      regels: c.ingredients.filter((r) => r.name).map((r) => ({
        regel_id: r.regel_id, gram: r.amount_grams, pct: r.percentage, kind: r.childRef ? r.childRef.recipeId : null,
      })),
    }));
  });
}

for (const naam of Object.keys(gevallen)) {
  test(`R9a laden: ${naam} toont per regel het gram en procent van het rekenblad`, async ({ page }) => {
    const geval = gevallen[naam];
    if (!geval.rekenblad.heeft_gewicht) test.skip();
    const kaarten = await openMetRekenblad(page, geval);
    const opRegel = {};
    Object.values(geval.rekenblad.regels).forEach((rs) => rs.forEach((r) => { opRegel[r.regel_id] = r; }));
    const koppels = geval.rekenblad.koppel_regels;
    let geteld = 0;
    kaarten.forEach((k) => k.regels.forEach((r) => {
      if (r.kind != null) {
        const koppel = koppels[k.recept + '/' + r.kind];
        if (!koppel) return;
        expect(r.gram).toBe(koppel.gram);
        if (koppel.procent != null) expect(Math.abs(r.pct - koppel.procent)).toBeLessThanOrEqual(0.005);
        geteld++;
        return;
      }
      const server = opRegel[r.regel_id];
      expect(server, `regel ${r.regel_id} staat in het rekenblad`).toBeTruthy();
      expect(r.gram).toBe(server.gram);
      expect(r.pct).toBe(server.procent);
      geteld++;
    }));
    expect(geteld).toBeGreaterThan(0);
  });
}

test('R9a laden: geen rekenblad (fout): geen eigen grammen of procenten als terugval', async ({ page }) => {
  const geval = gevallen.met_grammen;
  const detail = JSON.parse(JSON.stringify(geval.detail));
  // Een gramrecept zonder opgeslagen percentages.
  detail.ingredients.forEach((r) => { r.percentage = null; });
  await page.route('**/recipes/api/**', async (route) => {
    const pad = new URL(route.request().url()).pathname;
    if (pad === `/recipes/api/recipes/${detail.id}/`) return route.fulfill({ json: detail });
    return route.fulfill({ status: 404, json: {} });
  });
  await start(page, { recipe_id: detail.id });
  await startAlpine(page);
  await expect.poll(() => page.evaluate(() => window.meldingen.length)).toBeGreaterThan(0);
  const uit = await page.evaluate(() => {
    const s = window.Alpine.$data(document.getElementById('root'));
    const hd = s.cards.find((c) => c.type === 'hoofddeeg');
    return { result: s.calculationResult, pct: hd.ingredients.filter((r) => r.name && !r.childRef).map((r) => r.percentage) };
  });
  expect(uit.result).toBeNull();
  // Het scherm rekent er zelf geen percentage uit (vóór R9a: STAP 7.5 in load.js).
  expect(uit.pct.every((p) => p == null)).toBe(true);
});
