// Browser-unit-test voor de reserveringsmelding van de kassa in de paginataal (BO02T042):
// static/js/kassa/reserveringsmelding.js. NL blijft woordelijk gelijk (ook zonder catalogus);
// een andere taal krijgt hele zinnen uit de catalogus, naam en producten komen ongewijzigd binnen.

const { test, expect } = require('@playwright/test');

const DE = {
  'ONLINE RESERVERING · BETAALD': 'ONLINE-RESERVIERUNG · BEZAHLT',
  'BETAALD MAAR OP · GELD TERUG': 'BEZAHLT, ABER AUSVERKAUFT · GELD ZURÜCK',
  '1 van %(aantal)s': '1 von %(aantal)s',
  'Leg apart voor %(naam)s': 'Zurücklegen für %(naam)s',
  'haalt vandaag vóór %(tijd)s': 'holt heute vor %(tijd)s ab',
  '%(bedrag)s betaald': '%(bedrag)s bezahlt',
  'Het brood was al weg. %(bedrag)s gaat automatisch terug; de klant krijgt een mail.':
    'Das Brot war schon weg. %(bedrag)s wird automatisch zurückerstattet; der Kunde erhält eine E-Mail.',
  'Gezien, ligt apart': 'Gesehen, zurückgelegt',
  Gezien: 'Gesehen',
};

const MELDINGEN = [
  { id: 1, soort: 'betaald', naam: 'Jan %(naam)s', telefoon: '06 1234', ophalen_voor: '14:00', bedrag: 7.5,
    regels: [{ aantal: 2, naam: 'Volkoren' }] },
  { id: 2, soort: 'op', naam: 'Piet', bedrag: 3, regels: [{ aantal: 1, naam: 'Spelt' }] },
];

async function melding(page, catalogus) {
  await page.goto('/');
  await page.evaluate(([catalogus, meldingen]) => {
    if (catalogus) window.django = { gettext: (s) => catalogus[s] || s };
    document.body.innerHTML = '<div id="reservering-melding" hidden data-url="/m" data-gezien-url="/g"></div>';
    window.fetch = () => Promise.resolve({ ok: true, json: () => Promise.resolve({ meldingen }) });
  }, [catalogus, MELDINGEN]);
  await page.addScriptTag({ url: '/static/js/kassa/reserveringsmelding.js' });
  await page.waitForSelector('#reservering-melding .rm-kaart');
  const tekst = (sel) => page.locator('#reservering-melding ' + sel).textContent();
  const eerste = { label: await tekst('.rm-label'), titel: await tekst('.rm-titel'), info: await tekst('.rm-info'), knop: await tekst('.rm-knop') };
  await page.evaluate(() => {
    window.fetch = () => Promise.resolve({ ok: true, json: () => Promise.resolve({}) });
    document.querySelector('#reservering-melding .rm-knop').click();
  });
  await page.waitForFunction(() => document.querySelector('#reservering-melding .rm-titel').textContent === 'Piet');
  const tweede = { label: await tekst('.rm-label'), info: await tekst('.rm-info'), knop: await tekst('.rm-knop') };
  return { eerste, tweede };
}

test('BO02T042 NL zonder catalogus: woordelijk gelijk', async ({ page }) => {
  const u = await melding(page, null);
  expect(u.eerste).toEqual({
    label: 'ONLINE RESERVERING · BETAALD · 1 van 2',
    titel: 'Leg apart voor Jan %(naam)s',
    info: '06 1234 · haalt vandaag vóór 14:00 · € 7,50 betaald',
    knop: 'Gezien, ligt apart',
  });
  expect(u.tweede).toEqual({
    label: 'BETAALD MAAR OP · GELD TERUG',
    info: 'Het brood was al weg. € 3,00 gaat automatisch terug; de klant krijgt een mail.',
    knop: 'Gezien',
  });
});

test('BO02T042 DE uit de catalogus: hele zinnen, naam onvertaald', async ({ page }) => {
  const u = await melding(page, DE);
  expect(u.eerste).toEqual({
    label: 'ONLINE-RESERVIERUNG · BEZAHLT · 1 von 2',
    titel: 'Zurücklegen für Jan %(naam)s',
    info: '06 1234 · holt heute vor 14:00 ab · € 7,50 bezahlt',
    knop: 'Gesehen, zurückgelegt',
  });
  expect(u.tweede).toEqual({
    label: 'BEZAHLT, ABER AUSVERKAUFT · GELD ZURÜCK',
    info: 'Das Brot war schon weg. € 3,00 wird automatisch zurückerstattet; der Kunde erhält eine E-Mail.',
    knop: 'Gesehen',
  });
});
