// Een subrecept uit de kiezer en productgetallen in een nieuwe proef als getypte wijziging
// (COMMIT_R9d, getypt.js, picker.js, rekenblad.js): het eerste gewicht van een net gekoppeld
// subrecept wordt `nieuw_koppel` (nog eens typen vervangt het); een terugval houdt de nieuwe kaart;
// getypte productgetallen in een nieuwe proef gaan met de lijst naar het voorbeeld (geen terugval).
// De echte modules en Alpine draaien; de server is nagebootst (pariteitsfixture).

const fs = require('fs');
const path = require('path');
const { test, expect } = require('@playwright/test');

const INDEX = '/static/js/sheets/recipe-detail/index.js';
const ALPINE = '/static/vendor/alpinejs-3.14.8.min.js';
const gevallen = JSON.parse(fs.readFileSync(path.join(__dirname, '..', 'fixtures', 'recept-pariteit.json'), 'utf8'));
const clone = (o) => JSON.parse(JSON.stringify(o));
const PROEF = { id: 3, status: 'proef', naam: 'Meer water', nummer: 2, bijgewerkt: '2026-12-09T10:00:00+00:00' };

function blad(geval, rekenwijze) {
  const b = clone(gevallen[geval].rekenblad);
  b.eenduidig = true;
  b.rekenwijze = rekenwijze;
  return b;
}

async function open(page, geval, server) {
  const detail = gevallen[geval].detail;
  Object.assign(server, { voorbeelden: [], proefOpslaan: [], opslaan: [] });
  await page.route('**/recipes/api/**', async (route) => {
    const v = route.request();
    const pad = new URL(v.url()).pathname;
    const basis = `/recipes/api/recipes/${detail.id}/`;
    if (pad === basis) return route.fulfill({ json: detail });
    if (pad === basis + 'rekenblad/') return route.fulfill({ json: server.rust });
    if (pad === basis + 'versies/') return route.fulfill({ json: { versies: [] } });
    if (pad === basis + 'rekenblad/voorbeeld/') {
      const body = JSON.parse(v.postData());
      server.voorbeelden.push(body);
      const a = server.voorbeeld(body, server.voorbeelden.length);
      return route.fulfill({ status: a.status || 200, json: a.json });
    }
    if (pad === basis + 'proeven/3/opslaan/') {
      const body = JSON.parse(v.postData());
      server.proefOpslaan.push(body);
      const a = server.proef ? server.proef(body) : { json: { id: 3, wijzigingen: [], bijgewerkt: PROEF.bijgewerkt } };
      return route.fulfill({ status: a.status || 200, json: a.json });
    }
    if (pad === basis + 'opslaan/') {
      server.opslaan.push(JSON.parse(v.postData()));
      return route.fulfill({ json: { id: detail.id, updated_at: detail.updated_at } });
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
  await expect.poll(() => staat(page, (s) => !!(s.geladen && s.calculationResult)), { timeout: 5000 }).toBe(true);
}

function staat(page, fn, arg) {
  return page.evaluate(([f, a]) => {
    const s = window.Alpine.$data(document.getElementById('root'));
    const hd = s.cards.find((c) => c.type === 'hoofddeeg');
    const rij = (naam) => hd.ingredients.find((i) => i.name === naam);
    // eslint-disable-next-line no-new-func
    return new Function('s', 'hd', 'rij', 'a', `return (${f})(s, hd, rij, a);`)(s, hd, rij, a);
  }, [fn.toString(), arg === undefined ? null : arg]);
}

async function kies(page) {
  await staat(page, (s) => s.chooseSubrecipe({ id: 99, name: 'Poolish' }));
  await expect.poll(() => staat(page, (s) => s.cards.some((c) => c.linked_recipe_id === 99))).toBe(true);
}

test('nieuw koppel: de kiezer houdt de lijst; het eerste gewicht wordt nieuw_koppel, nog eens typen vervangt het', async ({ page }) => {
  const metKoppel = () => {
    const b = blad('met_grammen', 'gram');
    b.koppel_regels = Object.assign({}, b.koppel_regels, { [`${gevallen.met_grammen.detail.id}/99`]: { gram: 300.01, procent: 8 } });
    return b;
  };
  const server = { rust: blad('met_grammen', 'gram'), voorbeeld: () => ({ json: metKoppel() }) };
  await open(page, 'met_grammen', server);
  await kies(page);
  expect(await staat(page, (s) => [s.lijstModus(), s._lijst.length])).toEqual([true, 0]);
  await staat(page, (s) => s.onCompositionInput(s.cards.find((c) => c.linked_recipe_id === 99), '250'));
  await staat(page, (s) => s.onCompositionInput(s.cards.find((c) => c.linked_recipe_id === 99), '300'));
  expect(await staat(page, (s) => [s.lijstModus(), s._lijst.map((w) => [w.veld, w.sleutel, w.kind, w.waarde])]))
    .toEqual([true, [['nieuw_koppel', 'nieuw-1', 99, 300]]]);
  await expect.poll(() => server.voorbeelden.length).toBeGreaterThan(0);
  expect(server.voorbeelden[server.voorbeelden.length - 1]).toEqual({
    wijzigingen: [{ veld: 'nieuw_koppel', sleutel: 'nieuw-1', waarde: 300, eenheid: 'g', kind: 99 }],
  });
  // Het gewicht van het (nog niet geladen) subrecept komt uit het antwoord van de server.
  await expect.poll(() => staat(page, (s, hd) => {
    const kaart = s.cards.find((c) => c.linked_recipe_id === 99);
    return hd.ingredients.find((i) => i.childRef && i.childRef.cardId === kaart.id).amount_grams;
  })).toBe(300.01);
  await staat(page, (s) => s.saveAll());
  await expect.poll(() => server.opslaan.length).toBe(1);
  expect(server.opslaan[0].wijzigingen).toEqual([{ veld: 'nieuw_koppel', sleutel: 'nieuw-1', waarde: 300, eenheid: 'g', kind: 99 }]);
  expect(server.opslaan[0].structuur).toBeUndefined();
});

test('nieuwe proef op live: getypte productgetallen gaan met de lijst naar het voorbeeld', async ({ page }) => {
  const server = { rust: blad('met_grammen', 'gram'), voorbeeld: () => ({ json: blad('met_grammen', 'gram') }) };
  await open(page, 'met_grammen', server);
  await staat(page, (s) => { s.versiesAan = true; s.nieuweProefNaam = 'Meer water'; });
  await staat(page, (s, hd, rij) => s.onAnyPctInput(hd, rij('Water / H2O'), '75'));
  await staat(page, (s) => s._maakInProef({ id: 5 }, 'weight_grams', 700));
  expect(await staat(page, (s) => s.lijstModus())).toBe(true);
  await expect.poll(() => server.voorbeelden.length).toBeGreaterThan(0);
  expect(server.voorbeelden[server.voorbeelden.length - 1]).toEqual({
    wijzigingen: [{ veld: 'regel', sleutel: '17', waarde: 75, eenheid: 'pct' }],
    producten: [{ product_id: 5, weight_grams: 700 }],
    // Nog geen proef: het voorbeeld rekent zoals in een proef (koude blik 7f7b4953d, M5).
    nieuwe_proef: true,
  });
});
