// Browser-unit-test voor de teksten van het tafelpaneel van de kassa in de paginataal (BO02T069):
// static/js/kassa/tafel_paneel.js. NL blijft woordelijk gelijk (ook zonder catalogus); een andere
// taal krijgt de teksten uit de catalogus. De foutreden van de server blijft zoals hij komt.

const { test, expect } = require('@playwright/test');

const EN = {
  '%(minuten)s min stil': '%(minuten)s min idle',
  '%(naam)s is inmiddels vrij.': '%(naam)s is free now.',
  '%(naam)s geopend. Mandje bewaard: %(aantal)s regel(s) · %(bedrag)s': '%(naam)s opened. Basket kept: %(aantal)s line(s) · %(bedrag)s',
  'Het mandje is leeg.': 'The basket is empty.',
  '%(bedrag)s - erbij zetten': '%(bedrag)s - add to it',
  '%(seats)s pers. - vrij': '%(seats)s seats - free',
  'Niet gelukt.': 'That did not work.',
  'Afbreken mislukt.': 'Cancelling failed.',
  '%(naam)s afgerekend': '%(naam)s paid',
  'Betaling mislukt of verlopen; de tafel staat er nog.': 'Payment failed or expired; the table is still there.',
  'Die regel staat niet meer op de tafel.': 'That line is no longer on the table.',
};

async function uitkomst(page, catalogus) {
  await page.goto('/');
  await page.evaluate((catalogus) => {
    if (catalogus) window.django = { gettext: (s) => catalogus[s] || s };
  }, catalogus);
  await page.addScriptTag({ url: '/static/js/kassa/tafel_paneel.js' });
  return page.evaluate(async () => {
    const toasts = [];
    window.showToast = (soort, tekst) => toasts.push(tekst);
    const m = window.kassaTafelPaneelMixin();
    const basis = Object.assign(m, {
      orderLines: [],
      orderTotal: 12,
      formatPrice: (x) => '€' + x,
      zaalBedrag: (x) => '€' + x,
      zaalTafels: [],
      zaalActief: { id: 3, naam: 'Terras 3' },
      zaalBezig: false,
      zaalPin: null,
      zaalQr: null,
      zaalBitcoin: null,
      rekBezig: false,
      rekRegels: [],
      rekStand: 'afrekenen',
      rekTerug: () => {},
      rekLaadRegels: () => {},
      _rekVerversActief: () => {},
      _verseTafel: () => null,
      laadZaal: () => Promise.resolve(),
      _errText: () => '',
      _postZaal: () => Promise.resolve({ ok: false, data: null }),
    });
    const tafel = { naam: 'Terras 3', id: 3, bezet: true, seats: 4, bedrag: '35.00', stil_minuten: 12 };
    const stil = basis.tegelStil(tafel);
    const labels = [basis.opslaanLabel(tafel), basis.opslaanLabel({ seats: 4, bezet: false })];
    await basis.openTafel(tafel);
    basis.openSaveTable();
    basis._meldMandjeBewaard(tafel);
    basis.orderLines = [{}, {}];
    basis._meldMandjeBewaard(tafel);
    await basis._startTafelBetaling('/x/', 'zaalQr');
    await basis._afbrekenTafelBetaling('/x/', 'zaalQr');
    basis._postZaal = () => Promise.resolve({
      ok: true,
      data: { regels: [{ naam: 'Koffie', aantal: 1, bedrag: '3', line_id: 5 }] },
    });
    await basis._corrigeer({ line_id: 99, aantal: 1 }, 1);
    for (const state of ['paid', 'failed']) {
      window.fetch = () => Promise.resolve({ ok: true, json: () => Promise.resolve({ state }) });
      basis.zaalQr = { order_id: 7 };
      basis._startTafelPoll(tafel);
      await new Promise((r) => setTimeout(r, 2700));
    }
    return { stil, labels, toasts };
  });
}

test('BO02T069 NL zonder catalogus: woordelijk gelijk', async ({ page }) => {
  const u = await uitkomst(page, null);
  expect(u.stil).toBe('12 min stil');
  expect(u.labels).toEqual(['€35.00 - erbij zetten', '4 pers. - vrij']);
  expect(u.toasts).toEqual([
    'Terras 3 is inmiddels vrij.',
    'Het mandje is leeg.',
    'Terras 3 geopend. Mandje bewaard: 2 regel(s) · €12',
    'Niet gelukt.',
    'Afbreken mislukt.',
    'Die regel staat niet meer op de tafel.',
    'Terras 3 afgerekend',
    'Betaling mislukt of verlopen; de tafel staat er nog.',
  ]);
});

test('BO02T069 EN uit de catalogus', async ({ page }) => {
  const u = await uitkomst(page, EN);
  expect(u.stil).toBe('12 min idle');
  expect(u.labels).toEqual(['€35.00 - add to it', '4 seats - free']);
  expect(u.toasts).toEqual([
    'Terras 3 is free now.',
    'The basket is empty.',
    'Terras 3 opened. Basket kept: 2 line(s) · €12',
    'That did not work.',
    'Cancelling failed.',
    'That line is no longer on the table.',
    'Terras 3 paid',
    'Payment failed or expired; the table is still there.',
  ]);
});
