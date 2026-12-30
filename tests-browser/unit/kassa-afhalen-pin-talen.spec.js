// Browser-unit-test voor de meldingen van de pinbetaling bij het afhalen in de paginataal
// (BO02T050): static/js/kassa/afhalen_pin.js. NL blijft woordelijk gelijk (ook zonder
// catalogus); een andere taal krijgt de zinnen uit de catalogus.

const { test, expect } = require('@playwright/test');

const EN = {
  'Netwerkfout. Probeer opnieuw.': 'Network error. Please try again.',
  'Betaling mislukt of geannuleerd op de terminal.': 'Payment failed or was cancelled on the terminal.',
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
  }, [catalogus, EN_CTX]);
  // Zelfde volgorde als kassa/templates/kassa/shell.html: afhalen.js legt de mixins uit
  // pin_feedback.js en afhaal_splitsen.js (metDeel) over de pin-mixin heen.
  await page.addScriptTag({ url: '/static/js/kassa/pin_feedback.js' });
  await page.addScriptTag({ url: '/static/js/kassa/afhalen_pin.js' });
  await page.addScriptTag({ url: '/static/js/kassa/afhaal_splitsen.js' });
  await page.addScriptTag({ url: '/static/js/kassa/afhalen.js' });
  return page.evaluate(async () => {
    const wacht = (ms) => new Promise((klaar) => setTimeout(klaar, ms));
    const order = { id: 7, total: '10.00' };
    const a = window.kassaAfhalen();
    window.fetch = () => Promise.reject(new Error('offline'));
    a.startPinTerminal(order);
    await wacht(20);
    const netwerk = a.actionError;
    a.actionError = '';
    a.busy = false;
    a.pinOrderId = 7;
    window.fetch = () => Promise.resolve({ ok: true, json: () => Promise.resolve({ state: 'failed' }) });
    a._startPinPoll(7);
    await wacht(2200);
    a._stopPinPoll();
    const mislukt = a.actionError;
    const b = window.kassaAfhalen();
    b.orders = [order];
    b.pinOrderId = 7;
    window.fetch = () => Promise.resolve({ ok: true, json: () => Promise.resolve({ state: 'paid' }) });
    b._startPinPoll(7);
    await wacht(2200);
    b._stopPinPoll();
    return { netwerk, mislukt, klaar: b.doneVia };
  });
}

test('BO02T050 NL zonder catalogus: woordelijk gelijk', async ({ page }) => {
  expect(await uitkomst(page, null)).toEqual({
    netwerk: 'Netwerkfout. Probeer opnieuw.',
    mislukt: 'Betaling mislukt of geannuleerd op de terminal.',
    klaar: 'Pin',
  });
});

test('BO02T050 EN uit de catalogus', async ({ page }) => {
  expect(await uitkomst(page, EN)).toEqual({
    netwerk: 'Network error. Please try again.',
    mislukt: 'Payment failed or was cancelled on the terminal.',
    klaar: 'Card',
  });
});
