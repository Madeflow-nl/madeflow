// Typen zonder rekenen (COMMIT_R9b2, static/js/sheets/recipe-detail/getypt.js): het scherm stuurt
// per getypt veld één wijziging {veld, sleutel, waarde, eenheid} en zet het antwoord van de server
// op de kaarten. De echte modules en Alpine draaien; de server is nagebootst (pariteitsfixture).
//
// Het oude rekenwerk (de terugval: een deeg dat niet eenduidig is, of een wijziging die niet in de
// lijst past) houden de bestaande specs bij; hun rekenbladen zijn niet eenduidig.

const fs = require('fs');
const path = require('path');
const { test, expect } = require('@playwright/test');

const INDEX = '/static/js/sheets/recipe-detail/index.js';
const ALPINE = '/static/vendor/alpinejs-3.14.8.min.js';
const gevallen = JSON.parse(fs.readFileSync(path.join(__dirname, '..', 'fixtures', 'recept-pariteit.json'), 'utf8'));
const clone = (o) => JSON.parse(JSON.stringify(o));

// Het rekenblad met een vastgelegde rekenwijze: de server neemt de lijst (test_scherm_getypt_terugval.py).
function blad(geval, rekenwijze, regels) {
  const b = clone(gevallen[geval].rekenblad);
  b.eenduidig = true;
  b.rekenwijze = rekenwijze;
  Object.values(b.regels).forEach((rs) => rs.forEach((r) => Object.assign(r, (regels || {})[r.regel_id] || {})));
  return b;
}

// Het rekenblad met de weergave van de server bij N keer het recept (rekenblad_weergave.py).
function metWeergave(b, n) {
  const uit = clone(b);
  const regels = {};
  Object.keys(uit.regels).forEach((k) => { regels[k] = uit.regels[k].map((r) => (r.gram == null ? null : r.gram * n)); });
  uit.weergave = { aantal: n, gelijk: n === 1, regels, koppel_regels: {}, deeg: (uit.batch || 0) * n, meel: 0, kostprijs: null };
  return uit;
}

// De nagebootste server: *voorbeeld(body, n)* geeft {status, json, wacht} of 'weg' (netwerkfout).
async function open(page, geval, server) {
  const detail = gevallen[geval].detail;
  server.voorbeelden = [];
  server.opslaan = [];
  await page.route('**/recipes/api/**', async (route) => {
    const v = route.request();
    const pad = new URL(v.url()).pathname;
    if (pad === `/recipes/api/recipes/${detail.id}/`) return route.fulfill({ json: detail });
    if (pad === `/recipes/api/recipes/${detail.id}/rekenblad/`) {
      const keer = new URL(v.url()).searchParams.get('keer');
      return route.fulfill({ json: keer ? metWeergave(server.rust, parseInt(keer, 10)) : server.rust });
    }
    if (pad === `/recipes/api/recipes/${detail.id}/rekenblad/voorbeeld/`) {
      const body = JSON.parse(v.postData());
      server.voorbeelden.push(body);
      const a = server.voorbeeld(body, server.voorbeelden.length);
      if (a === 'weg') return route.abort();
      if (a.wacht) await new Promise((r) => setTimeout(r, a.wacht));
      return route.fulfill({ status: a.status || 200, json: a.json });
    }
    if (pad === `/recipes/api/recipes/${detail.id}/opslaan/`) {
      server.opslaan.push(JSON.parse(v.postData()));
      if (server.naOpslaan) server.rust = server.naOpslaan;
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

// Een functie op de staat van het scherm; *arg* gaat mee naar de browser.
function staat(page, fn, arg) {
  return page.evaluate(([f, a]) => {
    const s = window.Alpine.$data(document.getElementById('root'));
    const hd = s.cards.find((c) => c.type === 'hoofddeeg');
    const rij = (naam) => hd.ingredients.find((i) => i.name === naam);
    // eslint-disable-next-line no-new-func
    return new Function('s', 'hd', 'rij', 'a', `return (${f})(s, hd, rij, a);`)(s, hd, rij, a);
  }, [fn.toString(), arg === undefined ? null : arg]);
}

const lijst = (page) => staat(page, (s) => s._lijst.map((w) => ({ veld: w.veld, sleutel: w.sleutel, waarde: w.waarde, eenheid: w.eenheid })));
const WATER = 'Water / H2O';

test('gram: één wijziging op het regel-id; het getypte veld blijft, de rest wordt na 400 ms grijs en dan het antwoord', async ({ page }) => {
  const server = {
    rust: blad('met_grammen', 'gram'),
    voorbeeld: () => ({ wacht: 900, json: blad('met_grammen', 'gram', { 17: { gram: 400, procent: 80, percentage: 80 }, 18: { gram: 12 } }) }),
  };
  await open(page, 'met_grammen', server);
  await staat(page, (s, hd, rij) => s.onAnyGramInput(hd, rij('Water / H2O'), '400'));

  expect(await lijst(page)).toEqual([{ veld: 'regel', sleutel: '17', waarde: 400, eenheid: 'g' }]);
  // Het scherm rekent niets: het procent van water en het zout blijven tot het antwoord.
  expect(await staat(page, (s, hd, rij) => [rij('Water / H2O').amount_grams, rij('Water / H2O').percentage, rij('Zout').amount_grams])).toEqual([400, 68, 11]);
  expect(await staat(page, (s) => s._grijs)).toBe(false);

  await page.waitForTimeout(500);
  expect(await staat(page, (s, hd, rij) => [s._grijs, s.grijsRij(rij('Zout')), s.grijsRij(rij('Water / H2O'))])).toEqual([true, true, false]);

  await expect.poll(() => staat(page, (s, hd, rij) => rij('Zout').amount_grams)).toBe(12);
  expect(await staat(page, (s, hd, rij) => [rij('Water / H2O').amount_grams, rij('Water / H2O').percentage, s._grijs])).toEqual([400, 80, false]);
  expect(server.voorbeelden).toEqual([{ wijzigingen: [{ veld: 'regel', sleutel: '17', waarde: 400, eenheid: 'g' }] }]);
});

test('procent, weghalen en hetzelfde veld nog eens: elk één wijziging, meel blijft het anker', async ({ page }) => {
  const server = { rust: blad('met_grammen', 'gram'), voorbeeld: () => ({ json: blad('met_grammen', 'gram') }) };
  await open(page, 'met_grammen', server);
  await staat(page, (s, hd, rij) => {
    s.onAnyPctInput(hd, rij('Tarwebloem'), '90');  // meel: genegeerd, zoals voorheen
    s.onAnyPctInput(hd, rij('Water / H2O'), '70,5');
    s.onAnyPctInput(hd, rij('Water / H2O'), '71');  // vervangt de vorige
    s.onAnyGramInput(hd, rij('Zout'), 'abc');  // geen getal: niets
    s.removeRowAny(hd, rij('Zout'));
  });
  expect(await lijst(page)).toEqual([
    { veld: 'regel', sleutel: '17', waarde: 71, eenheid: 'pct' },
    { veld: 'verwijder_regel', sleutel: '18', waarde: null, eenheid: '' },
  ]);
  expect(await staat(page, (s, hd, rij) => [rij('Water / H2O').amount_grams, !!rij('Zout'), s.isDirty])).toEqual([340, false, true]);
});

test('een tweede wijziging vóór het eerste antwoord: het oude antwoord telt niet', async ({ page }) => {
  const server = {
    rust: blad('met_grammen', 'gram'),
    voorbeeld: (body, n) => (n === 1
      ? { wacht: 1200, json: blad('met_grammen', 'gram', { 18: { gram: 21 } }) }
      : { json: blad('met_grammen', 'gram', { 18: { gram: 31 } }) }),
  };
  await open(page, 'met_grammen', server);
  await staat(page, (s, hd, rij) => s.onAnyGramInput(hd, rij('Water / H2O'), '400'));
  await expect.poll(() => server.voorbeelden.length).toBe(1);
  await staat(page, (s, hd, rij) => s.onAnyGramInput(hd, rij('Zout'), '15'));
  await expect.poll(() => staat(page, (s, hd, rij) => rij('Zout').amount_grams)).toBe(31);
  await page.waitForTimeout(1300);
  expect(await staat(page, (s, hd, rij) => rij('Zout').amount_grams)).toBe(31);
  expect(server.voorbeelden[1].wijzigingen.map((w) => w.sleutel)).toEqual(['17', '18']);
});

test('een weigering: de melding van de server, het getypte veld blijft, opslaan uit tot het verbeterd is', async ({ page }) => {
  const server = {
    rust: blad('met_grammen', 'gram'),
    voorbeeld: (body) => (body.wijzigingen[0].waarde > 1000
      ? { status: 400, json: { error: 'Het deeg wordt te licht.' } }
      : { json: blad('met_grammen', 'gram', { 17: { gram: 390 } }) }),
  };
  await open(page, 'met_grammen', server);
  await staat(page, (s, hd, rij) => s.onAnyGramInput(hd, rij('Water / H2O'), '5000'));
  await expect.poll(() => staat(page, (s) => s._lijstFout)).toBe('Het deeg wordt te licht.');
  expect(await staat(page, () => window.__toasts)).toContainEqual(['error', 'Het deeg wordt te licht.']);
  expect(await staat(page, (s, hd, rij) => rij('Water / H2O').amount_grams)).toBe(5000);
  await staat(page, (s) => s.saveAll());
  expect(server.opslaan).toEqual([]);

  await staat(page, (s, hd, rij) => s.onAnyGramInput(hd, rij('Water / H2O'), '390'));
  await expect.poll(() => staat(page, (s) => s._lijstFout)).toBe(null);
  await staat(page, (s) => s.saveAll());
  expect(server.opslaan).toEqual([{
    wijzigingen: [{ veld: 'regel', sleutel: '17', waarde: 390, eenheid: 'g' }],
    loaded_updated_at: gevallen.met_grammen.detail.updated_at,
  }]);
});

test('opslaan stuurt de lijst; daarna is hij leeg en staat het rekenblad op het scherm', async ({ page }) => {
  const na = blad('met_grammen', 'gram', { 17: { gram: 400, procent: 80, percentage: 80 } });
  const server = { rust: blad('met_grammen', 'gram'), naOpslaan: na, voorbeeld: () => ({ json: na }) };
  await open(page, 'met_grammen', server);
  await staat(page, (s, hd, rij) => s.onAnyGramInput(hd, rij('Water / H2O'), '400'));
  await expect.poll(() => server.voorbeelden.length).toBe(1);
  await staat(page, (s) => s.saveAll());
  expect(server.opslaan[0].wijzigingen).toEqual([{ veld: 'regel', sleutel: '17', waarde: 400, eenheid: 'g' }]);
  expect(server.opslaan[0].structuur).toBeUndefined();
  await expect.poll(() => staat(page, (s) => [s._lijst.length, s.isDirty, s.prodDirty, s.lijstModus()])).toEqual([0, false, false, true]);
  // Sinds O6 hangt lijstModus niet meer van het rekenblad af: wacht op het rekenblad zelf.
  await expect.poll(() => staat(page, (s, hd, rij) => [rij('Water / H2O').amount_grams, rij('Water / H2O').percentage])).toEqual([400, 80]);
});

test('netwerkfout: de bestaande melding, het getypte veld blijft en opslaan kan', async ({ page }) => {
  const server = { rust: blad('met_grammen', 'gram'), voorbeeld: () => 'weg' };
  await open(page, 'met_grammen', server);
  await staat(page, (s, hd, rij) => s.onAnyGramInput(hd, rij('Water / H2O'), '400'));
  await expect.poll(() => staat(page, () => window.__toasts || [])).toContainEqual(['error', 'Berekening mislukt']);
  expect(await staat(page, (s, hd, rij) => [rij('Water / H2O').amount_grams, s._grijs, s._lijstFout])).toEqual([400, false, null]);
  await staat(page, (s) => s.saveAll());
  expect(server.opslaan.length).toBe(1);
});

test('aantal, verlies, batch per stuk en koppel: elk zijn wijziging, het scherm schaalt niets', async ({ page }) => {
  const server = { rust: blad('met_voordeeg', 'pct'), voorbeeld: () => ({ wacht: 2000, json: blad('met_voordeeg', 'pct') }) };
  await open(page, 'met_voordeeg', server);
  const voor = await staat(page, (s) => s.cards.map((c) => c.ingredients.map((i) => i.amount_grams)));
  await staat(page, (s) => {
    s.onProdInput('quantity', '20');
    s.onProdInput('productionLoss', '7,5');
    s.onProdInput('bakeLoss', '');
    s.onProdInput('batchG', '12000');
    s.onCompositionInput(s.cards.find((c) => c.name === 'Pariteit voordeeg'), '2500');
  });
  expect(await lijst(page)).toEqual([
    { veld: 'aantal', sleutel: '', waarde: 20, eenheid: '' },
    { veld: 'productieverlies', sleutel: '', waarde: 7.5, eenheid: 'pct' },
    { veld: 'bakverlies', sleutel: '', waarde: null, eenheid: 'pct' },
    { veld: 'batch', sleutel: '', waarde: 12000, eenheid: 'g' },
    { veld: 'koppel', sleutel: '3', waarde: 2500, eenheid: 'g' },
  ]);
  const nu = await staat(page, (s) => [s.cards.map((c) => c.ingredients.map((i) => i.amount_grams)), s.quantity, s.prodDirty, s.isDirty]);
  // Alleen het getypte koppel staat anders; geen regel geschaald.
  const koppelPlek = await staat(page, (s, hd) => hd.ingredients.findIndex((i) => i.childRef));
  const verwacht = clone(voor);
  verwacht[0][koppelPlek] = 2500;
  expect(nu).toEqual([verwacht, '20', true, true]);
});

test('niet eenduidig: geen getal, een melding; de kop kan wel (O6, geen oude invoer meer)', async ({ page }) => {
  const server = { rust: clone(gevallen.met_grammen.rekenblad), voorbeeld: () => ({ json: gevallen.met_grammen.rekenblad }) };
  await open(page, 'met_grammen', server);
  const water = await staat(page, (s, hd, rij) => rij('Water / H2O').amount_grams);
  await staat(page, (s, hd, rij) => s.onAnyGramInput(hd, rij('Water / H2O'), '400'));
  const na = await staat(page, (s, hd, rij) => [s.lijstModus(), s._lijst.length, rij('Water / H2O').amount_grams, s.isDirty, (window.__toasts || []).map((t) => t[1])]);
  expect(na.slice(0, 4)).toEqual([true, 0, water, false]);
  expect(na[4]).toContain('Dit deeg is niet eenduidig; zet eerst de rekenwijze vast.');
  await staat(page, (s) => { s.recipeName = 'Andere naam'; s.markDirty(); });
  await staat(page, (s) => s.saveAll());
  await expect.poll(() => server.opslaan.length).toBe(1);
  expect(server.opslaan[0]).toEqual(expect.objectContaining({ wijzigingen: [], kop: expect.objectContaining({ naam: 'Andere naam' }) }));
  expect(server.opslaan[0].structuur).toBeUndefined();
});

test('weekwater gaat als wijziging in de lijst; geen getal verandert, de lijst blijft (O2b)', async ({ page }) => {
  const server = { rust: blad('met_grammen', 'gram'), voorbeeld: () => ({ json: blad('met_grammen', 'gram', { 17: { gram: 400, procent: 80 } }) }) };
  await open(page, 'met_grammen', server);
  await staat(page, (s, hd, rij) => s.onAnyGramInput(hd, rij('Water / H2O'), '400'));
  await expect.poll(() => staat(page, (s, hd, rij) => rij('Water / H2O').amount_grams)).toBe(400);
  const zout = await staat(page, (s, hd, rij) => rij('Zout').amount_grams);
  await staat(page, (s, hd, rij) => s.toggleWeekwater(hd, rij('Water / H2O')));
  const na = await staat(page, (s, hd, rij) => [s.lijstModus(), rij('Water / H2O').amount_grams, rij('Water / H2O').is_weekwater, rij('Zout').amount_grams]);
  expect(na).toEqual([true, 400, true, zout]);
  expect(await lijst(page)).toEqual([
    { veld: 'regel', sleutel: '17', waarde: 400, eenheid: 'g' },
    { veld: 'weekwater', sleutel: '17', waarde: 1, eenheid: '' },
  ]);
  await staat(page, (s) => s.saveAll());
  await expect.poll(() => server.opslaan.length).toBe(1);
  expect(server.opslaan[0].structuur).toBeUndefined();
  expect(server.opslaan[0].kop).toBeUndefined();
});

test('naam, bereiding en voorraad gaan als kop mee bij opslaan, niet naar het voorbeeld; de lijst blijft (O2b)', async ({ page }) => {
  const server = { rust: blad('met_grammen', 'gram'), voorbeeld: () => ({ json: blad('met_grammen', 'gram') }) };
  await open(page, 'met_grammen', server);
  await staat(page, (s, hd, rij) => s.onAnyGramInput(hd, rij('Water / H2O'), '400'));
  await staat(page, (s) => { s.recipeName = 'Nieuwe naam'; s.markDirty(); s.addStep(); s.mainSteps()[0].instruction = 'Kneden'; s.markDirty(); s.onVoorraadInput('houdVoorraad', true); });
  expect(await staat(page, (s) => [s.lijstModus(), s._kop])).toEqual([true, true]);
  await expect.poll(() => server.voorbeelden.length).toBeGreaterThan(0);
  server.voorbeelden.forEach((b) => expect(b.kop).toBeUndefined());
  await staat(page, (s) => s.saveAll());
  await expect.poll(() => server.opslaan.length).toBe(1);
  expect(server.opslaan[0].wijzigingen).toEqual([{ veld: 'regel', sleutel: '17', waarde: 400, eenheid: 'g' }]);
  expect(server.opslaan[0].kop).toEqual({
    naam: 'Nieuwe naam', categorie: null,
    bereiding: [{ instruction: 'Kneden', duration_minutes: null, temperature: null }],
    houd_voorraad: true, uitgang: 'verkoop',
  });
});

test('slepen gaat als volgorde; een ander ingrediënt als wissel vooraan; per batch als per_batch (O2b)', async ({ page }) => {
  const server = { rust: blad('met_grammen', 'gram'), voorbeeld: () => ({ json: blad('met_grammen', 'gram') }) };
  await open(page, 'met_grammen', server);
  await staat(page, (s, hd) => { s.dragStartRow(hd, 2); s.dropOnRow(hd, 0); });
  expect(await staat(page, (s, hd) => hd.ingredients.map((i) => i.name))).toEqual(['Zout', 'Tarwebloem', WATER]);
  await staat(page, (s, hd, rij) => { const z = rij('Zout'); z.ingredient_id = 4242; z.name = 'Zeezout'; s.onAnyNameInput(hd, z); });
  await staat(page, (s) => s.onProdInput('batchInvoer', true));
  expect(await staat(page, (s) => [s.lijstModus(), s.batchInvoer])).toEqual([true, true]);
  const body = await staat(page, (s) => s._lijstVerzoek(true));
  expect(body.wijzigingen).toEqual([
    { veld: 'wissel', sleutel: '18', waarde: null, eenheid: '', ingredient: 4242 },
    { veld: 'volgorde', sleutel: '18', waarde: 0, eenheid: '' },
    { veld: 'per_batch', sleutel: '', waarde: 1, eenheid: '' },
  ]);
  // Een aantal dat geen heel getal is: genegeerd, geen terugval.
  await staat(page, (s) => s.onProdInput('quantity', '2,5'));
  expect(await staat(page, (s) => [s.lijstModus(), s._lijst.length])).toEqual([true, 2]);
});

test('een getal op een nieuwe regel zonder ingrediënt wacht; met het ingrediënt wordt het nieuwe_regel (O2b)', async ({ page }) => {
  const server = { rust: blad('met_grammen', 'gram'), voorbeeld: () => ({ json: blad('met_grammen', 'gram') }) };
  await open(page, 'met_grammen', server);
  await staat(page, (s, hd, rij) => { s.addRowAny(hd, rij('Zout')); const n = hd.ingredients[3]; n.name = 'Noten'; s.onAnyNameInput(hd, n); s.onAnyGramInput(hd, n, '50'); });
  expect(await staat(page, (s, hd) => [s.lijstModus(), s._lijst.length, hd.ingredients[3].amount_grams])).toEqual([true, 0, 50]);
  await staat(page, (s, hd) => { hd.ingredients[3].ingredient_id = 777; });
  const body = await staat(page, (s) => s._lijstVerzoek(false));
  expect(body.wijzigingen).toEqual([{ veld: 'nieuwe_regel', sleutel: 'nieuw-1', waarde: 50, eenheid: 'g', ingredient: 777 }]);
});

test('Stap terug haalt de getypte wijziging uit de lijst', async ({ page }) => {
  const server = { rust: blad('met_grammen', 'gram'), voorbeeld: () => ({ json: blad('met_grammen', 'gram') }) };
  await open(page, 'met_grammen', server);
  await staat(page, (s, hd, rij) => { s.onAnyGramInput(hd, rij('Water / H2O'), '400'); s.onAnyGramInput(hd, rij('Zout'), '12'); });
  await staat(page, (s) => s.stapTerug());
  expect((await lijst(page)).map((w) => w.sleutel)).toEqual(['17']);
  await staat(page, (s) => s.stapTerug());
  expect(await staat(page, (s, hd, rij) => [s._lijst.length, rij('Water / H2O').amount_grams, s.isDirty])).toEqual([0, 340, false]);
});

test('Enter maakt een lege regel: de lijst blijft, ook met een naam (bakkersproef 9 dec R2); de regel blijft', async ({ page }) => {
  const server = { rust: blad('met_grammen', 'gram'), voorbeeld: () => ({ json: blad('met_grammen', 'gram', { 17: { gram: 400 }, 18: { gram: 99 } }) }) };
  await open(page, 'met_grammen', server);
  await staat(page, (s, hd, rij) => { s.addRowAny(hd, rij('Zout')); s.onAnyGramInput(hd, rij('Water / H2O'), '400'); });
  expect(await staat(page, (s, hd) => [s.lijstModus(), s._lijst.length, hd.ingredients.length])).toEqual([true, 1, 4]);
  await expect.poll(() => staat(page, (s, hd, rij) => rij('Zout').amount_grams)).toBe(99);
  await staat(page, (s, hd) => { const nieuw = hd.ingredients[3]; nieuw.name = 'Suiker'; s.onAnyNameInput(hd, nieuw); });
  const na = await staat(page, (s, hd, rij) => [s.lijstModus(), hd.ingredients.map((i) => i.name), rij('Water / H2O').amount_grams, rij('Zout').amount_grams]);
  // Sinds 9 dec (R2) breekt een naam op een nieuwe regel de lijst niet meer; het antwoord van de
  // server blijft staan (geen oude invoer die opnieuw rekent).
  expect(na).toEqual([true, ['Tarwebloem', 'Water / H2O', 'Zout', 'Suiker'], 400, 99]);
  // Een lege regel weghalen is geen wijziging.
  await staat(page, (s, hd, rij) => s.removeRowAny(hd, hd.ingredients[3]));
  expect(await staat(page, (s, hd) => hd.ingredients.length)).toBe(3);
});

// lijstModus bij receptversies, proef en nieuw recept: recipe-getypt-proef.spec.js (R9c).

test('koppel: gewicht én procent van het koppel komen uit het antwoord (getoond = opgeslagen)', async ({ page }) => {
  const antwoord = blad('met_voordeeg', 'pct');
  antwoord.koppel_regels['8/7'] = { gram: 2500, procent: 43.63 };
  const server = { rust: blad('met_voordeeg', 'pct'), voorbeeld: () => ({ json: antwoord }) };
  await open(page, 'met_voordeeg', server);
  await staat(page, (s) => s.onCompositionInput(s.cards.find((c) => c.name === 'Pariteit voordeeg'), '2500'));
  await expect.poll(() => staat(page, (s, hd) => { const k = hd.ingredients.find((i) => i.childRef); return [k.amount_grams, k.percentage]; })).toEqual([2500, 43.63]);
});

// Besluit productowner 9 dec 2026: typen bij N keer het recept. Het getypte gewicht gaat met `keer` naar de
// server, die het door N deelt; het scherm rekent niets terug en toont na het antwoord wat de server
// bij Nx toont (getypt = getoond).
test('typen bij 10x: keer gaat mee, de server deelt, het veld toont wat getypt is', async ({ page }) => {
  const na = blad('met_grammen', 'gram', { 17: { gram: 400, procent: 80, percentage: 80 } });
  const server = { rust: blad('met_grammen', 'gram'), naOpslaan: na, voorbeeld: (body) => ({ json: body.weergave ? metWeergave(na, body.weergave.keer) : na }) };
  await open(page, 'met_grammen', server);
  const begin = await staat(page, (s, hd, rij) => rij('Water / H2O').amount_grams);
  await staat(page, (s) => s.weergaveKies(10));
  await expect.poll(() => staat(page, (s) => s.weergaveGetoond())).toBe(10);
  expect(await staat(page, (s, hd, rij) => s.toonGram(rij('Water / H2O')))).toBe(begin * 10);
  await staat(page, (s, hd, rij) => s.onAnyGramInput(hd, rij('Water / H2O'), '4000'));
  // Meteen: het veld toont het getypte getal; het recept zelf is nog niet geraakt.
  expect(await staat(page, (s, hd, rij) => [s.toonGram(rij('Water / H2O')), rij('Water / H2O').amount_grams])).toEqual([4000, begin]);
  expect(await staat(page, (s) => s._lijst.map((w) => w.keer))).toEqual([10]);
  await expect.poll(() => staat(page, (s, hd, rij) => rij('Water / H2O').amount_grams)).toBe(400);
  expect(await staat(page, (s, hd, rij) => s.toonGram(rij('Water / H2O')))).toBe(4000);
  expect(server.voorbeelden[0]).toEqual({ weergave: { keer: 10 }, wijzigingen: [{ veld: 'regel', sleutel: '17', waarde: 4000, eenheid: 'g', keer: 10 }] });
  await staat(page, (s) => s.saveAll());
  expect(server.opslaan[0].wijzigingen).toEqual([{ veld: 'regel', sleutel: '17', waarde: 4000, eenheid: 'g', keer: 10 }]);
  // Na opslaan en herladen (rekenblad met keer=10): getypt = getoond.
  await expect.poll(() => staat(page, (s) => [s._lijst.length, s.isDirty])).toEqual([0, false]);
  await expect.poll(() => staat(page, (s, hd, rij) => s.toonGram(rij('Water / H2O')))).toBe(4000);
});

test('nieuwe regel: naam en ingrediënt houden de lijst, het gewicht wordt nieuwe_regel, nog eens typen regel', async ({ page }) => {
  const server = { rust: blad('met_grammen', 'pct'), voorbeeld: () => ({ json: blad('met_grammen', 'pct') }) };
  await open(page, 'met_grammen', server);
  const r = await staat(page, (s, hd) => {
    s.addRowAny(hd, null);
    const nieuw = hd.ingredients[hd.ingredients.length - 1];
    nieuw.name = 'Notenmix';
    s.onAnyNameInput(hd, nieuw);
    s._koppelRegel(nieuw, { id: 77, name: 'Notenmix', category: 'overig', allergens: ['nuts'] });
    s.naamGewijzigd(hd, nieuw);
    const voor = s.lijstModus();
    s.onAnyGramInput(hd, nieuw, '50');
    s.onAnyGramInput(hd, nieuw, '55');  // vervangt de vorige
    s.onAnyPctInput(hd, nieuw, '6');    // andere eenheid: dezelfde tijdelijke sleutel als regel
    return { voor, na: s.lijstModus(), gram: nieuw.amount_grams };
  });
  expect(r).toEqual({ voor: true, na: true, gram: 55 });
  expect(await staat(page, (s) => s._lijst.map((w) => [w.veld, w.sleutel, w.waarde, w.eenheid, w.ingredient || null]))).toEqual([
    ['nieuwe_regel', 'nieuw-1', 55, 'g', 77],
    ['regel', 'nieuw-1', 6, 'pct', null],
  ]);
  await expect.poll(() => server.voorbeelden.length).toBeGreaterThan(0);
  const laatste = server.voorbeelden[server.voorbeelden.length - 1];
  expect(laatste.wijzigingen[0]).toEqual({ veld: 'nieuwe_regel', sleutel: 'nieuw-1', waarde: 55, eenheid: 'g', ingredient: 77 });
  // Weghalen: de wijzigingen van die regel gaan uit de lijst, de lijst blijft.
  await staat(page, (s, hd) => s.removeRowAny(hd, hd.ingredients[hd.ingredients.length - 1]));
  expect(await staat(page, (s) => [s._lijst.length, s.lijstModus()])).toEqual([0, true]);
});

// Herbeoordeling 9453906d4 (laag, race): kies Notenmix, verander de naam in "Pinda" en typ 60 g
// voordat het voorstel terug is. Opgeslagen werd Notenmix 60 g; nu wacht het getal op het nieuwe
// ingrediënt.
test('race: na een naamwijziging gaat het oude ingrediënt niet mee als nieuwe_regel', async ({ page }) => {
  const server = { rust: blad('met_grammen', 'gram'), voorbeeld: () => ({ json: blad('met_grammen', 'gram') }) };
  await open(page, 'met_grammen', server);
  const r = await staat(page, (s, hd, rij) => {
    s.addRowAny(hd, rij('Zout'));
    const n = hd.ingredients[3];
    n.name = 'Notenmix'; n.ingredient_id = 50; s.onAnyNameInput(hd, n);
    n.name = 'Pinda'; s.onAnyNameInput(hd, n);
    s.onAnyGramInput(hd, n, '60');
    const voor = s._lijstVerzoek(false).wijzigingen;
    n.ingredient_id = 61;  // het voorstel voor "Pinda" komt binnen (aanvullen.js)
    return [voor, s._lijstVerzoek(false).wijzigingen];
  });
  expect(r[0]).toEqual([]);
  expect(r[1]).toEqual([{ veld: 'nieuwe_regel', sleutel: 'nieuw-1', waarde: 60, eenheid: 'g', ingredient: 61 }]);
});

// Koude blik 7f7b4953d, H1: nieuwe regel, Notenmix kiezen, 60 g typen, dan Pinda kiezen. Het scherm
// toonde Pinda 60 g, de server bewaarde Notenmix 60 g (pinda ontbrak op het etiket).
test('H1: een ander ingrediënt na het getal gaat mee op de nieuwe_regel, bij voorbeeld en opslaan', async ({ page }) => {
  const server = { rust: blad('met_grammen', 'gram'), voorbeeld: () => ({ json: blad('met_grammen', 'gram') }) };
  await open(page, 'met_grammen', server);
  const r = await staat(page, (s, hd, rij) => {
    s.addRowAny(hd, rij('Zout'));
    const n = hd.ingredients[3];
    n.name = 'Notenmix'; s.onAnyNameInput(hd, n);
    s._koppelRegel(n, { id: 50, name: 'Notenmix', category: 'overig', allergens: ['nuts'] });
    s.naamGewijzigd(hd, n);
    s.onAnyGramInput(hd, n, '60');
    n.name = 'Pinda'; s.onAnyNameInput(hd, n);
    const tussen = s._lijstVerzoek(false).wijzigingen;
    s._koppelRegel(n, { id: 61, name: 'Pinda', category: 'overig', allergens: ['peanuts'] });
    s.naamGewijzigd(hd, n);
    return [tussen, s._lijstVerzoek(false).wijzigingen];
  });
  // Naam veranderd, nog niets gekozen: het getal wacht, het oude ingrediënt gaat niet mee.
  expect(r[0]).toEqual([]);
  expect(r[1]).toEqual([{ veld: 'nieuwe_regel', sleutel: 'nieuw-1', waarde: 60, eenheid: 'g', ingredient: 61 }]);
  await staat(page, (s) => { s.saveAll(); });
  await expect.poll(() => server.opslaan.length).toBe(1);
  expect(server.opslaan[0].wijzigingen).toEqual([{ veld: 'nieuwe_regel', sleutel: 'nieuw-1', waarde: 60, eenheid: 'g', ingredient: 61 }]);
});

test('H1: opslaan met een nieuwe regel zonder gekozen ingrediënt weigert met een melding', async ({ page }) => {
  const server = { rust: blad('met_grammen', 'gram'), voorbeeld: () => ({ json: blad('met_grammen', 'gram') }) };
  await open(page, 'met_grammen', server);
  const body = await staat(page, (s, hd, rij) => {
    s.addRowAny(hd, rij('Zout'));
    const n = hd.ingredients[3];
    n.name = 'Notenmix'; s.onAnyNameInput(hd, n);
    s._koppelRegel(n, { id: 50, name: 'Notenmix', category: 'overig', allergens: ['nuts'] });
    s.naamGewijzigd(hd, n);
    s.onAnyGramInput(hd, n, '60');
    n.name = 'Pinda'; s.onAnyNameInput(hd, n);
    return s._lijstVerzoek(true);
  });
  expect(body).toBeNull();
  expect(await page.evaluate(() => window.__toasts.map((t) => t[1]))).toContain('Kies eerst een ingrediënt voor Pinda.');
});

// Koude blik 7f7b4953d, M1: gram typen, dan naam, bereiding en voorraad, Stap terug, Opslaan. De
// melding zei "opgeslagen" met {wijzigingen: []} en zonder kop: na herladen was alles weg.
test('M1: na Stap terug en Alles terug gaan naam, bereiding en voorraad nog als kop mee', async ({ page }) => {
  const server = { rust: blad('met_grammen', 'gram'), voorbeeld: () => ({ json: blad('met_grammen', 'gram') }) };
  await open(page, 'met_grammen', server);
  await staat(page, (s, hd, rij) => s.onAnyGramInput(hd, rij('Water / H2O'), '400'));
  await staat(page, (s) => { s.recipeName = 'Nieuwe naam'; s.markDirty(); s.addStep(); s.mainSteps()[0].instruction = 'Kneden'; s.markDirty(); s.onVoorraadInput('houdVoorraad', true); });
  await staat(page, (s) => { s.stapTerug(); s.allesTerug(); });
  expect(await staat(page, (s) => [s._lijst.length, s._kop, s.isDirty])).toEqual([0, true, true]);
  await staat(page, (s) => s.saveAll());
  await expect.poll(() => server.opslaan.length).toBe(1);
  expect(server.opslaan[0].wijzigingen).toEqual([]);
  expect(server.opslaan[0].kop).toEqual({
    naam: 'Nieuwe naam', categorie: null,
    bereiding: [{ instruction: 'Kneden', duration_minutes: null, temperature: null }],
    houd_voorraad: true, uitgang: 'verkoop',
  });
});

// Koude blik 7f7b4953d, M4: Water kiezen, "week" aan, dan 200 g. Het scherm toonde weekwater aan,
// bewaard werd het uit.
test('M4: weekwater op een nieuwe regel gaat mee als weekwater op zijn tijdelijke sleutel, ook vóór het getal', async ({ page }) => {
  const server = { rust: blad('met_grammen', 'gram'), voorbeeld: () => ({ json: blad('met_grammen', 'gram') }) };
  await open(page, 'met_grammen', server);
  const r = await staat(page, (s, hd, rij) => {
    s.addRowAny(hd, rij('Zout'));
    const n = hd.ingredients[3];
    n.name = 'Water'; s.onAnyNameInput(hd, n);
    s._koppelRegel(n, { id: 5, name: 'Water', category: 'vocht', allergens: [] });
    s.naamGewijzigd(hd, n);
    s._lijstWeekwater(hd, n);
    s.onAnyGramInput(hd, n, '200');
    const aan = s._lijstVerzoek(false).wijzigingen;
    s._lijstWeekwater(hd, n);
    return [aan, s._lijstVerzoek(false).wijzigingen];
  });
  expect(r[0]).toEqual([
    { veld: 'nieuwe_regel', sleutel: 'nieuw-1', waarde: 200, eenheid: 'g', ingredient: 5 },
    { veld: 'weekwater', sleutel: 'nieuw-1', waarde: 1, eenheid: '' },
  ]);
  expect(r[1]).toEqual([{ veld: 'nieuwe_regel', sleutel: 'nieuw-1', waarde: 200, eenheid: 'g', ingredient: 5 }]);
});

// Koude blik 7f7b4953d, L1: een ongeldig aantal, batch of verlies werd zonder melding genegeerd; het
// vak bleef "2,5" tonen terwijl het recept 42 hield.
test('L1: een ongeldig aantal, batch of verlies geeft een melding en het vak toont weer het recept', async ({ page }) => {
  const server = { rust: blad('met_grammen', 'gram'), voorbeeld: () => ({ json: blad('met_grammen', 'gram') }) };
  await open(page, 'met_grammen', server);
  const voor = await staat(page, (s) => s.quantity);
  await staat(page, (s) => { s.onProdInput('quantity', '2,5'); s.onProdInput('batchG', '0'); s.onProdInput('productionLoss', 'x'); });
  expect(await lijst(page)).toEqual([]);
  expect(await page.evaluate(() => window.__toasts.map((t) => t[1]))).toEqual([
    'Vul een heel aantal van 1 of meer in.',
    'Vul een batchgrootte groter dan 0 in.',
    'Vul een percentage in, of laat het leeg voor de standaard.',
  ]);
  await expect.poll(() => staat(page, (s) => s.quantity)).toBe(voor);
});

// Bakkersproef 10 dec 2026: 30 g op een regel zonder ingrediënt telde op het scherm mee en verdween
// bij opslaan stil.
test('een gewicht op een regel zonder ingrediënt: opslaan weigert met een melding', async ({ page }) => {
  const server = { rust: blad('met_grammen', 'gram'), voorbeeld: () => ({ json: blad('met_grammen', 'gram') }) };
  await open(page, 'met_grammen', server);
  await staat(page, (s, hd, rij) => {
    s.addRowAny(hd, rij('Zout'));
    s.onAnyGramInput(hd, hd.ingredients[3], '30');
    return s.saveAll();
  });
  expect(server.opslaan).toEqual([]);
  expect(await page.evaluate(() => window.__toasts.map((t) => t[1]))).toContain('Er staat een gewicht op een regel zonder ingrediënt. Kies een ingrediënt of haal de regel weg.');
});
