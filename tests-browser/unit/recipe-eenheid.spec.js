// g of kg in het receptscherm (productowner 6 dec 2026, "1c", "2a"): een standaard voor het recept en
// per regel een knopje; komma en punt allebei, een punt met drie cijfers in een grammenvak is een
// duizendtal ("1a"). Pure regels uit schermgram.js en eenheid.js, en de bedrading op het scherm.

const { test, expect } = require('@playwright/test');

const GRAM = '/static/js/sheets/recipe-detail/schermgram.js';
const EENHEID = '/static/js/sheets/recipe-detail/eenheid.js';
const INDEX = '/static/js/sheets/recipe-detail/index.js';
const ALPINE = '/static/vendor/alpinejs-3.14.8.min.js';

test.beforeEach(async ({ page }) => {
  await page.goto('/static/js/sheets/');
});

test('komma, punt en duizendtal', async ({ page }) => {
  const r = await page.evaluate(async (mod) => {
    const m = await import(mod);
    return [
      m.leesDecimaal('2,5', true), m.leesDecimaal('2.5', true), m.leesDecimaal('1.200', true),
      m.leesDecimaal('1.200', false), m.leesDecimaal('1.234,5', true), m.leesDecimaal('1.234,5', false),
      m.leesDecimaal('12.50', true), m.leesDecimaal(' 65 000 ', true),
    ];
  }, GRAM);
  expect(r).toEqual([2.5, 2.5, 1200, 1.2, 1234.5, 1234.5, 12.5, 65000]);
});

test('lezen in een gekozen eenheid: geen raden, "kg" en "g" erachter winnen', async ({ page }) => {
  const r = await page.evaluate(async (mod) => {
    const m = await import(mod);
    const g = (x, nu, e) => { const v = m.leesGewicht(x, nu, e); return v && v.gram; };
    return {
      kgVak: [g('1,5', 500, 'kg'), g('1.200', 500, 'kg'), g('300 g', 500, 'kg')],
      gVak: [g('65000', 1200, 'g'), g('1.200', 5, 'g'), g('2 kg', 5, 'g')],
      auto: [g('1050', 1100, ''), g('1.200', 500, '')],
      fout: [m.leesGewicht('abc', 5, 'g'), m.leesGewicht('-3', 5, 'kg')],
    };
  }, GRAM);
  expect(r.kgVak).toEqual([1500, 1200, 300]);
  expect(r.gVak).toEqual([65000, 1200, 2000]);
  // Automatisch (geen keuze): zoals vroeger, met de vangrail van tien keer.
  expect(r.auto).toEqual([1050, 1200]);
  expect(r.fout).toEqual([null, null]);
});

test('tonen in een gekozen eenheid', async ({ page }) => {
  const r = await page.evaluate(async (mod) => {
    const m = await import(mod);
    return [m.getalIn(65000, 'g'), m.getalIn(540, 'kg'), m.getalIn(1200, ''), m.getalIn(null, 'g'),
      m.eenheidIn(65000, 'g'), m.eenheidIn(540, 'kg'), m.eenheidIn(1200, '')];
  }, GRAM);
  expect(r).toEqual(['65000', '0,540', '1,200', '', 'g', 'kg', 'kg']);
});

test('regels: sleutel op regel-id (R9b1), gelijk aan de standaard valt weg', async ({ page }) => {
  const r = await page.evaluate(async (mod) => {
    const m = await import(mod);
    const e = { standaard: 'kg', regels: {} };
    // K19: twee waterregels met elk een eigen keuze; een nieuwe regel op een tijdelijke sleutel.
    const water1 = { regel_id: 11, uid: 'a', name: 'Water' };
    const water2 = { regel_id: 12, uid: 'b', name: 'Water' };
    const nieuw = { regel_id: null, uid: 'c', name: 'Zout' };
    const zout = m.metRegel(m.metRegel(e, water1, 'g'), nieuw, 'g');
    const terug = m.metRegel(zout, water1, 'kg');
    return {
      zout, terug, nieuw: m.eenhedenUit(null), oud: m.eenhedenUit({ eenheden: { standaard: '', regels: {} } }),
      sleutels: [m.regelsleutel(water1), m.regelsleutel(water2), m.regelsleutel(nieuw), m.regelsleutel(null)],
      naarServer: m.bewaarbareRegels(zout.regels),
    };
  }, EENHEID);
  expect(r.zout).toEqual({ standaard: 'kg', regels: { 11: 'g', 'nieuw-c': 'g' } });
  expect(r.terug).toEqual({ standaard: 'kg', regels: { 'nieuw-c': 'g' } });
  expect(r.sleutels).toEqual(['11', '12', 'nieuw-c', '']);
  expect(r.naarServer).toEqual({ 11: 'g' });
  expect(r.nieuw.standaard).toBe('g');
  expect(r.oud.standaard).toBe('');
});

test('een nieuwe regel houdt zijn g/kg na opslaan: de keuze gaat naar zijn nieuwe regel-id (R9b2)', async ({ page }) => {
  const r = await page.evaluate(async (mod) => {
    const m = await import(mod);
    const voor = [
      { linked_recipe_id: null, ingredients: [
        { uid: 'a', regel_id: 11, ingredient_id: 1, name: 'Bloem' },
        { uid: 'b', regel_id: null, ingredient_id: 5, name: 'Rozijnen' },
        { uid: 'c', regel_id: null, ingredient_id: null, name: ' Nieuw kruid ' },
        { uid: 'd', regel_id: null, ingredient_id: 6, name: 'Noten' },
      ] },
      { linked_recipe_id: 40, ingredients: [{ uid: 'e', regel_id: null, ingredient_id: 5, name: 'Rozijnen' }] },
    ];
    const eenheden = { standaard: 'g', regels: { 11: 'kg', 'nieuw-b': 'kg', 'nieuw-c': 'kg', 'nieuw-e': 'kg' } };
    const onthouden = m.nieuweKeuzes(voor, eenheden);
    const na = [
      { linked_recipe_id: null, ingredients: [
        { regel_id: 11, ingredient_id: 1 }, { regel_id: 30, ingredient_id: 5 },
        { regel_id: 31, ingredient_id: 77, name: 'nieuw kruid' }, { regel_id: 32, ingredient_id: 6 },
      ] },
      { linked_recipe_id: 40, ingredients: [{ regel_id: 41, ingredient_id: 5 }] },
    ];
    return { geen: m.nieuweKeuzes(voor, { standaard: 'g', regels: { 11: 'kg' } }), regels: m.keuzesOpRegelId(onthouden, na) };
  }, EENHEID);
  expect(r.geen).toBe(null);
  // Rozijnen in het hoofddeeg en in het subrecept elk op hun eigen nieuwe regel; het nieuwe kruid
  // (pas bij opslaan een ingrediënt) op zijn naam; Noten had geen eigen keuze.
  // 41 hoort bij subrecept 40 en gaat naar diens /eenheden/, niet naar de ouder (die weigert hem:
  // test_services_recept_eenheid.py; koude blik 9 dec).
  expect(r.regels).toEqual({ 30: 'kg', 31: 'kg', 41: 'kg' });
});

test('op het scherm: standaard kg, regel in g, typen in die eenheid en bewaren', async ({ page }) => {
  const verzonden = [];
  await page.route('**/recipes/api/**', async (route) => {
    const req = route.request();
    if (req.method() === 'POST' && req.url().includes('/eenheden/')) {
      verzonden.push(JSON.parse(req.postData()));
      return route.fulfill({ json: { eenheden: {} } });
    }
    return route.fulfill({ status: 400, json: { error: 'test' } });
  });
  await page.evaluate(async (index) => {
    window.showToast = () => {};
    document.body.innerHTML = '<script id="detail-config" type="application/json">{}</script><div id="root" x-data="recipeDetail"></div>';
    await import(index);
  }, INDEX);
  await page.addScriptTag({ url: ALPINE });
  await expect.poll(() => page.evaluate(() => !!(window.Alpine.$data(document.getElementById('root')) || {}).cards), { timeout: 5000 }).toBe(true);
  const r = await page.evaluate(async () => {
    const s = window.Alpine.$data(document.getElementById('root'));
    const kaart = s.cards.find((c) => c.type === 'hoofddeeg');
    const rij = kaart.ingredients[0];
    rij.name = 'Water';
    rij.regel_id = 41;
    const begin = s.eenheidStandaard();
    s.onAnyGramInput(kaart, rij, s.gewichtInvoer('65000', rij.amount_grams, rij));
    const inGram = [rij.amount_grams, s.gramValue(rij), s.rowEenheid(kaart, rij)];
    s.zetStandaardEenheid('kg');
    const inKg = [s.gramValue(rij), s.rowEenheid(kaart, rij)];
    s.wisselRijEenheid(rij);
    const regelG = [s.gramValue(rij), s.rowEenheid(kaart, rij), JSON.stringify(s.eenheden)];
    s.onAnyGramInput(kaart, rij, s.gewichtInvoer('1.200', rij.amount_grams, rij));
    s.recipeId = 9;
    await s._bewaarEenheden();
    return { begin, inGram, inKg, regelG, naPunt: rij.amount_grams };
  });
  expect(r.begin).toBe('g');
  expect(r.inGram).toEqual([65000, '65000', 'g']);
  expect(r.inKg).toEqual(['65,000', 'kg']);
  expect(r.regelG).toEqual(['65000', 'g', '{"standaard":"kg","regels":{"41":"g"}}']);
  expect(r.naPunt).toBe(1200);
  // Zonder recept-id (nog niet opgeslagen) gaat er niets naar de server; daarna wel.
  expect(verzonden).toEqual([{ standaard: 'kg', regels: { 41: 'g' } }]);
});

test('subrecept: een regel hoort bij zijn eigen recept (koude blik 9 dec)', async ({ page }) => {
  const r = await page.evaluate(async (mod) => {
    const m = await import(mod);
    const detail = {
      eenheden: { standaard: 'kg', regels: { 11: 'g' } },
      components: [{ child_recipe_id: 40, eenheden: { standaard: 'g', regels: { 41: 'kg' } } }],
    };
    const cards = [
      { linked_recipe_id: null, ingredients: [{ regel_id: 11 }, { regel_id: 12 }] },
      { linked_recipe_id: 40, ingredients: [{ regel_id: 41 }] },
    ];
    return {
      uit: m.eenhedenUit(detail),
      kind: m.kindStandaarden(detail),
      // 99: een weggehaalde regel staat op geen kaart en gaat nergens heen.
      per: m.regelsPerRecept(cards, { 11: 'g', 41: 'kg', 99: 'kg', 'nieuw-a': 'g' }, 9),
    };
  }, EENHEID);
  expect(r.uit).toEqual({ standaard: 'kg', regels: { 11: 'g', 41: 'kg' } });
  expect(r.kind).toEqual({ 40: 'g' });
  expect(r.per).toEqual({ 9: { 11: 'g' }, 40: { 41: 'kg' } });
});

test('op het scherm: subreceptregel naar het subrecept, 400 meldt en stuurt de sleutel niet meer', async ({ page }) => {
  const verzonden = [];
  let weiger = false;
  await page.route('**/recipes/api/**', async (route) => {
    const req = route.request();
    if (req.method() === 'POST' && req.url().includes('/eenheden/')) {
      const body = JSON.parse(req.postData());
      verzonden.push({ url: req.url().replace(/^.*\/recipes\/api\/recipes\//, ''), body });
      if (weiger) return route.fulfill({ status: 400, json: { error: 'Kies gram of kilo.' } });
      return route.fulfill({ json: { eenheden: { standaard: body.standaard, regels: body.regels } } });
    }
    return route.fulfill({ status: 400, json: { error: 'test' } });
  });
  await page.evaluate(async (index) => {
    window.showToast = () => {};
    document.body.innerHTML = '<script id="detail-config" type="application/json">{}</script><div id="root" x-data="recipeDetail"></div>';
    await import(index);
  }, INDEX);
  await page.addScriptTag({ url: ALPINE });
  await expect.poll(() => page.evaluate(() => !!(window.Alpine.$data(document.getElementById('root')) || {}).cards), { timeout: 5000 }).toBe(true);
  const r = await page.evaluate(async () => {
    const s = window.Alpine.$data(document.getElementById('root'));
    s.recipeId = 9;
    s._laadEenheden({
      eenheden: { standaard: 'g', regels: {} },
      components: [{ child_recipe_id: 40, eenheden: { standaard: 'kg', regels: {} } }],
    });
    const eigen = s.cards.find((c) => c.type === 'hoofddeeg');
    eigen.ingredients[0].regel_id = 11;
    eigen.ingredients[0].name = 'Bloem';
    eigen.ingredients[0].amount_grams = 500;
    const kind = { linked_recipe_id: 40, type: 'voorbereiding', ingredients: [{ regel_id: 41, name: 'Gist', amount_grams: 10 }] };
    s.cards.push(kind);
    const gist = s.cards[s.cards.length - 1].ingredients[0];
    s.wisselRijEenheid(gist);
    await new Promise((ok) => setTimeout(ok, 50));
    const naKind = JSON.stringify(s.eenheden);
    // Een foute sleutel in de eigen regels (zoals een oude stand): de server weigert.
    s.eenheden = { standaard: 'g', regels: Object.assign({}, s.eenheden.regels, { 11: 'kg' }) };
    return { naKind };
  });
  // Gist (standaard van het scherm g) wordt kg en gaat met de standaard van het subrecept naar 40.
  expect(verzonden).toEqual([{ url: '40/eenheden/', body: { standaard: 'kg', regels: { 41: 'kg' } } }]);
  expect(JSON.parse(r.naKind)).toEqual({ standaard: 'g', regels: { 41: 'kg' } });
  weiger = true;
  const na = await page.evaluate(async () => {
    const s = window.Alpine.$data(document.getElementById('root'));
    const toasts = [];
    window.showToast = (soort, tekst) => toasts.push([soort, tekst]);
    await s._bewaarEenheden();
    return { regels: JSON.stringify(s.eenheden.regels), toasts };
  });
  // De ouder kreeg alleen zijn eigen regel; na de weigering valt die keuze terug op wat de server
  // kent (niets), de subreceptregel blijft staan.
  expect(verzonden[1]).toEqual({ url: '9/eenheden/', body: { standaard: 'g', regels: { 11: 'kg' } } });
  expect(JSON.parse(na.regels)).toEqual({ 41: 'kg' });
  expect(na.toasts[0]).toEqual(['error', 'Kies gram of kilo.']);
});

// Eindproef 9 dec 2026 (productowner "1a"): zout 0,3 g in kg werd "0,000 kg". Een kleine hoeveelheid blijft
// zichtbaar: 0,3 g = 0,0003 kg, 8,4 g = 0,0084 kg; vanaf 20 g zoals altijd op drie decimalen.
test('kleine hoeveelheden in kg blijven zichtbaar', async ({ page }) => {
  const r = await page.evaluate(async (mod) => {
    const m = await import(mod);
    return [0.3, 8.4, 10.9, 10, 19.95, 312, 4000, 1234.5].map((g) => m.getalIn(g, 'kg'));
  }, GRAM);
  expect(r).toEqual(['0,0003', '0,0084', '0,0109', '0,010', '0,020', '0,312', '4,000', '1,235']);
});

// Eindproef 9 dec 2026 (productowner "1a"): een g/kg-klik in een proef geldt alleen voor die proef. In een
// opgeslagen proef gaat hij naar die proef (met de regels van de subrecepten en de negatieve sleutel
// van een regel die alleen in de proef staat); in een nieuwe proef die nog niet bestaat gaat er
// niets naar de server tot de proef er is. Zonder receptversies zoals altijd naar het recept.
test('g/kg in een proef: naar die proef, in een nieuwe proef pas na het maken', async ({ page }) => {
  const verzonden = [];
  await page.route('**/recipes/api/**', async (route) => {
    const req = route.request();
    verzonden.push([new URL(req.url()).pathname, JSON.parse(req.postData() || '{}')]);
    return route.fulfill({ json: { eenheden: {} } });
  });
  const r = await page.evaluate(async (mod) => {
    const m = await import(mod);
    window.showToast = () => {};
    const eigen = { regel_id: 41, name: 'Zout', uid: 'a' };
    const alleenProef = { regel_id: -2, name: 'Rozijnen', uid: 'b' };
    const kind = { regel_id: 77, name: 'Desemwater', uid: 'c' };
    const maak = (extra) => Object.assign({
      recipeId: 9, versiesAan: true, eenheden: { standaard: '', regels: {} }, _kindStandaard: { 3: '' },
      cards: [{ id: 'h', ingredients: [eigen, alleenProef] }, { id: 'k', linked_recipe_id: 3, ingredients: [kind] }],
    }, m.eenheidMixin, extra);
    const proef = maak({ openVersie: { id: 5, status: 'proef' } });
    proef.wisselRijEenheid(eigen);
    proef.wisselRijEenheid(alleenProef);
    proef.wisselRijEenheid(kind);
    await new Promise((klaar) => setTimeout(klaar, 300));
    const nieuw = maak({ openVersie: null });
    nieuw.wisselRijEenheid(eigen);
    await new Promise((klaar) => setTimeout(klaar, 300));
    nieuw.openVersie = { id: 6, status: 'proef' };
    await nieuw._bewaarEenheden();
    const live = maak({ versiesAan: false, openVersie: null });
    live.wisselRijEenheid(eigen);
    await new Promise((klaar) => setTimeout(klaar, 300));
    return nieuw.eenheden.regels;
  }, EENHEID);
  // In de nieuwe proef bleef de keuze in het scherm staan tot de proef er was.
  expect(r).toEqual({ 41: 'kg' });
  expect(verzonden).toEqual([
    ['/recipes/api/recipes/9/eenheden/', { versie: 5, standaard: '', regels: { 41: 'kg' } }],
    ['/recipes/api/recipes/9/eenheden/', { versie: 5, standaard: '', regels: { 41: 'kg', '-2': 'kg' } }],
    ['/recipes/api/recipes/9/eenheden/', { versie: 5, standaard: '', regels: { 41: 'kg', '-2': 'kg', 77: 'kg' } }],
    ['/recipes/api/recipes/9/eenheden/', { versie: 6, standaard: '', regels: { 41: 'kg' } }],
    ['/recipes/api/recipes/9/eenheden/', { standaard: '', regels: { 41: 'kg' } }],
  ]);
});
