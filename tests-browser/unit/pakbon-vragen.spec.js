// Browser-unit-test: de slimme controle in het pakbon-reviewscherm (besluit 3 dec 2026).
// Antwoorden overleven een herlaad, een verwijderde regel laat geen vraag achter, en
// "excl. btw" uit de keuzelijst wordt ook als exclusief verstuurd. Synthetische data.
//
// Draaien: npx playwright test --config=playwright.unit.config.js tests-browser/unit/pakbon-vragen.spec.js

const { test, expect } = require('@playwright/test');

const VRAAG = { sleutel: 'prijs:1:9:6.00', regel_id: 1, titel: 'x', uitleg: '', opties: [{ waarde: 'klopt', label: 'Prijs klopt' }] };
const LEV = {
  id: 7,
  bevestig_url: '/bevestig/',
  regels: [{ id: 1, gekoppeld: true, verwijder_url: '/weg/', eenheid_is_massa: true, inkoopprijs: '6.00' }],
  vragen: [VRAAG],
};

async function scherm(page, json, stap) {
  await page.goto('/');
  await page.addScriptTag({ url: '/static/js/sourcing/pakbon_review.js' });
  return page.evaluate(
    async ({ json, stap }) => {
      window.confirm = () => true;
      window.fetch = (url) =>
        Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve(url === '/wachtrij/' ? json : {}) });
      const w = window.pakbonWachtrij('/wachtrij/', '/auto/', '/upload/');
      w.csrf = () => 'tok';
      await w.load();
      const voor = w.openVragen(w.leveringen[0]);
      if (stap === 'antwoord') {
        w.antwoord(w.leveringen[0], w.leveringen[0].vragen[0], 'klopt');
        await w.load();
      }
      if (stap === 'verwijder') {
        json.leveringen[0].vragen = [];
        await w.verwijderRegel(w.leveringen[0], w.leveringen[0].regels[0]);
      }
      return {
        voor,
        na: w.openVragen(w.leveringen[0]),
        btw: ['false', 'true', false, true].map((v) => w.inhoudPayload({ prijs_incl_btw: v }).prijs_incl_btw),
      };
    },
    { json, stap },
  );
}

test('een antwoord blijft staan als de wachtrij herlaadt', async ({ page }) => {
  const r = await scherm(page, { leveringen: [LEV] }, 'antwoord');
  expect([r.voor, r.na]).toEqual([1, 0]);
});

test('een verwijderde regel laat geen open vraag achter', async ({ page }) => {
  const r = await scherm(page, { leveringen: [LEV] }, 'verwijder');
  expect([r.voor, r.na]).toEqual([1, 0]);
});

test('excl. btw uit de keuzelijst blijft exclusief', async ({ page }) => {
  const r = await scherm(page, { leveringen: [LEV] }, '');
  expect(r.btw).toEqual([false, true, false, true]);
});
