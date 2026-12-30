// Browser-unit-test PLAN_LEVERING_ANDERE_DAG COMMIT_5: de lade kiest een andere dag voor één
// levering (levering/, actie datum) of voortaan (wijzig/, pickup_date), met de datum in de
// paginataal in de zinnen van de server.
//
// Draaien: npx playwright test --config=playwright.unit.config.js tests-browser/unit/levering-lade-andere-dag.spec.js

const { test, expect } = require('@playwright/test');

async function lade(page, lang) {
  await page.goto('/');
  await page.evaluate((l) => {
    document.documentElement.lang = l;
    window.addProductMixin = () => ({});
    window.verstuurd = [];
    window.recurringApiCall = (methode, pad, body) => {
      window.verstuurd.push({ methode, pad, body });
      return new Promise(() => {});
    };
  }, lang);
  await page.addScriptTag({ url: '/static/js/webshop/levering_lade.js' });
}

const DATA = {
  schedule_id: 7,
  run_date: '2026-12-26',
  datum_min: '2026-12-04',
  datum_max: '2027-03-03',
  toon_voortaan: true,
  datum_teksten: {
    alleen: 'Alleen %(dag)s',
    voortaan: 'Voortaan op %(weekdag)s',
    voortaan_sub: 'Vanaf %(dag)s elke %(weekdag)s',
    melding_alleen: 'Je bestelling van %(oud)s komt nu op %(dag)s.',
    melding_voortaan: 'Je vaste bestelling komt voortaan op %(weekdag)s, vanaf %(dag)s.',
  },
};

test('alleen deze keer: levering/ met actie datum en NL-zinnen', async ({ page }) => {
  await lade(page, 'nl');
  const uit = await page.evaluate((data) => {
    const l = window.leveringLade();
    l.data = data;
    l.modus = 'datum';
    const leeg = l.datumGeldig();
    l.nieuweDatum = '2026-12-26';
    const zelfde = l.datumGeldig();
    l.nieuweDatum = '2027-06-01';
    const teVer = l.datumGeldig();
    l.nieuweDatum = '2026-12-24';
    const titels = [l.datumTekst('alleen'), l.datumTekst('voortaan'), l.datumTekst('voortaan_sub')];
    l.opslaan();
    return { leeg, zelfde, teVer, titels, verstuurd: window.verstuurd };
  }, DATA);
  expect([uit.leeg, uit.zelfde, uit.teVer]).toEqual([false, false, false]);
  expect(uit.titels).toEqual(['Alleen do 24 dec', 'Voortaan op donderdag', 'Vanaf do 24 dec elke donderdag']);
  expect(uit.verstuurd).toEqual([
    {
      methode: 'POST',
      pad: '/api/order-schedules/7/levering/',
      body: { scope: 'alleen_deze', actie: 'datum', nieuwe_datum: '2026-12-24', run_date: '2026-12-26' },
    },
  ]);
});

test('voortaan: wijzig/ met pickup_date, zonder run_date', async ({ page }) => {
  await lade(page, 'nl');
  const verstuurd = await page.evaluate((data) => {
    const l = window.leveringLade();
    l.data = data;
    l.modus = 'datum';
    l.nieuweDatum = '2026-12-24';
    l.datumScope = 'voortaan';
    l.opslaan();
    return window.verstuurd;
  }, DATA);
  expect(verstuurd).toEqual([
    { methode: 'POST', pad: '/api/order-schedules/7/wijzig/', body: { pickup_date: '2026-12-24' } },
  ]);
});

test('voortaan niet toegestaan: altijd alleen deze keer', async ({ page }) => {
  await lade(page, 'nl');
  const pad = await page.evaluate((data) => {
    const l = window.leveringLade();
    l.data = Object.assign({}, data, { toon_voortaan: false });
    l.modus = 'datum';
    l.nieuweDatum = '2026-12-24';
    l.datumScope = 'voortaan';
    l.opslaan();
    return window.verstuurd[0].pad;
  }, DATA);
  expect(pad).toBe('/api/order-schedules/7/levering/');
});

test('datum in de paginataal (de, fr)', async ({ page }) => {
  for (const [lang, weekdag] of [
    ['de', 'Donnerstag'],
    ['fr', 'jeudi'],
  ]) {
    await lade(page, lang);
    const tekst = await page.evaluate((data) => {
      const l = window.leveringLade();
      l.data = data;
      l.nieuweDatum = '2026-12-24';
      return l.datumTekst('voortaan');
    }, DATA);
    expect(tekst).toBe('Voortaan op ' + weekdag);
  }
});

// COMMIT_8: op de nieuwe dag staat een losse bestelling. De 409 met vraag 'samenvoegen' is geen
// fout maar een keuze; erbij of apart gaat met `samenvoegen` true/false terug naar levering/.
async function ladeMetAntwoord(page, status, antwoord) {
  await lade(page, 'nl');
  await page.evaluate(
    ([s, a]) => {
      window.recurringApiCall = (methode, pad, body) => {
        window.verstuurd.push({ methode, pad, body });
        const r = new Response(JSON.stringify(a), { status: s });
        return Promise.resolve(r);
      };
      window.recurringFormatError = (r) => r.json().then((b) => 'FOUT: ' + b.detail);
    },
    [status, antwoord]
  );
}

const VRAAG = {
  detail: 'Op do 24 dec heb je al een bestelling. Wil je deze levering erbij voegen?',
  vraag: 'samenvoegen',
  kan_erbij: true,
  order_number: 'KRS-2026-3036',
  datum: '2026-12-24',
  uitleg: '',
};

test('409 met de vraag: lade toont de keuze, geen fout', async ({ page }) => {
  await ladeMetAntwoord(page, 409, VRAAG);
  const uit = await page.evaluate(async (data) => {
    const l = window.leveringLade();
    l.data = data;
    l.modus = 'datum';
    l.nieuweDatum = '2026-12-24';
    l.opslaan();
    await new Promise((r) => setTimeout(r, 50));
    return { vraag: l.samenVraag, fout: l.fout, bezig: l.bezig };
  }, DATA);
  expect(uit.vraag).toEqual(VRAAG);
  expect([uit.fout, uit.bezig]).toEqual(['', false]);
});

test('een andere 409 blijft een fout', async ({ page }) => {
  await ladeMetAntwoord(page, 409, { detail: 'Deze vaste bestelling loopt niet.' });
  const uit = await page.evaluate(async (data) => {
    const l = window.leveringLade();
    l.data = data;
    l.modus = 'datum';
    l.nieuweDatum = '2026-12-24';
    l.opslaan();
    await new Promise((r) => setTimeout(r, 50));
    return { vraag: l.samenVraag, fout: l.fout };
  }, DATA);
  expect(uit).toEqual({ vraag: null, fout: 'FOUT: Deze vaste bestelling loopt niet.' });
});

test('samenvoegen en toch apart sturen hun keuze mee', async ({ page }) => {
  await lade(page, 'nl');
  const verstuurd = await page.evaluate((data) => {
    const l = window.leveringLade();
    l.data = Object.assign({}, data, {
      datum_teksten: Object.assign({}, data.datum_teksten, {
        melding_samen: 'Je levering van %(oud)s zit nu in je bestelling van %(dag)s.',
      }),
    });
    l.modus = 'datum';
    l.nieuweDatum = '2026-12-24';
    l.samenvoegen(true);
    l.bezig = false;
    l.samenvoegen(false);
    return window.verstuurd.map((v) => v.body);
  }, DATA);
  expect(verstuurd).toEqual([
    { scope: 'alleen_deze', actie: 'datum', nieuwe_datum: '2026-12-24', samenvoegen: true, run_date: '2026-12-26' },
    { scope: 'alleen_deze', actie: 'datum', nieuwe_datum: '2026-12-24', samenvoegen: false, run_date: '2026-12-26' },
  ]);
});
