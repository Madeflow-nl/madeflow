// Een nieuw recept via de lijst getypte wijzigingen (plan oude invoer weg, O4; regel "leeg vel",
// besluit productowner 10 dec 2026 "1a"): het scherm rekent niets, het voorbeeld en aanmaken krijgen de
// lijst en de kop; de server maakt het recept (recipes/services/recept_aanmaken.py, maak_uit_lijst).

const { test, expect } = require('@playwright/test');

const INDEX = '/static/js/sheets/recipe-detail/index.js';
const ALPINE = '/static/vendor/alpinejs-3.14.8.min.js';

async function nieuwRecept(page, server) {
  server.voorbeelden = [];
  server.aanmaken = [];
  await page.route('**/recipes/api/**', async (route) => {
    const v = route.request();
    const pad = new URL(v.url()).pathname;
    if (pad === '/recipes/api/recipes/rekenblad/voorbeeld/') {
      server.voorbeelden.push(JSON.parse(v.postData()));
      return route.fulfill({ json: server.blad });
    }
    if (pad === '/recipes/api/recipes/create/') {
      server.aanmaken.push(JSON.parse(v.postData()));
      return route.fulfill({ status: 400, json: { error: 'test: niet verder' } });
    }
    return route.fulfill({ status: 400, json: { error: 'test' } });
  });
  await page.goto('/static/js/sheets/');
  await page.evaluate(async (index) => {
    window.showToast = (soort, tekst) => { (window.__toasts = window.__toasts || []).push([soort, tekst]); };
    document.body.innerHTML = '<script id="detail-config" type="application/json">{}</script><div id="root" x-data="recipeDetail"></div>';
    await import(index);
  }, INDEX);
  await page.addScriptTag({ url: ALPINE });
  await expect.poll(() => page.evaluate(() => !!(window.Alpine.$data(document.getElementById('root')) || {}).cards), { timeout: 5000 }).toBe(true);
}

test('nieuw recept: typen gaat als lijst naar het voorbeeld; aanmaken stuurt lijst en kop (O4)', async ({ page }) => {
  const server = {
    blad: { recept_id: 999, batch: 1650, regels: { '0/999': [
      { regel_id: 1, ingredient_id: 11, naam: 'Bloem', gram: 1000, percentage: 100, procent: 100, is_flour: true },
      { regel_id: 2, ingredient_id: 12, naam: 'Water', gram: 650, percentage: 65, procent: 65, is_flour: false },
    ] }, koppel_regels: {}, kop: null, uitkomst: {}, producten: [] },
  };
  await nieuwRecept(page, server);
  await page.evaluate(() => {
    const s = window.Alpine.$data(document.getElementById('root'));
    const hd = s.cards.find((c) => c.type === 'hoofddeeg');
    const bloem = hd.ingredients[0];
    bloem.name = 'Bloem'; bloem.ingredient_id = 11; bloem.is_flour = true;
    s.onAnyNameInput(hd, bloem);
    s.onAnyGramInput(hd, bloem, '1000');
    s.addRowAny(hd, bloem);
    const water = hd.ingredients[1];
    water.name = 'Water'; water.ingredient_id = 12;
    s.onAnyNameInput(hd, water);
    s.onAnyPctInput(hd, water, '65');
  });
  await expect.poll(() => server.voorbeelden.length).toBeGreaterThan(0);
  const laatste = server.voorbeelden[server.voorbeelden.length - 1];
  expect(laatste.wijzigingen).toEqual([
    { veld: 'nieuwe_regel', sleutel: 'nieuw-1', waarde: 1000, eenheid: 'g', ingredient: 11 },
    { veld: 'nieuwe_regel', sleutel: 'nieuw-2', waarde: 65, eenheid: 'pct', ingredient: 12 },
  ]);
  expect(laatste.nieuw).toBeUndefined();
  // Het antwoord van de server staat op het scherm: water 650 g, het scherm rekende het niet zelf.
  await expect.poll(() => page.evaluate(() => {
    const s = window.Alpine.$data(document.getElementById('root'));
    return s.cards.find((c) => c.type === 'hoofddeeg').ingredients.map((i) => i.amount_grams);
  })).toEqual([1000, 650]);
  await page.evaluate(() => {
    const s = window.Alpine.$data(document.getElementById('root'));
    s.recipeName = 'Wit brood';
    s.controleerNieuweNamen = async () => true;
    return s.saveNew();
  });
  await expect.poll(() => server.aanmaken.length).toBe(1);
  expect(server.aanmaken[0].wijzigingen.length).toBe(2);
  expect(server.aanmaken[0].kop.naam).toBe('Wit brood');
  expect(server.aanmaken[0].ingredients).toBeUndefined();
});

test('nieuw recept: per batch kiezen op een leeg vel vraagt nog niets en geeft geen rode melding (oranje 10 dec, 5)', async ({ page }) => {
  const server = { blad: { recept_id: 999, batch: 0, regels: {}, koppel_regels: {}, kop: null, uitkomst: {}, producten: [] } };
  await nieuwRecept(page, server);
  await page.route('**/recipes/api/recipes/rekenblad/voorbeeld/', (route) => {
    server.voorbeelden.push(JSON.parse(route.request().postData()));
    return route.fulfill({ status: 400, json: { error: 'Per batch vraagt een batch in grammen.' } });
  });
  await page.evaluate(() => window.Alpine.$data(document.getElementById('root')).maakKies(true));
  await page.waitForTimeout(700);
  const uit = await page.evaluate(() => ({
    toasts: window.__toasts || [],
    fout: window.Alpine.$data(document.getElementById('root'))._lijstFout || null,
    perBatch: window.Alpine.$data(document.getElementById('root')).batchInvoer,
  }));
  expect(uit.perBatch).toBe(true);
  expect(server.voorbeelden).toEqual([]);
  expect(uit.toasts.filter((t) => t[0] === 'error')).toEqual([]);
  expect(uit.fout).toBeNull();
  // Pas bij opslaan: de melding van aanmaken, zonder verzoek.
  await page.evaluate(() => {
    const s = window.Alpine.$data(document.getElementById('root'));
    s.recipeName = 'Leeg per batch';
    s.controleerNieuweNamen = async () => true;
    return s.saveNew();
  });
  expect(server.aanmaken).toEqual([]);
  expect(await page.evaluate(() => (window.__toasts || []).filter((t) => t[0] === 'error'))).toEqual([
    ['error', 'Voeg minstens één ingrediënt of subrecept toe.'],
  ]);
});
