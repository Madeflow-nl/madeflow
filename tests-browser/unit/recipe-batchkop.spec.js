// Browser-unit-tests voor de batchkop van het receptscherm
// (static/js/sheets/recipe-detail/batchkop.js). COMMIT_10 van PLAN_RECEPT_BATCHGEWICHT;
// visueel anker docs/plans/PLAN_RECEPT_BATCHGEWICHT_MOCKUP.html.

const { test, expect } = require('@playwright/test');

const MOD = '/static/js/sheets/recipe-detail/batchkop.js';

test.beforeEach(async ({ page }) => {
  await page.goto('/static/js/sheets/');
});

test('getypt batchgewicht: kilo is de eenheid, "kg" en "g" mogen erbij', async ({ page }) => {
  const r = await page.evaluate(async (mod) => {
    const m = await import(mod);
    return ['50', '50,5', '50.5', ' 50 kg ', '500 g', '0', '', 'veel', '-3'].map(m.leesBatch);
  }, MOD);
  expect(r).toEqual([50000, 50500, 50500, 50000, 500, null, null, null, null]);
});

test('batchgewicht als tekst: een decimaal vanaf 10 kg, twee eronder', async ({ page }) => {
  const r = await page.evaluate(async (mod) => {
    const m = await import(mod);
    return [50000, 51930, 6000.1, 920, null].map(m.kgTekst);
  }, MOD);
  expect(r).toEqual(['50,0', '51,9', '6,00', '0,92', '']);
});

test('batchveld: alleen open in de wijzigstand, per stuk en in de bekijkstand doet invoer niets', async ({ page }) => {
  const r = await page.evaluate(async (mod) => {
    const m = await import(mod);
    const posts = [];
    const echteFetch = window.fetch;
    window.fetch = async (url) => { posts.push(String(url)); return new Response('{}', { status: 200 }); };
    const maak = (extra) => Object.assign({
      recipeId: 12, batchInvoer: false, cards: [], inLeesStand: () => true,
      _hoofddeegCard: () => null,
    }, m.batchkopMixin, extra);
    const uit = [
      maak({}).onBatchInput('50'),
      maak({ inLeesStand: () => false }).onBatchInput('50'),
      maak({ batchInvoer: true }).onBatchInput('50'),
    ];
    window.fetch = echteFetch;
    return {
      uit, posts,
      open: [maak({}).batchVeldOpen(), maak({ batchInvoer: true }).batchVeldOpen(), maak({ batchInvoer: true, inLeesStand: () => false }).batchVeldOpen()],
    };
  }, MOD);
  expect(r.uit).toEqual([false, false, false]);
  expect(r.posts).toEqual([]);
  expect(r.open).toEqual([false, false, true]);
});

// Koude blik 5 dec 2026: het product staat een fractie zwaarder dan het stuksgewicht van het recept.
