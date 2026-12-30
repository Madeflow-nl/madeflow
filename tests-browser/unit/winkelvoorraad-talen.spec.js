// Browser-unit-test voor Winkelvoorraad nu in de paginataal (BO03T009):
// static/js/backoffice/winkelvoorraad.js. NL blijft woordelijk gelijk (ook zonder catalogus).

const { test, expect } = require('@playwright/test');

const CATALOGI = {
  en: {
    'bijgewerkt %(tijd)s': 'updated %(tijd)s',
    'winkel open tot %(tijd)s': 'shop open until %(tijd)s',
    'winkel dicht': 'shop closed',
    'moest %(gepland)s · werd %(gebakken)s': 'planned %(gepland)s · baked %(gebakken)s',
    'moest %(gepland)s · wacht op de wekker': 'planned %(gepland)s · waiting for the oven timer',
    'Opslaan mislukt.': 'Saving failed.',
    '%(naam)s: er is %(aantal)s meer verkocht of gereserveerd dan er ligt. Tel het brood en corrigeer.': [
      '%(naam)s: %(aantal)s more sold or reserved than is on the shelf. Count the bread and correct it.',
      '%(naam)s: %(aantal)s more sold or reserved than are on the shelf. Count the bread and correct it.',
    ],
  },
  fr: {
    'bijgewerkt %(tijd)s': 'mis à jour à %(tijd)s',
    'winkel dicht': 'boutique fermée',
    'moest %(gepland)s · werd %(gebakken)s': 'prévu %(gepland)s · cuit %(gebakken)s',
  },
};

async function component(page, taal, catalogus) {
  await page.goto('/');
  await page.evaluate(({ taal, catalogus }) => {
    document.documentElement.setAttribute('lang', taal);
    if (catalogus) {
      window.django = {
        gettext: (s) => (typeof catalogus[s] === 'string' ? catalogus[s] : s),
        ngettext: (een, meer, n) => {
          const eigen = catalogus[een];
          if (eigen) return n === 1 ? eigen[0] : eigen[1];
          return n === 1 ? een : meer;
        },
      };
    }
    const data = document.createElement('script');
    data.type = 'application/json';
    data.id = 'winkelvoorraad-data';
    data.textContent = JSON.stringify({
      dag: '2026-11-17',
      bijgewerkt: '2026-11-17T08:45:00',
      winkel: { aangewezen: true, open: true, sluit_om: '17:30' },
      broden: [],
      bereidingen: [],
    });
    document.body.appendChild(data);
    window.Alpine = { data(naam, fabriek) { window.__wv = fabriek(); } };
  }, { taal, catalogus });
  await page.addScriptTag({ url: '/static/js/backoffice/winkelvoorraad.js' });
  await page.evaluate(() => document.dispatchEvent(new Event('alpine:init')));
}

function teksten(page) {
  return page.evaluate(() => {
    const wv = window.__wv;
    const brood = { naam: 'Desem', gemeld: true, gepland: 12, gebakken: 10, vrij: -1 };
    const veel = Object.assign({}, brood, { vrij: -3 });
    wv.scherm.winkel.open = false;
    return [wv.ondertitel, wv.planTekst(brood), wv.tekortTekst(brood), wv.tekortTekst(veel),
      wv.planTekst(Object.assign({}, brood, { gemeld: false }))];
  });
}

test('BO03T009 NL zonder catalogus: teksten woordelijk gelijk', async ({ page }) => {
  await component(page, 'nl', null);
  const [onder, plan, een, drie, wacht] = await teksten(page);
  expect(onder).toBe('Dinsdag 17 november · bijgewerkt 08:45 · winkel dicht');
  expect(plan).toBe('moest 12 · werd 10');
  expect(een).toBe('Desem: er is 1 meer verkocht of gereserveerd dan er ligt. Tel het brood en corrigeer.');
  expect(drie).toBe('Desem: er zijn 3 meer verkocht of gereserveerd dan er ligt. Tel het brood en corrigeer.');
  expect(wacht).toBe('moest 12 · wacht op de wekker');
});

test('BO03T009 EN: hele zinnen uit de catalogus, datum in de paginataal', async ({ page }) => {
  await component(page, 'en', CATALOGI.en);
  const [onder, plan, een, drie, wacht] = await teksten(page);
  expect(onder).toBe('Tuesday, November 17 · updated 08:45 · shop closed');
  expect(plan).toBe('planned 12 · baked 10');
  expect(een).toBe('Desem: 1 more sold or reserved than is on the shelf. Count the bread and correct it.');
  expect(drie).toBe('Desem: 3 more sold or reserved than are on the shelf. Count the bread and correct it.');
  expect(wacht).toBe('planned 12 · waiting for the oven timer');
});

test('BO03T009 EN: open tot en mislukt opslaan', async ({ page }) => {
  await component(page, 'en', CATALOGI.en);
  const uit = await page.evaluate(async () => {
    const wv = window.__wv;
    const open = wv.ondertitel;
    wv.$root = { dataset: { correctieUrl: '/x', csrf: 't' } };
    window.fetch = () => Promise.resolve({ ok: false, json: () => Promise.resolve({}) });
    wv.geteld = '3';
    await wv.telOp({ product_id: 1, naam: 'Desem' });
    return [open, wv.telFout];
  });
  expect(uit[0]).toContain('shop open until 17:30');
  expect(uit[1]).toBe('Desem: Saving failed.');
});

test('BO03T009 FR: dag en maand in het Frans', async ({ page }) => {
  await component(page, 'fr', CATALOGI.fr);
  const [onder, plan] = await teksten(page);
  expect(onder).toBe('Mardi 17 novembre · mis à jour à 08:45 · boutique fermée');
  expect(plan).toBe('prévu 12 · cuit 10');
});
