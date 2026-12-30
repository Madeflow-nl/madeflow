// Browser-unit-test voor static/js/reports.js en reports-chart.js in de paginataal (BO04T120 en verder).
//
// NL blijft woordelijk gelijk (ook zonder catalogus); een andere taal krijgt hele zinnen uit de
// catalogus en datums in de paginataal. Alpine is hier een minimale stub.

const { test, expect } = require('@playwright/test');

const DE = {
  'gisteren': 'gestern',
  'vorige week': 'Vorwoche',
  'vorige maand': 'Vormonat',
  'vorig kwartaal': 'Vorquartal',
  'vorig jaar': 'Vorjahr',
  'vorige periode': 'Vorperiode',
  'vs %(periode)s': 'ggü. %(periode)s',
  'excl. %(bedrag)s': 'exkl. %(bedrag)s',
  'over %(bedrag)s omzet': 'auf %(bedrag)s Umsatz',
  'Vandaag': 'Heute',
  'Deze week': 'Diese Woche',
  'Gisteren': 'Gestern',
  'Dit jaar': 'Dieses Jahr',
  'Vorige week': 'Letzte Woche',
  'Vorig jaar': 'Letztes Jahr',
  'Laag tarief (%(procent)s)': 'Ermäßigter Satz (%(procent)s)',
  'Nultarief': 'Nullsatz',
  '%(delen)s verstuurd': '%(delen)s gesendet',
  'Geen boekingen om te versturen': 'Keine Buchungen zum Senden',
  '%(aantal)s al gesyncet': '%(aantal)s bereits synchronisiert',
  'Let op: %(aantal)s dagomzet-betalingen nog niet geregistreerd': 'Achtung: %(aantal)s Tagesumsatz-Zahlungen noch nicht erfasst',
  '%(aantal)s mislukt': '%(aantal)s fehlgeschlagen',
  'Sync mislukt': 'Synchronisierung fehlgeschlagen',
};
const DE_GRAFIEK = {
  'Omzet per dag': 'Umsatz pro Tag',
  'Bestellingen per week': 'Bestellungen pro Woche',
  'Omzet per maand': 'Umsatz pro Monat',
  'Bestellingen per dag': 'Bestellungen pro Tag',
  'Grafiek': 'Diagramm',
  '%(kop)s, lijngrafiek met %(punten)s punten. Hoogste %(waarde)s op %(label)s.': '%(kop)s, Liniendiagramm mit %(punten)s Punkten. Höchstwert %(waarde)s am %(label)s.',
  'piek %(waarde)s': 'Spitze %(waarde)s',
  'deze week': 'diese Woche',
  'dit jaar': 'dieses Jahr',
  'deze periode': 'diesen Zeitraum',
  'Je omzet groeide %(periode)s': 'Dein Umsatz ist %(periode)s gewachsen',
  'Je aantal bestellingen daalde %(periode)s': 'Deine Bestellungen sind %(periode)s zurückgegangen',
  '%(procent)s t.o.v. %(periode)s.': '%(procent)s ggü. %(periode)s.',
  'Drukste dag: %(label)s, %(waarde)s.': 'Tag mit den meisten Bestellungen: %(label)s, %(waarde)s.',
  'Beste dag: %(label)s, %(waarde)s.': 'Bester Tag: %(label)s, %(waarde)s.',
  'Drukste maand: %(label)s, %(waarde)s.': 'Monat mit den meisten Bestellungen: %(label)s, %(waarde)s.',
  'Brutowinst per week': 'Bruttogewinn pro Woche',
  'over %(procent)s van de omzet': 'auf %(procent)s des Umsatzes',
  '%(bedrag)s winst': '%(bedrag)s Gewinn',
};
const DE_PL = {
  '%(aantal)s bestellingen': ['%(aantal)s Bestellung', '%(aantal)s Bestellungen'],
  '%(bedrag)s openstaand in %(aantal)s factuur': ['%(bedrag)s offen in %(aantal)s Rechnung', '%(bedrag)s offen in %(aantal)s Rechnungen'],
  '%(bedrag)s openstaand, %(verlopen)s factuur verlopen': ['%(bedrag)s offen, %(verlopen)s Rechnung überfällig', '%(bedrag)s offen, %(verlopen)s Rechnungen überfällig'],
  '%(aantal)sx verkocht': ['%(aantal)sx verkauft', '%(aantal)sx verkauft'],
  '%(aantal)s facturen': ['%(aantal)s Rechnung', '%(aantal)s Rechnungen'],
  '%(aantal)s dagomzet-boekingen': ['%(aantal)s Buchung', '%(aantal)s Buchungen'],
};

async function boot(page, catalogus, taal) {
  if (catalogus) catalogus = Object.assign({}, catalogus, DE_GRAFIEK);
  await page.goto('/');
  await page.evaluate(([catalogus, DE_PL, taal]) => {
    document.documentElement.setAttribute('lang', taal);
    if (catalogus) {
      window.django = {
        gettext: (s) => catalogus[s] || s,
        ngettext: (een, meer, n) => (DE_PL[een] ? DE_PL[een][n === 1 ? 0 : 1] : (n === 1 ? een : meer)),
      };
    }
    window.__tekst = [];
    window.showToast = (soort, t) => { window.__tekst.push(t); };
    window.Alpine = { data: (naam, fn) => { window.__pagina = fn; } };
  }, [catalogus, DE_PL, taal]);
  await page.addScriptTag({ url: '/static/js/backoffice/bedrag.js' });
  await page.addScriptTag({ url: '/static/js/reports-chart.js' });
  await page.addScriptTag({ url: '/static/js/reports-weergave.js' });
  await page.addScriptTag({ url: '/static/js/reports.js' });
  await page.evaluate(() => document.dispatchEvent(new Event('alpine:init')));
}

function teksten(page) {
  return page.evaluate(() => {
    const p = window.__pagina();
    const uit = { trend: [], label: [] };
    for (const periode of ['day', 'week', 'month', 'quarter', 'year', 'onbekend']) {
      p.period = periode;
      uit.trend.push(p.trendRef());
    }
    p.kpi.outstanding = '12.5';
    p.kpi.invoice_count = 1;
    p.kpi.overdue_count = 0;
    uit.facturen = [p.dueText()];
    p.kpi.invoice_count = 3;
    p.kpi.overdue_count = 2;
    uit.facturen.push(p.dueText());
    uit.rij = [
      p.rowSub({ quantity: 4, gross_profit: '2.5' }),
      p.rowSub({ quantity: 1, gross_profit: null }),
      p.vatBaseLabel('10'),
    ];
    for (const periode of ['day', 'week', 'year']) {
      p.period = periode;
      p.periodOffset = 0;
      uit.label.push(p.periodLabel());
      p.periodOffset = -1;
      uit.label.push(p.periodLabel());
    }
    p.dateFrom = '2026-11-02';
    p.dateTo = '2026-11-08';
    uit.datum = p.dateRangeLabel;
    return uit;
  });
}

test('BO04T120 NL zonder catalogus: teksten woordelijk gelijk', async ({ page }) => {
  await boot(page, null, 'nl');
  const t = await teksten(page);
  expect(t.trend).toEqual(['vs gisteren', 'vs vorige week', 'vs vorige maand', 'vs vorig kwartaal', 'vs vorig jaar', 'vs vorige periode']);
  expect(t.facturen).toEqual(['€ 12,50 openstaand in 1 factuur', '€ 12,50 openstaand, 2 facturen verlopen']);
  expect(t.rij).toEqual(['4x verkocht · € 2,50 winst', '1x verkocht', 'over € 10,00 omzet']);
  expect(t.label).toEqual(['Vandaag', 'Gisteren', 'Deze week', 'Vorige week', 'Dit jaar', 'Vorig jaar']);
  expect(t.datum).toBe('2 nov 2026 — 8 nov 2026');
});

test('BO04T120 DE: hele zinnen uit de catalogus en datums in de paginataal', async ({ page }) => {
  await boot(page, DE, 'de');
  const t = await teksten(page);
  expect(t.trend).toEqual(['ggü. gestern', 'ggü. Vorwoche', 'ggü. Vormonat', 'ggü. Vorquartal', 'ggü. Vorjahr', 'ggü. Vorperiode']);
  expect(t.facturen).toEqual(['12,50\u00a0€ offen in 1 Rechnung', '12,50\u00a0€ offen, 2 Rechnungen überfällig']);
  expect(t.rij).toEqual(['4x verkauft · 2,50\u00a0€ Gewinn', '1x verkauft', 'auf 10,00\u00a0€ Umsatz']);
  expect(t.label).toEqual(['Heute', 'Gestern', 'Diese Woche', 'Letzte Woche', 'Dieses Jahr', 'Letztes Jahr']);
  const verwacht = await page.evaluate(() => {
    const o = { day: 'numeric', month: 'short', year: 'numeric' };
    const f = (d) => new Date(d + 'T00:00:00').toLocaleDateString('de-DE', o);
    return f('2026-11-02') + ' — ' + f('2026-11-08');
  });
  expect(t.datum).toBe(verwacht);
  expect(t.datum).not.toBe('2 nov 2026 — 8 nov 2026');
});

function sync(page) {
  return page.evaluate(async () => {
    const wacht = () => new Promise((r) => setTimeout(r, 50));
    const p = window.__pagina();
    p._urls = { sync: '/sync' };
    const antwoorden = [
      { stats: { total: 3, synced: 3, skipped: 0, failed: 0 }, dr_stats: { total: 0, synced: 0, failed: 0 } },
      { stats: { total: 3, synced: 2, skipped: 1, failed: 1 }, dr_stats: { total: 2, synced: 2, failed: 0, payments_failed: 1 } },
      { stats: { total: 0, synced: 0, skipped: 0, failed: 0 }, dr_stats: { total: 0, synced: 0, failed: 0 } },
    ];
    for (const a of antwoorden) {
      window.fetch = () => Promise.resolve({ json: () => Promise.resolve(a) });
      p.doSyncAccounting();
      await wacht();
    }
    window.fetch = () => Promise.reject(new Error('uit'));
    p.doSyncAccounting();
    await wacht();
    window.fetch = () => Promise.reject(Object.assign(new Error('x'), { name: 'Fout' }));
    p.fetchAll();
    await wacht();
    return {
      meldingen: window.__tekst,
      btw: ['0.09', '0.21', '0'].map((r) => p.vatLabel(r)),
    };
  });
}

test('BO04T121 NL zonder catalogus: synchronisatiemeldingen en btw-labels woordelijk gelijk', async ({ page }) => {
  await boot(page, null, 'nl');
  const t = await sync(page);
  expect(t.meldingen).toEqual([
    '3 facturen verstuurd',
    '2 facturen + 2 dagomzet-boekingen verstuurd, 1 al gesyncet. Let op: 1 dagomzet-betalingen nog niet geregistreerd, 1 mislukt',
    'Geen boekingen om te versturen',
    'Sync mislukt',
    'Kon rapportagedata niet laden',
  ]);
  expect(t.btw).toEqual(['Laag tarief (9%)', 'Hoog tarief (21%)', 'Nultarief']);
});

test('BO04T121 DE: synchronisatiemeldingen en btw-labels uit de catalogus', async ({ page }) => {
  await boot(page, DE, 'de');
  const t = await sync(page);
  expect(t.meldingen.slice(0, 4)).toEqual([
    '3 Rechnungen gesendet',
    '2 Rechnungen + 2 Buchungen gesendet, 1 bereits synchronisiert. Achtung: 1 Tagesumsatz-Zahlungen noch nicht erfasst, 1 fehlgeschlagen',
    'Keine Buchungen zum Senden',
    'Synchronisierung fehlgeschlagen',
  ]);
  expect(t.btw).toEqual(['Ermäßigter Satz (9%)', 'Hoog tarief (21%)', 'Nullsatz']);
});

function grafiek(page) {
  return page.evaluate(() => {
    const p = Object.assign(window.__pagina(), { chartItems: [] });
    const uit = { koppen: [], aria: [], piek: [] };
    for (const [periode, metric] of [['week', 'revenue'], ['quarter', 'orders'], ['year', 'revenue'], ['onbekend', 'orders']]) {
      p.period = periode;
      p.chartMetric = metric;
      uit.koppen.push(p.chartHeading());
    }
    uit.aria.push(p.chartAriaLabel());
    p.chartItems = [{ label: 'Ma', revenue_excl: '10', order_count: 1 }, { label: 'Di', revenue_excl: '1500', order_count: 3 }];
    p.period = 'week';
    p.chartMetric = 'revenue';
    uit.aria.push(p.chartAriaLabel());
    uit.piek.push(p.peakLabel());
    p.chartMetric = 'orders';
    uit.aria.push(p.chartAriaLabel());
    uit.piek.push(p.peakLabel());
    p.chartItems[1].order_count = 1;
    uit.aria.push(p.chartAriaLabel());
    return uit;
  });
}

test('BO04T123 NL zonder catalogus: grafiekteksten woordelijk gelijk', async ({ page }) => {
  await boot(page, null, 'nl');
  const t = await grafiek(page);
  expect(t.koppen).toEqual(['Omzet per dag', 'Bestellingen per week', 'Omzet per maand', 'Bestellingen per dag']);
  expect(t.aria).toEqual([
    'Grafiek',
    'Omzet per dag, lijngrafiek met 2 punten. Hoogste \u20ac1,5k op Di.',
    'Bestellingen per dag, lijngrafiek met 2 punten. Hoogste 3 bestellingen op Di.',
    'Bestellingen per dag, lijngrafiek met 2 punten. Hoogste 1 bestellingen op Ma.',
  ]);
  expect(t.piek).toEqual(['piek \u20ac1,5k', 'piek 3']);
});

test('BO04T123 DE: grafiekteksten uit de catalogus', async ({ page }) => {
  await boot(page, DE, 'de');
  const t = await grafiek(page);
  expect(t.koppen).toEqual(['Umsatz pro Tag', 'Bestellungen pro Woche', 'Umsatz pro Monat', 'Bestellungen pro Tag']);
  expect(t.aria[0]).toBe('Diagramm');
  expect(t.aria[1]).toBe('Umsatz pro Tag, Liniendiagramm mit 2 Punkten. Höchstwert \u20ac1,5k am Di.');
  expect(t.aria[3]).toBe('Bestellungen pro Tag, Liniendiagramm mit 2 Punkten. Höchstwert 1 Bestellung am Ma.');
  expect(t.piek).toEqual(['Spitze \u20ac1,5k', 'Spitze 3']);
});

function inzicht(page) {
  return page.evaluate(() => {
    const p = window.__pagina();
    p.chartItems = [{ label: 'Ma', revenue_excl: '10', order_count: 1 }, { label: 'Di', revenue_excl: '1500', order_count: 3 }];
    p.kpi.trend_direction = 'up';
    p.kpi.trend_percent = '12.4';
    p.kpi.order_trend_direction = 'down';
    p.kpi.order_trend_percent = '-8.0';
    p.kpi.has_previous = true;
    const uit = [];
    for (const [periode, metric] of [['week', 'revenue'], ['year', 'orders'], ['onbekend', 'revenue']]) {
      p.period = periode;
      p.chartMetric = metric;
      uit.push([p.insightPrefix(), p.insightDelta(), p.insightPeakText()]);
    }
    return uit;
  });
}

test('BO04T124 NL zonder catalogus: inzichtzin woordelijk gelijk', async ({ page }) => {
  await boot(page, null, 'nl');
  expect(await inzicht(page)).toEqual([
    ['Je omzet groeide deze week', '12% t.o.v. vorige week.', 'Beste dag: Di, \u20ac1,5k.'],
    ['Je aantal bestellingen daalde dit jaar', '8% t.o.v. vorig jaar.', 'Drukste maand: Di, 3 bestellingen.'],
    ['Je omzet groeide deze periode', '12% t.o.v. vorige periode.', 'Beste dag: Di, \u20ac1,5k.'],
  ]);
});

test('BO04T124 DE: inzichtzin uit de catalogus', async ({ page }) => {
  await boot(page, DE, 'de');
  const t = await inzicht(page);
  expect(t[0]).toEqual(['Dein Umsatz ist diese Woche gewachsen', '12% ggü. Vorwoche.', 'Bester Tag: Di, \u20ac1,5k.']);
  expect(t[1][0]).toBe('Deine Bestellungen sind dieses Jahr zurückgegangen');
  expect(t[1][2]).toBe('Monat mit den meisten Bestellungen: Di, 3 Bestellungen.');
  expect(t[2][0]).toBe('Dein Umsatz ist diesen Zeitraum gewachsen');
});

// NL-23d: bedragen in dezelfde notatie als het filter `bedrag` (duizendpunt in nl).
function bedragen(page) {
  return page.evaluate(() => {
    const p = window.__pagina();
    return {
      plat: ['1128.55', '-1128.55', 1234567.8, '0', '', null, 'abc'].map((v) => p.formatCurrency(v)),
      labels: [p.vatBaseLabel('-1128.55')],
      kort: [p.formatCompact('1128.55'), p.formatCompact('12.4')],
    };
  });
}

test('NL-23d NL: duizendpunt, minteken vooraan, nul bij een lege waarde', async ({ page }) => {
  await boot(page, null, 'nl');
  const t = await bedragen(page);
  expect(t.plat).toEqual(['€ 1.128,55', '-€ 1.128,55', '€ 1.234.567,80', '€ 0,00', '€ 0,00', '€ 0,00', '€ 0,00']);
  expect(t.labels).toEqual(['over -€ 1.128,55 omzet']);
  // De korte notatie op de tegels en de as blijft zoals hij was (geen bedrag met centen).
  expect(t.kort).toEqual(['€1,1k', '€12']);
});

test('NL-23d EN en FR: bedragen volgen de paginataal', async ({ page }) => {
  await boot(page, null, 'en');
  expect((await bedragen(page)).plat.slice(0, 3)).toEqual(['€1,128.55', '-€1,128.55', '€1,234,567.80']);
  await boot(page, null, 'fr');
  expect((await bedragen(page)).plat.slice(0, 2)).toEqual(['1\u00a0128,55\u00a0€', '-1\u00a0128,55\u00a0€']);
});

// Rapportage dec 2026: brutowinst, trend zonder vorige periode, marge en de inklapbare tabel.
function brutowinst(page) {
  return page.evaluate(() => {
    const p = window.__pagina();
    const uit = {};
    p.kpi.trend_direction = 'up';
    p.kpi.has_previous = false;
    uit.zonderVorige = p.trendShown(p.kpi.trend_direction);
    p.kpi.has_previous = true;
    uit.metVorige = p.trendShown(p.kpi.trend_direction);
    uit.marge = [p.marginText('75.2'), p.marginText(null), p.marginClass('55'), p.marginClass('75'), p.marginClass(null)];
    p.kpi.gross_profit = null;
    uit.sub = [p.profitSub()];
    p.kpi.gross_profit = '100.00';
    p.kpi.cost_coverage_pct = '43.5';
    uit.sub.push(p.profitSub());
    p.period = 'month';
    p.chartMetric = 'profit';
    p.chartOverlay = false;
    uit.kop = p.chartHeading();
    p.chartItems = [{ label: 'Wk 1', revenue_excl: '10', order_count: 1, gross_profit: '7' }, { label: 'Wk 2', revenue_excl: '20', order_count: 2, gross_profit: '15' }];
    uit.piek = p.insightPeakText();
    p.items = Array.from({ length: 20 }, (_, i) => ({ product_id: i, product_name: 'P' + i, quantity: 1, revenue_excl: String(20 - i), revenue_incl: String(20 - i) }));
    p.sortKey = 'revenue_incl';
    uit.zichtbaar = [p.visibleItems().length, p.hiddenCount(), p.moreLabel()];
    p.showAll = true;
    uit.zichtbaar.push(p.visibleItems().length, p.moreLabel());
    uit.balk = [p.shareWidth(p.items[0]), p.shareWidth(p.items[19])];
    return uit;
  });
}

test('Rapportage NL: brutowinst, marge, trend en top 15', async ({ page }) => {
  await boot(page, null, 'nl');
  const t = await brutowinst(page);
  expect(t.zonderVorige).toBe(false);
  expect(t.metVorige).toBe(true);
  expect(t.marge).toEqual(['75%', '\u2014', 'is-low', '', 'is-none']);
  expect(t.sub).toEqual(['Nog geen kostprijzen', 'over 44% van de omzet']);
  expect(t.kop).toBe('Brutowinst per week');
  expect(t.piek).toBe('Beste week: Wk 2, \u20ac15.');
  expect(t.zichtbaar).toEqual([15, 5, 'Toon alle 20', 20, 'Toon minder']);
  expect(t.balk).toEqual([100, 5]);
});

test('Rapportage DE: brutowinstteksten uit de catalogus', async ({ page }) => {
  await boot(page, DE, 'de');
  const t = await brutowinst(page);
  expect(t.kop).toBe('Bruttogewinn pro Woche');
  expect(t.sub[1]).toBe('auf 44% des Umsatzes');
});

// Grafiek met lagen (dec 2026): omzet + brutowinst op één euro-as, bestellingen apart,
// vorige periode gestippeld en per vak uitgelijnd.
function lagen(page) {
  return page.evaluate(() => {
    const p = window.__pagina();
    const uit = {};
    p.period = 'month';
    p.kpi.gross_profit = '100.00';
    p.kpi.gross_margin_pct = '74.6';
    p.setChartItems([
      { label: 'Wk 1', revenue_excl: '100', gross_profit: '70', costed_revenue: '90', order_count: 4 },
      { label: 'Wk 2', revenue_excl: '200', gross_profit: '150', costed_revenue: '200', order_count: 6 },
      { label: 'Wk 3', revenue_excl: '0', gross_profit: '0', costed_revenue: '0', order_count: 0, future: true },
    ]);
    uit.zichtbaar = [p.chartItems.length, p.chartSlots.length];
    uit.aan = ['revenue', 'profit', 'orders'].map((k) => p.seriesOn(k));
    uit.kop = p.chartHeading();
    p.toggleSeries('revenue');
    uit.naUitOmzet = [p.chartMetric, p.seriesOn('revenue'), p.seriesOn('profit')];
    p.toggleSeries('profit');
    uit.laatsteBlijft = p.seriesOn('profit');
    p.toggleSeries('revenue');
    uit.weerSamen = [p.seriesOn('revenue'), p.seriesOn('profit')];
    p.toggleSeries('orders');
    uit.bestellingen = ['revenue', 'profit', 'orders'].map((k) => p.seriesOn(k));
    p.toggleSeries('orders');
    p.chartMetric = 'revenue';
    p.chartOverlay = true;
    uit.geoZonder = p.chartGeo().n;
    p._urls = { chart: '/x' };
    p.comparePrev = true;
    p.prevChartItems = [
      { label: 'Wk A', revenue_excl: '50', gross_profit: '30', order_count: 2 },
      { label: 'Wk B', revenue_excl: '60', gross_profit: '40', order_count: 2 },
      { label: 'Wk C', revenue_excl: '70', gross_profit: '50', order_count: 2 },
      { label: 'Wk D', revenue_excl: '80', gross_profit: '60', order_count: 2 },
    ];
    const geo = p.chartGeo();
    uit.geoMet = [geo.n, geo.prev.revenue.length];
    p.tipIndex = 0;
    uit.tip = [p.tipDayLabel(), p.tipMargin(), p.tipPrevText()];
    p.tipIndex = 2;
    uit.tipToekomst = [p.tipHasNow(), p.tipDayLabel()];
    p.tipIndex = -1;
    p.chartItems = p.chartItems.slice();
    uit.inzicht = p.insightPeakText();
    return uit;
  });
}

test('Rapportage NL: grafiek met lagen en vorige periode', async ({ page }) => {
  await boot(page, null, 'nl');
  const t = await lagen(page);
  expect(t.zichtbaar).toEqual([2, 3]);
  expect(t.aan).toEqual([true, true, false]);
  expect(t.kop).toBe('Omzet en brutowinst per week');
  expect(t.naUitOmzet).toEqual(['profit', false, true]);
  expect(t.laatsteBlijft).toBe(true);
  expect(t.weerSamen).toEqual([true, true]);
  expect(t.bestellingen).toEqual([false, false, true]);
  expect(t.geoZonder).toBe(2);
  // De as is deze periode (3 vakken); de 4e week van de vorige periode valt weg.
  expect(t.geoMet).toEqual([3, 3]);
  expect(t.tip).toEqual(['Wk 1 (vorige: Wk A)', '78%', '€50 · €30']);
  expect(t.tipToekomst).toEqual([false, 'Wk 3 (vorige: Wk C)']);
  expect(t.inzicht).toBe('Beste week: Wk 2, €200. Het gat tussen de lijnen is je grondstof; marge 75%.');
});

// Wat telt (productowner 15 dec, 1a 2a 3a): afhaaldag, t/m vandaag, prognose en nog niet betaald.
test('Rapportage NL: wat telt, prognose en eerlijke trend', async ({ page }) => {
  await boot(page, null, 'nl');
  const t = await page.evaluate(() => {
    const p = window.__pagina();
    p.period = 'month';
    p.dateTo = '2026-12-31';
    p.kpi = Object.assign(p.kpi, {
      until: '2026-12-15', revenue_excl: '7384.06', planned_excl: '6734.89', unpaid_excl: '2896.99',
      period_running: true, previous_to: '2026-11-15',
    });
    const uit = { lever: p.countsText(), plan: [p.hasPlanned(), p.prognoseText(), p.plannedText()], open: p.unpaidText(), ref: p.trendRef() };
    p.datum = 'besteld';
    uit.besteld = p.countsText();
    p.kpi.planned_excl = '0.00';
    p.kpi.unpaid_excl = '0.00';
    uit.leeg = [p.hasPlanned(), p.unpaidText()];
    return uit;
  });
  expect(t.lever).toBe('Omzet excl. btw · op afhaal-/bezorgdag · t/m vandaag (15 dec) · betaald en nog niet betaald');
  expect(t.besteld).toBe('Omzet excl. btw · op besteldag · t/m vandaag (15 dec) · betaald en nog niet betaald');
  expect(t.plan).toEqual([true, 'Prognose € 14.118,95', '€ 6.734,89 al besteld na vandaag']);
  expect(t.open).toBe('waarvan € 2.896,99 nog niet betaald');
  expect(t.ref).toBe('vs vorige maand t/m 15 nov');
  expect(t.leeg).toEqual([false, '']);
});
