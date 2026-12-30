// Het basisdeeg van een variant typen, op het echte receptscherm (modules en Alpine draaien echt).
// Bakkersproef f87a5ff34 (10 dec 2026), oranje: in F87 Rozijnenbrood (basisdeeg + rozijnenweek)
// werd 2 kg in het basisdeegveld de hele batch. Besluit productowner "2a": het basisdeeg wordt wat je
// typt, de rozijnen blijven staan. Zonder eigen subrecept blijft het zoals het was.
//
// De lijst die het scherm stuurt, staat in tests-browser/fixtures/schermlijst-variant-basisdeeg.json;
// de server-tests (recipes/tests/test_variant_basisdeeg_schermlijst.py) spelen precies die lijst af.
// Opnieuw opnemen: SCHERMLIJST_OPNEMEN=1 npm run test:browser:unit -- recipe-variant-basisdeeg-schermlijst

const fs = require('fs');
const path = require('path');
const { test, expect } = require('@playwright/test');

const INDEX = '/static/js/sheets/recipe-detail/index.js';
const ALPINE = '/static/vendor/alpinejs-3.14.8.min.js';
const FIXTURE = path.join(__dirname, '..', 'fixtures', 'schermlijst-variant-basisdeeg.json');
const OPNEMEN = !!process.env.SCHERMLIJST_OPNEMEN;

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

/** Typ *gram* in het basisdeegveld zoals het sjabloon dat doet (_structuur.html, @change). */
async function typBasisdeeg(page, gram) {
  return page.evaluate((waarde) => {
    const s = window.Alpine.$data(document.getElementById('root'));
    const kaart = s.cards.find((c) => c.type === 'hoofddeeg');
    const voor = s.koppelGram(kaart);
    const w = s.gewichtInvoer(String(waarde), voor, null, kaart);
    s.typUitlegNaWijziging(s.typSoortKoppel ? s.typSoortKoppel(kaart) : 'gewicht', voor, w, kaart.name);
    s.onCompositionInput(kaart, w);
    return { voor, venster: s.typUitleg(), lijst: s._lijst };
  }, gram);
}

const PROEVEN = {
  // F87: basisdeeg 1.670 g + rozijnenweek 360 g; 2.000 g in het basisdeegveld.
  met_week_2000: ['met_week', 2000],
  // Regressie: een variant met alleen het basisdeeg; het veld is daar de batch.
  zonder_week_2000: ['zonder_week', 2000],
};

for (const [naam, [geval, gram]] of Object.entries(PROEVEN)) {
  test(`schermlijst variant: ${naam}`, async ({ page }) => {
    const server = {};
    await open(page, geval, server);
    await typBasisdeeg(page, gram);
    await expect.poll(() => server.voorbeelden.length, { timeout: 5000 }).toBeGreaterThan(0);
    const lijst = server.voorbeelden[server.voorbeelden.length - 1].wijzigingen;
    if (OPNEMEN) {
      const fixture = leesFixture();
      fixture.lijsten[naam] = { stappen: [geval, gram], wijzigingen: lijst };
      const blok = (o) => Object.entries(o).sort(([a], [b]) => (a < b ? -1 : 1))
        .map(([k, v]) => `    ${JSON.stringify(k)}: ${JSON.stringify(v)}`).join(',\n');
      fs.writeFileSync(FIXTURE, `{\n  "lijsten": {\n${blok(fixture.lijsten)}\n  },\n  "recepten": {\n${blok(fixture.recepten)}\n  }\n}\n`);
      return;
    }
    expect(lijst).toEqual(leesFixture().lijsten[naam].wijzigingen);
  });
}

test('met week: het basisdeegveld stuurt het basisdeeg, niet de batch', async ({ page }) => {
  await open(page, 'met_week', {});
  const r = await typBasisdeeg(page, 2000);
  expect(r.lijst.map((w) => [w.veld, w.waarde, w.eenheid])).toEqual([['basisdeeg', 2000, 'g']]);
});

// Het scherm kent het verschil niet: ook zonder week stuurt het veld `basisdeeg`; de server maakt
// het daar de batch, precies als `batch` (test_variant_basisdeeg_schermlijst, ZonderWeekTests).
test('zonder week: het basisdeegveld stuurt ook het basisdeeg, het scherm rekent niets', async ({ page }) => {
  await open(page, 'zonder_week', {});
  const r = await typBasisdeeg(page, 2000);
  expect(r.lijst.map((w) => [w.veld, w.waarde, w.eenheid])).toEqual([['basisdeeg', 2000, 'g']]);
});

test('met week: het venster zegt wat er gebeurt (basisdeeg wordt wat je typt, de week blijft)', async ({ page }) => {
  await open(page, 'met_week', {});
  const r = await typBasisdeeg(page, 2000);
  const tekst = r.venster.regels.join(' ');
  expect(tekst).toContain('Het basisdeeg wordt wat je typt');
  expect(tekst).toContain('subrecept houdt zijn gewicht');
  expect(tekst).not.toContain('schuift mee');
  expect(tekst).not.toContain('Alleen deze regel verandert');
});

test('met week: Stap terug haalt de wijziging weg en zet het veld terug', async ({ page }) => {
  await open(page, 'met_week', {});
  const r = await typBasisdeeg(page, 2000);
  const na = await page.evaluate(() => {
    const s = window.Alpine.$data(document.getElementById('root'));
    s.typVensterSluit(false);
    s.stapTerug();
    const kaart = s.cards.find((c) => c.type === 'hoofddeeg');
    return { lijst: s._lijst.length, gram: s.koppelGram(kaart), kanTerug: s.kanTerug() };
  });
  expect(na).toEqual({ lijst: 0, gram: r.voor, kanTerug: false });
});
