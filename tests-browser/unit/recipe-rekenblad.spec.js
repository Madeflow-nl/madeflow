// Browser-unit-test voor het rekenblad op het recept-detail 1-scherm
// (static/js/sheets/recipe-detail/rekenblad.js, ADR-0027).
//
// Draait lokaal via playwright.unit.config.js (http-server + dynamic import).
//
// Het scherm zet na laden de grammen van de server op de regels, op de sleutel van de regel.
// Daardoor toont het bij een ongewijzigd recept wat productie afweegt, ook bij vormen waar
// het eigen rekenwerk van het scherm afweek (water in twee delen, hoofddeeg zonder meel).

const { test, expect } = require('@playwright/test');

const CARDS = [
  {
    id: 'hd', type: 'hoofddeeg', linked_recipe_id: null,
    ingredients: [
      { regel_id: 11, name: 'Tarwebloem', amount_grams: 1, is_flour: true },
      { regel_id: 12, name: 'Water', amount_grams: 1 },
      { regel_id: 13, name: 'Water', amount_grams: 1 },
      { regel_id: null, name: 'Nieuw getypt', amount_grams: 7 },
      { regel_id: 99, name: 'Niet in het rekenblad', amount_grams: 5 },
      { name: 'Desem', amount_grams: 1, childRef: { cardId: 'desem', recipeId: 20 } },
    ],
  },
  {
    id: 'desem', type: 'voorbereiding', linked_recipe_id: 20,
    ingredients: [
      { regel_id: 21, name: 'Roggemeel', amount_grams: 1 },
      { regel_id: 22, name: 'Water', amount_grams: 1 },
      { name: 'Starter', amount_grams: 1, childRef: { cardId: 'starter', recipeId: 30 } },
    ],
  },
  {
    id: 'starter', type: 'voorbereiding', linked_recipe_id: 30, ouder_recept_id: 20,
    ingredients: [{ regel_id: 31, name: 'Roggemeel', amount_grams: 1 }],
  },
];

const BLAD = {
  regels: {
    '0/10': [
      { regel_id: 11, gram: 500 }, { regel_id: 12, gram: 290 }, { regel_id: 13, gram: 30 },
    ],
    '10/20': [{ regel_id: 21, gram: 60 }, { regel_id: 22, gram: 55 }],
    '20/30': [{ regel_id: 31, gram: 15 }],
  },
  // Elk koppel in de boom met gewicht en procent van de server (R9a): het scherm telt niets op.
  koppel_regels: { '10/20': { gram: 130, procent: 26 }, '20/30': { gram: 15, procent: 25 } },
};

const clone = (o) => JSON.parse(JSON.stringify(o));

test.beforeEach(async ({ page }) => {
  await page.goto('/static/js/sheets/');
});

async function pasToe(page, cards, blad) {
  return page.evaluate(async ([c, b]) => {
    const mod = await import('/static/js/sheets/recipe-detail/rekenblad.js');
    const gezet = mod.pasRekenbladToe(c, b, 10);
    return { gezet, cards: c };
  }, [cards, blad]);
}

test('elke regel krijgt het getal van zijn sleutel, ook een dubbel ingrediënt', async ({ page }) => {
  const { gezet, cards } = await pasToe(page, clone(CARDS), BLAD);
  const hd = cards[0].ingredients;
  expect(gezet).toBe(6);
  expect(hd[0].amount_grams).toBe(500);
  expect(hd[1].amount_grams).toBe(290); // water deel 1
  expect(hd[2].amount_grams).toBe(30);  // water deel 2: eigen regel, eigen getal
  expect(cards[1].ingredients[0].amount_grams).toBe(60);
  expect(cards[2].ingredients[0].amount_grams).toBe(15);
});

test('een regel zonder sleutel of zonder plek in het rekenblad blijft zoals hij was', async ({ page }) => {
  const { cards } = await pasToe(page, clone(CARDS), BLAD);
  expect(cards[0].ingredients[3].amount_grams).toBe(7);
  expect(cards[0].ingredients[4].amount_grams).toBe(5);
});

test('een koppelregel toont het gewicht en procent van zijn koppel op de server, ook dieper', async ({ page }) => {
  const { cards } = await pasToe(page, clone(CARDS), BLAD);
  expect(cards[1].ingredients[2].amount_grams).toBe(15);        // starter in de desem
  expect(cards[1].ingredients[2].percentage).toBe(25);
  expect(cards[0].ingredients[5].amount_grams).toBe(130);       // desem: de hele tak, van de server
  expect(cards[0].ingredients[5].percentage).toBe(26);
});

test('R9a: het scherm telt niets op; een koppel dat de server niet kent blijft zoals het was', async ({ page }) => {
  const blad = clone(BLAD);
  delete blad.koppel_regels['10/20'];
  // Andere getallen op het scherm dan op de server: de server wint, er wordt niets opgeteld.
  const cards = clone(CARDS);
  cards[1].ingredients[0].amount_grams = 999;
  const { cards: uit } = await pasToe(page, cards, blad);
  expect(uit[1].ingredients[0].amount_grams).toBe(60);
  expect(uit[0].ingredients[5].amount_grams).toBe(1);           // geen 60 + 55 + 15
  expect(uit[0].ingredients[5].percentage).toBeUndefined();
});

test('R9a: een gramdeeg krijgt het procent van de server, het opgeslagen percentage blijft leeg', async ({ page }) => {
  const blad = { regels: { '0/10': [
    { regel_id: 11, gram: 500, percentage: null, procent: 100 },
    { regel_id: 12, gram: 290, percentage: null, procent: 58 },
  ] } };
  const cards = clone(CARDS);
  cards[0].ingredients[1].percentage = 12.3;   // een eigen afleiding van vóór R9a: wint niet
  const { cards: uit } = await pasToe(page, cards, blad);
  expect(uit[0].ingredients[0].percentage).toBe(100);
  expect(uit[0].ingredients[1].percentage).toBe(58);
});

test('R9a: een opgeslagen koppelpercentage blijft staan', async ({ page }) => {
  const blad = clone(BLAD);
  blad.koppel_regels['10/20'].procent = 105.77;
  const cards = clone(CARDS);
  cards[0].ingredients[5].percentage = 20;
  const { cards: uit } = await pasToe(page, cards, blad);
  expect(uit[0].ingredients[5].percentage).toBe(20);
});

test('hetzelfde subrecept op twee plekken: elke kaart krijgt het getal van zijn eigen plek', async ({ page }) => {
  const cards = [
    { id: 'hd', type: 'hoofddeeg', linked_recipe_id: null, ingredients: [{ regel_id: 1, amount_grams: 0 }] },
    { id: 'a', type: 'voorbereiding', linked_recipe_id: 20, ingredients: [{ regel_id: 5, amount_grams: 0 }] },
    { id: 'b', type: 'voorbereiding', linked_recipe_id: 20, ouder_recept_id: 40, ingredients: [{ regel_id: 5, amount_grams: 0 }] },
  ];
  const blad = { regels: { '0/10': [{ regel_id: 1, gram: 100 }], '40/20': [{ regel_id: 5, gram: 7 }], '10/20': [{ regel_id: 5, gram: 33 }] } };
  const uit = await pasToe(page, cards, blad);
  expect(uit.cards[1].ingredients[0].amount_grams).toBe(33);
  expect(uit.cards[2].ingredients[0].amount_grams).toBe(7);
});

async function draaiMixin(page, extra, antwoord) {
  return page.evaluate(async ([cards, blad, ex, antw]) => {
    const mod = await import('/static/js/sheets/recipe-detail/rekenblad.js');
    const gevraagd = [];
    window.fetch = async (url, init) => {
      gevraagd.push([(init && init.method) || 'GET', url]);
      if (url.indexOf('/rekenblad/') >= 0) {
        return { ok: antw !== null, status: antw === null ? 400 : 200, json: async () => Object.assign({ batch: 950, eenduidig: true, uitkomst: { total_dough_weight: 950 } }, blad, antw || {}) };
      }
      return { ok: true, status: 200, json: async () => ({ total_dough_weight: 1, components: [] }) };
    };
    const ctx = Object.assign({}, mod.rekenbladMixin, {
      recipeId: 10, isDirty: false, prodDirty: false, cards, lastDetail: {}, openVersie: null,
      calculationResult: null, finalWeight: 750, quantity: 1, inputMode: 'pct', recipeName: 'Test',
      productionLoss: '', bakeLoss: '', tenantProductionLoss: 0, tenantBakeLoss: 0,
    }, ex);
    await ctx.calculateResult();
    return { gevraagd, bloem: ctx.cards[0].ingredients[0].amount_grams, resultaat: ctx.calculationResult, batch: ctx.rekenbladBatch };
  }, [clone(CARDS), BLAD, extra, antwoord]);
}

test('de mixin: rekenblad aan en niets gewijzigd: grammen en uitkomst komen van de server', async ({ page }) => {
  const uit = await draaiMixin(page, {}, {});
  expect(uit.gevraagd).toEqual([['GET', '/recipes/api/recipes/10/rekenblad/']]);
  expect(uit.bloem).toBe(500);
  expect(uit.resultaat.total_dough_weight).toBe(950);
  expect(uit.batch).toBe(950);
});

test('de mixin: ook met de oude schakelaar uit komt alles van de server (COMMIT_15)', async ({ page }) => {
  const uit = await draaiMixin(page, { lastDetail: { rekenblad_aan: false } }, {});
  expect(uit.gevraagd).toEqual([['GET', '/recipes/api/recipes/10/rekenblad/']]);
  expect(uit.bloem).toBe(500);
});

test('de mixin: een open proef krijgt het rekenblad van die proef', async ({ page }) => {
  const uit = await draaiMixin(page, { openVersie: { id: 3, status: 'proef' } }, {});
  expect(uit.gevraagd).toEqual([['GET', '/recipes/api/recipes/10/rekenblad/?versie=3']]);
  expect(uit.bloem).toBe(500);
});

test('de mixin: geen rekenblad van de server (fout): geen eigen rekenwerk, geen uitkomst', async ({ page }) => {
  const uit = await draaiMixin(page, {}, null);
  expect(uit.gevraagd).toEqual([['GET', '/recipes/api/recipes/10/rekenblad/']]);
  expect(uit.bloem).toBe(1);
  expect(uit.resultaat).toBeNull();
});

test('het percentage van de regel komt mee, per regel', async ({ page }) => {
  const blad = { regels: { '0/10': [{ regel_id: 12, gram: 290, percentage: 58 }, { regel_id: 13, gram: 30, percentage: 6 }] } };
  const { cards } = await pasToe(page, clone(CARDS), blad);
  expect(cards[0].ingredients[1].percentage).toBe(58);
  expect(cards[0].ingredients[2].percentage).toBe(6);
});

test('de mixin: ook een recept dat niet eenduidig rekent krijgt het rekenblad', async ({ page }) => {
  const uit = await draaiMixin(page, {}, { eenduidig: false });
  expect(uit.gevraagd[0]).toEqual(['GET', '/recipes/api/recipes/10/rekenblad/']);
  expect(uit.bloem).toBe(500);
});

test('de mixin: een proef die tijdens het wachten opengaat krijgt het rekenblad van live niet', async ({ page }) => {
  const uit = await page.evaluate(async ([cards, blad]) => {
    const mod = await import('/static/js/sheets/recipe-detail/rekenblad.js');
    let ctx = null;
    window.fetch = async () => {
      ctx.openVersie = { id: 7 };   // de bakker klikt "Verder met proef" terwijl het antwoord onderweg is
      return { ok: true, status: 200, json: async () => Object.assign({ batch: 950, eenduidig: true, uitkomst: {} }, blad) };
    };
    ctx = Object.assign({}, mod.rekenbladMixin, {
      recipeId: 10, isDirty: false, prodDirty: false, cards, lastDetail: {}, openVersie: null, calculationResult: null,
    });
    await ctx.calculateResult();
    return { bloem: ctx.cards[0].ingredients[0].amount_grams, resultaat: ctx.calculationResult };
  }, [clone(CARDS), BLAD]);
  expect(uit.bloem).toBe(1);
  expect(uit.resultaat).toBeNull();
});

test('de mixin: van twee verzoeken telt alleen het laatste antwoord', async ({ page }) => {
  const uit = await page.evaluate(async ([cards, blad]) => {
    const mod = await import('/static/js/sheets/recipe-detail/rekenblad.js');
    const wachtenden = [];
    window.fetch = () => new Promise((klaar) => wachtenden.push(klaar));
    const antwoord = (batch) => ({ ok: true, status: 200, json: async () => Object.assign({ batch, eenduidig: true, uitkomst: { total_dough_weight: batch } }, blad) });
    const ctx = Object.assign({}, mod.rekenbladMixin, {
      recipeId: 10, isDirty: false, prodDirty: false, cards, lastDetail: {}, openVersie: null, calculationResult: null,
    });
    const eerste = ctx.calculateResult();
    const tweede = ctx.calculateResult();
    await new Promise((r) => setTimeout(r, 10));
    wachtenden[1](antwoord(222));
    await tweede;
    wachtenden[0](antwoord(111));   // het oude antwoord komt later binnen
    await eerste;
    return ctx.rekenbladBatch;
  }, [clone(CARDS), BLAD]);
  expect(uit).toBe(222);
});

// Tijdens het wijzigen geldt het voorbeeld van de server (de echte opslag, teruggedraaid); het
// scherm rekent niet zelf. De body (de lijst getypte wijzigingen, getypt.js) komt hier uit een
// stub; de lijst heeft zijn eigen tests (recipe-getypt*.spec.js).
async function draaiVoorbeeld(page, cards, blad, opties) {
  return page.evaluate(async ([cards, blad, opt]) => {
    const mod = await import('/static/js/sheets/recipe-detail/rekenblad.js');
    const getypt = await import('/static/js/sheets/recipe-detail/getypt.js');
    window.showToast = () => {};
    const gevraagd = [];
    let ctx = null;
    window.fetch = async (url, init) => {
      gevraagd.push([(init && init.method) || 'GET', url, init && init.body ? JSON.parse(init.body) : null]);
      if (url.indexOf('/rekenblad/voorbeeld/') >= 0) {
        if (opt.typtIntussen) ctx._body = { wijzigingen: [{ veld: 'regel', sleutel: '11', waarde: 9, eenheid: 'g' }] };
        if (opt.weigert) return { ok: false, status: 400, json: async () => ({ error: 'Naam ontbreekt' }) };
        return { ok: true, status: 200, json: async () => Object.assign({ batch: 950, eenduidig: true, uitkomst: { total_dough_weight: 950 } }, blad, opt.antwoord || {}) };
      }
      return { ok: true, status: 200, json: async () => ({ total_dough_weight: 1, components: [] }) };
    };
    ctx = Object.assign(getypt.getyptState({}), getypt.getyptMixin, mod.rekenbladMixin, {
      recipeId: 10, isDirty: true, prodDirty: false, cards, lastDetail: {}, openVersie: null,
      calculationResult: null, finalWeight: 750, quantity: 1, inputMode: 'pct', recipeName: 'Test',
      productionLoss: '', bakeLoss: '', tenantProductionLoss: 0, tenantBakeLoss: 0,
      _body: { wijzigingen: [] },
      _voorbeeldBody() { return this._body; },
    }, opt.extra || {});
    await ctx.calculateResult();
    return { gevraagd, cards: ctx.cards, resultaat: ctx.calculationResult };
  }, [cards, blad, opties]);
}

test('voorbeeld: tijdens het wijzigen alleen het voorbeeld van de server, geen eigen rekenwerk', async ({ page }) => {
  const uit = await draaiVoorbeeld(page, clone(CARDS), BLAD, {});
  expect(uit.gevraagd.map((g) => g[0] + ' ' + g[1])).toEqual([
    'POST /recipes/api/recipes/10/rekenblad/voorbeeld/',
  ]);
  expect(uit.gevraagd[0][2]).toEqual({ wijzigingen: [] });
  expect(uit.cards[0].ingredients[0].amount_grams).toBe(500);
  expect(uit.resultaat.total_dough_weight).toBe(950);
});

test('voorbeeld: een half getypt getal dat gelijk is aan dat van de server blijft staan', async ({ page }) => {
  const cards = clone(CARDS);
  cards[0].ingredients[0].amount_grams = '500.';
  cards[0].ingredients[1].amount_grams = '28';
  const uit = await draaiVoorbeeld(page, cards, BLAD, {});
  expect(uit.cards[0].ingredients[0].amount_grams).toBe('500.');
  expect(uit.cards[0].ingredients[1].amount_grams).toBe(290);
});

for (const [naam, opt] of [
  ['een weigering van de server', { weigert: true }],
  ['een wijziging terwijl het antwoord onderweg was', { typtIntussen: true }],
  ['geen te vragen voorbeeld (leeg batchgrootte-veld)', { extra: { _body: null } }],
]) {
  test(`voorbeeld: ${naam} laat het beeld van het scherm staan`, async ({ page }) => {
    const uit = await draaiVoorbeeld(page, clone(CARDS), BLAD, opt);
    expect(uit.cards[0].ingredients[0].amount_grams).toBe(1);
    expect(uit.resultaat).toBeNull();   // geen eigen rekenwerk van het scherm
    expect(uit.gevraagd.map((g) => g[1]).filter((u) => u.indexOf('/calculate/') >= 0)).toEqual([]);
  });
}

test('een koppelregel naar een leeg subrecept houdt het gewicht van de koppeling', async ({ page }) => {
  const cards = [
    { id: 'hd', type: 'hoofddeeg', linked_recipe_id: null, ingredients: [
      { regel_id: 11, name: 'Tarwebloem', amount_grams: 1 },
      { name: 'Kaneelvulling', amount_grams: 1842.41, childRef: { cardId: 'kv' } },
    ] },
    { id: 'kv', type: 'voorbereiding', linked_recipe_id: 40, ingredients: [{ name: '', amount_grams: null }] },
  ];
  const { cards: uit } = await pasToe(page, cards, { regels: { '0/10': [{ regel_id: 11, gram: 500 }] } });
  expect(uit[0].ingredients[1].amount_grams).toBe(1842.41);
});

test('terugval: een regel zonder bekende sleutel krijgt de plek van zijn ingrediënt', async ({ page }) => {
  // Een regel die alleen in een proef bestaat: bij elk terugzetten een nieuwe sleutel (88 -> 501).
  const cards = [
    { id: 'hd', type: 'hoofddeeg', linked_recipe_id: null, ingredients: [
      { regel_id: 11, ingredient_id: 1, amount_grams: 1 },
      { regel_id: 88, ingredient_id: 7, amount_grams: 1 },
      { regel_id: null, ingredient_id: 2, amount_grams: 1 },   // tweede water, net getypt
      { regel_id: 12, ingredient_id: 2, amount_grams: 1 },
    ] },
    { id: 'desem', type: 'voorbereiding', linked_recipe_id: 20, ingredients: [
      { regel_id: 90, ingredient_id: 7, amount_grams: 1 },
    ] },
  ];
  const blad = { regels: {
    '0/10': [
      { regel_id: 11, ingredient_id: 1, gram: 500 }, { regel_id: 501, ingredient_id: 7, gram: 10 },
      { regel_id: 12, ingredient_id: 2, gram: 300 }, { regel_id: 502, ingredient_id: 2, gram: 40 },
    ],
    '10/20': [{ regel_id: 503, ingredient_id: 7, gram: 3 }],
  } };
  const { gezet, cards: uit } = await pasToe(page, cards, blad);
  expect(gezet).toBe(5);
  expect(uit[0].ingredients.map((i) => i.amount_grams)).toEqual([500, 10, 40, 300]);
  expect(uit[1].ingredients[0].amount_grams).toBe(3);   // zelfde ingrediënt, eigen recept
});

test('voorbeeld van een open proef gaat naar het voorbeeld met versie en de lijst', async ({ page }) => {
  const uit = await draaiVoorbeeld(page, clone(CARDS), BLAD, { extra: {
    openVersie: { id: 7, status: 'proef' },
    _body: { versie: 7, wijzigingen: [] },
  } });
  expect(uit.gevraagd[0][1]).toBe('/recipes/api/recipes/10/rekenblad/voorbeeld/');
  expect(uit.gevraagd[0][2]).toEqual({ versie: 7, wijzigingen: [] });
  expect(uit.cards[0].ingredients[0].amount_grams).toBe(500);
});

// Een nieuw recept (nog geen id): het voorbeeld zonder recept-id, met de lijst en de kop (O4).
test('nieuw recept: het voorbeeld gaat zonder id, met de lijst en de kop', async ({ page }) => {
  const cards = clone(CARDS);
  cards[0].ingredients.forEach((ing) => { ing.regel_id = null; });
  cards[0].ingredients[0].ingredient_id = 501;
  const blad = { recept_id: 4242, regels: { '0/4242': [{ regel_id: 77, ingredient_id: 501, gram: 640 }] } };
  const uit = await draaiVoorbeeld(page, cards, blad, { extra: {
    recipeId: null, lastDetail: null, _body: { wijzigingen: [], kop: { naam: 'voorbeeld' } },
  } });
  expect(uit.gevraagd[0][1]).toBe('/recipes/api/recipes/rekenblad/voorbeeld/');
  expect(uit.gevraagd[0][2]).toEqual({ wijzigingen: [], kop: { naam: 'voorbeeld' } });
  expect(uit.cards[0].ingredients[0].amount_grams).toBe(640);
});

test('nieuw recept zonder wijziging: geen verzoek en geen uitkomst', async ({ page }) => {
  const uit = await draaiMixin(page, { recipeId: null, lastDetail: null }, {});
  expect(uit.gevraagd).toEqual([]);
  expect(uit.resultaat).toBeNull();
});

// Sessie Film, 7 dec 2026 (variant 937): in een nieuwe proef (nog niet opgeslagen) ging het
// getypte gewicht per stuk niet mee met het voorbeeld; afwegen bleef 1070 g bij 1000 g gebakken.
async function nieuweProefBody(page, extra) {
  return page.evaluate(async (extra) => {
    const mod = await import('/static/js/sheets/recipe-detail/rekenblad.js');
    const maak = await import('/static/js/sheets/recipe-detail/maak.js');
    const getypt = await import('/static/js/sheets/recipe-detail/getypt.js');
    const ctx = Object.assign(getypt.getyptState({}), getypt.getyptMixin, mod.rekenbladMixin, maak.maakMixin, {
      recipeId: 937, openVersie: null, isDirty: false, prodDirty: true, batchInvoer: false,
      cards: [], recipeName: 'Desembrood met rozijnen', finalWeight: 930.43, quantity: 1,
      inputMode: 'gram', productionLoss: '', bakeLoss: '', tenantProductionLoss: 15, tenantBakeLoss: 0,
      nieuweProefNaam: 'zwaarder', maakGetypt: { 1805: { weight_grams: 1000 } },
    }, extra || {});
    return ctx._voorbeeldBody();
  }, extra);
}

test('nieuwe proef: het getypte gewicht per stuk gaat mee met het voorbeeld', async ({ page }) => {
  const body = await nieuweProefBody(page);
  expect(body.producten).toEqual([{ product_id: 1805, weight_grams: 1000 }]);
  expect(body.wijzigingen).toEqual([]);
  expect(body.versie).toBeUndefined();
});

test('live wijzigen (geen proef): geen producten in het voorbeeld', async ({ page }) => {
  const body = await nieuweProefBody(page, { nieuweProefNaam: '' });
  expect(body.producten).toBeUndefined();
  const leeg = await nieuweProefBody(page, { maakGetypt: {} });
  expect(leeg.producten).toBeUndefined();
});
