// Browser-unit-tests voor de weergave-keuze van het receptscherm
// (static/js/sheets/recipe-detail/weergave.js) en het Wijzigen-venster van het blok (maak.js).
// Idee de productowner 6 dec 2026: het recept tonen voor 1x, 10x, 20x, 50x of een eigen aantal. Besluit
// De productowner 9 dec 2026: Nx is N keer het recept, van de server; geen product in de weergave.

const { test, expect } = require('@playwright/test');

const MOD = '/static/js/sheets/recipe-detail/weergave.js';
const MAAK = '/static/js/sheets/recipe-detail/maak.js';
const VELD = '/static/js/sheets/recipe-detail/gewichtveld.js';
const TERUG = '/static/js/sheets/recipe-detail/terug.js';
const GEVOLG = '/static/js/sheets/recipe-detail/gevolg.js';

test.beforeEach(async ({ page }) => {
  await page.goto('/static/js/sheets/');
});

test('leesAantal: hele aantallen van 1 t/m 9999', async ({ page }) => {
  const r = await page.evaluate(async (mod) => {
    const m = await import(mod);
    return ['1', ' 75 ', '0', '10000', '2,5', '', 'x', null].map(m.leesAantal);
  }, MOD);
  expect(r).toEqual([1, 75, null, null, null, null, null, null]);
});

test('"was" en het gevolgkader noemen de gewichten zoals ze er staan', async ({ page }) => {
  const r = await page.evaluate(async ([terug, gevolg]) => {
    const t = await import(terug);
    const g = await import(gevolg);
    const begin = { regels: { a: { naam: 'Water', gram: 14 } } };
    const nu = { regels: { a: { naam: 'Water', gram: 15 } } };
    return {
      was: t.wasVan({ a: 14 }, { uid: 'a', amount_grams: 15 }, 10).tekst,
      exact: t.wasVan({ a: 14 }, { uid: 'a', amount_grams: 15 }, 10).exact,
      // 10,02 naast 10,04 g is op 1x gelijk, op 50x 501 naast 502 g.
      klein1: t.wasVan({ a: 10.02 }, { uid: 'a', amount_grams: 10.04 }),
      klein50: t.wasVan({ a: 10.02 }, { uid: 'a', amount_grams: 10.04 }, 50).tekst,
      zin1: g.regelZinnen(begin, nu),
      zin10: g.regelZinnen(begin, nu, 10),
    };
  }, [TERUG, GEVOLG]);
  expect(r.was).toBe('140 g');
  expect(r.exact).toBe(14);
  expect(r.klein1).toBeNull();
  expect(r.klein50).toBe('501 g');
  expect(r.zin1).toEqual(['Water 14 g → 15 g']);
  expect(r.zin10).toEqual(['Water 140 g → 150 g']);
});

// Klikproef 9 dec 2026 (middel), manager "a": op 37x toonde het veld zout 10,9 g en Gevolg
// "Zout 312 g → 10,7 g": Gevolg rekende de 1x-gram van de server (0,2946 naar buiten als 0,29) maal
// 37. Bij N keer het recept noemt Gevolg het getal van de server bij Nx, zoals het veld.
test('gevolg bij Nx: het getal van de server, niet de 1x-gram maal N', async ({ page }) => {
  const r = await page.evaluate(async (gevolg) => {
    const g = await import(gevolg);
    const kaart = (gram) => [{ id: 'h', ingredients: [{ uid: 'z', name: 'Zout', amount_grams: gram }] }];
    const begin = g.meetKaarten(kaart(8.42), (c, i) => i.amount_grams, 'h', (i) => 311.62, 37);
    const nu = g.meetKaarten(kaart(0.29), (c, i) => i.amount_grams, 'h', (i) => 10.9, 37);
    const zonderToon = g.meetKaarten(kaart(0.29), (c, i) => i.amount_grams, 'h');
    return {
      nx: g.regelZinnen(begin, nu, 37),
      // Een begin op een ander aantal: dan geldt N keer de 1x-gram, zoals voorheen.
      anderAantal: g.regelZinnen(Object.assign({}, begin, { keer: 10 }), nu, 37),
      een: g.regelZinnen(g.meetKaarten(kaart(8.42), (c, i) => i.amount_grams, 'h'), zonderToon, 1),
    };
  }, GEVOLG);
  expect(r.nx).toEqual(['Zout 312 g → 10,9 g']);
  expect(r.anderAantal).toEqual(['Zout 312 g → 10,9 g']);
  expect(r.een).toEqual(['Zout 8,4 g → 0,3 g']);
});

test('venster: bevestigen zet het getal klaar voor Opslaan, een fout getal blijft open', async ({ page }) => {
  const r = await page.evaluate(async (maak) => {
    const m = await import(maak);
    const stappen = [];
    const s = Object.assign({
      recipeId: 1, versiesAan: true, openVersie: { status: 'proef' }, batchInvoer: false, quantity: '1',
      maakGetypt: {}, maakVenster: null, prodDirty: false,
      rekenbladProducten: [{ id: 7, naam: 'Croissant', gewicht: 80, afwegen: 92, gebakken: 80 }],
      isVoordeegScherm: function () { return false; },
      _bewaarStap: function () { stappen.push('stap'); },
      triggerCalculate: function () { stappen.push('reken'); },
      onProdInput: function (veld, waarde) { stappen.push(veld + '=' + waarde); },
    }, m.maakMixin);
    const regel = s.maakRegels()[0];
    s.maakVensterOpen(regel, 0);
    const titel = s.maakVensterTitel();
    const begin = s.maakVenster.waarde;
    s.maakVenster.waarde = 'zwaar';
    const fout = s.maakVensterBevestig();
    const open = !!s.maakVenster && !!s.maakVenster.fout;
    s.maakVenster.waarde = '85';
    const goed = s.maakVensterBevestig();
    // Buiten een proef: geen knop en geen venster.
    s.openVersie = { status: 'in_gebruik' };
    const dicht = s.maakVensterOpen(regel, 0);
    // Per batch: de bovenste regel zonder eigen getal is het recept-aantal.
    s.batchInvoer = true;
    s.rekenbladProducten = [{ id: 7, naam: 'Boterkoek', stuks: 42, stuks_eigen: null, afwegen: 33, gebakken: 29 }];
    s.quantity = '42';
    s.maakVensterOpen(s.maakRegels()[0], 0);
    const batchTitel = s.maakVensterTitel();
    s.maakVenster.waarde = '40';
    s.maakVensterBevestig();
    return { titel, begin, fout, open, goed, getypt: s.maakGetypt, tekst: s.maakGewichtTekst(regel), dicht, batchTitel, stappen, gevolgen: s.maakVensterGevolgen().length };
  }, MAAK);
  expect(r.titel).toBe('Let op: je wijzigt het gewicht van Croissant');
  expect(r.begin).toBe('80');
  expect(r.fout).toBe(false);
  expect(r.open).toBe(true);
  expect(r.goed).toBe(true);
  expect(r.getypt).toEqual({ 7: { weight_grams: 85 } });
  expect(r.tekst).toBe('85 g');
  expect(r.dicht).toBe(false);
  expect(r.batchTitel).toBe('Let op: je wijzigt het aantal stuks per batch van Boterkoek');
  expect(r.stappen).toEqual(['stap', 'reken', 'quantity=40']);
  expect(r.gevolgen).toBe(0);
});

// Besluit productowner 9 dec 2026 (1a, 5a vervalt): per stuk volgt het aantal uit het product; het blok
// vraagt het niet, nieuw of opgeslagen. Alleen een opgeslagen recept per batch zonder product houdt
// "Eén batch geeft N stuks" (zelf ingevuld: dat is de batch van het recept).
test('per stuk vraagt het blok geen aantal, nieuw of opgeslagen; per batch zonder product wel', async ({ page }) => {
  const r = await page.evaluate(async (maak) => {
    const m = await import(maak);
    const s = Object.assign({
      recipeId: null, batchInvoer: false, rekenbladProducten: [], lastDetail: null,
      isVoordeegScherm: function () { return false; },
      isVerbruikBatch: function () { return false; },
    }, m.maakMixin);
    const nieuw = [s.maakAan(), s.maakNieuw(), s.maakSoort(), s.maakAantalAan()];
    s.batchInvoer = true;
    const nieuwPerBatch = s.maakAantalAan();
    s.batchInvoer = false;
    s.recipeId = 5;
    const opgeslagenPerStuk = s.maakAantalAan();
    s.batchInvoer = true;
    const opgeslagenPerBatch = s.maakAantalAan();
    s.batchInvoer = false;
    s.rekenbladProducten = [{ id: 1, naam: 'Croissant', gewicht: 80, afwegen: 92, gebakken: 80 }];
    const metProduct = [s.maakAan(), s.maakNieuw(), s.maakAantalAan()];
    s.rekenbladProducten = [];
    s.batchInvoer = true;
    s.isVerbruikBatch = function () { return true; };
    return { nieuw, nieuwPerBatch, opgeslagenPerStuk, opgeslagenPerBatch, metProduct, verbruik: s.maakAantalAan() };
  }, MAAK);
  expect(r.nieuw).toEqual([true, true, 'geenproduct', false]);
  expect(r.nieuwPerBatch).toBe(false);
  expect(r.opgeslagenPerStuk).toBe(false);
  expect(r.opgeslagenPerBatch).toBe(true);
  expect(r.metProduct).toEqual([true, false, false]);
  expect(r.verbruik).toBe(false);
});

// Besluit productowner 9 dec 2026: het receptscherm gaat alleen over het recept.
test('som: alleen het deeg', async ({ page }) => {
  const r = await page.evaluate(async (mod) => {
    const m = await import(mod);
    return [m.weergaveSom({ deeg: 2800 }), m.weergaveSom({ deeg: 920 }), m.weergaveSom({ deeg: 0 })];
  }, MOD);
  expect(r).toEqual(['2,800 kg deeg', '920 g deeg', '']);
});

// Klikproef 9 dec 2026: bij 1x bleef de som na typen op het oude gewicht (926 g, subtotaal 933 g);
// hij rekende zelf aantal x stuk x verlies. Nu het deeg van het laatste antwoord van de server.
test('som bij 1x volgt het voorbeeld van de server, niet het eigen doel', async ({ page }) => {
  const r = await page.evaluate(async ([mod, maak]) => {
    const w = await import(mod);
    const m = await import(maak);
    const s = Object.assign({
      recipeId: 9, batchInvoer: false, rekenbladBatch: 926,
      isVoordeegScherm: function () { return false; },
      doelGram: function () { return 926; },
    }, m.maakMixin, w.weergaveMixin);
    w.weergaveState(s);
    s.weergaveLaad();
    const voor = s.weergaveSomTekst();
    s.rekenbladBatch = 933;  // het voorbeeld na Water 343 -> 350 g
    return [voor, s.weergaveSomTekst()];
  }, [MOD, MAAK]);
  expect(r).toEqual(['926 g deeg', '933 g deeg']);
});

test('per stuk met producten: opent op 1x, geen productkeuze, Nx vraagt de server N keer het recept', async ({ page }) => {
  const r = await page.evaluate(async ([mod, maak]) => {
    const w = await import(mod);
    const m = await import(maak);
    // Een keuze van vroeger in de browser: geldt niet (het scherm opent altijd op 1x) en wordt opgeruimd.
    const opslag = { 'rd-weergave-9': 'keer:7' };
    Object.defineProperty(window, 'localStorage', { configurable: true, value: {
      getItem: (k) => (k in opslag ? opslag[k] : null), setItem: (k, v) => { opslag[k] = String(v); },
      removeItem: (k) => { delete opslag[k]; },
    } });
    const verzoeken = [];
    const s = Object.assign({
      recipeId: 9, batchInvoer: false, quantity: '20', rekenbladBatch: 1680,
      rekenbladProducten: [
        { id: 7, naam: 'Croissant', gewicht: 80, afwegen: 92, gebakken: 80 },
        { id: 8, naam: 'Mini-croissant', gewicht: 30, afwegen: 35, gebakken: 30 },
      ],
      isVoordeegScherm: function () { return false; },
      doelGram: function () { return 1680; },
      calculateResult: function () { verzoeken.push(this.weergaveVraag()); },
    }, m.maakMixin, w.weergaveMixin);
    w.weergaveState(s);
    s.weergaveLaad();
    const open = [s.weergaveN(), s.weergaveVraag(), s.weergaveEenheid(), s.weergaveSomTekst(), s.weergaveKostLabel(), 'weergaveProducten' in s];
    s.weergaveKies(10);
    // Het antwoord van de server (rekenblad.js zet het): N keer het recept.
    s.rekenbladWeergave = { aantal: 10, gelijk: false, deeg: 16800, meel: 10000, kostprijs: '23.40' };
    const tien = [s.weergaveSomTekst(), s.weergaveKostLabel(), s.weergaveKost('2.34'), s.weergaveMeel(1000), s.weergaveKnopAan(10)];
    s.weergaveLaad();
    return { open, tien, verzoeken, bewaard: s.weergaveN(), opslag };
  }, [MOD, MAAK]);
  expect(r.open).toEqual([1, null, 'keer het recept', '1,680 kg deeg', 'Grondstoffen voor het recept', false]);
  expect(r.tien).toEqual(['16,800 kg deeg', 'Grondstoffen voor 10 keer het recept', 23.4, 10000, true]);
  expect(r.verzoeken).toEqual([{ keer: 10 }]);
  // Opnieuw openen (weergaveLaad): weer 1x, en er wordt niets bewaard.
  expect(r.bewaard).toBe(1);
  expect(r.opslag).toEqual({});
});

test('gewichtsveld bij Nx: toont de server, typen gaat ongedeeld door; buiten de lijst alleen bij 1x', async ({ page }) => {
  const r = await page.evaluate(async ([mod, veld]) => {
    const w = await import(mod);
    const v = await import(veld);
    const meldingen = [];
    window.showToast = (soort, tekst) => meldingen.push(tekst);
    const ing = { uid: 'a', amount_grams: 234.5 };
    const s = Object.assign({ recipeId: 1, batchInvoer: true, rowGrams: function (c, i) { return parseFloat(i.amount_grams); },
      _lijstGewichtKan: function () { return this.kan; }, kan: true }, v.gewichtveldMixin, w.weergaveMixin);
    w.weergaveState(s);
    const een = [s.gramValue(ing), s.gewichtInvoer('250', ing.amount_grams, ing, {})];
    s.rekenbladWeergave = { aantal: 10, gelijk: false, deeg: 0, meel: 0 };
    s._toonOp = { a: 2345 };
    const tien = [s.gramValue(ing), s.rowGramsDisplay(null, ing), s.gewichtInvoer('2,4', ing.amount_grams, ing, {})];
    s.toonGetypt(ing, 2400);
    const getypt = s.gramValue(ing);
    s.kan = false;
    const geweigerd = s.gewichtInvoer('2500', ing.amount_grams, ing, {});
    return { een, tien, getypt, geweigerd, meldingen, opgeslagen: ing.amount_grams };
  }, [MOD, VELD]);
  expect(r.een).toEqual(['235', '250']);
  // Zonder keuze blijft de regel bij 10x in gram, zoals bij 1x (klikproef 9 dec, "3a"); 2,4 in een
  // gramveld van 2345 g is 2,4 kg (het inlezen raadt nog).
  expect(r.tien).toEqual(['2345', '2345', '2400']);
  expect(r.getypt).toBe('2400');
  expect(r.geweigerd).toBeNull();
  expect(r.meldingen).toEqual(['2,4 gelezen als 2,4 kg', 'Dit gewicht wijzig je bij 1x het recept.']);
  expect(r.opgeslagen).toBe(234.5);
});

// Klikproef 9 dec 2026 ("Op xN schakelt een regel zelf naar kg", de productowner "3a"): de eenheid van een
// regel verandert alleen als de bakker op g/kg klikt, nooit vanzelf doordat N het getal groter maakt.
test('eenheid bij Nx: zonder keuze blijft een regel in de eenheid van 1x; een keuze blijft staan', async ({ page }) => {
  const r = await page.evaluate(async ([mod, veld]) => {
    const w = await import(mod);
    const v = await import(veld);
    window.showToast = () => {};
    const water = { uid: 'w', regel_id: 5, amount_grams: 252.7 };
    const zout = { uid: 'z', regel_id: 6, amount_grams: 8.4 };
    const koppel = { uid: 'k', amount_grams: 300, childRef: { cardId: 'c' } };
    const kaart = { id: 'c', linked_recipe_id: 3, type: 'subrecept' };
    const s = Object.assign({ recipeId: 1, batchInvoer: false, keuze: { standaard: '', regels: {} },
      rowGrams: function (c, i) { return parseFloat(i.amount_grams); },
      _koppelRijVan: function () { return koppel; },
      _lijstGewichtKan: function () { return true; },
      eenheidStandaard: function () { return this.keuze.standaard; },
      eenheidVanRij: function (i) { return this.keuze.regels[i.regel_id] || this.keuze.standaard; },
    }, v.gewichtveldMixin, w.weergaveMixin);
    w.weergaveState(s);
    s.rekenbladWeergave = { aantal: 37, gelijk: false, deeg: 0, meel: 0 };
    s._toonOp = { w: 9349.9, z: 310.8, k: 11100 };
    const auto = [s.gramValue(water), s.rowEenheid(null, water), s.gramValue(zout), s.rowEenheid(null, zout),
      s.gewichtInvoer('9348', water.amount_grams, water, null), s.gewichtInvoer('10,9', zout.amount_grams, zout, null),
      s.gramValue(koppel), s.gewichtInvoer('11050', null, null, kaart)];
    s.keuze = { standaard: '', regels: { 5: 'kg' } };
    const gekozen = [s.gramValue(water), s.rowEenheid(null, water), s.rowEenheid(null, zout)];
    s.keuze = { standaard: 'kg', regels: {} };
    const kolom = [s.gramValue(zout), s.rowEenheid(null, zout)];
    return { auto, gekozen, kolom };
  }, [MOD, VELD]);
  expect(r.auto).toEqual(['9350', 'g', '311', 'g', '9348', '10.9', '11100', '11050']);
  expect(r.gekozen).toEqual(['9,350', 'kg', 'g']);
  expect(r.kolom).toEqual(['0,311', 'kg']);
});

test('eigen aantal: toont "35x" zoals de server het toont, een getypte x mag, een knopwaarde maakt het vakje leeg', async ({ page }) => {
  const r = await page.evaluate(async (mod) => {
    const m = await import(mod);
    const s = Object.assign({ recipeId: 1, batchInvoer: false }, m.weergaveMixin, {
      calculateResult: function () { this.rekenbladWeergave = { aantal: this.weergaveN(), gelijk: false }; },
    });
    m.weergaveState(s);
    const veld = { value: '35' };
    const uit = [];
    uit.push([s.weergaveEigen(veld), veld.value, s.weergaveAantal]);
    veld.value = '40x';
    uit.push([s.weergaveEigen(veld), veld.value, s.weergaveAantal]);
    veld.value = '10';
    uit.push([s.weergaveEigen(veld), veld.value, s.weergaveAantal, s.weergaveIsEigen()]);
    veld.value = 'abc';
    uit.push([s.weergaveEigen(veld), veld.value, s.weergaveAantal]);
    return uit;
  }, MOD);
  expect(r).toEqual([[true, '35x', 35], [true, '40x', 40], [true, '', 10, false], [false, '', 10]]);
});

test('kostprijs: label in batches of keer het recept, nooit in stuks', async ({ page }) => {
  const r = await page.evaluate(async (mod) => {
    const m = await import(mod);
    const nieuw = Object.assign({ recipeId: null, batchInvoer: false, quantity: '20' }, m.weergaveMixin);
    m.weergaveState(nieuw);
    return [
      m.kostLabel({ aantal: 1, batch: true }),
      m.kostLabel({ aantal: 10, batch: true }),
      m.kostLabel({ aantal: 1, batch: false }),
      m.kostLabel({ aantal: 3, batch: false }),
      nieuw.weergaveKostLabel(),
    ];
  }, MOD);
  expect(r).toEqual([
    'Grondstoffen voor 1 batch',
    'Grondstoffen voor 10 batches',
    'Grondstoffen voor het recept',
    'Grondstoffen voor 3 keer het recept',
    'Grondstoffen voor het recept',
  ]);
});
