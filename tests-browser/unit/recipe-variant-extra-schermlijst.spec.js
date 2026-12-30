// Een losse extra in een variant, op het echte receptscherm (modules en Alpine draaien echt).
//
// Open receptpunten 11 dec 2026, punt 1 (BV Rozijnendesem 1608 op test): "+ Ingrediënt" stond in
// het blok van het gedeelde basisdeeg, en Rozijnen 250 g bleef daar leeg: het gramveld nam niets
// aan (variantslot.js) en de regel leek bij het deeg te horen. Besluit productowner "1 ok" = a: de knop
// gaat uit het deegblok, de extra komt in het blok "Extra voor dit brood" naast het deeg, en hij
// telt echt mee. Een extra hoeft geen subrecept te zijn.
//
// Schermvolgorde: "+ Ingrediënt" in het extra-blok, Rozijnen kiezen, 250 g typen. De lijst die het
// scherm stuurt staat in tests-browser/fixtures/schermlijst-variant-basisdeeg.json
// (met_week_rozijnen_250); recipes/tests/test_variant_extra_schermlijst.py speelt die af op de
// server. Opnieuw opnemen: SCHERMLIJST_OPNEMEN=1 npm run test:browser:unit -- recipe-variant-extra-schermlijst

const fs = require('fs');
const path = require('path');
const { test, expect } = require('@playwright/test');

const INDEX = '/static/js/sheets/recipe-detail/index.js';
const ALPINE = '/static/vendor/alpinejs-3.14.8.min.js';
const FIXTURE = path.join(__dirname, '..', 'fixtures', 'schermlijst-variant-basisdeeg.json');
const OPNEMEN = !!process.env.SCHERMLIJST_OPNEMEN;
const ROZIJNEN = { id: 22, name: 'Rozijnen', category: 'overig', allergens: [] };

function leesFixture() { return JSON.parse(fs.readFileSync(FIXTURE, 'utf8')); }

async function open(page, geval, server) {
  Object.assign(server, { voorbeelden: [] });
  const { detail, rekenblad } = leesFixture().recepten[geval];
  await page.route('**/recipes/api/**', async (route) => {
    const v = route.request();
    const pad = new URL(v.url()).pathname;
    if (pad === `/recipes/api/recipes/${detail.id}/`) return route.fulfill({ json: detail });
    if (pad === `/recipes/api/recipes/${detail.id}/rekenblad/`) return route.fulfill({ json: rekenblad });
    if (pad === `/recipes/api/recipes/${detail.id}/rekenblad/voorbeeld/`) {
      server.voorbeelden.push(JSON.parse(v.postData()));
      return route.fulfill({ json: rekenblad });
    }
    return route.fulfill({ status: 400, json: { error: 'test: geen antwoord nodig' } });
  });
  await page.goto('/static/js/sheets/');
  await page.evaluate(async ([config, index]) => {
    window.showToast = (soort, tekst) => { (window.__toasts = window.__toasts || []).push([soort, tekst]); };
    document.body.innerHTML =
      `<script id="detail-config" type="application/json">${JSON.stringify(config)}</script>` +
      '<div id="root" x-data="recipeDetail"></div>';
    await import(index);
  }, [{ recipe_id: detail.id }, INDEX]);
  await page.addScriptTag({ url: ALPINE });
  await expect.poll(() => page.evaluate(() => {
    const s = window.Alpine.$data(document.getElementById('root'));
    return !!(s && s.geladen && s.cards && s.cards.length && s.calculationResult);
  }), { timeout: 5000 }).toBe(true);
}

/**
 * De schermvolgorde, zoals het sjabloon de handlers aanroept (_structuur.html en
 * _structuur_rij.html): "+ Ingrediënt" in het extra-blok, Rozijnen uit de zoeklijst, 250 g typen.
 */
async function rozijnenErbij(page, gram) {
  return page.evaluate(([rozijnen, waarde]) => {
    const s = window.Alpine.$data(document.getElementById('root'));
    const blok = s.variantExtraBlok();
    const hd = blok[0];
    const voor = {
      blok: blok.length,
      knoppenInDeeg: s.canEditRows(hd) && !s.isVariantDeeg(hd),
      deegRegels: hd.ingredients.filter((i) => !s.variantExtraRij(hd, i)).map((i) => i.name),
    };
    // "+ Ingrediënt" (_structuur_knoppen.html): @click="addRowAny(section, null)".
    s.addRowAny(hd, null);
    const ing = hd.ingredients[hd.ingredients.length - 1];
    const nieuw = { inExtraBlok: s.variantLosseExtra(hd, ing), inDeeg: !s.variantExtraRij(hd, ing) };
    // De zoeklijst: @mousedown="selectIngredient(section.id, ing.uid, result); naamGewijzigd(section, ing)".
    s.selectIngredient(hd.id, ing.uid, rozijnen);
    s.naamGewijzigd(hd, ing);
    // Het gramveld: :readonly="gramOpSlot(section, ing)", @change -> gewichtInvoer, onAnyGramInput.
    const dicht = s.gramOpSlot(hd, ing);
    const w = s.gewichtInvoer(String(waarde), ing.amount_grams, ing, hd);
    s.typUitlegNaWijziging('gewicht', s.toonGram(ing), w, ing.name);
    s.onAnyGramInput(hd, ing, w);
    return { voor, nieuw, dicht, lijst: s._lijst };
  }, [ROZIJNEN, gram]);
}

test('variant: "Extra voor dit brood" staat naast het deeg, het deegblok heeft geen knoppen', async ({ page }) => {
  await open(page, 'met_week', {});
  const r = await rozijnenErbij(page, 250);
  expect(r.voor.blok).toBe(1);
  expect(r.voor.knoppenInDeeg).toBe(false);
  expect(r.voor.deegRegels).toEqual(['Tarwebloem', 'Water', 'Zout']);
  expect(r.nieuw).toEqual({ inExtraBlok: true, inDeeg: false });
});

test('variant: Rozijnen 250 g in het extra-blok gaat als nieuwe regel in gram naar de server', async ({ page }) => {
  const server = {};
  await open(page, 'met_week', server);
  const r = await rozijnenErbij(page, 250);
  expect(r.dicht).toBe(false);
  await expect.poll(() => server.voorbeelden.length, { timeout: 5000 }).toBeGreaterThan(0);
  const lijst = server.voorbeelden[server.voorbeelden.length - 1].wijzigingen;
  expect(lijst.map((w) => [w.veld, w.waarde, w.eenheid, w.ingredient])).toEqual([['nieuwe_regel', 250, 'g', 22]]);
  if (OPNEMEN) {
    const fixture = leesFixture();
    fixture.lijsten.met_week_rozijnen_250 = { stappen: ['met_week', 'rozijnen', 250], wijzigingen: lijst };
    const blok = (o) => Object.entries(o).sort(([a], [b]) => (a < b ? -1 : 1))
      .map(([k, v]) => `    ${JSON.stringify(k)}: ${JSON.stringify(v)}`).join(',\n');
    fs.writeFileSync(FIXTURE, `{\n  "lijsten": {\n${blok(fixture.lijsten)}\n  },\n  "recepten": {\n${blok(fixture.recepten)}\n  }\n}\n`);
    return;
  }
  expect(lijst).toEqual(leesFixture().lijsten.met_week_rozijnen_250.wijzigingen);
});

test('gewoon recept (geen variant): geen extra-blok, de knoppen blijven in het deeg', async ({ page }) => {
  await open(page, 'met_week', {});
  const r = await page.evaluate(() => {
    const s = window.Alpine.$data(document.getElementById('root'));
    const hd = s.cards.find((c) => c.type === 'hoofddeeg');
    hd._basisChain = false;
    return { blok: s.variantExtraBlok().length, knoppen: s.canEditRows(hd) && !s.isVariantDeeg(hd) };
  });
  expect(r).toEqual({ blok: 0, knoppen: true });
});

// Koude blik recepten 11 dec 2026, H1: het basisdeegveld toont het basisdeeg zonder de losse extra.
// Typt de bakker daar 2000, dan moet het basisdeeg 2000 worden en de rozijnen 250 g blijven
// (test_variant_extra_schermlijst.BasisdeegMetLosseExtraTests speelt deze lijst af).
test('variant: Rozijnen 250 g erbij, daarna 2000 in het basisdeegveld', async ({ page }) => {
  const server = {};
  await open(page, 'met_week', server);
  await rozijnenErbij(page, 250);
  const r = await page.evaluate((waarde) => {
    const s = window.Alpine.$data(document.getElementById('root'));
    const kaart = s.cards.find((c) => c.type === 'hoofddeeg');
    // Het basisdeegveld (_structuur.html, @change): gewichtInvoer, typUitleg, onCompositionInput.
    const voor = s.koppelGram(kaart);
    const w = s.gewichtInvoer(String(waarde), voor, null, kaart);
    s.typUitlegNaWijziging(s.typSoortKoppel ? s.typSoortKoppel(kaart) : 'gewicht', voor, w, kaart.name);
    s.onCompositionInput(kaart, w);
    return { lijst: s._lijst, venster: s.typUitleg() };
  }, 2000);
  expect(r.lijst.map((w) => [w.veld, w.waarde, w.eenheid])).toEqual([['nieuwe_regel', 250, 'g'], ['basisdeeg', 2000, 'g']]);
  expect(r.venster.regels.join(' ')).toContain('Het basisdeeg wordt wat je typt');
  const laatste = () => (server.voorbeelden[server.voorbeelden.length - 1] || { wijzigingen: [] }).wijzigingen.length;
  await expect.poll(laatste, { timeout: 5000 }).toBe(2);
  const lijst = server.voorbeelden[server.voorbeelden.length - 1].wijzigingen;
  if (OPNEMEN) {
    const fixture = leesFixture();
    fixture.lijsten.met_week_rozijnen_250_basisdeeg_2000 = { stappen: ['met_week', 'rozijnen', 250, 'basisdeeg', 2000], wijzigingen: lijst };
    const blok = (o) => Object.entries(o).sort(([a], [b]) => (a < b ? -1 : 1))
      .map(([k, v]) => `    ${JSON.stringify(k)}: ${JSON.stringify(v)}`).join(',\n');
    fs.writeFileSync(FIXTURE, `{\n  "lijsten": {\n${blok(fixture.lijsten)}\n  },\n  "recepten": {\n${blok(fixture.recepten)}\n  }\n}\n`);
    return;
  }
  expect(lijst).toEqual(leesFixture().lijsten.met_week_rozijnen_250_basisdeeg_2000.wijzigingen);
});

// Hertest H1 (11 dec 2026), hoog: een variant met alleen een losse extra (geen week, geen
// subrecept). Opslag 1: Rozijnen 250 g. Opslag 2: alleen het basisdeegveld op 2200. De server
// bewaarde de oude percentages (2,178 kg en 272 g). De lijsten van beide opslagen komen hier uit het
// scherm; test_variant_extra_schermlijst.ZonderWeekTweeOpslagenTests speelt ze na elkaar af.
const ZONDER_WEEK = {
  zonder_week_rozijnen_250: async (page) => { await rozijnenErbij(page, 250); return 1; },
  zonder_week_basisdeeg_2200: async (page) => {
    await page.evaluate((waarde) => {
      const s = window.Alpine.$data(document.getElementById('root'));
      const kaart = s.cards.find((c) => c.type === 'hoofddeeg');
      const voor = s.koppelGram(kaart);
      const w = s.gewichtInvoer(String(waarde), voor, null, kaart);
      s.typUitlegNaWijziging(s.typSoortKoppel ? s.typSoortKoppel(kaart) : 'gewicht', voor, w, kaart.name);
      s.onCompositionInput(kaart, w);
    }, 2200);
    return 1;
  },
};

for (const [naam, stap] of Object.entries(ZONDER_WEEK)) {
  test(`schermlijst variant zonder week: ${naam}`, async ({ page }) => {
    const server = {};
    await open(page, 'zonder_week', server);
    const aantal = await stap(page);
    const laatste = () => (server.voorbeelden[server.voorbeelden.length - 1] || { wijzigingen: [] }).wijzigingen.length;
    await expect.poll(laatste, { timeout: 5000 }).toBe(aantal);
    const lijst = server.voorbeelden[server.voorbeelden.length - 1].wijzigingen;
    if (OPNEMEN) {
      const fixture = leesFixture();
      fixture.lijsten[naam] = { stappen: ['zonder_week', naam], wijzigingen: lijst };
      const blok = (o) => Object.entries(o).sort(([a], [b]) => (a < b ? -1 : 1))
        .map(([k, v]) => `    ${JSON.stringify(k)}: ${JSON.stringify(v)}`).join(',\n');
      fs.writeFileSync(FIXTURE, `{\n  "lijsten": {\n${blok(fixture.lijsten)}\n  },\n  "recepten": {\n${blok(fixture.recepten)}\n  }\n}\n`);
      return;
    }
    expect(lijst).toEqual(leesFixture().lijsten[naam].wijzigingen);
  });
}

test('uitlegvenster basisdeeg: de extra\'s houden hun gewicht', async ({ page }) => {
  await open(page, 'zonder_week', {});
  await rozijnenErbij(page, 250);
  const venster = await page.evaluate(() => {
    const s = window.Alpine.$data(document.getElementById('root'));
    const kaart = s.cards.find((c) => c.type === 'hoofddeeg');
    const voor = s.koppelGram(kaart);
    s.typUitlegNaWijziging(s.typSoortKoppel ? s.typSoortKoppel(kaart) : 'gewicht', voor, 2200, kaart.name);
    return s.typUitleg().regels.join(' ');
  });
  expect(venster).toContain("Je extra's voor dit brood houden hun gewicht.");
  expect(venster).not.toContain('percentage');
});
