// Browser-unit-test voor de vraag "Toch verkopen?" in de paginataal (BO02T041):
// static/js/kassa/vast_online.js. NL blijft woordelijk gelijk (ook zonder catalogus); een andere
// taal krijgt de teksten uit de catalogus, de productnaam komt er ongewijzigd in.

const { test, expect } = require('@playwright/test');

const DE = {
  'Toch verkopen?': 'Trotzdem verkaufen?',
  'Dit %(product)s ligt vast voor een online reservering (nog %(minuten)s min). Verkoop je het toch, dan krijgt die klant zijn geld terug.':
    '%(product)s ist für eine Online-Reservierung reserviert (noch %(minuten)s Min.). Verkaufst du es trotzdem, bekommt dieser Kunde sein Geld zurück.',
  Nee: 'Nein',
  'Toch verkopen': 'Trotzdem verkaufen',
};

async function vraag(page, catalogus) {
  await page.goto('/');
  await page.evaluate((catalogus) => {
    if (catalogus) window.django = { gettext: (s) => catalogus[s] || s };
  }, catalogus);
  await page.addScriptTag({ url: '/static/js/kassa/vast_online.js' });
  return page.evaluate(() => {
    let doorgegaan = 0;
    const detail = { qty: 2, product: { name: 'Volkoren %(minuten)s', vast_online: { vrij: 1, minuten: 7 } } };
    window.kassaVastOnline(detail, 0, () => { doorgegaan += 1; });
    const kaart = document.querySelector('.rm-kaart');
    return {
      titel: kaart.querySelector('.rm-titel').textContent,
      info: kaart.querySelector('.rm-info').textContent,
      knoppen: Array.from(kaart.querySelectorAll('button')).map((b) => b.textContent),
      doorgegaan,
    };
  });
}

test('BO02T041 NL zonder catalogus: woordelijk gelijk', async ({ page }) => {
  const u = await vraag(page, null);
  expect(u.titel).toBe('Toch verkopen?');
  expect(u.info).toBe(
    'Dit Volkoren %(minuten)s ligt vast voor een online reservering (nog 7 min). Verkoop je het toch, dan krijgt die klant zijn geld terug.'
  );
  expect(u.knoppen).toEqual(['Nee', 'Toch verkopen']);
  expect(u.doorgegaan).toBe(0);
});

test('BO02T041 DE uit de catalogus: productnaam met plaatshouder blijft staan', async ({ page }) => {
  const u = await vraag(page, DE);
  expect(u.titel).toBe('Trotzdem verkaufen?');
  expect(u.info).toBe(
    'Volkoren %(minuten)s ist für eine Online-Reservierung reserviert (noch 7 Min.). Verkaufst du es trotzdem, bekommt dieser Kunde sein Geld zurück.'
  );
  expect(u.knoppen).toEqual(['Nein', 'Trotzdem verkaufen']);
});
