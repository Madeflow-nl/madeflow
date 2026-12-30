// Getypte wijzigingen in een proef en in een subrecept (COMMIT_R9c, getypt.js, versies.js): een open
// proef en een nieuwe proef op live sturen de lijst; voorbeeld en proef opslaan nemen hem; een regel
// van een eigen subrecept wordt `kindregel`; `code: terugval` van de server zet de oude invoer aan.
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
    if (pad === basis + 'proeven/' && v.method() === 'POST') {
      server.proefMaken = (server.proefMaken || []).concat([JSON.parse(v.postData())]);
      return route.fulfill({ json: { id: 3, nummer: 4, bijgewerkt: PROEF.bijgewerkt } });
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

function inProef(page) {
  return staat(page, (s, hd, rij, p) => { s.versiesAan = true; s.openVersie = Object.assign({}, p); s.openVersieId = p.id; }, PROEF);
}

test('lijstModus: live, een open proef, een nieuwe proef op live en een oudere versie (O5) en een nieuw recept (O4); geen weggegooide versie', async ({ page }) => {
  const server = { rust: blad('met_grammen', 'gram'), voorbeeld: () => ({ json: blad('met_grammen', 'gram') }) };
  await open(page, 'met_grammen', server);
  const r = await staat(page, (s) => {
    const uit = [s.lijstModus()];
    s.versiesAan = true; uit.push(s.lijstModus());
    s.openVersie = { id: 3, status: 'proef' }; uit.push(s.lijstModus());
    s.openVersie = { id: 2, status: 'eerder' }; uit.push(s.lijstModus());
    s.openVersie = { id: 2, status: 'weggegooid' }; uit.push(s.lijstModus()); s.openVersie = null;
    const id = s.recipeId; s.recipeId = null; uit.push(s.lijstModus()); s.recipeId = id;
    return uit;
  });
  expect(r).toEqual([true, true, true, true, false, true]);
});

test('open proef: het voorbeeld stuurt de lijst met de proef, proef opslaan stuurt de lijst', async ({ page }) => {
  const server = { rust: blad('met_grammen', 'gram'), voorbeeld: () => ({ json: blad('met_grammen', 'gram') }) };
  await open(page, 'met_grammen', server);
  await inProef(page);
  await staat(page, (s, hd, rij) => s.onAnyPctInput(hd, rij('Water / H2O'), '75'));
  await expect.poll(() => server.voorbeelden.length).toBe(1);
  expect(server.voorbeelden[0]).toEqual({ wijzigingen: [{ veld: 'regel', sleutel: '17', waarde: 75, eenheid: 'pct' }], versie: 3 });
  await staat(page, (s) => s.saveAll());
  await expect.poll(() => server.proefOpslaan.length).toBe(1);
  expect(server.proefOpslaan[0]).toEqual({
    wijzigingen: [{ veld: 'regel', sleutel: '17', waarde: 75, eenheid: 'pct' }],
    geladen_bijgewerkt: PROEF.bijgewerkt,
  });
});

test('een regel die alleen in de proef bestaat gaat met zijn negatieve sleutel', async ({ page }) => {
  const server = { rust: blad('met_grammen', 'gram'), voorbeeld: () => ({ json: blad('met_grammen', 'gram') }) };
  await open(page, 'met_grammen', server);
  await inProef(page);
  await staat(page, (s, hd, rij) => { rij('Zout').regel_id = -3; s.onAnyGramInput(hd, rij('Zout'), '14'); });
  expect(await staat(page, (s) => s._lijst.map((w) => [w.veld, w.sleutel]))).toEqual([['regel', '-3']]);
});

test('kindregel: een regel van een eigen subrecept gaat met het subrecept-id', async ({ page }) => {
  const server = { rust: blad('met_voordeeg', 'pct'), voorbeeld: () => ({ wacht: 0, json: blad('met_voordeeg', 'pct') }) };
  await open(page, 'met_voordeeg', server);
  const r = await staat(page, (s) => {
    const kaart = s.cards.find((c) => c.name === 'Pariteit voordeeg');
    const water = kaart.ingredients.find((i) => i.name === 'Water / H2O');
    s.onAnyPctInput(kaart, water, '110');
    return [s.lijstModus(), s._lijst.map((w) => [w.veld, w.sleutel, w.kind, w.waarde])];
  });
  expect(r).toEqual([true, [['kindregel', '20', 7, 110]]]);
  await expect.poll(() => server.voorbeelden.length).toBe(1);
  expect(server.voorbeelden[0].wijzigingen).toEqual([{ veld: 'kindregel', sleutel: '20', waarde: 110, eenheid: 'pct', kind: 7 }]);
});

test('kindregel: een gedeeld subrecept in een proef gaat als kindregel (O3b; keuze bij proef opslaan)', async ({ page }) => {
  const server = { rust: blad('met_voordeeg', 'pct'), voorbeeld: () => ({ json: blad('met_voordeeg', 'pct') }) };
  await open(page, 'met_voordeeg', server);
  const r = await staat(page, (s) => {
    const kaart = s.cards.find((c) => c.name === 'Pariteit voordeeg');
    kaart.used_in_count = 2;
    kaart._gedeeldBewerkbaar = true;
    s.onAnyPctInput(kaart, kaart.ingredients.find((i) => i.name === 'Water / H2O'), '110');
    return [s.lijstModus(), s._lijst.map((w) => [w.veld, w.sleutel, w.kind, w.waarde])];
  });
  expect(r).toEqual([true, [['kindregel', '20', 7, 110]]]);
});

test('subrecept: regel erbij (nieuwe_kindregel), daarna typen, regel eraf (verwijder_kindregel) (O3b)', async ({ page }) => {
  const server = { rust: blad('met_voordeeg', 'pct'), voorbeeld: () => ({ json: blad('met_voordeeg', 'pct') }) };
  await open(page, 'met_voordeeg', server);
  const r = await staat(page, (s) => {
    const kaart = s.cards.find((c) => c.name === 'Pariteit voordeeg');
    const water = kaart.ingredients.find((i) => i.name === 'Water / H2O');
    s.addRowAny(kaart, water);
    const nieuw = kaart.ingredients[kaart.ingredients.indexOf(water) + 1];
    nieuw.name = 'Zout';
    nieuw.ingredient_id = 12;
    s.onAnyNameInput(kaart, nieuw);
    s.onAnyGramInput(kaart, nieuw, '5');
    s.onAnyGramInput(kaart, nieuw, '6');
    s.onAnyPctInput(kaart, water, '90');
    s.removeRowAny(kaart, water);
    return [s.lijstModus(), s._lijst.map((w) => [w.veld, w.sleutel, w.kind, w.waarde, w.ingredient])];
  });
  expect(r).toEqual([true, [
    ['nieuwe_kindregel', 'nieuw-1', 7, 6, 12],
    ['kindregel', '20', 7, 90, undefined],
    ['verwijder_kindregel', '20', 7, null, undefined],
  ]]);
});

test('subrecept: het kruisje wordt verwijder_koppel; de kaart gaat weg, de lijst blijft (O3b)', async ({ page }) => {
  const server = { rust: blad('met_voordeeg', 'pct'), voorbeeld: () => ({ json: blad('met_voordeeg', 'pct') }) };
  await open(page, 'met_voordeeg', server);
  const r = await staat(page, (s, hd) => {
    const kaart = s.cards.find((c) => c.name === 'Pariteit voordeeg');
    const koppel = hd.ingredients.find((i) => i.childRef && i.childRef.cardId === kaart.id);
    s.subreceptWeg(kaart);
    return [s.lijstModus(), s._lijst.map((w) => [w.veld, w.sleutel]), s.cards.some((c) => c.id === kaart.id), String(koppel.koppel_id)];
  });
  expect(r[0]).toBe(true);
  expect(r[1]).toEqual([['verwijder_koppel', r[3]]]);
  expect(r[2]).toBe(false);
});

// Plan oude invoer weg, O5: een oudere versie wijzigen gaat ook via de lijst. Het voorbeeld rekent
// op die versie; bij opslaan wordt het een nieuwe proef met die versie als basis, met dezelfde lijst.
test('oudere versie: voorbeeld met de versie, opslaan maakt een proef en stuurt de lijst (O5)', async ({ page }) => {
  const server = { rust: blad('met_grammen', 'gram'), voorbeeld: () => ({ json: blad('met_grammen', 'gram') }) };
  await open(page, 'met_grammen', server);
  await staat(page, (s) => { s.versiesAan = true; s.openVersie = { id: 2, status: 'eerder', nummer: 1 }; s.openVersieId = 2; });
  await staat(page, (s, hd, rij) => s.onAnyGramInput(hd, rij('Water / H2O'), '400'));
  expect(await staat(page, (s) => s.lijstModus())).toBe(true);
  await expect.poll(() => server.voorbeelden.length).toBe(1);
  expect(server.voorbeelden[0]).toEqual({ wijzigingen: [{ veld: 'regel', sleutel: '17', waarde: 400, eenheid: 'g' }], versie: 2 });
  await staat(page, (s) => { s.proefNaam = 'Terug naar 400'; return s.maakProefEnBewaar(); });
  await expect.poll(() => server.proefOpslaan.length).toBe(1);
  expect(server.proefMaken).toEqual([{ naam: 'Terug naar 400', basis_id: 2 }]);
  expect(server.proefOpslaan[0].wijzigingen).toEqual([{ veld: 'regel', sleutel: '17', waarde: 400, eenheid: 'g' }]);
  expect(server.proefOpslaan[0].structuur).toBeUndefined();
});

// Koude blik 7f7b4953d, M2: een regel die alleen in de kindproef bestaat (negatieve regel-id) liet
// het getal en een gekozen ander ingrediënt stil vallen; de server vertaalt die sleutel nu.
test('M2: een regel die alleen in de kindproef bestaat gaat als kindregel en wissel met zijn negatieve sleutel', async ({ page }) => {
  const server = { rust: blad('met_voordeeg', 'pct'), voorbeeld: () => ({ json: blad('met_voordeeg', 'pct') }) };
  await open(page, 'met_voordeeg', server);
  await inProef(page);
  const r = await staat(page, (s) => {
    const kaart = s.cards.find((c) => c.name === 'Pariteit voordeeg');
    const water = kaart.ingredients.find((i) => i.name === 'Water / H2O');
    water.regel_id = -2;
    water._ingGeladen = water.ingredient_id;
    s.onAnyPctInput(kaart, water, '110');
    water.ingredient_id = 99;
    return s._lijstVerzoek(false).wijzigingen.map((w) => [w.veld, w.sleutel, w.kind, w.waarde]);
  });
  expect(r).toEqual([['wissel', '-2', 7, null], ['kindregel', '-2', 7, 110]]);
});

test('M2: het kruisje op een koppel dat alleen in de proef bestaat wordt verwijder_koppel', async ({ page }) => {
  const server = { rust: blad('met_voordeeg', 'pct'), voorbeeld: () => ({ json: blad('met_voordeeg', 'pct') }) };
  await open(page, 'met_voordeeg', server);
  await inProef(page);
  const r = await staat(page, (s, hd) => {
    const kaart = s.cards.find((c) => c.name === 'Pariteit voordeeg');
    const koppel = hd.ingredients.find((i) => i.childRef && i.childRef.cardId === kaart.id);
    koppel.koppel_id = -7;  // zoals versie_lezen een koppel toont dat alleen in de proef bestaat
    s.subreceptWeg(kaart);
    return s._lijst.map((w) => [w.veld, w.sleutel]);
  });
  expect(r).toEqual([['verwijder_koppel', '-7']]);
});

test('M4: weekwater op een nieuwe regel in een subrecept gaat mee met het subrecept-id', async ({ page }) => {
  const server = { rust: blad('met_voordeeg', 'pct'), voorbeeld: () => ({ json: blad('met_voordeeg', 'pct') }) };
  await open(page, 'met_voordeeg', server);
  const r = await staat(page, (s) => {
    const kaart = s.cards.find((c) => c.name === 'Pariteit voordeeg');
    const water = kaart.ingredients.find((i) => i.name === 'Water / H2O');
    s.addRowAny(kaart, water);
    const nieuw = kaart.ingredients[kaart.ingredients.indexOf(water) + 1];
    nieuw.name = 'Water'; nieuw.ingredient_id = 5;
    s.onAnyNameInput(kaart, nieuw);
    s._lijstWeekwater(kaart, nieuw);
    s.onAnyGramInput(kaart, nieuw, '50');
    return s._lijstVerzoek(false).wijzigingen.map((w) => [w.veld, w.sleutel, w.kind, w.waarde]);
  });
  expect(r).toEqual([['nieuwe_kindregel', 'nieuw-1', 7, 50], ['weekwater', 'nieuw-1', 7, 1]]);
});

// Koude blik 7f7b4953d, M5: met versies aan en nog geen proef rekende het voorbeeld als live en
// weigerde een gedeeld subrecept; opslaan maakte daarna een lege proef en stopte op de melding.
test('M5: een nieuwe proef die nog niet bestaat vraagt het voorbeeld als proef; een weigering maakt geen lege proef', async ({ page }) => {
  const server = { rust: blad('met_voordeeg', 'pct'), voorbeeld: () => ({ status: 400, json: { error: 'geweigerd' } }) };
  await open(page, 'met_voordeeg', server);
  await staat(page, (s) => {
    s.versiesAan = true;
    const kaart = s.cards.find((c) => c.name === 'Pariteit voordeeg');
    kaart.used_in_count = 2;
    kaart._gedeeldBewerkbaar = true;
    s.onAnyPctInput(kaart, kaart.ingredients.find((i) => i.name === 'Water / H2O'), '110');
  });
  await expect.poll(() => server.voorbeelden.length).toBe(1);
  expect(server.voorbeelden[0].nieuwe_proef).toBe(true);
  await expect.poll(() => staat(page, (s) => s._lijstFout)).toBe('geweigerd');
  await staat(page, (s) => { s.proefNaam = 'Meer water'; return s.maakProefEnBewaar(); });
  expect(server.proefMaken || []).toEqual([]);
});
