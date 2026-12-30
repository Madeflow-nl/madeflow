// Browser-unit-test: toch bevestigen in het pakbon-reviewscherm (inkoop COMMIT_3, besluit 3a).
// Een 409 met toch_mogelijk opent het venster met de redenen; de knop blijft uit tot er een
// reden van minstens 10 tekens staat; Toch bevestigen post toch + reden. Synthetische data.
//
// Draaien: npx playwright test --config=playwright.unit.config.js tests-browser/unit/pakbon-toch-bevestigen.spec.js

const { test, expect } = require('@playwright/test');

async function laad(page) {
  await page.goto('/');
  await page.addScriptTag({ url: '/static/js/sourcing/pakbon_review.js' });
}

// Draait een scenario in de pagina: fetch is nep en onthoudt elke aanroep.
async function scenario(page, antwoorden, stappen) {
  return page.evaluate(
    async ({ antwoorden, stappen }) => {
      const aanroepen = [];
      let i = 0;
      window.fetch = (url, opts = {}) => {
        const body = opts.body instanceof FormData ? Object.fromEntries(opts.body) : null;
        aanroepen.push({ url, body });
        const a = antwoorden[Math.min(i++, antwoorden.length - 1)];
        return Promise.resolve({
          ok: a.status < 400,
          status: a.status,
          json: () => Promise.resolve(a.json || {}),
        });
      };
      const w = window.pakbonWachtrij('/wachtrij/', '/auto/', '/upload/');
      w.csrf = () => 'tok';
      const lev = { id: 7, bevestig_url: '/leveringen/api/7/bevestig/' };
      const uit = {};
      for (const stap of stappen) {
        if (stap === 'bevestig') await w.bevestig(lev);
        if (stap === 'kort') w.toch.reden = 'klopt';
        if (stap === 'lang') w.toch.reden = 'Dozen nagewogen, klopt.';
        if (stap === 'toch') await w.tochBevestig();
        uit[stap] = { open: w.toch.open, kan: w.tochKan(), redenen: w.toch.redenen, fout: w.toch.fout };
      }
      return { uit, aanroepen, state: w.state, errorMsg: w.errorMsg };
    },
    { antwoorden, stappen },
  );
}

const GRENS = { status: 409, json: { redenen: ['Bloem: 625 kg is meer dan 400 kg per regel.'], toch_mogelijk: true } };

test('409 opent het venster met de redenen, knop uit zonder reden', async ({ page }) => {
  await laad(page);
  const r = await scenario(page, [GRENS], ['bevestig', 'kort']);

  expect(r.uit.bevestig.open).toBe(true);
  expect(r.uit.bevestig.redenen).toEqual(['Bloem: 625 kg is meer dan 400 kg per regel.']);
  expect(r.uit.bevestig.kan).toBe(false);
  expect(r.uit.kort.kan).toBe(false);
});

test('toch bevestigen post toch en reden en sluit het venster', async ({ page }) => {
  await laad(page);
  const r = await scenario(
    page,
    [GRENS, { status: 200, json: { id: 7, status: 'bevestigd' } }, { status: 200, json: { leveringen: [] } }],
    ['bevestig', 'lang', 'toch'],
  );

  expect(r.uit.lang.kan).toBe(true);
  expect(r.aanroepen[1].body).toEqual({ toch: 'true', reden: 'Dozen nagewogen, klopt.' });
  expect(r.uit.toch.open).toBe(false);
});

test('weigert de server toch, dan blijft het venster open met de melding', async ({ page }) => {
  await laad(page);
  const r = await scenario(
    page,
    [GRENS, { status: 400, json: { error: 'Geef een reden van minstens 10 tekens om toch te bevestigen.' } }],
    ['bevestig', 'lang', 'toch'],
  );

  expect(r.uit.toch.open).toBe(true);
  expect(r.uit.toch.fout).toContain('minstens 10 tekens');
});

test('409 zonder toch (geannuleerd) toont de melding, geen venster', async ({ page }) => {
  await laad(page);
  const r = await scenario(
    page,
    [{ status: 409, json: { redenen: ['Alleen een concept-levering kan bevestigd worden.'], toch_mogelijk: false } }],
    ['bevestig'],
  );

  expect(r.uit.bevestig.open).toBe(false);
  expect(r.state).toBe('fout');
  expect(r.errorMsg).toContain('concept-levering');
});
