// Browser-unit-tests voor de strakke kop van het recept-detail-scherm
// (static/js/sheets/recipe-detail/kop.js, commitplan recept_versies R3).

const { test, expect } = require('@playwright/test');

const MOD = '/static/js/sheets/recipe-detail/kop.js';

test.beforeEach(async ({ page }) => {
  await page.goto('/static/js/sheets/');
});

// De kop leest de getallen van het rekenblad van de server (R9a): batch, aantal, stuk na bakken,
// afwegen per stuk en de verliesfactor (`rekenbladKop`), zoals de server ze geeft.

// Zondagsbrood (kopie): 817 g na bakken, 15% bakkerij-standaard verlies.
const BROOD = {
  versiesAan: true, recipeId: 396, batchInvoer: false, houdVoorraad: false, uitgang: 'verkoop',
  _stuksgewichtIngevuld: true, rekenbladKop: { deeg: 939.55, aantal: 1, stuk: 817, afwegen: 939.55, factor: 1 / 0.85 }, quantity: '1', productionLoss: '', tenantProductionLoss: '15', bakeLoss: '', tenantBakeLoss: '0',
  lastDetail: { used_in: { recipes: [], products: [] }, linked_products: [{ id: 1 }] },
};

test('kopzin van een brood per stuk', async ({ page }) => {
  const r = await page.evaluate(async ([mod, brood]) => {
    const m = await import(mod);
    const s = Object.assign({ _heeftStuksgewicht: () => true, sideHydration: () => ({ percentage: 67 }) }, m.kopMixin, brood);
    return { zin: s.kopZin() };
  }, [MOD, BROOD]);
  // Besluit productowner 9 dec 2026: alleen het deeg, geen afwegen per stuk of na bakken.
  expect(r.zin).toBe('940 g deeg');
  // De standnamen ("Brood wordt zwaarder" / "Brood blijft 817 g") zijn weg sinds 4 dec 2026.
});

// Besluit 3a (5 dec 2026): per stuk rekent de kop op één stuk, ook bij recept-aantal 40. Er is
// geen kuip meer (PLAN_RECEPT_STUK_OF_BATCH, besluit 1c).
test('kopzin per stuk rekent altijd op één stuk', async ({ page }) => {
  const r = await page.evaluate(async ([mod, brood]) => {
    const m = await import(mod);
    const basis = Object.assign({ _heeftStuksgewicht: () => true, sideHydration: () => null }, m.kopMixin, brood,
      { rekenbladKop: { deeg: 16170.0, aantal: 40, stuk: 350, afwegen: 404.25, factor: 1.155 } });
    const zin = (extra) => Object.assign({}, basis, extra).kopZin();
    return {
      veel: zin({ quantity: '40' }),
      een: zin({ quantity: '1' }),
      getallen: m.kopGetallen(Object.assign({}, basis, { quantity: '40' })),
    };
  }, [MOD, BROOD]);
  // De kop toont het deeg van het recept (productowner 9 dec 2026); de getallen rekenen nog op één stuk.
  expect(r.veel).toBe('16,170 kg deeg');
  expect(r.een).toBe('16,170 kg deeg');
  expect(r.getallen).toMatchObject({ batch: false, aantal: 40, naBakken: 350 });
  expect(r.getallen.kuip).toBeUndefined();
});

test('voordeeg: subrecept zonder product, alleen met de schakelaar aan', async ({ page }) => {
  const r = await page.evaluate(async ([mod, brood]) => {
    const m = await import(mod);
    const detail = { used_in: { recipes: [{ id: 396 }], products: [] }, linked_products: [] };
    const s = Object.assign({ _heeftStuksgewicht: () => true, sideHydration: () => null }, m.kopMixin, brood,
      { rekenbladKop: { deeg: 863.07, aantal: 1, stuk: 750.5, afwegen: 863.07, factor: 1 / 0.85 }, lastDetail: detail });
    return {
      metProduct: m.isVoordeeg(brood.lastDetail),
      scherm: s.isVoordeegScherm(),
      schakelaarUit: Object.assign({}, s, { versiesAan: false }).isVoordeegScherm(),
      metVoorraad: Object.assign({}, s, { lastDetail: Object.assign({}, detail, { houd_voorraad: true }) }).isVoordeegScherm(),
      // In een proef voorraad aanzetten laat het scherm staan tot na opslaan (koude blik R3, punt 3).
      voorraadGetikt: Object.assign({}, s, { houdVoorraad: true }).isVoordeegScherm(),
      zin: s.kopZin(),
    };
  }, [MOD, BROOD]);
  expect(r).toEqual({
    metProduct: false, scherm: true, schakelaarUit: false, metVoorraad: false, voorraadGetikt: true,
    zin: '863 g deeg',
  });
});

test('In gebruik nemen pas na opslaan, en statuspil met bakdagen', async ({ page }) => {
  const r = await page.evaluate(async (mod) => {
    const m = await import(mod);
    document.documentElement.lang = 'nl';
    const proef = { id: 7, status: 'proef', naam: 'meer water' };
    const s = Object.assign({}, m.kopMixin, {
      openVersie: proef, nieuweProefNaam: '', isDirty: false, prodDirty: false, isSaving: false,
      versies: [{ id: 1, status: 'in_gebruik', nummer: 1, in_gebruik_van: '2026-11-03T08:00:00', gebakken: { dagen: 12 } }],
    });
    return {
      schoon: s.kanInGebruikNemen(),
      vuil: Object.assign({}, s, { isDirty: true }).kanInGebruikNemen(),
      nogNietOpgeslagen: Object.assign({}, s, { openVersie: null, nieuweProefNaam: 'x' }).kanInGebruikNemen(),
      geenProef: Object.assign({}, s, { openVersie: null }).kanInGebruikNemen(),
      proefNaam: s.proefInScherm(),
      sinds: s.statusSinds(),
    };
  }, MOD);
  expect(r).toEqual({
    schoon: true, vuil: false, nogNietOpgeslagen: false, geenProef: false,
    proefNaam: 'meer water', sinds: 'in gebruik sinds 3 nov · 12 bakdagen',
  });
});

// Besluit productowner 9 dec 2026: geen "Stuksgewicht nog niet ingevuld" meer; de kop toont het deeg.
test('zonder opgeslagen stuksgewicht toont de kop het deeg', async ({ page }) => {
  const r = await page.evaluate(async ([mod, brood]) => {
    const m = await import(mod);
    const s = Object.assign({ _heeftStuksgewicht: () => false }, m.kopMixin, brood, { _stuksgewichtIngevuld: false });
    return { zin: s.kopZin() };
  }, [MOD, BROOD]);
  expect(r).toEqual({ zin: '940 g deeg' });
});

test('proefkader: titelregel zegt of de proef al opgeslagen is', async ({ page }) => {
  // Wens de productowner 5 dec 2026: in een proef staat het recept in een kader met de naam en de stand.
  const r = await page.evaluate(async (mod) => {
    const m = await import(mod);
    return [
      m.proefKaderZin({ nieuw: true, dirty: true, inGebruik: 2 }),
      m.proefKaderZin({ nieuw: false, dirty: true, inGebruik: 2 }),
      m.proefKaderZin({ nieuw: false, dirty: false, inGebruik: 3 }),
    ];
  }, MOD);
  expect(r).toEqual([
    'nog niet opgeslagen · er wordt nog met v2 gebakken',
    'niet opgeslagen wijzigingen · er wordt nog met v2 gebakken',
    'nog niet in gebruik · er wordt nog met v3 gebakken',
  ]);
});

// Een basisdeeg van een variant is een gewoon recept: stuks en verlies in de kop, geen voordeeg
// (sessie variantregel, 7 dec 2026: Broodje aap als basis van Broodje aap met noten).
test('basisdeeg van een variant is geen voordeeg', async ({ page }) => {
  const r = await page.evaluate(async ([mod, brood]) => {
    const m = await import(mod);
    const detail = (rollen) => ({
      used_in: { recipes: rollen.map((rol, i) => ({ id: 900 + i, rol: rol })), products: [] },
      linked_products: [],
    });
    const s = Object.assign({ _heeftStuksgewicht: () => true, sideHydration: () => null }, m.kopMixin, brood,
      { rekenbladKop: { deeg: 920.0, aantal: 1, stuk: 800, afwegen: 920.0, factor: 1 / 0.85 }, quantity: '1',
        lastDetail: detail(['basisdeeg']) });
    return {
      basis: m.isVoordeeg(detail(['basisdeeg'])),
      ookVoordeeg: m.isVoordeeg(detail(['basisdeeg', 'voorbereiding'])),
      zonderRol: m.isVoordeeg(detail([undefined])),
      scherm: s.isVoordeegScherm(),
    };
  }, [MOD, BROOD]);
  expect(r).toEqual({ basis: false, ookVoordeeg: true, zonderRol: true, scherm: false });
});

// Besluit productowner 9 dec 2026: het receptscherm gaat alleen over het recept. Per stuk met een product
// volgen kop en "Over dit recept" het recept (rekenblad), niet het afweeggewicht van een product.
test('per stuk met product: kop en Over volgen het recept, niet het product', async ({ page }) => {
  const r = await page.evaluate(async ([mod, over, brood]) => {
    const m = await import(mod);
    const o = await import(over);
    const regels = [{ id: 1, naam: 'Krentenbol', afwegen: 1150, gebakken: 1000 }, { id: 2, naam: 'Klein', afwegen: 575, gebakken: 500 }];
    const s = Object.assign({ _heeftStuksgewicht: () => true, sideHydration: () => null, hydratatieTekst: () => '' },
      m.kopMixin, o.overMixin, brood, {
        rekenbladKop: { deeg: 1075.25, aantal: 1, stuk: 935, afwegen: 1075.25, factor: 1 / 0.85 },
        maakSoort: () => 'producten', maakRegels: () => regels,
        maakVerliesStandaard: () => true,
      });
    const kop = s.kopZin();
    const afwegen = s.overFeiten().filter((f) => f[0] === 'Afwegen' || f[0] === 'Na bakken');
    return { kop, afwegen, product: 'metProduct' in m };
  }, [MOD, '/static/js/sheets/recipe-detail/over.js', BROOD]);
  expect(r.kop).toBe('1,075 kg deeg');
  expect(r.afwegen).toEqual([]);
  expect(r.product).toBe(false);
});

// R9a: zonder rekenblad geen kop, en de kop rekent niet zelf (ook niet uit finalWeight of verlies).
test('de kop neemt de getallen van de server over en telt niets zelf uit', async ({ page }) => {
  const r = await page.evaluate(async ([mod, brood]) => {
    const m = await import(mod);
    const basis = Object.assign({ _heeftStuksgewicht: () => true, sideHydration: () => null }, m.kopMixin, brood);
    const metFout = Object.assign({}, basis, { finalWeight: '999', tenantProductionLoss: '50' });
    const batch = Object.assign({}, basis, { batchInvoer: true, quantity: '114',
      rekenbladKop: { deeg: 6820, aantal: 114, stuk: 59.82, afwegen: 59.82, factor: 1 } });
    return {
      zonder: m.kopGetallen(Object.assign({}, basis, { rekenbladKop: null })),
      zinZonder: Object.assign({}, basis, { rekenbladKop: null }).kopZin(),
      metFout: metFout.kopZin(),
      batch: batch.kopZin(),
    };
  }, [MOD, BROOD]);
  expect(r.zonder).toBeNull();
  expect(r.zinZonder).toBe('');
  expect(r.metFout).toBe('940 g deeg');
  // Per batch exact de batch van de server: 6,820 kg, geen 6,819 kg uit een afgerond stuk.
  expect(r.batch).toBe('6,820 kg deeg');
});

// Klikproef 9 dec (recept 24/25): per stuk met een gekoppeld product van 75 g zei de kop "Stuksgewicht
// nog niet ingevuld" en "Over dit recept" toonde alleen hydratatie. Sinds 5a heeft het product het
// gewicht, niet het recept. Besluit productowner 9 dec: het receptscherm gaat over het recept, dus kop en
// "Over" tonen dan het deeg en het verlies, geen productgewicht. Met de echte getter (index.js).
test('per stuk met product zonder stuksgewicht van het recept: kop en Over gaan over het recept', async ({ page }) => {
  const r = await page.evaluate(async ([mod, over, brood]) => {
    const m = await import(mod);
    const o = await import(over);
    const s = Object.assign({ sideHydration: () => null, hydratatieTekst: () => '' }, m.kopMixin, o.overMixin, brood, {
      _heeftStuksgewicht: function () { return !!this._stuksgewichtIngevuld; },
      _stuksgewichtIngevuld: false, quantity: '20', productionLoss: 12, bakeLoss: 0,
      rekenbladKop: { deeg: 1680, aantal: 20, stuk: 75, afwegen: 84, factor: 1 / 0.88 },
      maakSoort: () => 'producten', maakRegels: () => [{ id: 62, naam: 'Bolletje', afwegen: 84, gebakken: 75 }],
      _weergaveProduct: () => null, maakVerliesStandaard: () => false,
    });
    const zonderProduct = Object.assign({}, s, { maakSoort: () => 'geenproduct' });
    return { kop: s.kopZin(), over: s.overFeiten(), zonderProduct: zonderProduct.kopZin() };
  }, [MOD, '/static/js/sheets/recipe-detail/over.js', BROOD]);
  // Sinds 9 dec (productowner) alleen het deeg in de kop; Over houdt deeg en verlies.
  expect(r.kop).toBe('1,680 kg deeg');
  expect(r.over).toEqual([['Deeg', '1680 g'], ['Verlies', '12%']]);
  expect(r.zonderProduct).toBe('1,680 kg deeg');
});

// Klikproef 9 dec (laag): "1,680 kg deeg" in de kop, "Subtotaal 1680 g" en "Meel totaal 1,000 kg".
// Kop en meel volgen de eenheid van het recept, zoals het subtotaal (eenheidStandaard); zonder
// keuze automatisch (vanaf 1000 g in kg), zoals altijd.
test('kop en meel volgen de eenheid van het recept', async ({ page }) => {
  const r = await page.evaluate(async ([mod, brood]) => {
    const m = await import(mod);
    const g = await import('/static/js/sheets/recipe-detail/gevolg.js');
    const basis = Object.assign({ sideHydration: () => null }, m.kopMixin, g.gevolgMixin, brood, {
      _heeftStuksgewicht: () => false, _stuksgewichtIngevuld: false, quantity: '20',
      rekenbladKop: { deeg: 1680, aantal: 20, stuk: 75, afwegen: 84, factor: 1 / 0.88 },
      maakSoort: () => 'producten', _meetStand: () => ({ meel: 1000, hydratatie: null, meelUit: [] }),
    });
    const inGram = Object.assign({}, basis, { eenheidStandaard: () => 'g' });
    const auto = Object.assign({}, basis, { eenheidStandaard: () => '' });
    return {
      gram: [inGram.kopZin(), inGram.meelRegel().meel],
      auto: [auto.kopZin(), auto.meelRegel().meel],
    };
  }, [MOD, BROOD]);
  expect(r.gram).toEqual(['1680 g deeg', '1000 g']);
  expect(r.auto).toEqual(['1,680 kg deeg', '1,000 kg']);
});

// Besluit productowner 9 dec 2026 ("dit gaat toch over recept niet over product"): kop en "Over dit
// recept" tonen alleen het deeg, voor elk recept. Geen afwegen per stuk, na bakken, stuks per
// batch of "Stuksgewicht nog niet ingevuld".
test('kop en Over: alleen het deeg, voor elk soort recept', async ({ page }) => {
  const r = await page.evaluate(async ([mod, brood]) => {
    const m = await import(mod);
    const o = await import('/static/js/sheets/recipe-detail/over.js');
    const maak = (extra) => Object.assign({ _heeftStuksgewicht: () => true, sideHydration: () => null,
      maakSoort: () => 'producten', maakVerliesStandaard: () => true }, m.kopMixin, o.overMixin, brood, extra);
    const soorten = {
      stuk: maak({}),
      zonderStuksgewicht: maak({ _heeftStuksgewicht: () => false, _stuksgewichtIngevuld: false }),
      batch: maak({ batchInvoer: true, quantity: '42', rekenbladKop: { deeg: 2800, aantal: 42, stuk: 58, afwegen: 66.7, factor: 1 / 0.85 } }),
      geenProduct: maak({ maakSoort: () => 'geenproduct' }),
    };
    const uit = {};
    Object.keys(soorten).forEach((k) => { uit[k] = [soorten[k].kopZin(), soorten[k].overFeiten()]; });
    return uit;
  }, [MOD, BROOD]);
  const verlies = ['Verlies', '15% (bakkerij-standaard)'];
  expect(r.stuk).toEqual(['940 g deeg', [['Deeg', '940 g'], verlies]]);
  expect(r.zonderStuksgewicht).toEqual(['940 g deeg', [['Deeg', '940 g'], verlies]]);
  expect(r.batch).toEqual(['2,800 kg deeg', [['Deeg', '2800 g'], verlies]]);
  expect(r.geenProduct).toEqual(['940 g deeg', [['Deeg', '940 g'], verlies]]);
});

// Klikproef 9 dec 2026 (productowner "4a"): Poolish weegt 126 g in Pain de campagne, maar apart geopend
// stond er "Nog geen gewicht". Een voordeeg zonder eigen gewicht noemt zijn gewicht in het brood:
// dat waar de bakker vandaan kwam (?van=), of het enige brood; anders zoals voorheen.
test('voordeeg zonder eigen gewicht: het gewicht in het brood', async ({ page }) => {
  const verzoeken = [];
  await page.route('**/recipes/api/recipes/22/rekenblad/', (route) => {
    verzoeken.push(route.request().url());
    return route.fulfill({ json: { koppels: { 5: 126.4 }, koppel_regels: { '22/5': { gram: 126.4 } } } });
  });
  const r = await page.evaluate(async (mod) => {
    const m = await import(mod);
    const detail = (recepten) => ({ used_in: { recipes: recepten, products: [] }, linked_products: [] });
    const maak = (recepten, van) => Object.assign({
      versiesAan: true, recipeId: 5, batchInvoer: false, rekenbladKop: null, rekenbladBatch: null,
      rekenbladHeeftGewicht: false, lastDetail: detail(recepten),
      terugRecept: function () { return (this.lastDetail.used_in.recipes.filter((x) => x.id === van)[0]) || null; },
    }, m.kopMixin);
    const een = maak([{ id: 22, name: 'Pain de campagne', rol: 'voorbereiding' }], null);
    const voor = een.kopZin();
    await een._laadVoordeegInOuder();
    const twee = maak([{ id: 22, name: 'Pain de campagne', rol: 'voorbereiding' }, { id: 30, name: 'Stokbrood', rol: 'voorbereiding' }], null);
    await twee._laadVoordeegInOuder();
    const vanaf = maak([{ id: 22, name: 'Pain de campagne', rol: 'voorbereiding' }, { id: 30, name: 'Stokbrood', rol: 'voorbereiding' }], 22);
    await vanaf._laadVoordeegInOuder();
    return { voor, een: een.kopZin(), twee: twee.kopZin(), vanaf: vanaf.kopZin() };
  }, MOD);
  expect(r.voor).toBe('Nog geen gewicht');
  expect(r.een).toBe('126 g in Pain de campagne');
  expect(r.twee).toBe('Nog geen gewicht');
  expect(r.vanaf).toBe('126 g in Pain de campagne');
  expect(verzoeken.length).toBe(2);
});
