// Browser-unit-tests voor het blok "Wat maak je per keer" (static/js/sheets/recipe-detail/maak.js),
// PLAN_RECEPT_STUK_OF_BATCH deel B. De getallen komen van het rekenblad; hier alleen regels en zinnen.

const { test, expect } = require('@playwright/test');

const MOD = '/static/js/sheets/recipe-detail/maak.js';

test.beforeEach(async ({ page }) => {
  await page.goto('/static/js/sheets/');
});

const PRODUCTEN = [
  { id: 1, naam: 'Boterkoek', variant_van: null, stuks: 42, stuks_eigen: null, gewicht: 143, afwegen: 33.33, gebakken: 28.99 },
  { id: 2, naam: 'Boterkoek rond', variant_van: 1, stuks: 4, stuks_eigen: 4, gewicht: null, afwegen: 350, gebakken: 304.35 },
];

test('regels: de getallen van de server, variant en klein stuk gemarkeerd', async ({ page }) => {
  const r = await page.evaluate(async ([mod, producten]) => {
    const m = await import(mod);
    return m.maakRegels(producten.concat([{ id: 3, naam: 'Kruimel', stuks: 1000, afwegen: 1.4, gebakken: 1.2 }]));
  }, [MOD, PRODUCTEN]);
  expect(r.map((x) => [x.naam, x.variant, x.stuks, x.klein])).toEqual([
    ['Boterkoek', false, 42, false],
    ['Boterkoek rond', true, 4, false],
    ['Kruimel', false, 1000, true],
  ]);
  expect(r[1].afwegen).toBe(350);
});

test('uitleg per batch: kop, een regel per product en een slotregel', async ({ page }) => {
  const r = await page.evaluate(async ([mod, producten]) => {
    const m = await import(mod);
    const regels = m.maakRegels(producten);
    return [
      m.maakUitleg({ perBatch: true, kg: '1,40', regels }),
      m.maakUitleg({ perBatch: true, kg: '1,40', regels: regels.slice(0, 1) }),
      m.maakUitleg({ perBatch: true, kg: '', regels }),
      m.maakUitleg({ perBatch: false, kg: '1,40', regels }),
    ];
  }, [MOD, PRODUCTEN]);
  expect(r[0]).toEqual({
    kop: 'Eén batch is 1,40 kg deeg',
    regels: ['42 x Boterkoek van 33 g', 'óf 4 x Boterkoek rond van 350 g'],
    slot: 'Meer besteld dan er in één batch gaan? Dan maakt de productie een batch extra: 43 x Boterkoek = 2 batches.',
    letop: '',
  });
  expect(r[1].regels).toEqual(['42 x Boterkoek van 33 g']);
  expect(r[2]).toBeNull();
  expect(r[3]).toBeNull();
});

test('uitleg per batch waarschuwt bij een stuk onder 5 g', async ({ page }) => {
  const r = await page.evaluate(async (mod) => {
    const m = await import(mod);
    return m.maakUitleg({ perBatch: true, kg: '0,08', regels: m.maakRegels([{ id: 1, naam: 'Koek', stuks: 100, afwegen: 0.8, gebakken: 0.7 }]) });
  }, MOD);
  expect(r.letop).toContain('minder dan 5 g');
});

test('uitleg per stuk: een kop en twee korte regels', async ({ page }) => {
  const r = await page.evaluate(async (mod) => {
    const m = await import(mod);
    return [m.perStukUitleg(), m.maakMixin.maakPerStukUitleg()];
  }, MOD);
  expect(r[0]).toEqual({
    kop: 'Geen vaste hoeveelheid deeg',
    regels: ['Je maakt zoveel als er besteld is.', 'Elk stuk blijft even zwaar.'],
    slot: '', letop: '',
  });
  expect(r[1]).toEqual(r[0]);
});


test('getypte stuks: heel getal van 1 of meer, leeg = het aantal van het recept', async ({ page }) => {
  const r = await page.evaluate(async (mod) => {
    const m = await import(mod);
    return ['42', ' 4 ', '', '0', '4,5', 'veel', '-3'].map(m.leesStuks);
  }, MOD);
  expect(r).toEqual([
    { leeg: false, stuks: 42 }, { leeg: false, stuks: 4 }, { leeg: true, stuks: null }, null, null, null, null,
  ]);
});

test('getypt gewicht per stuk: hele grammen van 1 of meer, anders niets', async ({ page }) => {
  const r = await page.evaluate(async (mod) => {
    const m = await import(mod);
    return ['80', ' 35 ', '', '0', '92,5', 'zwaar', '-3', '100001'].map(m.leesGram);
  }, MOD);
  expect(r).toEqual([80, 35, null, null, null, null, null, null]);
});

test('per stuk: gewicht alleen invulbaar in een proef; zonder versies via het productscherm', async ({ page }) => {
  const r = await page.evaluate(async (mod) => {
    const m = await import(mod);
    const basis = Object.assign({}, m.maakMixin, {
      recipeId: 6, batchInvoer: false, openVersie: null, nieuweProefNaam: '',
      isVoordeegScherm: () => false,
      rekenbladProducten: [{ id: 1, naam: 'Croissant', gewicht: 80, gebakken: 80, afwegen: 92 }],
    });
    const proef = Object.assign({}, basis, { versiesAan: true, openVersie: { id: 9, status: 'proef' } });
    const gepland = Object.assign({}, basis, { versiesAan: true, openVersie: { id: 8, status: 'gepland' } });
    const batch = Object.assign({}, basis, { batchInvoer: true });
    return {
      open: basis.maakGewichtOpen(), proefOpen: proef.maakGewichtOpen(),
      geplandOpen: gepland.maakGewichtOpen(), batchOpen: batch.maakGewichtOpen(),
    };
  }, MOD);
  expect(r).toEqual({ open: false, proefOpen: true, geplandOpen: false, batchOpen: false });
});

test('per batch: de bovenste regel zonder eigen stuks is het recept-aantal (stap 9)', async ({ page }) => {
  const r = await page.evaluate(async ([mod, producten]) => {
    const m = await import(mod);
    const s = Object.assign({}, m.maakMixin, {
      recipeId: 5, batchInvoer: true, isVoordeegScherm: () => false,
      rekenbladProducten: producten,
    });
    const allesEigen = Object.assign({}, s, {
      rekenbladProducten: producten.map((p) => Object.assign({}, p, { stuks_eigen: 4 })),
    });
    return {
      batch: [s.maakIsRecept(0), s.maakIsRecept(1)],
      perStuk: Object.assign({}, s, { batchInvoer: false }).maakIsRecept(0),
      allesEigen: [allesEigen.maakIsRecept(0), allesEigen.maakIsRecept(1)],
    };
  }, [MOD, PRODUCTEN]);
  expect(r).toEqual({ batch: [true, false], perStuk: false, allesEigen: [false, false] });
});

test('per batch: een product dat per stuk rekent is nooit het recept-aantal (koude blik 5 dec)', async ({ page }) => {
  const r = await page.evaluate(async (mod) => {
    const m = await import(mod);
    // Kokosmakroon: twee producten zonder eigen aantal rekenen per stuk, zoals het werkvel.
    const producten = [
      { id: 1, naam: 'Kokos klein', variant_van: null, stuks: null, stuks_eigen: null, gewicht: 12, afwegen: 12, gebakken: 12, per_stuk: true },
      { id: 2, naam: 'Kokos groot', variant_van: null, stuks: 8, stuks_eigen: 8, gewicht: 102, afwegen: 852.5, gebakken: 852.5, per_stuk: false },
    ];
    const s = Object.assign({}, m.maakMixin, {
      recipeId: 5, batchInvoer: true, isVoordeegScherm: () => false,
      rekenbladProducten: producten,
    });
    return {
      perStuk: m.maakRegels(producten).map((x) => x.perStuk),
      recept: [s.maakIsRecept(0), s.maakIsRecept(1)],
      zin: JSON.stringify(m.maakUitleg({ perBatch: true, kg: '6,82', regels: m.maakRegels(producten) })).includes('Kokos klein'),
    };
  }, MOD);
  expect(r).toEqual({ perStuk: [true, false], recept: [false, false], zin: false });
});

// Klikproef de productowner 6 dec 2026: bij Bekijken een rustig overzicht, de vraag alleen bij wijzigen.
test('overzicht per batch: kuip en stuks in één regel, een tweede product met óf', async ({ page }) => {
  const r = await page.evaluate(async ([mod, producten]) => {
    const m = await import(mod);
    const regels = m.maakRegels(producten);
    return [
      m.maakOverzicht({ perBatch: true, kg: '1,40', regels: regels.slice(0, 1) }),
      m.maakOverzicht({ perBatch: true, kg: '1,40', regels }),
      m.maakOverzicht({ perBatch: true, kg: '', regels: regels.slice(0, 1) }),
    ];
  }, [MOD, PRODUCTEN]);
  expect(r[0]).toEqual(['1,40 kg deeg: 42 x Boterkoek van 33 g']);
  expect(r[1]).toEqual(['1,40 kg deeg: 42 x Boterkoek van 33 g', 'óf 4 x Boterkoek rond van 350 g']);
  expect(r[2]).toEqual(['Nog geen deeg per batch ingevuld', '42 x Boterkoek van 33 g']);
});

test('overzicht per stuk: elk product een regel met zijn gewicht; per batch zonder eigen aantal: per stuk', async ({ page }) => {
  const r = await page.evaluate(async (mod) => {
    const m = await import(mod);
    return [
      m.maakStukLijst(m.maakRegels([
        { id: 1, naam: 'Croissant', gebakken: 80 }, { id: 2, naam: 'Mini-croissant', gebakken: 30 }])),
      m.maakOverzicht({ perBatch: true, kg: '6,82', regels: m.maakRegels([
        { id: 1, naam: 'Kokos klein', stuks: null, gebakken: 12, afwegen: 12, per_stuk: true },
        { id: 2, naam: 'Kokos groot', stuks: 8, stuks_eigen: 8, gebakken: 852.5, afwegen: 852.5 }]) }),
    ];
  }, MOD);
  // De productowner 7 dec 2026: elk product een eigen regel, naam en gewicht apart (geen zin met komma's).
  expect(r[0]).toEqual([['Croissant', '80 g'], ['Mini-croissant', '30 g']]);
  expect(r[1]).toEqual(['6,82 kg deeg: 8 x Kokos groot van 853 g', 'Kokos klein: per stuk, 12 g']);
});

// De productowner 9 dec 2026: verkoopgewicht, verlies en afweeggewicht naast elkaar, alle drie van de server.
test('verkoop, verlies en afwegen naast elkaar, per stuk en per batch', async ({ page }) => {
  const r = await page.evaluate(async (mod) => {
    const m = await import(mod);
    return [
      m.maakStukLijst(m.maakRegels([
        { id: 1, naam: 'Baguette de seigle', gebakken: 600, afwegen: 690, verlies_pct: 15 },
        { id: 2, naam: 'Zonder gewicht', gebakken: null, afwegen: null, verlies_pct: 15 }])),
      m.maakOverzicht({ perBatch: true, kg: '1,40', regels: m.maakRegels([
        { id: 3, naam: 'Boterkoek', stuks: 42, stuks_eigen: 42, gebakken: 30.3, afwegen: 33.3, verlies_pct: 10 },
        { id: 4, naam: 'Kokos klein', stuks: null, gebakken: 12, afwegen: 13.2, verlies_pct: 10, per_stuk: true }]) }),
    ];
  }, MOD);
  expect(r[0]).toEqual([
    ['Baguette de seigle', 'verkoop 600 g · verlies 15 % · afwegen 690 g'],
    ['Zonder gewicht', '-'],
  ]);
  expect(r[1]).toEqual([
    '1,40 kg deeg: 42 x Boterkoek: verkoop 30 g · verlies 10 % · afwegen 33 g',
    'Kokos klein: per stuk, verkoop 12 g · verlies 10 % · afwegen 13,2 g',
  ]);
});

test('vraag en uitleg alleen bij wijzigen; stuks in een proef open', async ({ page }) => {
  const r = await page.evaluate(async ([mod, producten]) => {
    const m = await import(mod);
    const lees = { inLeesStand: () => true };
    const proef = { inLeesStand: () => false };
    const basis = Object.assign({}, m.maakMixin, {
      recipeId: 5, batchInvoer: true, isVoordeegScherm: () => false,
      versiesAan: true, openVersie: { id: 9, status: 'proef' }, nieuweProefNaam: '',
    });
    const een = Object.assign({}, basis, proef, { rekenbladProducten: producten.slice(0, 1) });
    const twee = Object.assign({}, basis, proef, { rekenbladProducten: producten });
    return {
      wizardLees: Object.assign({}, basis, lees).maakWizard(),
      wizardProef: een.maakWizard(),
      openEen: een.maakStuksOpen(),
      openTwee: twee.maakStuksOpen(),
    };
  }, [MOD, PRODUCTEN]);
  expect(r).toEqual({ wizardLees: false, wizardProef: true, openEen: true, openTwee: true });
});

// Besluit productowner 6 dec 2026: stuks en gewicht gaan mee met de receptversie (B+C stap 3).
test('in een proef: getypte stuks gaan mee met Opslaan, geen eigen POST', async ({ page }) => {
  const r = await page.evaluate(async ([mod, producten]) => {
    const m = await import(mod);
    let berekend = 0;
    const s = Object.assign({}, m.maakMixin, {
      recipeId: 5, batchInvoer: true, versiesAan: true, openVersie: { id: 9, status: 'proef' },
      nieuweProefNaam: '', maakGetypt: {}, prodDirty: false,
      isVoordeegScherm: () => false, _bewaarStap: () => {},
      triggerCalculate: () => { berekend += 1; },
      rekenbladProducten: producten,
    });
    const regel = s.maakRegels()[1];
    const veld = { value: '5' };
    const gelukt = await s.maakStuksGewijzigd(regel, veld);
    const zelfde = await s.maakStuksGewijzigd(regel, { value: '5' });
    return {
      gelukt, zelfde, berekend, dirty: s.prodDirty, waarde: s.maakStuksWaarde(regel),
      body: s.maakProductenBody(),
    };
  }, [MOD, PRODUCTEN]);
  expect(r).toEqual({
    gelukt: true, zelfde: false, berekend: 1, dirty: true, waarde: 5,
    body: [{ product_id: 2, stuks_per_batch: 5 }],
  });
});

test('was-tekst alleen bij een ander getal dan in de versie in gebruik', async ({ page }) => {
  const r = await page.evaluate(async (mod) => {
    const m = await import(mod);
    const ig = { nummer: 1, stuks_per_batch: 42, weight_grams: 80 };
    return [
      m.wasTekst(ig, 'stuks_per_batch', 40),
      m.wasTekst(ig, 'stuks_per_batch', 42),
      m.wasTekst(ig, 'weight_grams', 85),
      m.wasTekst({ nummer: 2, stuks_per_batch: null }, 'stuks_per_batch', 40),
      m.wasTekst(null, 'stuks_per_batch', 40),
    ];
  }, MOD);
  expect(r).toEqual(['was 42 in v1', '', 'was 80 g in v1', 'was standaard in v2', '']);
});

test('gaat in op: datum, versie en de productwijzigingen in één regel', async ({ page }) => {
  const r = await page.evaluate(async ([mod, versiesMod]) => {
    const m = await import(mod);
    const v = await import(versiesMod);
    const w = [
      { soort: 'product', naam: 'Boterkoek', veld: 'stuks_per_batch', oud: 42, nieuw: 40 },
      { soort: 'product', naam: 'Croissant', veld: 'weight_grams', oud: 80, nieuw: 85 },
    ];
    return [m.gaatInOpTekst('9 dec', 3, w.map(v.wijzigingZin)), m.gaatInOpTekst('9 dec', 3, [])];
  }, [MOD, '/static/js/sheets/recipe-detail/versies.js']);
  expect(r).toEqual([
    'Gaat in op 9 dec (v3): Boterkoek 42 → 40 per batch, Croissant 80 g → 85 g per stuk',
    'Gaat in op 9 dec (v3)',
  ]);
});

test('zonder receptversies verwijst het blok naar het productscherm', async ({ page }) => {
  const r = await page.evaluate(async ([mod, producten]) => {
    const m = await import(mod);
    const s = Object.assign({}, m.maakMixin, {
      recipeId: 5, batchInvoer: true, versiesAan: false, openVersie: null, nieuweProefNaam: '',
      isVoordeegScherm: () => false,
      rekenbladProducten: producten,
    });
    const veld = { value: '7' };
    const gelukt = await s.maakStuksGewijzigd(s.maakRegels()[1], veld);
    return { naar: s.maakNaarProduct(), open: s.maakStuksOpen(), gelukt, terug: veld.value };
  }, [MOD, PRODUCTEN]);
  expect(r).toEqual({ naar: true, open: false, gelukt: false, terug: 4 });
});

// Koude blik 6 dec 2026, middel 1: een product dat per stuk rekent onder een recept per batch
// (Kokosmakroon) krijgt in de proef een eigen knop voor zijn gewicht.
test('per batch: één venster met stuks en gewicht bij een product dat per stuk rekent, alleen in een proef', async ({ page }) => {
  const r = await page.evaluate(async ([mod]) => {
    const m = await import(mod);
    const producten = [
      { id: 1, naam: 'Boterkoek', stuks: 42, stuks_eigen: 42, per_stuk: false, gewicht: 33, afwegen: 33, gebakken: 33 },
      { id: 2, naam: 'Makroon', stuks: null, stuks_eigen: null, per_stuk: true, gewicht: 20, afwegen: 20, gebakken: 20,
        in_gebruik: { nummer: 1, weight_grams: 20, stuks_per_batch: null } },
    ];
    const s = Object.assign({}, m.maakMixin, {
      recipeId: 5, batchInvoer: true, versiesAan: true, openVersie: { status: 'proef' }, nieuweProefNaam: '',
      isVoordeegScherm: () => false, _bewaarStap: () => {}, triggerCalculate: () => {},
      rekenbladProducten: producten, maakGetypt: {}, maakVenster: null, prodDirty: false,
    });
    const [koek, makroon] = s.maakRegels();
    const uit = { koek: s.maakKanGewicht(koek), makroon: s.maakKanGewicht(makroon) };
    // Eén knop Wijzigen: het venster heeft de stuks (leeg) en het gewicht samen.
    s.maakVensterOpen(makroon, 1);
    uit.veld = s.maakVenster.veld;
    uit.open = [s.maakVenster.waarde, s.maakVenster.gewicht, s.maakVensterGewichtVolgt(), s.maakVensterTitel()];
    s.maakVenster.gewicht = 'x';
    uit.fout = [s.maakVensterBevestig(), s.maakVenster.fout];
    s.maakVenster.gewicht = '22';
    s.maakVensterBevestig();
    uit.body = s.maakProductenBody();
    uit.tekst = s.maakGebakkenTekst(makroon);
    uit.was = s.maakWasGewicht(makroon);
    // Met een getypt eigen aantal volgt het gewicht uit het deeg: het vak gaat dicht en het
    // getypte gewicht vervalt.
    s.maakVensterOpen(makroon, 1);
    s.maakVenster.waarde = '60';
    uit.volgt = [s.maakVensterGewichtVolgt(), s.maakVensterStuksHint()];
    s.maakVensterBevestig();
    uit.naStuks = { kan: s.maakKanGewicht(makroon), body: s.maakProductenBody() };
    // Het product met een eigen aantal houdt het gewone venster met alleen de stuks.
    s.maakVensterOpen(koek, 0);
    uit.koekVeld = s.maakVenster.veld;
    s.openVersie = { status: 'in_gebruik' };
    s.maakGetypt = {};
    uit.bekijken = s.maakKanGewicht(makroon);
    return uit;
  }, [MOD]);
  expect(r).toEqual({
    koek: false, makroon: true, veld: 'beide',
    open: ['', '20', false, 'Let op: je wijzigt Makroon'],
    fout: [false, 'Typ het gewicht in hele grammen.'],
    body: [{ product_id: 2, weight_grams: 22 }],
    tekst: '22 g', was: 'was 20 g in v1',
    volgt: [true, 'Met een aantal volgt het gewicht uit het deeg.'],
    naStuks: { kan: false, body: [{ product_id: 2, stuks_per_batch: 60 }] },
    koekVeld: 'stuks_per_batch',
    bekijken: false,
  });
});

// De productowner 6 dec 2026: een gekoppeld product heeft een gewicht, dus ook een aantal. Onder Stuks staat
// bij een product dat per stuk rekent wat er uit één batch gaat (van de server), licht gedrukt.
test('per batch: product per stuk toont het uitgerekende aantal uit één batch', async ({ page }) => {
  const r = await page.evaluate(async ([mod]) => {
    const m = await import(mod);
    const producten = [
      { id: 1, naam: 'Masteluin', stuks: null, stuks_eigen: null, per_stuk: true, uit_batch: 10, gewicht: 1050, afwegen: 1208, gebakken: 1050 },
      { id: 2, naam: 'Te zwaar', stuks: null, stuks_eigen: null, per_stuk: true, uit_batch: null, gewicht: 99000, afwegen: 99000, gebakken: 99000 },
      { id: 3, naam: 'Rond', stuks: 4, stuks_eigen: 4, per_stuk: false, uit_batch: null, gewicht: 350, afwegen: 350, gebakken: 304 },
    ];
    const s = Object.assign({}, m.maakMixin, {
      recipeId: 5, batchInvoer: true, versiesAan: true, openVersie: { status: 'proef' }, nieuweProefNaam: '', quantity: 10,
      isVoordeegScherm: () => false, _bewaarStap: () => {}, triggerCalculate: () => {},
      rekenbladProducten: producten, maakGetypt: {}, maakVenster: null, prodDirty: false,
    });
    const regels = s.maakRegels();
    const uit = regels.map((regel, i) => [s.maakStuksTekst(regel, i), s.maakStuksVolgt(regel, i)]);
    uit.push(s.maakStuksKolom());
    s._maakInProef(regels[0], 'stuks_per_batch', 12);
    uit.push([s.maakStuksTekst(regels[0], 0), s.maakStuksVolgt(regels[0], 0)]);
    return uit;
  }, [MOD]);
  // Per batch blijft het: daar is "uit één batch" wat de bakker ziet (productowner 6 dec 2026).
  expect(r).toEqual([['10 uit één batch', true], ['-', false], ['4', false], true, ['12', false]]);
});

// Klikproef 11 dec 2026, punt 8: het overzicht "Wat maak je per keer" noemde KG Busbrood B "per
// stuk", de tabel in de proef alleen "106 uit één batch". Nu staat "per stuk" ook in de tabel,
// bij Bekijken en in de proef, en niet bij een product met een eigen aantal of een getypt aantal.
test('per batch: een product dat per stuk rekent heet in de tabel ook "per stuk"', async ({ page }) => {
  const r = await page.evaluate(async ([mod]) => {
    const m = await import(mod);
    const producten = [
      { id: 1890, naam: 'KG Busbrood A', stuks: 90, stuks_eigen: 90, per_stuk: false, uit_batch: null, gewicht: 1063, afwegen: 1251, gebakken: 1063, verlies_pct: 15 },
      { id: 1891, naam: 'KG Busbrood B', stuks: null, stuks_eigen: null, per_stuk: true, uit_batch: 106, gewicht: 1000, afwegen: 1176, gebakken: 1000, verlies_pct: 15 },
    ];
    const scherm = (openVersie) => Object.assign({}, m.maakMixin, {
      recipeId: 1625, batchInvoer: true, versiesAan: true, openVersie, nieuweProefNaam: '', quantity: 100,
      isVoordeegScherm: () => false, _bewaarStap: () => {}, triggerCalculate: () => {},
      rekenbladProducten: producten, maakGetypt: {}, maakVenster: null, prodDirty: false,
      batchKgTekst: () => '125,0', maakSoort: () => 'producten', inLeesStand: () => !openVersie,
    });
    const rij = (s) => s.maakRegels().map((regel, i) => [s.maakStuksTekst(regel, i), s.maakPerStukTekst(regel, i)]);
    const bekijken = scherm(null);
    const proef = scherm({ status: 'proef' });
    const voor = rij(proef);
    proef._maakInProef(proef.maakRegels()[1], 'stuks_per_batch', 100);
    return { overzicht: bekijken.maakOverzicht(), bekijken: rij(bekijken), proef: voor, getypt: rij(proef)[1] };
  }, [MOD]);
  expect(r.overzicht[1]).toContain('KG Busbrood B: per stuk');
  expect(r.bekijken).toEqual([['90', ''], ['106 uit één batch', 'per stuk']]);
  expect(r.proef).toEqual(r.bekijken);
  expect(r.getypt).toEqual(['100', '']);
});

// COMMIT_R16b: per stuk geen vraag "Hoe zwaar is één stuk?" en geen vak voor het stuksgewicht van
// het recept. Eindproef 9 dec 2026 (productowner "4a"): per stuk is er geen batch, dus ook geen kolom
// Stuks met "21 uit één batch"; het receptscherm gaat over het recept.
test('per stuk: geen kolom Stuks en geen "uit één batch", geen rekenmaat meer', async ({ page }) => {
  const r = await page.evaluate(async ([mod]) => {
    const m = await import(mod);
    const producten = [
      { id: 1, naam: 'Croissant', stuks: null, stuks_eigen: null, per_stuk: false, uit_batch: 21, gewicht: 80, afwegen: 92, gebakken: 80 },
      { id: 2, naam: 'Mini-croissant', stuks: null, stuks_eigen: null, per_stuk: false, uit_batch: 57, gewicht: 30, afwegen: 34.5, gebakken: 30 },
      { id: 3, naam: 'Zonder gewicht', stuks: null, stuks_eigen: null, per_stuk: false, uit_batch: null, gewicht: null, afwegen: null, gebakken: null },
    ];
    const s = Object.assign({}, m.maakMixin, {
      recipeId: 5, batchInvoer: false, versiesAan: false, openVersie: null, nieuweProefNaam: '', quantity: 20,
      isVoordeegScherm: () => false, rekenbladProducten: producten, maakGetypt: {},
    });
    const regels = s.maakRegels();
    return {
      kolom: s.maakStuksKolom(),
      soort: s.maakSoort(),
      tabel: regels.map((regel, i) => [
        regel.naam, s.maakStuksTekst(regel, i), s.maakStuksVolgt(regel, i), s.maakGewichtTekst(regel), s.maakGramTekst(regel.afwegen),
      ]),
      weg: ['maakRekenmaatAan', 'maakRekenmaatTekst', 'maakAfwegenTekst'].filter((f) => f in m.maakMixin),
      zonder: (() => { s.rekenbladProducten = []; return [s.maakSoort(), s.maakRegels().length]; })(),
    };
  }, [MOD]);
  expect(r.kolom).toBe(false);
  expect(r.soort).toBe('producten');
  expect(r.tabel).toEqual([
    ['Croissant', '-', false, '80 g', '92 g'],
    ['Mini-croissant', '-', false, '30 g', '35 g'],
    ['Zonder gewicht', '-', false, '-', '-'],
  ]);
  expect(r.weg).toEqual([]);
  expect(r.zonder).toEqual(['geenproduct', 0]);
});

test('per batch ongewijzigd: het recept-aantal en een eigen aantal', async ({ page }) => {
  const r = await page.evaluate(async ([mod]) => {
    const m = await import(mod);
    const s = Object.assign({}, m.maakMixin, {
      recipeId: 5, batchInvoer: true, versiesAan: false, openVersie: null, nieuweProefNaam: '', quantity: 42,
      isVoordeegScherm: () => false, maakGetypt: {},
      rekenbladProducten: [
        { id: 1, naam: 'Boterkoek', stuks: 42, stuks_eigen: null, per_stuk: false, uit_batch: null, gewicht: 143, afwegen: 157, gebakken: 143 },
        { id: 2, naam: 'Rond', stuks: 4, stuks_eigen: 4, per_stuk: false, uit_batch: null, gewicht: null, afwegen: 1650, gebakken: 1500 },
      ],
    });
    return s.maakRegels().map((regel, i) => [s.maakStuksTekst(regel, i), s.maakStuksVolgt(regel, i)]);
  }, [MOD]);
  expect(r).toEqual([['42', false], ['4', false]]);
});

// Fixronde klikproef 9 dec, punt 7: per stuk staat "Uit deze batch" niet meer als losse regel
// onder de lijst of boven de tabel. Eindproef 9 dec (productowner "4a"): ook niet in de kolom Stuks.
test('per stuk: geen "uit één batch", niet als losse regel en niet in de kolom', async ({ page }) => {
  const r = await page.evaluate(async (mod) => {
    const m = await import(mod);
    const s = Object.assign({}, m.maakMixin, {
      recipeId: 5, batchInvoer: false, versiesAan: true, openVersie: null, nieuweProefNaam: '', quantity: 1,
      isVoordeegScherm: () => false, maakGetypt: {},
      rekenbladProducten: [
        { id: 1, naam: 'Bolletje', uit_batch: 20, gewicht: 75, afwegen: 84, gebakken: 75 },
        { id: 2, naam: 'Zonder gewicht', uit_batch: null, gewicht: null, afwegen: null, gebakken: null },
      ],
    });
    return {
      export: 'uitDezeBatch' in m,
      mixin: 'maakUitDezeBatch' in m.maakMixin,
      stuks: s.maakRegels().map((regel, i) => [s.maakStuksTekst(regel, i), s.maakStuksVolgt(regel, i)]),
    };
  }, MOD);
  expect(r.export).toBe(false);
  expect(r.mixin).toBe(false);
  expect(r.stuks).toEqual([['-', false], ['-', false]]);
});

// Punt 7: op een desem- of voordeegscherm geen eigen blok "Zit in" meer; de band bovenin en de
// zijbalk "Gebruikt in" zeggen het al.
test('voordeegscherm: het blok staat er niet', async ({ page }) => {
  const r = await page.evaluate(async (mod) => {
    const m = await import(mod);
    const s = Object.assign({}, m.maakMixin, { recipeId: 6, rekenbladProducten: [] });
    return [
      Object.assign({}, s, { isVoordeegScherm: () => true }).maakAan(),
      Object.assign({}, s, { isVoordeegScherm: () => false }).maakAan(),
    ];
  }, MOD);
  expect(r).toEqual([false, true]);
});

// De productowner 10 dec 2026 ("1a dan is het namelijk een keuze"): geeft de batch een ander gewicht per stuk
// dan het product heeft, dan verandert niets stil; de bakker kiest in de proef.
test('gewichtskeuze: vraag, twee antwoorden en de keuze gaat als producten-rij mee', async ({ page }) => {
  const r = await page.evaluate(async (mod) => {
    const m = await import(mod);
    const regels = m.maakRegels([{
      id: 5, naam: 'Brood', stuks: 100, gewicht: 1000, afwegen: 1250, gebakken: 1062.5,
      gewicht_keuze: { gewicht: 1000, batch_gewicht: 1063, stuks_voorstel: 106 },
    }, { id: 6, naam: 'Gewoon', stuks: 10, gewicht: 100, afwegen: 118, gebakken: 100 }]);
    let proef = true;
    let bewaard = 0;
    let triggers = 0;
    const staat = Object.assign({
      versiesAan: true, nieuweProefNaam: 'x', openVersie: null, batchInvoer: true, maakGetypt: {},
      _bewaarStap() { bewaard += 1; }, triggerCalculate() { triggers += 1; }, prodDirty: false,
    }, m.maakMixin);
    const vraag = staat.maakKeuzeVraag(regels[0]);
    const batch = staat.maakKeuzeBatch(regels[0]);
    const stuk = staat.maakKeuzeStuk(regels[0]);
    staat.maakKiesGewicht(regels[0], 'stuk');
    const body = staat.maakProductenBody();
    return { geen: regels[1].keuze, vraag, batch, stuk, body, triggers, proef };
  }, MOD);
  expect(r.geen).toBeNull();
  expect(r.vraag).toContain('1063');
  expect(r.vraag).toContain('1000');
  expect(r.batch).toContain('1063');
  expect(r.stuk).toContain('106 stuks');
  expect(r.body).toEqual([{ product_id: 5, gewicht_keuze: 'stuk' }]);
  expect(r.triggers).toBe(1);
});

test('gewichtskeuze: buiten een proef kiest het scherm niets', async ({ page }) => {
  const r = await page.evaluate(async (mod) => {
    const m = await import(mod);
    const regel = m.maakRegels([{ id: 5, naam: 'Brood', gewicht: 1000, gewicht_keuze: { gewicht: 1000, batch_gewicht: 1063 } }])[0];
    const staat = Object.assign({ versiesAan: true, nieuweProefNaam: '', openVersie: null, maakGetypt: {} }, m.maakMixin);
    return { open: staat.maakKeuzeOpen(), gekozen: staat.maakKiesGewicht(regel, 'batch'), body: m.productenBody(staat.maakGetypt) };
  }, MOD);
  expect(r).toEqual({ open: false, gekozen: false, body: [] });
});
