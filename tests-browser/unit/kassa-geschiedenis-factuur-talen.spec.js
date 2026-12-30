// Browser-unit-test voor de teksten van "Factuur sturen" in de geschiedenis van de kassa in de
// paginataal (BO02T059): static/js/kassa/geschiedenis_factuur.js. NL blijft woordelijk gelijk
// (ook zonder catalogus); een andere taal krijgt de zinnen uit de catalogus. Het factuurnummer en
// het adres komen van de server en staan er één keer in, ook als ze zelf iets als %(email)s bevatten.

const { test, expect } = require('@playwright/test');

const EN = {
  'Factuur opnieuw sturen': 'Resend invoice',
  'Factuur sturen': 'Send invoice',
  'Factuur %(nummer)s gemaakt, maar de mail is niet verstuurd.': 'Invoice %(nummer)s created, but the email was not sent.',
  'Factuur %(nummer)s verstuurd naar %(email)s': 'Invoice %(nummer)s sent to %(email)s',
  'Netwerkfout. Probeer opnieuw.': 'Network error. Please try again.',
};

async function uitkomst(page, catalogus) {
  await page.goto('/');
  await page.evaluate((catalogus) => {
    if (catalogus) window.django = { gettext: (s) => catalogus[s] || s };
  }, catalogus);
  await page.addScriptTag({ url: '/static/js/kassa/geschiedenis_factuur.js' });
  return page.evaluate(async () => {
    const f = window.kassaGeschiedenisFactuur();
    window.fetch = () => Promise.reject(new Error('offline'));
    f.openFactuur({ id: 3, status: 'completed' });
    await new Promise((klaar) => setTimeout(klaar, 20));
    return {
      knop: [f.factuurKnopTekst({}), f.factuurKnopTekst({ is_invoiced: true })],
      netwerk: f.factuurError,
      regel: [
        f.factuurRegel({ _factuur: { nummer: 'F-1', verstuurd: false } }),
        f.factuurRegel({ _factuur: { nummer: 'F-1', verstuurd: true, email: 'klant@%(nummer)s.nl' } }),
        f.factuurRegel({}),
      ],
    };
  });
}

test('BO02T059 NL zonder catalogus: woordelijk gelijk', async ({ page }) => {
  expect(await uitkomst(page, null)).toEqual({
    knop: ['Factuur sturen', 'Factuur opnieuw sturen'],
    netwerk: 'Netwerkfout. Probeer opnieuw.',
    regel: [
      'Factuur F-1 gemaakt, maar de mail is niet verstuurd.',
      'Factuur F-1 verstuurd naar klant@%(nummer)s.nl',
      '',
    ],
  });
});

test('BO02T059 EN uit de catalogus', async ({ page }) => {
  expect(await uitkomst(page, EN)).toEqual({
    knop: ['Send invoice', 'Resend invoice'],
    netwerk: 'Network error. Please try again.',
    regel: [
      'Invoice F-1 created, but the email was not sent.',
      'Invoice F-1 sent to klant@%(nummer)s.nl',
      '',
    ],
  });
});
