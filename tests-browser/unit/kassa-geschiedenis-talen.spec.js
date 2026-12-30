// Browser-unit-test voor de teksten van de geschiedenis-controller van de kassa in de paginataal
// (BO02T057): static/js/kassa/geschiedenis.js. NL blijft woordelijk gelijk (ook zonder catalogus);
// een andere taal krijgt de teksten uit de catalogus en de dagnaam via Intl in de paginataal.
// De foutreden van de server blijft zoals hij komt.

const { test, expect } = require('@playwright/test');

const EN = {
  'Geschiedenis kon niet geladen worden.': 'History could not be loaded.',
  'Netwerkfout bij laden.': 'Network error while loading.',
  'Netwerkfout. Probeer opnieuw.': 'Network error. Please try again.',
  'Er ging iets mis. Controleer en probeer opnieuw.': 'Something went wrong. Check and try again.',
  'Onbekend': 'Unknown',
  'Vandaag': 'Today',
  'Gisteren': 'Yesterday',
  'Kassa-verkoop': 'Till sale',
  'Afgehaalde bestelling': 'Collected order',
  'Online': 'Online',
  'Online betaling': 'Online payment',
  'Betaald': 'Paid',
  'Contant': 'Cash',
  'Op rekening': 'On account',
};
const EN_CTX = { betaalknop: { Pin: 'Card' } };

async function uitkomst(page, catalogus, taal) {
  await page.goto('/');
  await page.evaluate(([catalogus, ctx, taal]) => {
    document.documentElement.setAttribute('lang', taal);
    if (catalogus) {
      window.django = {
        gettext: (s) => catalogus[s] || s,
        pgettext: (c, s) => (ctx[c] && ctx[c][s]) || s,
      };
    }
  }, [catalogus, EN_CTX, taal]);
  await page.addScriptTag({ url: '/static/js/kassa/geschiedenis_factuur.js' });
  await page.addScriptTag({ url: '/static/js/kassa/geschiedenis.js' });
  return page.evaluate(async () => {
    const wacht = (ms) => new Promise((klaar) => setTimeout(klaar, ms));
    const g = window.kassaGeschiedenis();
    window.fetch = () => Promise.resolve({ ok: false, json: () => Promise.resolve(null) });
    g.load();
    await wacht(20);
    const laadfout = g.loadError;
    window.fetch = () => Promise.reject(new Error('offline'));
    g.load();
    await wacht(20);
    const netwerk = g.loadError;
    const iso = (aantal) => {
      const d = new Date();
      d.setDate(d.getDate() - aantal);
      return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0');
    };
    const labels = (o) => [g.payLabel(o)];
    return {
      laadfout,
      netwerk,
      dagen: [g.dayLabel(''), g.dayLabel(iso(0)), g.dayLabel(iso(1))],
      oud: g.dayLabel('2026-10-03'),
      sub: [
        g.histSub({ created_via: 'kassa', order_time: '10:15' }),
        g.histSub({ created_via: 'shop', pickup_time: '14:30' }),
      ],
      betaal: [
        { payment_method: 'mollie', created_via: 'kassa' },
        { payment_method: 'mollie', created_via: 'kassa', online_betaalwijze: 'iDEAL' },
        { payment_method: 'mollie', created_via: 'shop' },
        { payment_method: 'pin' },
        { payment_method: 'cod' },
        { payment_method: 'on_account' },
        { payment_paid: true },
        {},
      ].map((o) => g.payLabel(o)),
      fout: [g._errText(null), g._errText({ detail: 'Order is al geretourneerd.' })],
      lang: document.documentElement.getAttribute('lang'),
    };
  });
}

test('BO02T057 NL zonder catalogus: woordelijk gelijk', async ({ page }) => {
  const u = await uitkomst(page, null, 'nl');
  expect(u.laadfout).toBe('Geschiedenis kon niet geladen worden.');
  expect(u.netwerk).toBe('Netwerkfout bij laden.');
  expect(u.dagen).toEqual(['Onbekend', 'Vandaag', 'Gisteren']);
  expect(u.oud).toBe('za 3 okt');
  expect(u.sub).toEqual(['Kassa-verkoop · 10:15', 'Afgehaalde bestelling · 14:30']);
  expect(u.betaal).toEqual(['Online betaling', 'iDEAL', 'Online', 'Pin', 'Contant', 'Op rekening', 'Betaald', '']);
  expect(u.fout).toEqual(['Er ging iets mis. Controleer en probeer opnieuw.', 'Order is al geretourneerd.']);
});

test('BO02T057 EN uit de catalogus: dagnaam in de paginataal, tekst van de server niet', async ({ page }) => {
  const u = await uitkomst(page, EN, 'en');
  expect(u.laadfout).toBe('History could not be loaded.');
  expect(u.netwerk).toBe('Network error while loading.');
  expect(u.dagen).toEqual(['Unknown', 'Today', 'Yesterday']);
  expect(u.oud).toBe('Sat 3 Oct');
  expect(u.sub).toEqual(['Till sale · 10:15', 'Collected order · 14:30']);
  expect(u.betaal).toEqual(['Online payment', 'iDEAL', 'Online', 'Card', 'Cash', 'On account', 'Paid', '']);
  expect(u.fout).toEqual(['Something went wrong. Check and try again.', 'Order is al geretourneerd.']);
});

test('BO02T057 FR: dagnaam in het Frans', async ({ page }) => {
  const u = await uitkomst(page, null, 'fr');
  expect(u.oud).toBe('sam. 3 oct.');
});
