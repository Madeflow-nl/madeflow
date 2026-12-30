// De echte lijst van het scherm bij een nieuw recept, in klikvolgorde (wortel W1, stand recepturen
// 10 dec 2026). Elke proef klikt zoals de bakker in de bakkersproef (hertest C, 10 dec): eerst de
// regels, dan + Subrecept -> nieuw, regels erin, daarna pas een gewicht of per batch. De lijst die
// aanmaken krijgt, staat in tests-browser/fixtures/schermlijst-nieuw-recept.json; de server-tests
// (recipes/tests/test_nieuw_recept_schermlijst.py) spelen precies die lijst af.
//
// Opnieuw opnemen na een wijziging in het scherm: SCHERMLIJST_OPNEMEN=1 npm run test:browser:unit
// -- recipe-nieuw-schermlijst; daarna de Python-tests draaien.

const fs = require('fs');
const path = require('path');
const { test, expect } = require('@playwright/test');

const INDEX = '/static/js/sheets/recipe-detail/index.js';
const ALPINE = '/static/vendor/alpinejs-3.14.8.min.js';
const FIXTURE = path.join(__dirname, '..', 'fixtures', 'schermlijst-nieuw-recept.json');
const OPNEMEN = !!process.env.SCHERMLIJST_OPNEMEN;
const KIND = 1527;
// Ingrediënt-id -> naam en categorie; de server-test maakt ze zo aan.
const INGREDIENTEN = {
  11: { naam: 'Bloem', categorie: 'bloem' },
  12: { naam: 'Water', categorie: '' },
  13: { naam: 'Zout', categorie: '' },
  14: { naam: 'Speltbloem', categorie: 'bloem' },
};

function leesFixture() {
  try { return JSON.parse(fs.readFileSync(FIXTURE, 'utf8')); } catch (e) { return { ingredienten: INGREDIENTEN, kind: KIND, lijsten: {} }; }
}

async function nieuwRecept(page, server) {
  Object.assign(server, { voorbeelden: [], aanmaken: [] });
  await page.route('**/recipes/api/**', async (route) => {
    const v = route.request();
    const pad = new URL(v.url()).pathname;
    if (pad === '/recipes/api/recipes/rekenblad/voorbeeld/') {
      server.voorbeelden.push(JSON.parse(v.postData()));
      return route.fulfill({ json: server.blad });
    }
    if (pad === '/recipes/api/recipes/create/') {
      const body = JSON.parse(v.postData());
      // Het lege subrecept uit de kiezer; het recept zelf: niet verder.
      if (body.leeg_subrecept) return route.fulfill({ status: 201, json: { id: KIND, name: body.name } });
      server.aanmaken.push(body);
      return route.fulfill({ status: 400, json: { error: 'test: niet verder' } });
    }
    if (pad === `/recipes/api/recipes/${KIND}/`) {
      return route.fulfill({ json: { id: KIND, name: 'Speltdesem', ingredients: [], components: [], used_in: [] } });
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

/** Voer *stappen* uit in de pagina; elke stap is [functie, ...argumenten] (zie DOE). */
async function klik(page, stappen) {
  for (const stap of stappen) {
    await page.evaluate(async ([soort, args, ingredienten, kindId]) => {
      const s = window.Alpine.$data(document.getElementById('root'));
      const hd = s.cards.find((c) => c.type === 'hoofddeeg');
      const kaart = () => s.cards.find((c) => c.linked_recipe_id === kindId);
      const regel = (card, id, getal, eenheid) => {
        let rij = card.ingredients.find((i) => i.ingredient_id === id);
        if (!rij) {
          rij = card.ingredients.find((i) => !i.ingredient_id && !i.childRef);
          if (!rij) { s.addRowAny(card, card.ingredients[card.ingredients.length - 1]); rij = card.ingredients[card.ingredients.length - 1]; }
          rij.name = ingredienten[id].naam; rij.ingredient_id = id; rij.is_flour = ingredienten[id].categorie === 'bloem';
          s.onAnyNameInput(card, rij);
        }
        if (eenheid === 'pct') s.onAnyPctInput(card, rij, String(getal)); else s.onAnyGramInput(card, rij, String(getal));
      };
      if (soort === 'regel') regel(hd, ...args);
      else if (soort === 'kindregel') regel(kaart(), ...args);
      else if (soort === 'nieuw_subrecept') { s.pickerNewName = args[0]; await s.createSubrecipe(); }
      else if (soort === 'koppel') s.onCompositionInput(kaart(), String(args[0]));
      else if (soort === 'per_batch') s.onProdInput('batchInvoer', true);
      else if (soort === 'batch') s.onBatchInput(args[0]);
      else if (soort === 'aantal') s.onProdInput('quantity', String(args[0]));
      else if (soort === 'productieverlies') s.onProdInput('productionLoss', String(args[0]));
    }, [stap[0], stap.slice(1), INGREDIENTEN, KIND]);
  }
}

async function aanmaken(page, server) {
  await page.evaluate(() => {
    const s = window.Alpine.$data(document.getElementById('root'));
    s.recipeName = 'Schermlijst';
    s.controleerNieuweNamen = async () => true;
    return s.saveNew();
  });
  await expect.poll(() => server.aanmaken.length, { message: JSON.stringify(await page.evaluate(() => window.__toasts || [])) }).toBe(1);
  return server.aanmaken[0].wijzigingen;
}

const BLAD = { recept_id: 999, batch: 0, regels: {}, koppel_regels: {}, kop: null, uitkomst: {}, producten: [] };

// De proeven uit de bakkersproef (hertest C, 10 dec 2026) en de koude blik 4d75c0e1a (M1).
const PROEVEN = {
  // Rood 1: regels, + Subrecept -> nieuw, speltbloem erin, daarna pas 120 g op het subrecept.
  rood1: [['regel', 11, 1000, 'g'], ['regel', 12, 650, 'g'], ['regel', 13, 20, 'g'],
    ['nieuw_subrecept', 'Speltdesem'], ['kindregel', 14, 200, 'g'], ['kindregel', 14, 201, 'g'], ['koppel', 120]],
  // M1: batch 2 kg na de regels van een nieuw subrecept, per batch, 4 stuks.
  m1: [['regel', 11, 1000, 'g'], ['regel', 12, 650, 'g'], ['nieuw_subrecept', 'Speltdesem'],
    ['kindregel', 11, 200, 'g'], ['kindregel', 12, 200, 'g'], ['per_batch'], ['batch', '2'], ['aantal', 4]],
  // Rood 4 op een nieuw recept: eerst per batch, dan de batch, dan pas de eerste regel.
  rood4: [['per_batch'], ['batch', '2,2'], ['regel', 14, 1000, 'g']],
  // Een gewicht op een leeg subrecept (zonder regels): het koppel volgt zijn regels (2a).
  leeg_subrecept: [['regel', 11, 1000, 'g'], ['regel', 12, 650, 'g'], ['regel', 13, 20, 'g'],
    ['nieuw_subrecept', 'Speltdesem'], ['koppel', 360]],
  // Koude blik f87a5ff34 M1 (besluit productowner 10 dec, 1a): een regel ná de batch blijft het getypte
  // gewicht (650 g), de batch groeit mee, net als bij een bestaand recept.
  regel_na_batch: [['regel', 11, 1000, 'g'], ['per_batch'], ['batch', '2'], ['regel', 12, 650, 'g']],
  // Rood 4 en daarna nog een regel: de batch zet alleen de eerste regel (2,2 kg), water blijft 650 g.
  rood4_daarna: [['per_batch'], ['batch', '2,2'], ['regel', 14, 1000, 'g'], ['regel', 12, 650, 'g']],
  // Verlies van 100 %: de server weigert (G6).
  verlies100: [['regel', 11, 1000, 'g'], ['productieverlies', 100]],
};

for (const [naam, stappen] of Object.entries(PROEVEN)) {
  test(`schermlijst nieuw recept: ${naam}`, async ({ page }) => {
    const server = { blad: BLAD };
    await nieuwRecept(page, server);
    await klik(page, stappen);
    const lijst = await aanmaken(page, server);
    if (OPNEMEN) {
      const fixture = leesFixture();
      fixture.lijsten[naam] = { stappen, wijzigingen: lijst };
      // Eén regel per proef: de fixture blijft klein en een diff toont per proef wat er veranderde.
      const proeven = Object.entries(fixture.lijsten).map(([k, v]) => `    ${JSON.stringify(k)}: ${JSON.stringify(v)}`);
      fs.writeFileSync(FIXTURE, `{\n  "ingredienten": ${JSON.stringify(fixture.ingredienten)},\n  "kind": ${fixture.kind},\n  "lijsten": {\n${proeven.join(',\n')}\n  }\n}\n`);
      return;
    }
    expect(lijst).toEqual(leesFixture().lijsten[naam].wijzigingen);
  });
}

test('leeg subrecept: een getypt gewicht gaat niet mee en het scherm zegt waarom', async ({ page }) => {
  // Hertest C, oranje, en koude blik f87a5ff34 L2: 360 g op een leeg subrecept werd stil 0 g
  // (besluit 2a: het koppel volgt de regels). Nu stuurt het scherm niets en legt het uit waarom.
  const server = { blad: BLAD };
  await nieuwRecept(page, server);
  await klik(page, PROEVEN.leeg_subrecept);
  await expect.poll(() => page.evaluate(() => (window.__toasts || []).map((t) => t[1]).join('|'))).toContain('weegt wat de regels erin wegen');
  expect(server.voorbeelden.some((b) => b.wijzigingen.some((w) => w.veld === 'nieuw_koppel' && w.waarde === 360))).toBe(false);
  const gram = await page.evaluate((kind) => {
    const s = window.Alpine.$data(document.getElementById('root'));
    const hd = s.cards.find((c) => c.type === 'hoofddeeg');
    return hd.ingredients.find((i) => i.childRef && i.childRef.recipeId === kind).amount_grams;
  }, KIND);
  expect(gram || 0).toBe(0);
});

test('leeg subrecept: het gewichtveld staat dicht met uitleg tot er een regel in staat (oranje 10 dec, 10)', async ({ page }) => {
  const server = { blad: BLAD };
  await nieuwRecept(page, server);
  await klik(page, [['regel', 11, 1000, 'g'], ['nieuw_subrecept', 'Speltdesem']]);
  const dicht = () => page.evaluate((kind) => {
    const s = window.Alpine.$data(document.getElementById('root'));
    const kaart = s.cards.find((c) => c.linked_recipe_id === kind);
    return [s.koppelDicht(kaart), s.koppelDichtUitleg(kaart)];
  }, KIND);
  await expect.poll(dicht).toEqual([true, 'Speltdesem weegt wat de regels erin wegen. Typ eerst een regel in Speltdesem.']);
  await klik(page, [['kindregel', 14, 200, 'g']]);
  await expect.poll(dicht).toEqual([false, '']);
  // De template zet het veld echt dicht en toont de uitleg.
  const sjabloon = fs.readFileSync(path.join(__dirname, '..', '..', 'templates', 'recipes', 'detail', '_structuur.html'), 'utf8');
  expect(sjabloon).toContain(':disabled="koppelDicht(section)"');
  expect(sjabloon).toContain('x-text="koppelDichtUitleg(section)"');
});
