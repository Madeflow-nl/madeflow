// Browser-unit-test voor de teksten van de verkoop-controller van de kassa in de paginataal
// (BO02T037): static/js/kassa/verkoop.js. NL blijft woordelijk gelijk (ook zonder catalogus);
// een andere taal krijgt de teksten uit de catalogus, tekst van de server of van de bakkerij
// (locatienaam, status van de pinautomaat) blijft zoals hij komt.

const { test, expect } = require('@playwright/test');

const EN = {
  'Netwerkfout. Probeer opnieuw.': 'Network error. Please try again.',
  'Er is nog geen pinautomaat gekoppeld.': 'No card terminal has been linked yet.',
  'Pinautomaten': 'Card terminals',
  'status onbekend': 'status unknown',
  'Contant': 'Cash',
  'Online betaling': 'Online payment',
};
const EN_CTX = { betaalknop: { Pin: 'Card' } };

async function uitkomst(page, catalogus) {
  await page.goto('/');
  await page.evaluate(([catalogus, ctx]) => {
    if (catalogus) {
      window.django = {
        gettext: (s) => catalogus[s] || s,
        pgettext: (c, s) => (ctx[c] && ctx[c][s]) || s,
      };
    }
    // De losse-bonmixin heeft zijn eigen script; hier alleen de twee haken die verkoop.js gebruikt.
    window.kassaLosseBonMixin = () => ({ initLosseBon() {}, metLosseBon: (p) => p });
  }, [catalogus, EN_CTX]);
  await page.addScriptTag({ url: '/static/js/kassa/cart.js' });
  await page.addScriptTag({ url: '/static/js/kassa/pin_feedback.js' });
  await page.addScriptTag({ url: '/static/js/kassa/verkoop_betalen.js' });
  await page.addScriptTag({ url: '/static/js/kassa/verkoop.js' });
  return page.evaluate(async () => {
    const v = window.kassaVerkoop();
    v.pinTerminals = [];
    v.selectedTerminalId = null;
    v.startPinSale();
    const geenPin = v.errorMsg;
    window.fetch = () => Promise.reject(new Error('offline'));
    v.errorMsg = '';
    v.finalizeSale('contant');
    await new Promise((klaar) => setTimeout(klaar, 20));
    const netwerk = v.errorMsg;
    v.pinTerminals = [{ id: 1, label: 'Balie', location: '', status: '' }, { id: 2, label: 'Terras', location: 'Terras', model: 'A920', status_label: 'Online' }];
    return {
      geenPin,
      netwerk,
      groepen: v.terminalGroups().map((g) => g.location),
      meta: [v.terminalMeta(v.pinTerminals[0]), v.terminalMeta(v.pinTerminals[1])],
      methoden: ['contant', 'pin', 'mollie', 'onbekend'].map((m) => v.methodLabel(m)),
    };
  });
}

test('BO02T037 NL zonder catalogus: woordelijk gelijk', async ({ page }) => {
  const u = await uitkomst(page, null);
  expect(u.geenPin).toBe('Er is nog geen pinautomaat gekoppeld.');
  expect(u.netwerk).toBe('Netwerkfout. Probeer opnieuw.');
  expect(u.groepen).toEqual(['Pinautomaten', 'Terras']);
  expect(u.meta).toEqual(['status onbekend', 'A920 · Online']);
  expect(u.methoden).toEqual(['Contant', 'Pin', 'Online betaling', 'onbekend']);
});

test('BO02T037 EN uit de catalogus: meldingen vertaald, namen van de bakkerij niet', async ({ page }) => {
  const u = await uitkomst(page, EN);
  expect(u.geenPin).toBe('No card terminal has been linked yet.');
  expect(u.netwerk).toBe('Network error. Please try again.');
  expect(u.groepen).toEqual(['Card terminals', 'Terras']);
  expect(u.meta).toEqual(['status unknown', 'A920 · Online']);
  expect(u.methoden).toEqual(['Cash', 'Card', 'Online payment', 'onbekend']);
});
