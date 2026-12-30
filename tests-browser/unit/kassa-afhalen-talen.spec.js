// Browser-unit-test voor de teksten van de afhaal-controller van de kassa in de paginataal
// (BO02T049): static/js/kassa/afhalen.js. NL blijft woordelijk gelijk (ook zonder catalogus);
// een andere taal krijgt de teksten uit de catalogus. Tekst van de server (detail van een
// weigering), de naam van de afhaallocatie en de afhaaldatum blijven zoals ze komen.

const { test, expect } = require('@playwright/test');

const EN = {
  'Lijst kon niet geladen worden.': 'The list could not be loaded.',
  'Netwerkfout bij laden.': 'Network error while loading.',
  'Een order moet minstens 1 regel houden.': 'An order must keep at least one line.',
  'Netwerkfout bij wijzigen.': 'Network error while changing.',
  'afhaal %(tijd)s': 'collection %(tijd)s',
  'Er ging iets mis. Controleer en probeer opnieuw.': 'Something went wrong. Check and try again.',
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
  }, [catalogus, EN_CTX]);
  await page.addScriptTag({ url: '/static/js/kassa/afhalen.js' });
  return page.evaluate(async () => {
    const a = window.kassaAfhalen();
    a.$store = { kassaOrders: { search: '' } };
    window.fetch = () => Promise.resolve({ ok: false, json: () => Promise.resolve(null) });
    a.load();
    await new Promise((klaar) => setTimeout(klaar, 20));
    const laadfout = a.loadError;
    window.fetch = () => Promise.reject(new Error('offline'));
    a.load();
    await new Promise((klaar) => setTimeout(klaar, 20));
    const netwerk = a.loadError;
    const order = { id: 1, lines: [{ id: 5, quantity: 1 }] };
    a.removeLine(order, order.lines[0]);
    const eenRegel = a.actionError;
    order.lines.push({ id: 6, quantity: 2 });
    a._postEdit(order);
    await new Promise((klaar) => setTimeout(klaar, 20));
    const wijzigen = a.actionError;
    return {
      laadfout,
      netwerk,
      eenRegel,
      wijzigen,
      sub: a.orderSub({ pickup_time: '14:30', pickup_location_name: 'Winkel' }),
      subDatum: a.orderSub({ pickup_date_display: 'morgen' }),
      fout: [a._errText(null), a._errText({ detail: 'Order is al afgehaald.' })],
      methoden: ['contant', 'pin', 'mollie', 'onbekend'].map((m) => a._methodLabel(m)),
    };
  });
}

test('BO02T049 NL zonder catalogus: woordelijk gelijk', async ({ page }) => {
  const u = await uitkomst(page, null);
  expect(u.laadfout).toBe('Lijst kon niet geladen worden.');
  expect(u.netwerk).toBe('Netwerkfout bij laden.');
  expect(u.eenRegel).toBe('Een order moet minstens 1 regel houden.');
  expect(u.wijzigen).toBe('Netwerkfout bij wijzigen.');
  expect(u.sub).toBe('afhaal 14:30 · Winkel');
  expect(u.subDatum).toBe('morgen');
  expect(u.fout).toEqual(['Er ging iets mis. Controleer en probeer opnieuw.', 'Order is al afgehaald.']);
  expect(u.methoden).toEqual(['Contant', 'Pin', 'Online betaling', 'onbekend']);
});

test('BO02T049 EN uit de catalogus: meldingen vertaald, tekst van de server niet', async ({ page }) => {
  const u = await uitkomst(page, EN);
  expect(u.laadfout).toBe('The list could not be loaded.');
  expect(u.netwerk).toBe('Network error while loading.');
  expect(u.eenRegel).toBe('An order must keep at least one line.');
  expect(u.wijzigen).toBe('Network error while changing.');
  expect(u.sub).toBe('collection 14:30 · Winkel');
  expect(u.subDatum).toBe('morgen');
  expect(u.fout).toEqual(['Something went wrong. Check and try again.', 'Order is al afgehaald.']);
  expect(u.methoden).toEqual(['Cash', 'Card', 'Online payment', 'onbekend']);
});
