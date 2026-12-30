// Browser-unit-test voor de bedragen op het scherm van een bestelling (NL-23f).
//
// Het script neemt de totalen over van de server. De rekenwaarden (orderTotal, lineTotal,
// verschilTekst: tekst met punt en twee decimalen) blijven wat ze waren; alleen de `x-text` in de
// templates maakt ze op via static/js/backoffice/bedrag.js, in dezelfde notatie als het filter
// `bedrag`. Deze test voert de echte `x-text`-expressies uit de templates uit tegen het echte
// component, en bewaakt dat wat naar de server gaat een kale tekst met punt blijft.

const { test, expect } = require('@playwright/test');

const DATA = {
  orderId: 7, isStaff: true, molliePaidAmount: '1500.00', splitLogs: {},
  verschilBedrag: '1128.55', verschilViaMollie: true,
  orderLines: [
    { id: 1, productName: 'Bruidstaart', quantity: 1, unitPriceIncl: '1128.55', totalIncl: '1128.55',
      totalPriceExcl: '1035.37', totalTax: '93.18', promoDiscount: '0.00', taxRatePct: 9,
      customText: 'Hoera', customTextFeeIncl: '2.50',
      selectedOptions: [{ name: 'Bladgoud', price_incl: '1250.00' }, { name: 'Gesneden', price_incl: '0.5' }, { name: 'Gewoon' }] },
    { id: 2, productName: 'Desem', quantity: 2, unitPriceIncl: '5.00', totalIncl: '9.06',
      totalPriceExcl: '8.31', totalTax: '0.75', promoDiscount: '0.94', taxRatePct: 9 },
  ],
};
const SJABLONEN = [
  'orders/detail/_overzicht_payment_card.html',
  'orders/detail/_order_lines.html',
  'orders/detail/_modal_refund_difference.html',
  'orders/detail/_modal_split_table.html',
];

async function laad(page, lang) {
  await page.goto('/');
  await page.evaluate(([data, lang]) => {
    document.documentElement.setAttribute('lang', lang);
    const el = document.createElement('script');
    el.type = 'application/json';
    el.id = 'order-data-json';
    el.textContent = JSON.stringify(data);
    document.body.appendChild(el);
    window.matchMedia = () => ({ matches: false, addEventListener() {} });
    window.Alpine = { data: (name, fn) => { window.__orderDetail = fn; } };
  }, [DATA, lang]);
  for (const script of ['backoffice/bedrag', 'order-detail-korting', 'order-detail-split', 'order-detail-refund', 'order-detail']) {
    await page.addScriptTag({ url: `/static/js/${script}.js` });
  }
  await page.evaluate(() => document.dispatchEvent(new Event('alpine:init')));
}

// Voert elke `x-text` met een bedrag uit zoals Alpine dat doet: in de scope van het component,
// met de regel, de optie en het deelnummer van de omringende lus.
function schermteksten(page) {
  return page.evaluate(async (sjablonen) => {
    const c = window.__orderDetail();
    c.init();
    c.openSplitModal();
    c.splitAllocations[1][0] = 1;
    c.splitAllocations[2][0] = 2;
    const uit = {};
    for (const pad of sjablonen) {
      const html = (await (await fetch('/templates/' + pad)).text())
        // De vertaalde zin staat in de template als Django-variabele; hier de Nederlandse bron.
        .replace("{{ t_totaal|escapejs }}", 'Totaal %(bedrag)s')
        .replace("{{ t_actiekorting|escapejs }}", 'Actiekorting %(bedrag)s (in het regeltotaal)');
      const expressies = Array.from(html.matchAll(/x-text="([^"]*BoBedrag[^"]*)"/g)).map((m) => m[1]);
      uit[pad] = expressies.map((e) => {
        const lijn = /lineDiscount/.test(e) ? c.orderLines[1] : c.orderLines[0];
        const per = (opt) => new Function('c', 'line', 'opt', 'j', 'with (c) { return ' + e + '; }')(c, lijn, opt, 1);
        return /\bopt\b/.test(e) ? lijn.selectedOptions.map(per) : per(null);
      });
    }
    uit.rekenwaarden = [c.orderTotal, c.orderTotalExcl, c.orderTotalTax, c.lineTotal(c.orderLines[0]), c.verschilTekst(), c.childTotal(1)];
    uit.verschil = c.paymentDiffText;
    c.molliePaidAmount = 100;
    uit.bij = c.paymentDiffText;
    return uit;
  }, SJABLONEN);
}

test('NL: bedragen met duizendpunt en minteken, in elke x-text van het scherm', async ({ page }) => {
  await laad(page, 'nl');
  const t = await schermteksten(page);
  expect(t['orders/detail/_overzicht_payment_card.html']).toEqual(['€ 1.043,68', '€ 93,93', '€ 1.137,61', '€ 1.128,55']);
  expect(t['orders/detail/_order_lines.html']).toEqual([
    'Totaal € 1.137,61',
    'Actiekorting -€ 0,94 (in het regeltotaal)',
    ['Bladgoud +€ 1.250,00', 'Gesneden +€ 0,50', 'Gewoon'],
    ' +€ 2,50',
    '€ 1.128,55',
    '€ 1.128,55',
  ]);
  expect(t['orders/detail/_modal_refund_difference.html']).toEqual(['€ 1.128,55', '€ 1.128,55']);
  expect(t['orders/detail/_modal_split_table.html']).toEqual(['€ 1.138,55']);
  expect(t.verschil).toBe('€ 362,39 terug te geven');
  expect(t.bij).toBe('€ 1.037,61 bij te betalen');
});

test('EN en DE: dezelfde plekken volgen de paginataal', async ({ page }) => {
  await laad(page, 'en');
  let t = await schermteksten(page);
  expect(t['orders/detail/_overzicht_payment_card.html']).toEqual(['€1,043.68', '€93.93', '€1,137.61', '€1,128.55']);
  expect(t['orders/detail/_order_lines.html'].slice(0, 2)).toEqual(['Totaal €1,137.61', 'Actiekorting -€0.94 (in het regeltotaal)']);
  await laad(page, 'de');
  t = await schermteksten(page);
  expect(t['orders/detail/_modal_refund_difference.html']).toEqual(['1.128,55 €', '1.128,55 €']);
  expect(t['orders/detail/_order_lines.html'][1]).toBe('Actiekorting -0,94 € (in het regeltotaal)');
});

test('de rekenwaarden blijven tekst met punt en twee decimalen, in elke taal', async ({ page }) => {
  for (const lang of ['nl', 'fr']) {
    await laad(page, lang);
    const t = await schermteksten(page);
    expect(t.rekenwaarden).toEqual(['1137.61', '1043.68', '93.93', '1128.55', '1128.55', 1138.55]);
  }
});

test('verschil terugstorten: naar de server gaat het kale bedrag, niet de schermtekst', async ({ page }) => {
  await laad(page, 'nl');
  const verzoek = await page.evaluate(async () => {
    const c = window.__orderDetail();
    c.init();
    c._getCsrfToken = () => 'x';
    const gezien = [];
    window.fetch = (url, opties) => {
      gezien.push([url, opties.body.toString()]);
      return new Promise(() => {});
    };
    c.verschilTerugstorten();
    return gezien;
  });
  expect(verzoek).toEqual([['/orders/7/refund/verschil/', 'bedrag=1128.55']]);
});
