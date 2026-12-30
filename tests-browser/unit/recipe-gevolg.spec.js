// Browser-unit-tests voor meel en gevolg in het receptscherm
// (static/js/sheets/recipe-detail/gevolg.js, commitplan recept_versies R5).

const { test, expect } = require('@playwright/test');

const MOD = '/static/js/sheets/recipe-detail/gevolg.js';

test.beforeEach(async ({ page }) => {
  await page.goto('/static/js/sheets/');
});

// Zondagsbrood-achtig: hoofddeeg met koppelregel naar een voordeeg-kaart.
function kaarten(water, sesam) {
  const hoofd = { id: 'h', name: 'Hoofddeeg', ingredients: [
    { uid: 'b', name: 'Tarwebloem', is_flour: true, category: 'bloem', amount_grams: 390, percentage: 100, allergens: ['gluten'] },
    { uid: 'w', name: 'Water', category: 'vloeistof', amount_grams: water, percentage: water / 3.9 },
    { uid: 'z', name: 'Zout', category: 'overig', amount_grams: 12, percentage: 3.08 },
    { uid: 'k', name: 'Voordeeg', childRef: { recipeId: 7 }, amount_grams: 331 },
  ] };
  if (sesam) hoofd.ingredients.push({ uid: 's', name: 'Sesam', category: 'overig', amount_grams: null, allergens: ['sesame'] });
  const voordeeg = { id: 'v', name: 'Tarwe voordeeg', ingredients: [
    { uid: 'vb', name: 'Tarwebloem', is_flour: true, category: 'bloem', amount_grams: 165, allergens: ['gluten'] },
    { uid: 'vw', name: 'Water', category: 'vloeistof', amount_grams: 165 },
    { uid: 'ww', name: 'Weekwater', category: 'vloeistof', is_weekwater: true, amount_grams: 50 },
  ] };
  return [hoofd, voordeeg];
}

test('meel en hydratatie over de hele boom; koppelregel en weekwater tellen niet', async ({ page }) => {
  const r = await page.evaluate(async ([mod, bron]) => {
    const m = await import(mod);
    const k = eval('(' + bron + ')');
    const meting = m.meetKaarten(k(207, true), (c, i) => (i.amount_grams == null ? null : i.amount_grams), 'h');
    return { meel: meting.meel, water: meting.water, deeg: meting.deeg, hydr: m.eenDecimaal(meting.hydratatie), allergenen: meting.allergenen, uit: meting.meelUit, op: m.opsomming(['a', 'b', 'c']) };
  }, [MOD, kaarten.toString()]);
  // Sesam zonder grammen brengt zijn allergeen al mee.
  expect(r).toEqual({ meel: 555, water: 372, deeg: 940, hydr: '67', allergenen: ['gluten', 'sesame'], uit: ['Tarwe voordeeg'], op: 'a, b en c' });
});

test('regelzinnen met eenheid, en geen melding meer bij een getypt percentage', async ({ page }) => {
  // Tot 4 dec 2026 meldde het kader "terwijl je hem niet typte" ook bij een percentage dat de
  // bakker juist wel typte. Met de rekenregel van de server verschuift een onaangeraakte
  // regel alleen nog van percentage als de bakker het meel in grammen wijzigt.
  const r = await page.evaluate(async ([mod, bron]) => {
    const m = await import(mod);
    const k = eval('(' + bron + ')');
    const gram = (c, i) => (i.amount_grams == null ? null : i.amount_grams);
    const begin = m.meetKaarten(k(207, false), gram, 'h');
    const nu = m.meetKaarten(k(228, true), gram, 'h');
    delete nu.regels.z;
    const meerBloem = m.meetKaarten(k(207, false), gram, 'h');
    meerBloem.regels.b.gram = 420;
    return {
      zinnen: m.regelZinnen(begin, nu),
      waterGram: m.bloemInGrammen(begin, nu, { w: 'gram' }),
      waterPct: m.bloemInGrammen(begin, nu, { w: 'pct' }),
      bloemGram: m.bloemInGrammen(begin, meerBloem, { b: 'gram' }),
      bloemNietGetypt: m.bloemInGrammen(begin, meerBloem, {}),
    };
  }, [MOD, kaarten.toString()]);
  // Sesam zonder grammen nog niet: die regel wordt nog benoemd (testbakkerij R7, D).
  expect(r.zinnen).toEqual(['Water 207 g → 228 g', 'Zout weg']);
  expect(r).toMatchObject({ waterGram: false, waterPct: false, bloemGram: true, bloemNietGetypt: false });
});

// Van feature (da0974ca0): het scherm onthoudt bij een getypt percentage het getal zelf.
test('getyptPct onthoudt het getypte percentage als getal', async ({ page }) => {
  const r = await page.evaluate(async (mod) => {
    const m = await import(mod);
    return [m.getyptPct({ percentage: 70 }), m.getyptPct({ percentage: '70,5' }), m.getyptPct({ percentage: '' })];
  }, MOD);
  expect(r).toEqual([70, 70.5, 'pct']);
});

test('batchzinnen: blijft, groeit met stuks, groeit met zwaardere stukken', async ({ page }) => {
  const r = await page.evaluate(async (mod) => {
    const m = await import(mod);
    const stuk = { batch: false, stuk: 350, aantal: 124, factor: 1.15 };
    const plaat = { batch: true, aantal: 42, factor: 1 };
    return [
      m.batchZinnen({ deeg: 50000, ...stuk }, { deeg: 50000.2, ...stuk }),
      m.batchZinnen({ deeg: 50000, ...stuk }, { deeg: 52000, ...stuk }),
      m.batchZinnen({ deeg: 6000.1, stuk: 142.86, ...plaat }, { deeg: 6300.1, stuk: 150, ...plaat }),
      m.batchZinnen({ deeg: 12000, batch: false, stuk: null }, { deeg: 12500, batch: false, stuk: null }),
      // 2 g zout erbij op één brood: in kilo's staat er hetzelfde, dus het verschil staat er precies.
      // Eerst stond er "Batch blijft" naast de hint "de batch verandert mee" (klikproef 6 dec 2026).
      m.batchZinnen({ deeg: 920, batch: false, stuk: null }, { deeg: 922, batch: false, stuk: null }),
      m.batchZinnen({ deeg: 6000, batch: true, stuk: 142.86, aantal: 42 }, { deeg: 6001.6, batch: true, stuk: 142.9, aantal: 42 }),
      // Per stuk zonder kuip: een getypt gewicht maakt het stuk zwaarder (stuk of batch, besluit 1c).
      m.batchZinnen({ deeg: 92, batch: false, stuk: 80, aantal: 1, factor: 1.15 }, { deeg: 102, batch: false, stuk: 88.69, aantal: 1, factor: 1.15 }),
      // Eén brood blijft één brood: geen zin over stuks (gevonden op de productiekopie, 4 dec 2026).
      m.batchZinnen({ deeg: 920, batch: false, stuk: 800, aantal: 1, factor: 1.15 }, { deeg: 934, batch: false, stuk: 800, aantal: 1, factor: 1.15 }),
      // Per stuk op 10x: het deeg zoals het op het scherm staat (klikproef Masteluin, 6 dec 2026).
      m.batchZinnen({ deeg: 1207.5, batch: false, stuk: null }, { deeg: 1228.5, batch: false, stuk: null }, 10),
      // Per batch telt de weergave niet mee: de zin gaat over één batch.
      m.batchZinnen({ deeg: 6000, batch: true, stuk: null }, { deeg: 6300, batch: true, stuk: null }, 5),
    ];
  }, MOD);
  expect(r).toEqual([
    ['Deeg blijft 50,000 kg'],
    ['Deeg 50,000 kg → 52,000 kg', 'Dat is 129 stuks van 350 g (was 124).'],
    ['Batch 6,00 → 6,30 kg', 'De batch blijft 42 stuks; een stuk wordt 143 → 150 g.'],
    ['Deeg 12,000 kg → 12,500 kg'],
    ['Deeg 920 g → 922 g'],
    ['Batch 6,000 kg → 6,002 kg'],
    ['Deeg 92 g → 102 g', 'Het stuk wordt 80 → 89 g.'],
    ['Deeg 920 g → 934 g'],
    ['Deeg 12,075 kg → 12,285 kg'],
    ['Batch 6,00 → 6,30 kg'],
  ]);
});

test('voordeeg-gewicht als regel, zonder melding (testbakkerij R7, A)', async ({ page }) => {
  const r = await page.evaluate(async ([mod, bron]) => {
    const m = await import(mod);
    const k = eval('(' + bron + ')');
    const gram = (c, i) => (i.amount_grams == null ? null : i.amount_grams);
    const begin = m.meetKaarten(k(207, false), gram, 'h');
    const kaarten = k(207, false);
    kaarten[0].ingredients[3].amount_grams = 351;
    kaarten[0].ingredients[3].percentage = 90;
    const nu = m.meetKaarten(kaarten, gram, 'h');
    begin.regels.k.pct = 84.9;
    return {
      zinnen: m.regelZinnen(begin, nu), meel: nu.meel, deeg: nu.deeg,
      letOp: m.bloemInGrammen(begin, nu, { k: 'gram' }),
    };
  }, [MOD, kaarten.toString()]);
  expect(r.zinnen).toEqual(['Voordeeg 331 g → 351 g']);
  expect(r.meel).toBe(555);
  expect(r.deeg).toBe(960);
  expect(r.letOp).toBe(false);
});

test('hydratatie in productieblok en Over volgt het scherm, anders de server (testbakkerij R7, B)', async ({ page }) => {
  const r = await page.evaluate(async ([mod, bron]) => {
    const m = await import(mod);
    const k = eval('(' + bron + ')');
    const basis = { recipeId: 1, _hoofddeegCard() { return this.cards[0]; }, rowGrams: (c, i) => (i.amount_grams == null ? null : i.amount_grams), _heeftStuksgewicht: () => false, sideHydration: () => ({ percentage: '67.0' }), quantity: '1', finalWeight: '' };
    const live = Object.assign({}, m.gevolgMixin, basis, { cards: k(228, false) });
    const zonder = Object.assign({}, m.gevolgMixin, basis, { cards: [] });
    return [live.hydratatieTekst(), zonder.hydratatieTekst()];
  }, [MOD, kaarten.toString()]);
  expect(r).toEqual(['70,8', '67']);
});

// Besluit productowner 9 dec 2026: Nx is N keer het recept. Het kader noemt het deeg zoals het er staat:
// bij 10x tien keer het deeg van toen en van nu (de server toont de tabel net zo).
test('gevolg bij Nx: het deeg van toen en van nu, N keer', async ({ page }) => {
  const r = await page.evaluate(async (mod) => {
    const m = await import(mod);
    const stuk = { batch: false, stuk: null };
    const ctx = (aantal) => Object.assign({}, m.gevolgMixin, {
      _historie: [1], weergaveGetoond() { return aantal; },
      _gevolgBegin: { deeg: 1070, regels: {}, allergenen: [], hydratatie: null, ...stuk },
      _meetStand() { return { deeg: 1150, regels: {}, allergenen: [], hydratatie: null, ...stuk }; },
    });
    return [ctx(1).gevolgZinnen(), ctx(10).gevolgZinnen()];
  }, MOD);
  expect(r[0]).toEqual(['Deeg 1,070 kg → 1,150 kg']);
  expect(r[1]).toEqual(['Deeg 10,700 kg → 11,500 kg']);
});

// V-gevolg (R12b; tekst akkoord productowner 8 dec, 1a): bij wijzigen van een deeg dat in andere
// recepten zit, één regel boven de opslagknop; niets bij 0 recepten of in de bekijkstand.
test('V-gevolg: dit deeg zit in n recepten, alleen bij wijzigen', async ({ page }) => {
  const r = await page.evaluate(async (mod) => {
    const m = await import(mod);
    const s = Object.assign({}, m.gevolgMixin, {
      recipeId: 3, inLeesStand: () => false,
      lastDetail: { used_in: { recipes: [{ id: 1, name: 'Desembrood' }, { id: 2, name: 'Rozijnenbol' }] } },
    });
    const twee = s.vGevolgTekst();
    s.lastDetail = { used_in: { recipes: [{ id: 1, name: 'Desembrood' }] } };
    const een = s.vGevolgTekst();
    s.inLeesStand = () => true;
    const bekijken = s.vGevolgTekst();
    s.inLeesStand = () => false;
    s.lastDetail = { used_in: { recipes: [] } };
    return [twee, een, bekijken, s.vGevolgTekst(), m.deegZitIn(undefined)];
  }, MOD);
  expect(r).toEqual([
    'Dit deeg zit in 2 recepten (Desembrood, Rozijnenbol). Daar schuiven de grammen mee; het werkvel ook.',
    'Dit deeg zit in 1 recept (Desembrood). Daar schuiven de grammen mee; het werkvel ook.',
    '', '', '',
  ]);
});

test('batchzinnen per batch met product: stuks en afwegen per product, geen "blijft 1 stuks" (oranje 10 dec, 4)', async ({ page }) => {
  const r = await page.evaluate(async (mod) => {
    const m = await import(mod);
    const b = { deeg: 2610, batch: true, stuk: 2480, aantal: 1, producten: [{ id: 7, naam: 'Boterkoek', stuks: 42, afwegen: 62.1 }] };
    const n = { deeg: 2660, batch: true, stuk: 2527, aantal: 1, producten: [{ id: 7, naam: 'Boterkoek', stuks: 50, afwegen: 53.2 }] };
    const n2 = { deeg: 2660, batch: true, stuk: 2527, aantal: 1, producten: [{ id: 7, naam: 'Boterkoek', stuks: 42, afwegen: 63.3 }] };
    return [
      m.batchZinnen(b, n),
      m.batchZinnen(b, n2),
      // Zonder product en zonder aantal: een batch van 1 is geen stuk.
      m.batchZinnen({ deeg: 2610, batch: true, stuk: 2480, aantal: 1 }, { deeg: 2660, batch: true, stuk: 2527, aantal: 1 }),
    ];
  }, MOD);
  expect(r).toEqual([
    ['Batch 2,61 → 2,66 kg', 'Boterkoek: 42 → 50 stuks per batch; afwegen per stuk 62 → 53 g.'],
    ['Batch 2,61 → 2,66 kg', 'Boterkoek: 42 stuks per batch; afwegen per stuk 62 → 63 g.'],
    ['Batch 2,61 → 2,66 kg'],
  ]);
});

test('batch vóór de eerste regel op een leeg recept: het scherm zegt waarom de regel de batch wordt (oranje 10 dec, 13)', async ({ page }) => {
  const r = await page.evaluate(async (mod) => {
    const m = await import(mod);
    const batch = { veld: 'batch', sleutel: '', waarde: 2200, eenheid: 'g' };
    const bloem = { veld: 'nieuwe_regel', sleutel: 'nieuw-1', waarde: 1000, eenheid: 'g', ingredient: 14 };
    const water = { veld: 'nieuwe_regel', sleutel: 'nieuw-2', waarde: 1000, eenheid: 'g', ingredient: 12 };
    const perBatch = { veld: 'per_batch', sleutel: '', waarde: 1, eenheid: '' };
    return [
      m.batchVoorEersteRegel([perBatch, batch, bloem, water]),
      m.batchVoorEersteRegel([perBatch, bloem, batch, water]),
      m.batchVoorEersteRegel([perBatch, { ...batch, waarde: '2.2', eenheid: 'kg' }, bloem]),
      m.batchVoorEersteRegel([perBatch, { ...batch, waarde: 1000 }, bloem]),
      m.batchSprongZin({ sleutel: 'nieuw-1', getypt: 1000, batch: 2200 }, 'Speltbloem'),
    ];
  }, MOD);
  expect(r[0]).toEqual({ sleutel: 'nieuw-1', getypt: 1000, batch: 2200 });
  expect(r[1]).toBeNull();
  expect(r[2]).toEqual({ sleutel: 'nieuw-1', getypt: 1000, batch: 2200 });
  expect(r[3]).toBeNull();
  expect(r[4]).toBe('Je typte de batch (2,200 kg) vóór de eerste regel. Daarom krijgt Speltbloem de hele batch: 2,200 kg in plaats van 1000 g. Wat je daarna typt, houdt zijn gewicht en de batch groeit mee.');
});

test('gevolgZinnen: op een leeg opgeslagen recept staat de batchsprong bovenaan; met regels niet (oranje 10 dec, 13)', async ({ page }) => {
  const r = await page.evaluate(async (mod) => {
    const m = await import(mod);
    const meting = { regels: {}, deeg: 2200, batch: true, stuk: null, aantal: 1, allergenen: [], hydratatie: null };
    const s = Object.assign({
      recipeId: 1536,
      lastDetail: { ingredients: [], components: [] },
      cards: [{ ingredients: [{ _nieuwSleutel: 'nieuw-1', name: 'Speltbloem' }] }],
      _lijst: [
        { veld: 'per_batch', sleutel: '', waarde: 1, eenheid: '' },
        { veld: 'batch', sleutel: '', waarde: 2200, eenheid: 'g' },
        { veld: 'nieuwe_regel', sleutel: 'nieuw-1', waarde: 1000, eenheid: 'g', ingredient: 14 },
      ],
      _gevolgBegin: Object.assign({}, meting, { deeg: 0 }),
      _historie: [1],
    }, m.gevolgMixin, { _meetStand: () => meting });
    const leeg = s.gevolgZinnen()[0];
    s.lastDetail = { ingredients: [{ id: 1 }], components: [] };
    const metRegels = s.gevolgZinnen()[0];
    return [leeg, metRegels];
  }, MOD);
  expect(r[0]).toContain('Daarom krijgt Speltbloem de hele batch: 2,200 kg in plaats van 1000 g.');
  expect(r[1] || '').not.toContain('Je typte de batch');
});
