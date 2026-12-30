// De ene rekenregel op het echte receptscherm: de modules en Alpine draaien echt, het
// detail-antwoord komt uit de pariteitsfixture. Bewaakt de bedrading (_naWijziging in
// recipe-detail/index.js), niet alleen de losse rekenfuncties (recipe-batchregel.spec.js).
// COMMIT_9 van PLAN_RECEPT_BATCHGEWICHT; sinds PLAN_RECEPT_STUK_OF_BATCH (besluit 1c) zonder kuip:
// per stuk wordt het stuk zwaarder bij een getypt gewicht (besluit sessie-manager 5 dec 2026).

const fs = require('fs');
const path = require('path');
const { test, expect } = require('@playwright/test');

const INDEX = '/static/js/sheets/recipe-detail/index.js';
const ALPINE = '/static/vendor/alpinejs-3.14.8.min.js';
const gevallen = JSON.parse(fs.readFileSync(path.join(__dirname, '..', 'fixtures', 'recept-pariteit.json'), 'utf8'));

async function open(page, detail) {
  await page.route('**/recipes/api/**', async (route) => {
    const pad = new URL(route.request().url()).pathname;
    if (pad === `/recipes/api/recipes/${detail.id}/`) return route.fulfill({ json: detail });
    // Het rekenblad zoals de server het geeft (getoond = opgeslagen, 6 dec 2026): het scherm
    // schaalt bij openen niet meer zelf.
    const geval = Object.values(gevallen).find((g) => g.detail.id === detail.id);
    if (geval && pad === `/recipes/api/recipes/${detail.id}/rekenblad/`) {
      return route.fulfill({ json: geval.rekenblad });
    }
    return route.fulfill({ status: 400, json: { error: 'test: geen antwoord nodig' } });
  });
  await page.goto('/static/js/sheets/');
  await page.evaluate(async ([config, index]) => {
    window.showToast = () => {};
    document.body.innerHTML =
      `<script id="detail-config" type="application/json">${JSON.stringify(config)}</script>` +
      '<div id="root" x-data="recipeDetail"></div>';
    await import(index);
  }, [{ recipe_id: detail.id }, INDEX]);
  await page.addScriptTag({ url: ALPINE });
  await expect.poll(() => page.evaluate(() => {
    const s = window.Alpine.$data(document.getElementById('root'));
    return !!(s && s.geladen && s.cards && s.cards.length);
  }), { timeout: 5000 }).toBe(true);
  // Wacht op het rekenblad: pas dan staan de grammen er (zoals de bakker het scherm ziet).
  if (Object.values(gevallen).some((g) => g.detail.id === detail.id)) {
    await expect.poll(() => page.evaluate(() => {
      const s = window.Alpine.$data(document.getElementById('root'));
      return !!s.calculationResult;
    }), { timeout: 5000 }).toBe(true);
  }
}

// Typ in het hoofddeeg en geef de stand terug: grammen per regel en stuksgewicht.
// --- Koude blik ronde 3 (5 dec 2026) ---

test('een gewoon recept en een variant met alleen het basisdeeg zijn niet op slot', async ({ page }) => {
  await open(page, gevallen.alleen_procenten.detail);
  const gewoon = await page.evaluate(() => window.Alpine.$data(document.getElementById('root')).batchOpSlot());
  const kaal = JSON.parse(JSON.stringify(gevallen.basisdeeg_variant.detail));
  kaal.ingredients = [];
  await open(page, kaal);
  const variant = await page.evaluate(() => window.Alpine.$data(document.getElementById('root')).batchOpSlot());
  expect([gewoon, variant]).toEqual([false, false]);
});

// Tweede koude blik op het slot (5 dec 2026): het herleiden raakte te veel regels.
// Bakkersproef 10 dec 2026 (5): het totaal van het hoofddeeg van een variant typen sprong terug.
// Nu gaat het als `basisdeeg` naar de server (de eigen regels houden hun %, een eigen subrecept
// zijn gewicht; besluit productowner 10 dec, "2a"); het scherm zelf herleidt niets aan de eigen regels.
test('variant op slot: het totaal van het hoofddeeg typen wordt het basisdeeg; het scherm verandert de eigen regels niet', async ({ page }) => {
  await open(page, gevallen.basisdeeg_variant.detail);
  const r = await page.evaluate(() => {
    const s = window.Alpine.$data(document.getElementById('root'));
    const kaart = () => s.cards.find((c) => c.type === 'hoofddeeg');
    const eigen = () => kaart().ingredients.filter((x) => !x.inherited && !x.childRef).map((x) => [Math.round(parseFloat(x.amount_grams) * 100) / 100, parseFloat(x.percentage)]);
    const voor = eigen();
    s._lijstKan = true;  // het rekenblad van de server zegt eenduidig (zoals op test)
    s.onCompositionInput(kaart(), '2000');
    return { voor, na: eigen(), vuil: s.isDirty, lijst: s._lijst.map((w) => [w.veld, w.waarde, w.eenheid]) };
  });
  expect(r.na).toEqual(r.voor);
  expect(r.vuil).toBe(true);
  expect(r.lijst).toEqual([['basisdeeg', 2000, 'g']]);
});

// Bakkersproef hertest 10 dec 2026 (rood 5): in een verse variant (alleen het basisdeeg, nog geen
// eigen regels) deed het totaal van het hoofddeeg typen niets: geen verzoek, geen melding.
test('verse variant zonder eigen regels: het totaal van het hoofddeeg typen gaat ook naar de server', async ({ page }) => {
  const kaal = JSON.parse(JSON.stringify(gevallen.basisdeeg_variant.detail));
  kaal.ingredients = [];
  await open(page, kaal);
  const r = await page.evaluate(() => {
    const s = window.Alpine.$data(document.getElementById('root'));
    const kaart = s.cards.find((c) => c.type === 'hoofddeeg');
    s._lijstKan = true;
    s.onCompositionInput(kaart, '2000');
    return { slot: s.batchOpSlot(), lijst: s._lijst.map((w) => [w.veld, w.waarde, w.eenheid]) };
  });
  expect(r).toEqual({ slot: false, lijst: [['basisdeeg', 2000, 'g']] });
});

test('een variant op een basisdeeg kan niet naar per batch: melding, en er verandert niets', async ({ page }) => {
  await open(page, gevallen.basisdeeg_variant.detail);
  const r = await page.evaluate(() => {
    const s = window.Alpine.$data(document.getElementById('root'));
    const meldingen = [];
    window.showToast = (soort, tekst) => meldingen.push(tekst);
    const kaart = s.cards.find((c) => c.type === 'hoofddeeg');
    const voor = JSON.stringify(kaart.ingredients.map((x) => [x.amount_grams, !!x._vastgezet]));
    s.onProdInput('batchInvoer', true);
    const na = JSON.stringify(s.cards.find((c) => c.type === 'hoofddeeg').ingredients.map((x) => [x.amount_grams, !!x._vastgezet]));
    return { batch: s.batchInvoer, vuil: s.isDirty, prod: s.prodDirty, gelijk: voor === na, meldingen };
  });
  expect(r.batch).toBe(false);
  expect(r.vuil).toBe(false);
  expect(r.prod).toBe(false);
  expect(r.gelijk).toBe(true);
  expect(r.meldingen).toEqual(['Een variant op een basisdeeg kan niet per batch.']);
});

// --- Koude blik op 11c41afbf (5 dec 2026): de wortel van per batch met een voordeeg ---

test('per batch: een koppeling zonder hoeveelheid weigert de wissel met een melding, zonder iets vast te leggen', async ({ page }) => {
  const detail = JSON.parse(JSON.stringify(gevallen.met_voordeeg.detail));
  detail.components[0].percentage = null;
  detail.components[0].amount_grams = null;
  await open(page, detail);
  const r = await page.evaluate(() => {
    const s = window.Alpine.$data(document.getElementById('root'));
    const meldingen = [];
    window.showToast = (soort, tekst) => meldingen.push(tekst);
    s.onProdInput('batchInvoer', true);
    const kaart = s.cards.find((c) => c.type === 'hoofddeeg');
    return { batch: s.batchInvoer, vuil: s.isDirty, vast: kaart.ingredients.some((x) => x._vastgezet), meldingen };
  });
  expect(r.batch).toBe(false);
  expect(r.vuil).toBe(false);
  expect(r.vast).toBe(false);
  expect(r.meldingen.length).toBe(1);
});

test('nieuw recept: eerst grammen typen en dan de batchgrootte laat de grammen staan', async ({ page }) => {
  await page.route('**/recipes/api/**', (route) => route.fulfill({ status: 400, json: { error: 'test' } }));
  await page.goto('/static/js/sheets/');
  await page.evaluate(async (index) => {
    window.showToast = () => {};
    document.body.innerHTML = '<script id="detail-config" type="application/json">{}</script><div id="root" x-data="recipeDetail"></div>';
    await import(index);
  }, INDEX);
  await page.addScriptTag({ url: ALPINE });
  await expect.poll(() => page.evaluate(() => !!(window.Alpine.$data(document.getElementById('root')) || {}).cards), { timeout: 5000 }).toBe(true);
  const r = await page.evaluate(() => {
    const s = window.Alpine.$data(document.getElementById('root'));
    const kaart = () => s.cards.find((c) => c.type === 'hoofddeeg');
    Object.assign(kaart().ingredients[0], { name: 'Bloem', amount_grams: 5000, is_flour: true, percentage: 100 });
    s.onProdInput('quantity', '12');
    s.onProdInput('bakeLoss', '12');
    return kaart().ingredients[0].amount_grams;
  });
  expect(r).toBe(5000);
});

async function nieuwRecept(page) {
  await page.route('**/recipes/api/**', (route) => route.fulfill({ status: 400, json: { error: 'test' } }));
  await page.goto('/static/js/sheets/');
  await page.evaluate(async (index) => {
    window.showToast = () => {};
    document.body.innerHTML = '<script id="detail-config" type="application/json">{}</script><div id="root" x-data="recipeDetail"></div>';
    await import(index);
  }, INDEX);
  await page.addScriptTag({ url: ALPINE });
  await expect.poll(() => page.evaluate(() => !!(window.Alpine.$data(document.getElementById('root')) || {}).cards), { timeout: 5000 }).toBe(true);
}

test('kop: alleen het deeg, met of zonder product of aantal; Over: deeg en verlies', async ({ page }) => {
  await page.goto('/static/js/sheets/');
  const r = await page.evaluate(async () => {
    const kop = await import('/static/js/sheets/recipe-detail/kop.js');
    const over = await import('/static/js/sheets/recipe-detail/over.js');
    const s = Object.assign({}, kop.kopMixin, over.overMixin, {
      recipeId: 7, batchInvoer: false, quantity: 1, _stuksgewichtIngevuld: true,
      rekenbladKop: { deeg: 1200, aantal: 1, stuk: 1043.48, afwegen: 1200, factor: 1 / 0.85 },
      productionLoss: '', bakeLoss: '', tenantProductionLoss: 15, tenantBakeLoss: 0,
      versiesAan: true, lastDetail: { final_weight: '1043.48' },
      maakSoort: () => 'geenproduct', isVoordeegScherm: () => false, _heeftStuksgewicht: () => true,
      maakVerliesStandaard: () => true, sideHydration: () => null, houdVoorraad: false,
    });
    const zonder = { kop: s.kopZin(), over: s.overFeiten() };
    s.quantity = 20;
    s.rekenbladKop = { deeg: 1380, aantal: 20, stuk: 60, afwegen: 69, factor: 1 / 0.85 };
    const metAantal = s.kopZin();
    s.quantity = 1;
    s.maakSoort = () => 'producten';
    const metProduct = s.kopZin();
    return { zonder, metAantal, metProduct };
  });
  // Besluit productowner 9 dec 2026: de kop toont alleen het deeg, voor elk recept.
  expect(r.zonder.kop).toBe('1,200 kg deeg');
  expect(r.zonder.over).toEqual([['Deeg', '1200 g'], ['Verlies', '15% (bakkerij-standaard)']]);
  expect(r.metAantal).toBe('1,380 kg deeg');
  expect(r.metProduct).toBe('1,380 kg deeg');
});
