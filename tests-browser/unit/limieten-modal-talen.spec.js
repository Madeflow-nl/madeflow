// Browser-unit-test voor static/js/backoffice/limits-modal.js (limietenvenster).
//
// Eerst het vastleggen van de Nederlandse uitvoer van de zinsbouwers (BO03T014), daarna per taal
// hele zinnen uit de catalogus. NL blijft woordelijk gelijk, ook zonder catalogus.

const { test, expect } = require('@playwright/test');

const DE_PL = {
  '%(kg)s kg vrij, %(aantal)s stuk': ['%(kg)s kg frei, %(aantal)s Stück', '%(kg)s kg frei, %(aantal)s Stück'],
};

async function boot(page, catalogus, taal, meervoud) {
  await page.goto('/');
  await page.evaluate(([catalogus, taal, meervoud]) => {
    document.documentElement.setAttribute('lang', taal);
    if (catalogus) {
      window.django = {
        gettext: (s) => catalogus[s] || s,
        ngettext: (een, meer, n) => (meervoud[een] ? meervoud[een][n === 1 ? 0 : 1] : (n === 1 ? een : meer)),
      };
    }
    window.Alpine = { store: (naam, obj) => { window.__store = obj; } };
  }, [catalogus, taal, meervoud || {}]);
  await page.addScriptTag({ url: '/static/js/backoffice/limits-modal.js' });
  await page.evaluate(() => document.dispatchEvent(new Event('alpine:init')));
}

function zinnen(page) {
  return page.evaluate(() => {
    const s = window.__store;
    const uit = {};
    s.productName = 'Desembrood';
    s.date = '2026-11-17';

    // Geen enkele limiet
    uit.leeg = [s.uitkomstZin, s.uitkomstWaarom];

    // Alleen een dag-instelling
    s.dayInput = '40';
    s.dayOrdered = 32;
    s.dayExtra = 10;
    s.dayCapacity = null;
    uit.dag = [s.uitkomstZin, s.uitkomstWaarom];

    // Dag-instelling zonder bindende laag en zonder cijfers van de pot
    s.dayInput = '';
    s.dayCapacity = null;
    s.dayOrdered = 0;
    s.dayExtra = 0;
    const lagen = {
      dag: { kind: 'day_fixed', capacity: 30, input: '30', ordered: 35, extra: 5, ordered_total: 35, window_start: '2026-11-17', window_end: '2026-11-17' },
      week: { kind: 'week', capacity: 100, input: '100', ordered: 60, extra: 0, ordered_total: 60, window_start: '2026-11-16', window_end: '2026-11-22' },
      periode: { kind: 'period', capacity: 80, input: '80', ordered: 20, extra: 2, ordered_total: 20, period_id: 7, window_start: '2026-11-14', window_end: '2026-11-30' },
      pot: {
        kind: 'pool', capacity: 50, input: '50', ordered: 10, extra: 0, ordered_total: 10, available: 11, window_start: '2026-11-17', window_end: '2026-11-17',
        pool: { pool_id: 3, pool_name: 'Tarwe', ordered_kilos: '8.0', extra_kilos: '2.0', free_kilos: '11.000', kilos_per_piece: '1.000', bakken: [] },
        bakken: [
          { date: '2026-11-17', input: '9', kilos: '9.000', isOverride: false, scheduleKilos: '9.000' },
          { date: '2026-11-18', input: '', kilos: '12.000', isOverride: true, scheduleKilos: '10.000' },
        ],
      },
    };
    uit.bindend = {};
    for (const naam of ['dag', 'week', 'periode']) {
      s.planLayers = [lagen[naam]];
      uit.bindend[naam] = [s.uitkomstZin, s.uitkomstWaarom, s.gebruiktTekst(lagen[naam]), s.planRest(lagen[naam])];
    }
    // Een laag die niet over de limiet gaat
    const ruim = Object.assign({}, lagen.week, { input: '200' });
    s.planLayers = [ruim];
    uit.ruim = [s.uitkomstZin, s.uitkomstWaarom, s.gebruiktTekst(ruim)];
    // Pot: de kilo's zijn het dak, de uitkomst komt uit de pot
    s.planLayers = [lagen.pot];
    uit.pot = [s.uitkomstZin, s.uitkomstWaarom];

    // Meldingen bij een dag-instelling die boven de planning uitkomt
    s.dayInput = '50';
    s.dayCapacity = 50;
    s.dayOrdered = 10;
    s.planLayers = [{ kind: 'week', capacity: 40, input: '40', ordered: 45, ordered_total: 45, window_start: '2026-11-16', window_end: '2026-11-22' }, lagen.periode, lagen.pot];
    lagen.periode.input = '30';
    lagen.periode.ordered_total = 29;
    uit.meldingen = s.meldingen.map((m) => m.tekst);
    s.dayInput = '';
    s.dayCapacity = null;

    // De pot
    uit.potTekst = {
      verbruik: s.potVerbruikTekst(lagen.pot),
      ruimte: s.potRuimteTekst(lagen.pot),
      bron: lagen.pot.bakken.map((b) => s.potBronTekst(b)),
      bak: lagen.pot.bakken.map((b) => s.bakLabel(b)),
    };
    const invoer = (a, b) => { lagen.pot.bakken[0].input = a; lagen.pot.bakken[1].input = b; };
    invoer('2', '3');
    uit.potTekst.boven = s.potRuimteTekst(lagen.pot);
    invoer('11', '0');
    uit.potTekst.een = s.potRuimteTekst(lagen.pot);
    invoer('11,5', '2');
    uit.potTekst.komma = s.potRuimteTekst(lagen.pot);
    lagen.pot.ordered = 0;
    invoer('9', '');
    uit.potTekst.leeg = s.potRuimteTekst(lagen.pot);

    // Datums en namen
    uit.datum = [s.dateLabel, s.dayHint, s.fmtShort('2026-11-17'), s.kg(1234.5)];
    uit.namen = ['day_fixed', 'week', 'pool', 'period'].map((k) => [s.rowLabel({ kind: k }), s.rowWindow({ kind: k, window_start: '2026-11-16', window_end: '2026-11-22' })]);
    uit.fout = s.humanSaveError(new Error('x'));
    return uit;
  });
}

async function laadfout(page) {
  return page.evaluate(async () => {
    const s = window.__store;
    s.breakdownUrlTemplate = '/api/0/';
    s.productId = 5;
    window.fetch = () => Promise.reject(new Error('uit'));
    await s.fetchBreakdown();
    return s.error;
  });
}

// Gouden standaard: de uitvoer van de oorspronkelijke code, vastgelegd vóór de ombouw.
const NL = {
  "leeg": [
    "Er is op deze dag geen limiet actief; de webshop verkoopt onbeperkt.",
    ""
  ],
  "dag": [
    "De webshop kan nog 8 Desembrood verkopen: dag-instelling 40, besteld 22, winkel 10.",
    "Dit komt uit je instelling voor deze dag; die wint van je week- en periodelimiet."
  ],
  "bindend": {
    "dag": [
      "De webshop kan nog 0 Desembrood verkopen: daglimiet 30, besteld 30, winkel 5.",
      "Je bakt 35, dat is 5 boven je daglimiet. De bestellingen die er al zijn blijven gewoon staan; de webshop neemt alleen geen nieuwe meer aan.",
      "besteld 30 + winkel 5 = 35 gebruikt, 5 boven je limiet",
      "0"
    ],
    "week": [
      "De webshop kan nog 40 Desembrood verkopen: weeklimiet 100, besteld 60, winkel 0.",
      "Dit komt uit je weeklimiet.",
      "besteld 60 + winkel 0 = 60 gebruikt",
      "40"
    ],
    "periode": [
      "De webshop kan nog 60 Desembrood verkopen: periodelimiet 80, besteld 18, winkel 2.",
      "Dit komt uit je periodelimiet.",
      "besteld 18 + winkel 2 = 20 gebruikt",
      "60"
    ]
  },
  "ruim": [
    "De webshop kan nog 140 Desembrood verkopen: weeklimiet 200, besteld 60, winkel 0.",
    "Dit komt uit je weeklimiet.",
    "besteld 60 + winkel 0 = 60 gebruikt"
  ],
  "pot": [
    "De webshop kan op deze dag nog 40 Desembrood verkopen.",
    "Dit komt uit de kilo's deeg in je pot."
  ],
  "meldingen": [
    "Hiermee kom je deze week op 85 terwijl je weeklimiet 40 is.",
    "Hiermee kom je in de periode za 14 nov t/m ma 30 nov op 69 terwijl je limiet voor die periode 30 is."
  ],
  "potTekst": {
    "verbruik": "besteld 8,0 kg + extra 2,0 kg = 10,0 kg gebruikt",
    "ruimte": "11,0 kg vrij, 11 stuks",
    "bron": [
      "weekschema",
      "uitzondering, weekschema 10,0"
    ],
    "bak": [
      "bak di 17 nov",
      "bak wo 18 nov"
    ],
    "boven": "5,0 kg boven de pot",
    "een": "1,0 kg vrij, 1 stuk",
    "komma": "3,5 kg vrij, 3 stuks",
    "leeg": "11,0 kg vrij, 11 stuks"
  },
  "datum": [
    "dinsdag 17 november 2026",
    "stuks, alleen op dinsdag 17 november",
    "di 17 nov",
    "1.234,5"
  ],
  "namen": [
    [
      "Daglimiet",
      "elke dag"
    ],
    [
      "Weeklimiet",
      "ma 16 nov t/m zo 22 nov"
    ],
    [
      "Deegpot",
      "ma 16 nov t/m zo 22 nov"
    ],
    [
      "Periodelimiet",
      "ma 16 nov t/m zo 22 nov"
    ]
  ],
  "fout": "Opslaan is niet gelukt. Controleer de waarden en probeer het opnieuw."
};

test('NL zonder catalogus: de zinnen van het limietenvenster staan vast', async ({ page }) => {
  await boot(page, null, 'nl');
  const t = await zinnen(page);
  for (const sleutel of Object.keys(NL)) {
    expect(t[sleutel], sleutel).toEqual(NL[sleutel]);
  }
  expect(await laadfout(page)).toBe('De limieten konden niet geladen worden. Probeer het opnieuw.');
});

const DE = {
  'Limieten: %(naam)s': 'Limits: %(naam)s',
  'De limieten konden niet geladen worden. Probeer het opnieuw.': 'Die Limits konnten nicht geladen werden. Versuche es erneut.',
  'besteld %(besteld)s + winkel %(winkel)s = %(gebruikt)s gebruikt': 'bestellt %(besteld)s + Laden %(winkel)s = %(gebruikt)s genutzt',
  'besteld %(besteld)s + winkel %(winkel)s = %(gebruikt)s gebruikt, %(boven)s boven je limiet': 'bestellt %(besteld)s + Laden %(winkel)s = %(gebruikt)s genutzt, %(boven)s über deinem Limit',
  'dag-instelling': 'Tageseinstellung',
  'daglimiet': 'Tageslimit',
  'weeklimiet': 'Wochenlimit',
  'periodelimiet': 'Zeitraumlimit',
  'Er is op deze dag geen limiet actief; de webshop verkoopt onbeperkt.': 'Für diesen Tag ist kein Limit aktiv; der Webshop verkauft unbegrenzt.',
  'De webshop kan op deze dag nog %(aantal)s %(product)s verkopen.': 'Der Webshop kann an diesem Tag noch %(aantal)s %(product)s verkaufen.',
  'De webshop kan nog %(aantal)s %(product)s verkopen: %(naam)s %(cap)s, besteld %(besteld)s, winkel %(winkel)s.': 'Der Webshop kann noch %(aantal)s %(product)s verkaufen: %(naam)s %(cap)s, bestellt %(besteld)s, Laden %(winkel)s.',
  'Je bakt %(gebruikt)s, dat is %(boven)s boven je %(naam)s. De bestellingen die er al zijn blijven gewoon staan; de webshop neemt alleen geen nieuwe meer aan.': 'Du bäckst %(gebruikt)s, das sind %(boven)s über deinem Limit (%(naam)s). Die vorhandenen Bestellungen bleiben bestehen; der Webshop nimmt nur keine neuen mehr an.',
  'Dit komt uit je instelling voor deze dag; die wint van je week- en periodelimiet.': 'Das kommt aus deiner Einstellung für diesen Tag; sie hat Vorrang vor deinem Wochen- und Zeitraumlimit.',
  'Dit komt uit je vaste daglimiet.': 'Das kommt aus deinem festen Tageslimit.',
  'Dit komt uit je weeklimiet.': 'Das kommt aus deinem Wochenlimit.',
  'Dit komt uit de kilo\'s deeg in je pot.': 'Das kommt aus den Kilo Teig in deinem Teigkontingent.',
  'Dit komt uit je periodelimiet.': 'Das kommt aus deinem Zeitraumlimit.',
  'Hiermee kom je deze week op %(straks)s terwijl je weeklimiet %(cap)s is.': 'Damit kommst du diese Woche auf %(straks)s, während dein Wochenlimit %(cap)s beträgt.',
  'besteld %(besteld)s kg + extra %(extra)s kg = %(gebruikt)s kg gebruikt': 'bestellt %(besteld)s kg + extra %(extra)s kg = %(gebruikt)s kg genutzt',
  '%(kg)s kg boven de pot': '%(kg)s kg über dem Teigkontingent',
  'weekschema': 'Wochenplan',
  'uitzondering, weekschema %(kg)s': 'Ausnahme, Wochenplan %(kg)s',
  'bak %(datum)s': 'Backgang %(datum)s',
  'stuks, alleen op %(dag)s': 'Stück, nur am %(dag)s',
  'Daglimiet': 'Tageslimit',
  'Deegpot': 'Teigkontingent',
  'elke dag': 'jeden Tag',
  '%(van)s t/m %(tot)s': '%(van)s bis %(tot)s',
  'Opslaan is niet gelukt. Controleer de waarden en probeer het opnieuw.': 'Speichern ist fehlgeschlagen. Prüfe die Werte und versuche es erneut.',
  'Hiermee kom je in de periode %(periode)s op %(straks)s terwijl je limiet voor die periode %(cap)s is.': 'Damit kommst du im Zeitraum %(periode)s auf %(straks)s, während dein Limit für diesen Zeitraum %(cap)s beträgt.',
};

test('NL: de titel volgt de productnaam', async ({ page }) => {
  await boot(page, null, 'nl');
  const titel = await page.evaluate(() => { window.__store.productName = 'Desembrood'; return window.__store.titel; });
  expect(titel).toBe('Limieten: Desembrood');
});

test('DE: hele zinnen uit de catalogus', async ({ page }) => {
  await boot(page, DE, 'de', DE_PL);
  const t = await zinnen(page);
  expect(t.leeg[0]).toBe('Für diesen Tag ist kein Limit aktiv; der Webshop verkauft unbegrenzt.');
  expect(t.dag).toEqual([
    'Der Webshop kann noch 8 Desembrood verkaufen: Tageseinstellung 40, bestellt 22, Laden 10.',
    'Das kommt aus deiner Einstellung für diesen Tag; sie hat Vorrang vor deinem Wochen- und Zeitraumlimit.',
  ]);
  expect(t.bindend.dag).toEqual([
    'Der Webshop kann noch 0 Desembrood verkaufen: Tageslimit 30, bestellt 30, Laden 5.',
    'Du bäckst 35, das sind 5 über deinem Limit (Tageslimit). Die vorhandenen Bestellungen bleiben bestehen; der Webshop nimmt nur keine neuen mehr an.',
    'bestellt 30 + Laden 5 = 35 genutzt, 5 über deinem Limit',
    '0',
  ]);
  expect(t.bindend.week[1]).toBe('Das kommt aus deinem Wochenlimit.');
  expect(t.bindend.periode[0]).toBe('Der Webshop kann noch 60 Desembrood verkaufen: Zeitraumlimit 80, bestellt 18, Laden 2.');
  expect(t.pot[1]).toBe('Das kommt aus den Kilo Teig in deinem Teigkontingent.');
  expect(t.meldingen[0]).toBe('Damit kommst du diese Woche auf 85, während dein Wochenlimit 40 beträgt.');
  expect(t.meldingen[1]).toContain('Damit kommst du im Zeitraum ');
  expect(await laadfout(page)).toBe('Die Limits konnten nicht geladen werden. Versuche es erneut.');
  expect(t.potTekst.verbruik).toBe('bestellt 8,0 kg + extra 2,0 kg = 10,0 kg genutzt');
  expect(t.potTekst.ruimte).toBe('11,0 kg frei, 11 Stück');
  expect(t.potTekst.een).toBe('1,0 kg frei, 1 Stück');
  expect(t.potTekst.boven).toBe('5,0 kg über dem Teigkontingent');
  expect(t.potTekst.bron[0]).toBe('Wochenplan');
  expect(t.potTekst.bron[1]).toMatch(/^Ausnahme, Wochenplan /);
  expect(t.potTekst.bak[0]).toMatch(/^Backgang /);
  expect(t.datum[0]).toBe('Dienstag, 17. November 2026');
  expect(t.datum[1]).toBe('Stück, nur am Dienstag, 17. November');
  expect(t.datum[3]).toBe('1.234,5');
  expect(t.namen[0]).toEqual(['Tageslimit', 'jeden Tag']);
  expect(t.namen[2][0]).toBe('Teigkontingent');
  expect(t.namen[1][1]).toMatch(/ bis /);
  expect(t.fout).toBe('Speichern ist fehlgeschlagen. Prüfe die Werte und versuche es erneut.');
});

test('FR: datums en getallen volgen de paginataal', async ({ page }) => {
  await boot(page, {}, 'fr');
  const t = await zinnen(page);
  expect(t.datum[0]).toBe('mardi 17 novembre 2026');
  expect(t.datum[3]).toBe('1\u202f234,5');
});

// LIM-2: een pot met een licht en een zwaar brood. Het verbruik van de hele pot
// (63,2 kg) gedeeld door de 15 stuks van dit brood gaf "3 stuks"; met het deeg
// van dit brood zelf (0,875 kg) passen er 19 in de 16,8 kg die vrij is.
test('pot met twee broden: stuks volgen het deeg van dit brood', async ({ page }) => {
  await boot(page, null, 'nl');
  const uit = await page.evaluate(() => {
    const s = window.__store;
    const pot = {
      kind: 'pool', capacity: 34, input: '34', ordered: 15, extra: 0, ordered_total: 15, available: 19,
      window_start: '2026-11-17', window_end: '2026-11-17',
      pool: { pool_id: 4, pool_name: 'Testdeeg', ordered_kilos: '60.200', extra_kilos: '3.000', free_kilos: '16.800', kilos_per_piece: '0.875', bakken: [] },
      bakken: [{ date: '2026-11-17', input: '80', kilos: '80.000', isOverride: false, scheduleKilos: null }],
    };
    const r = { server: s.potRuimteTekst(pot) };
    pot.bakken[0].input = '82';
    r.bijgetypt = s.potRuimteTekst(pot);
    pot.bakken[0].input = '79,9';
    r.minder = s.potRuimteTekst(pot);
    // Zonder gewicht: geen deling door nul, terug op het aantal van de server.
    pot.pool.kilos_per_piece = null;
    r.zonderGewicht = s.potRuimteTekst(pot);
    pot.pool.kilos_per_piece = '0.000';
    r.nulGewicht = s.potRuimteTekst(pot);
    return r;
  });
  expect(uit.server).toBe('16,8 kg vrij, 19 stuks');
  expect(uit.bijgetypt).toBe('18,8 kg vrij, 21 stuks');
  expect(uit.minder).toBe('16,7 kg vrij, 19 stuks');
  expect(uit.zonderGewicht).toBe('16,7 kg vrij, 19 stuks');
  expect(uit.nulGewicht).toBe('16,7 kg vrij, 19 stuks');
});

// Deeg vast (productowner 14 dec): alles blijft bewerkbaar, een melding zegt wat het doet.
test('deeg vast: melding bij een gewijzigde dag-instelling en bij gewijzigde limieten', async ({ page }) => {
  await boot(page, null, 'nl');
  const uit = await page.evaluate(() => {
    const s = window.__store;
    s.productName = 'Testbrood';
    s.date = '2026-12-12';
    s.prepared = { kind: 'prepared' };
    s.effectiveAvailable = 2;
    s.dayCapacity = null;
    s.dayInput = '';
    const week = { kind: 'week', capacity: 40, input: '40', ordered: 10, extra: 0, ordered_total: 10, window_start: '2026-12-07', window_end: '2026-12-13' };
    s.planLayers = [week];
    const r = { rust: s.deegVastMeldingen.map((m) => m.key) };
    s.dayInput = '30';
    r.dag = s.deegVastMeldingen.map((m) => m.tekst);
    s.dayInput = '';
    week.input = '50';
    r.plan = s.deegVastMeldingen.map((m) => m.tekst);
    s.prepared = null;
    r.nietVast = s.deegVastMeldingen.length;
    return r;
  });
  expect(uit.rust).toEqual([]);
  expect(uit.dag).toEqual(['Voor za 12 dec verandert dit niets meer: het deeg is al gemaakt en de webshop verkoopt nog 2 Testbrood. Meer verkopen op die dag? Zet meer extra voor de winkel in de productie; dan maak je er deeg bij. Minder? Zet daar de extra lager. Bestellingen die er al zijn blijven staan.']);
  expect(uit.plan).toEqual(['Dit geldt voor de dagen waarvan het deeg nog niet vastligt. Voor za 12 dec blijft het 2.']);
  expect(uit.nietVast).toBe(0);
});
