// Browser-unit-tests voor de melding bij het eerste gewicht- of procentvak
// (static/js/sheets/recipe-detail/typuitleg.js; de productowner 6 dec 2026).

const { test, expect } = require('@playwright/test');

const MOD = '/static/js/sheets/recipe-detail/typuitleg.js';

test.beforeEach(async ({ page }) => {
  await page.goto('/static/js/sheets/');
});

test('uitleg gewicht: per batch, per stuk met product, per stuk zonder product', async ({ page }) => {
  const r = await page.evaluate(async (mod) => {
    const m = await import(mod);
    return [
      m.typUitleg({ soort: 'gewicht', perBatch: true, metProduct: true, kg: '1,40', gram: 33, gramdeeg: true }),
      m.typUitleg({ soort: 'gewicht', perBatch: false, metProduct: true, kg: '', gram: 243, gramdeeg: true }),
      m.typUitleg({ soort: 'gewicht', perBatch: false, metProduct: false, kg: '', gram: 243, gramdeeg: true }),
    ];
  }, MOD);
  expect(r[0]).toEqual({
    titel: 'Je wijzigt een gewicht',
    regels: [
      'Alleen deze regel verandert; de andere gewichten blijven staan.',
      'De batch wordt daardoor zwaarder of lichter.',
      'De procenten rekent het scherm opnieuw uit.',
    ],
  });
  expect(r[1].regels[1]).toBe('Het deeg wordt daardoor zwaarder of lichter; het gewicht van je producten blijft gelijk.');
  expect(r[2].regels[1]).toBe('Het stuk wordt daardoor zwaarder of lichter.');
});

test('uitleg procent: wat gelijk blijft per stand', async ({ page }) => {
  const r = await page.evaluate(async (mod) => {
    const m = await import(mod);
    return [
      m.typUitleg({ soort: 'pct', perBatch: true, metProduct: true, kg: '1,40', gram: 33 }),
      m.typUitleg({ soort: 'pct', perBatch: true, metProduct: true, kg: '', gram: 33 }).regels[1],
      m.typUitleg({ soort: 'pct', perBatch: false, metProduct: true, kg: '', gram: 243 }).regels[1],
      m.typUitleg({ soort: 'pct', perBatch: false, metProduct: false, kg: '', gram: 243 }).regels[1],
      m.typUitleg({ soort: 'pct', perBatch: false, metProduct: false, kg: '', gram: NaN }).regels[1],
    ];
  }, MOD);
  expect(r[0]).toEqual({
    titel: 'Je wijzigt een percentage',
    regels: [
      'Je verandert de verhouding in het recept: dit ingrediënt krijgt het nieuwe percentage van de bloem.',
      'De batch blijft 1,40 kg.',
      'Daarom schuiven de andere regels mee: bloem, zout en de rest worden iets lichter of zwaarder. Hun onderlinge verhouding blijft zoals hij was.',
      'Een voordeeg of subrecept schuift mee als percentage van het meel.',
      'Voorbeeld: water van 70 naar 75 procent. Er komt meer water in, en bloem, zout en gist worden een beetje lichter.',
    ],
  });
  expect(r.slice(1)).toEqual([
    'De batch blijft even zwaar.', 'Het totaal deeg blijft gelijk.', 'Het stuk blijft 243 g.', 'Het stuk blijft even zwaar.',
  ]);
});

test('uitleg procent per deegvorm: gram blijft staan alleen in een gramdeeg (manager 10 dec)', async ({ page }) => {
  const r = await page.evaluate(async (mod) => {
    const m = await import(mod);
    const basis = { soort: 'pct', perBatch: false, metProduct: true, kg: '', gram: 243 };
    return [
      m.typUitleg(Object.assign({}, basis, { gramdeeg: false })).regels[3],
      m.typUitleg(Object.assign({}, basis, { gramdeeg: true })).regels[3],
    ];
  }, MOD);
  expect(r[0]).toBe('Een voordeeg of subrecept schuift mee als percentage van het meel.');
  expect(r[0]).not.toContain('in gram');
  expect(r[1]).toBe('Een subrecept in gram blijft staan, net als een gewicht dat je in deze proef zelf hebt getypt.');
});

// Bakkersproef 10 dec 2026 (oranje 12) en besluit 1a: in een procentdeeg schuiven ook zelf getypte
// gewichten mee bij een percentage, en een voordeeg schuift mee met het meel in gram.
test('uitleg per deegvorm: geen belofte dat getypte gewichten blijven; voordeeg schuift mee met het meel', async ({ page }) => {
  const r = await page.evaluate(async (mod) => {
    const m = await import(mod);
    const basis = { perBatch: false, metProduct: true, kg: '', gram: 243 };
    return {
      pct: m.typUitleg(Object.assign({ soort: 'pct', gramdeeg: false }, basis)).regels,
      gewichtPct: m.typUitleg(Object.assign({ soort: 'gewicht', gramdeeg: false }, basis)).regels[0],
      gewichtGram: m.typUitleg(Object.assign({ soort: 'gewicht', gramdeeg: true }, basis)).regels[0],
    };
  }, MOD);
  expect(r.pct.join(' ')).not.toContain('zelf hebt getypt');
  expect(r.gewichtPct).toBe('Alleen deze regel verandert; de andere regels houden hun gewicht. Een voordeeg of subrecept schuift mee met het meel.');
  expect(r.gewichtGram).toBe('Alleen deze regel verandert; de andere gewichten blijven staan.');
});

test('melding alleen na een echte wijziging van een bestaand getal, één keer per soort (M2, 6 dec)', async ({ page }) => {
  const r = await page.evaluate(async (mod) => {
    const m = await import(mod);
    const state = {};
    m.typuitlegState(state);
    const s = Object.assign(state, m.typuitlegMixin, {
      batchInvoer: false, finalWeight: '243', maakSoort: () => 'producten', batchKgTekst: () => '',
      $nextTick: (fn) => fn(),
    });
    const uit = {};
    // Tab naar het vak verandert niets: geen melding (vroeger opende focus hem al).
    uit.zelfde = s.typUitlegNaWijziging('gewicht', 1619, '1619', 'Rietsuiker');
    // Een nieuwe regel (nog geen gewicht, of nog geen naam): geen melding.
    uit.nieuweRegel = s.typUitlegNaWijziging('gewicht', null, '200', 'Zout');
    uit.zonderNaam = s.typUitlegNaWijziging('gewicht', 100, '200', '');
    // Tekst zonder getal is geen wijziging.
    uit.tekst = s.typUitlegNaWijziging('gewicht', 1619, 'abc', 'Rietsuiker');
    // Een echte wijziging: de melding.
    uit.echt = s.typUitlegNaWijziging('gewicht', 1619, '1700', 'Rietsuiker');
    uit.titel = s.typUitleg().titel;
    s.typVensterSluit(true);
    uit.tweede = s.typUitlegNaWijziging('gewicht', 1700, '1800', 'Rietsuiker');
    uit.pct = s.typUitlegNaWijziging('pct', 65, '70', 'Water');
    uit.pctTitel = s.typUitleg().titel;
    s.typVensterSluit(false);
    uit.dicht = s.typVenster;
    uit.komma = m.echteWijziging(1619.5, '1619,5', 'Rietsuiker');
    return uit;
  }, MOD);
  expect(r).toEqual({
    zelfde: false, nieuweRegel: false, zonderNaam: false, tekst: false,
    echt: true, titel: 'Je wijzigt een gewicht', tweede: false,
    pct: true, pctTitel: 'Je wijzigt een percentage', dicht: null, komma: false,
  });
});

test('M4: tekst in een gewichtsveld meldt en laat het gewicht staan; leeg mag', async ({ page }) => {
  const r = await page.evaluate(async () => {
    const m = await import('/static/js/sheets/recipe-detail/gewichtveld.js');
    const meldingen = [];
    window.showToast = (soort, tekst) => meldingen.push([soort, tekst]);
    const s = Object.assign({}, m.gewichtveldMixin, {
      weergaveF: () => 1, wg: (g) => g, eenheden: { standaard: '', regels: {} },
    });
    return {
      tekst: s.gewichtInvoer('suiker', 1619),
      leeg: s.gewichtInvoer('', 1619),
      getal: s.gewichtInvoer('1700', 1619),
      meldingen,
    };
  });
  expect(r.tekst).toBeNull();
  expect(r.leeg).toBe('');
  expect(r.getal).toBe('1700');
  expect(r.meldingen.filter((x) => x[0] === 'error')).toEqual([['error', '"suiker" is geen gewicht; het gewicht blijft staan.']]);
});

// Nakijkronde 6 dec 2026: in de wizard (en zonder product en aantal) is er geen stuk, alleen deeg.
test('zonder stuk: het venster spreekt over het deeg', async ({ page }) => {
  const r = await page.evaluate(async () => {
    const m = await import('/static/js/sheets/recipe-detail/typuitleg.js');
    return {
      gewicht: m.typUitleg({ soort: 'gewicht', perBatch: false, metProduct: false, zonderStuk: true }).regels[1],
      pct: m.typUitleg({ soort: 'pct', perBatch: false, metProduct: false, zonderStuk: true, gram: 60 }).regels[1],
      metStuk: m.typUitleg({ soort: 'gewicht', perBatch: false, metProduct: false, gram: 60 }).regels[1],
    };
  });
  expect(r.gewicht).toBe('Het deeg wordt daardoor zwaarder of lichter.');
  expect(r.pct).toBe('Het totaal deeg blijft gelijk.');
  expect(r.metStuk).toBe('Het stuk wordt daardoor zwaarder of lichter.');
});

// Besluit productowner 9 dec 2026: de balk telt in keer het recept of in batches, nooit in stuks.
test('weergavebalk: keer het recept, of batches; nooit stuk', async ({ page }) => {
  const r = await page.evaluate(async () => {
    const w = await import('/static/js/sheets/recipe-detail/weergave.js');
    const s = Object.assign({ batchInvoer: false, recipeId: 1 }, w.weergaveMixin);
    w.weergaveState(s);
    const stuk = s.weergaveEenheid();
    s.batchInvoer = true;
    const batch = s.weergaveEenheid();
    s.rekenbladWeergave = { aantal: 2, gelijk: false };
    return { stuk, batch, batches: s.weergaveEenheid() };
  });
  expect(r).toEqual({ stuk: 'keer het recept', batch: 'batch', batches: 'batches' });
});

test('uitleg procent bij een variant op slot: basisdeeg blijft, het stuk groeit (7 dec)', async ({ page }) => {
  const r = await page.evaluate(async (mod) => {
    const m = await import(mod);
    const s = Object.assign({}, m.typuitlegMixin, {
      recipeId: 7, batchInvoer: false, finalWeight: '886.96', maakSoort: () => 'producten', batchKgTekst: () => '',
      _hoofddeegCard: () => ({ source: { id: 1 } }), batchOpSlot: () => true, typVenster: { soort: 'pct' },
    });
    const opSlot = s.typUitleg();
    const los = s.typUitleg.call(Object.assign({}, s, { batchOpSlot: () => false }));
    const perBatch = s.typUitleg.call(Object.assign({}, s, { batchInvoer: true }));
    const nieuw = s.typUitleg.call(Object.assign({}, s, { recipeId: null }));
    const gewicht = s.typUitleg.call(Object.assign({}, s, { typVenster: { soort: 'gewicht' } }));
    return { opSlot, los: los.regels[1], perBatch: perBatch.regels[1], nieuw: nieuw.regels[1], gewicht: gewicht.titel };
  }, MOD);
  expect(r.opSlot).toEqual({
    titel: 'Je wijzigt een percentage',
    regels: [
      'Je verandert de verhouding in het recept: dit ingrediënt krijgt het nieuwe percentage van de bloem.',
      'Het basisdeeg blijft zoals het is; je extra komt erbij of gaat eraf.',
      'Daardoor wordt het stuk zwaarder of lichter.',
      'Voorbeeld: noten van 20 naar 25 procent. Er komen meer noten in, het basisdeeg blijft gelijk en het stuk wordt zwaarder.',
    ],
  });
  expect(r.los).toBe('Het totaal deeg blijft gelijk.');
  expect(r.perBatch).toBe('De batch blijft even zwaar.');
  expect(r.nieuw).toBe('Het totaal deeg blijft gelijk.');
  expect(r.gewicht).toBe('Je wijzigt een gewicht');
});

test('nieuw recept (leeg vel): meel blijft, batch groeit; gewichten en subrecepten blijven staan (oranje 10 dec, 1 en 2)', async ({ page }) => {
  const r = await page.evaluate(async (mod) => {
    const m = await import(mod);
    return [
      m.typUitleg({ soort: 'pct', leegVel: true, perBatch: false, metProduct: false, zonderStuk: true, gram: NaN }),
      m.typUitleg({ soort: 'gewicht', leegVel: true, perBatch: false, metProduct: false, zonderStuk: true, gram: NaN }),
      m.typUitleg({ soort: 'gewicht', leegVel: true, perBatch: true, kg: '2,20', gram: NaN }),
    ];
  }, MOD);
  expect(r[0]).toEqual({
    titel: 'Je wijzigt een percentage',
    regels: [
      'Dit ingrediënt krijgt het nieuwe percentage van de bloem.',
      'Het meel blijft staan; het deeg wordt daardoor zwaarder of lichter.',
      'Gewichten die je zelf hebt getypt, ook van een voordeeg of subrecept, blijven staan.',
      'Voorbeeld: bloem 1000 g en water van 65 naar 70 procent. Het water wordt 700 g, de bloem blijft 1000 g en het deeg wordt 50 g zwaarder.',
    ],
  });
  expect(r[1]).toEqual({
    titel: 'Je wijzigt een gewicht',
    regels: [
      'Alleen deze regel verandert; de andere gewichten blijven staan, ook van een voordeeg of subrecept.',
      'Het deeg wordt daardoor zwaarder of lichter.',
      'De procenten rekent het scherm opnieuw uit.',
    ],
  });
  expect(r[2].regels[0]).toBe('Alleen deze regel verandert; de andere gewichten blijven staan, ook van een voordeeg of subrecept.');
  expect(r[2].regels[1]).toBe('De batch wordt daardoor zwaarder of lichter.');
});

test('uitleg basisdeeg: "Elk subrecept houdt zijn gewicht" alleen als er een subrecept is (10 dec)', async ({ page }) => {
  const r = await page.evaluate(async (mod) => {
    const m = await import(mod);
    const hoofd = { source: { id: 1 } };
    const maak = (cards) => Object.assign({}, m.typuitlegMixin, {
      recipeId: 7, batchInvoer: false, finalWeight: '886.96', maakSoort: () => 'producten', batchKgTekst: () => '',
      _hoofddeegCard: () => hoofd, batchOpSlot: () => true, typVenster: { soort: 'basisdeeg' }, cards,
    });
    const zonder = maak([hoofd]).typUitleg();
    const met = maak([hoofd, { linked_recipe_id: 9 }]).typUitleg();
    return { zonder: zonder.regels, met: met.regels };
  }, MOD);
  expect(r.zonder).toEqual([
    "Het basisdeeg wordt wat je typt. Je extra's voor dit brood houden hun gewicht.",
    'De batch wordt daardoor zwaarder of lichter.',
  ]);
  expect(r.met).toContain('Elk subrecept houdt zijn gewicht.');
});

// De productowner 10 dec 2026, "1a": het rekenen blijft (een voordeeg in % schuift mee met het meel), maar het
// venster noemt het voordeeg met de getallen uit Gevolg. Klikproef: Desembrood 899, water 72 → 74 %,
// deeg 920 g blijft, Tarwedesem 12,84 % van het meel: 60 → 59 g.
test('uitleg procent: het venster noemt het voordeeg dat meeschoof met zijn getallen', async ({ page }) => {
  const r = await page.evaluate(async (mod) => {
    const m = await import(mod);
    const g = await import('/static/js/sheets/recipe-detail/gevolg.js');
    // Zoals het scherm meet (meetKaarten): vóór de wijziging en na het antwoord van de server.
    const kaart = (meel, water, desem) => [{ id: 'h', ingredients: [
      { uid: 'b', name: 'Tarwebloem', amount_grams: meel, is_flour: true, percentage: 100 },
      { uid: 'w', name: 'Water', amount_grams: water, category: 'vloeistof', percentage: 72 },
      { uid: 'd', name: 'Tarwedesem', amount_grams: desem, percentage: 12.8373, childRef: { cardId: 'desem' } },
    ] }];
    const gram = (c, i) => i.amount_grams;
    const begin = g.meetKaarten(kaart(467.39, 336.52, 60), gram, 'h');
    const nu = g.meetKaarten(kaart(462.69, 342.39, 59.4), gram, 'h');
    const mee = g.voordeegMee(begin, nu, 1);
    const venster = m.typUitleg({ soort: 'pct', perBatch: false, metProduct: true, gram: 782, voordeeg: mee });
    // Tot de server antwoordt (begin = nu): de algemene zin.
    const wacht = m.typUitleg({ soort: 'pct', perBatch: false, metProduct: true, gram: 782, voordeeg: g.voordeegMee(begin, begin, 1) });
    const gramdeeg = m.typUitleg({ soort: 'pct', perBatch: false, metProduct: true, gram: 782, gramdeeg: true, voordeeg: mee });
    const zonderPct = m.voordeegZinnen([{ naam: 'Poolish', pct: null, oud: '150', nieuw: '148 g' }]);
    return { mee, regels: venster.regels, wacht: wacht.regels[3], gramdeeg: gramdeeg.regels, zonderPct };
  }, MOD);
  expect(r.mee).toEqual([{ naam: 'Tarwedesem', pct: '12,8', oud: '60', nieuw: '59 g' }]);
  expect(r.regels[3]).toBe('Tarwedesem schuift mee met de bloem: hij blijft 12,8 procent van het meel, dus 60 → 59 g.');
  expect(r.regels).not.toContain('Een voordeeg of subrecept schuift mee als percentage van het meel.');
  expect(r.regels).toHaveLength(5);
  expect(r.wacht).toBe('Een voordeeg of subrecept schuift mee als percentage van het meel.');
  // Een gramdeeg houdt zijn eigen zin; daar blijft een subrecept in gram staan.
  expect(r.gramdeeg[3]).toBe('Een subrecept in gram blijft staan, net als een gewicht dat je in deze proef zelf hebt getypt.');
  expect(r.gramdeeg).toHaveLength(5);
  expect(r.zonderPct).toEqual(['Poolish schuift mee met de bloem: 150 → 148 g.']);
});

test('uitleg procent in het scherm: de mixin geeft de getallen uit Gevolg aan het venster', async ({ page }) => {
  const r = await page.evaluate(async (mod) => {
    const m = await import(mod);
    const begin = { regels: { d: { naam: 'Tarwedesem', gram: 60, pct: 12.8373, koppel: true }, w: { naam: 'Water', gram: 336.52 } } };
    const nu = { regels: { d: { naam: 'Tarwedesem', gram: 59.4, pct: 12.8373, koppel: true }, w: { naam: 'Water', gram: 342.39 } } };
    const ctx = Object.assign({}, m.typuitlegMixin, {
      typVenster: { soort: 'pct' }, batchInvoer: false, finalWeight: '782', recipeId: 899,
      _gevolgBegin: begin, _meetStand: () => nu, weergaveGetoond: () => 1,
      maakSoort: () => 'producten', maakNieuw: () => false, alleenDeeg: () => false,
      rekenbladRekenwijze: 'pct', cards: [], _hoofddeegCard: () => null, batchOpSlot: () => false,
    });
    const pct = ctx.typUitleg().regels;
    ctx.typVenster = { soort: 'gewicht' };
    const gewicht = ctx.typUitleg().regels;
    return { pct, gewicht };
  }, MOD);
  expect(r.pct).toContain('Tarwedesem schuift mee met de bloem: hij blijft 12,8 procent van het meel, dus 60 → 59 g.');
  expect(r.gewicht.join(' ')).not.toContain('Tarwedesem');
});

// Rekenslot (sessie-manager 10 dec 2026): het venster rekent niet zelf maar neemt dezelfde getoonde
// getallen als Gevolg (tekst in gevolg.js). Bij 10x is dat het getal van de server (toon), niet
// 10 keer het getal van 1x.
test('voordeeg meegeschoven bij 10x: de getallen van de server, zoals Gevolg', async ({ page }) => {
  const r = await page.evaluate(async () => {
    const g = await import('/static/js/sheets/recipe-detail/gevolg.js');
    const begin = { keer: 10, regels: { d: { naam: 'Tarwedesem', gram: 60, toon: 600, pct: 12.8373, koppel: true } } };
    const nu = { keer: 10, regels: { d: { naam: 'Tarwedesem', gram: 59.4, toon: 594, pct: 12.8373, koppel: true } } };
    const anders = { keer: 1, regels: { d: { naam: 'Tarwedesem', gram: 59.4, pct: 12.8373, koppel: true } } };
    return {
      server: g.voordeegMee(begin, nu, 10),
      gevolg: g.regelZinnen(begin, nu, 10),
      zonderMeting: g.voordeegMee(Object.assign({}, begin, { keer: 1 }), anders, 10),
    };
  });
  expect(r.server).toEqual([{ naam: 'Tarwedesem', pct: '12,8', oud: '600', nieuw: '594 g' }]);
  expect(r.gevolg).toEqual(['Tarwedesem 600 g → 594 g']);
  expect(r.zonderMeting).toEqual([{ naam: 'Tarwedesem', pct: '12,8', oud: '600', nieuw: '594 g' }]);
});
