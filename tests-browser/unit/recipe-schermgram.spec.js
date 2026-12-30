// Browser-unit-tests voor de grammen van het receptscherm
// (static/js/sheets/recipe-detail/schermgram.js, commitplan recept_versies R6).

const { test, expect } = require('@playwright/test');

const MOD = '/static/js/sheets/recipe-detail/schermgram.js';

test.beforeEach(async ({ page }) => {
  await page.goto('/static/js/sheets/');
});

test('onder 20 g één decimaal, halven naar boven; daarboven hele grammen', async ({ page }) => {
  const r = await page.evaluate(async (mod) => {
    const m = await import(mod);
    return [10.92, 10.85, 2.45, 0.05, 19.96, 20.4, 370.5, 0, null, 'x', -2.45].map((g) => m.schermGram(g)).concat([m.gramTekst(10.92), m.gramTekst(228)]);
  }, MOD);
  expect(r).toEqual([10.9, 10.9, 2.5, 0.1, 20, 20, 371, 0, null, null, -2.5, '10,9', '228']);
});

test('getypt getal met komma of punt (testbakkerij R7, C)', async ({ page }) => {
  const r = await page.evaluate(async (mod) => {
    const m = await import(mod);
    return ['7,6', ' 7.6 ', '232', '', null].map((v) => parseFloat(m.leesGetal(v)));
  }, MOD);
  expect(r).toEqual([7.6, 7.6, 232, NaN, NaN]);
});

test('kommaVeld: punt wordt komma in een veld, leeg blijft leeg', async ({ page }) => {
  const r = await page.evaluate(async (mod) => {
    const m = await import(mod);
    return ['2.5', 851, '', null, undefined, '15'].map((v) => m.kommaVeld(v));
  }, MOD);
  expect(r).toEqual(['2,5', '851', '', '', '', '15']);
});

// COMMIT_11 (PLAN_RECEPT_BATCHGEWICHT): gewichten in kilo of gram.
test('gewicht in kilo vanaf 1000 g, daaronder in gram', async ({ page }) => {
  const r = await page.evaluate(async (mod) => {
    const m = await import(mod);
    return [999.4, 999.6, 1000, 29761.9, 595.24, 10.85, 0, null, 'x'].map((g) => [m.gewichtGetal(g), m.gewichtEenheid(g), m.gewichtTekst(g)]);
  }, MOD);
  expect(r).toEqual([
    ['999', 'g', '999 g'], ['1,000', 'kg', '1,000 kg'], ['1,000', 'kg', '1,000 kg'], ['29,762', 'kg', '29,762 kg'],
    ['595', 'g', '595 g'], ['10,9', 'g', '10,9 g'], ['0', 'g', '0 g'], ['', 'g', ''], ['', 'g', ''],
  ]);
});

test('getypt gewicht: de eenheid die er staat, of uitdrukkelijk kg of g', async ({ page }) => {
  const r = await page.evaluate(async (mod) => {
    const m = await import(mod);
    return [
      m.leesGewicht('21,345', 19345), // staat in kg
      m.leesGewicht('600', 595), // staat in g
      m.leesGewicht('2 kg', 595),
      m.leesGewicht('500 g', 19345),
      m.leesGewicht('12', null), // nieuwe regel: gram
      m.leesGewicht('veel', 595),
      m.leesGewicht('-3', 595),
    ].map((x) => (x ? [Math.round(x.gram * 100) / 100, x.gelezenAls] : null));
  }, MOD);
  expect(r).toEqual([[21345, null], [600, null], [2000, null], [500, null], [12, null], null, null]);
});

test('een getal dat in de getoonde eenheid niet kan kloppen wordt in de andere gelezen', async ({ page }) => {
  // Zout van 950 g: typ 1100 (wordt 1,100 kg), zie dat het te veel is en typ 1050.
  // Dat is 1050 g, nooit 1050 kg (nalooplijst van het plan, punt 12).
  const r = await page.evaluate(async (mod) => {
    const m = await import(mod);
    return [
      m.leesGewicht('1100', 950),
      m.leesGewicht('1050', 1100),
      m.leesGewicht('1,2', 950), // in gram zou het 1,2 g zijn; 1,2 kg ligt voor de hand
      m.leesGewicht('25', 19345), // 25 kg water: gewoon in de getoonde eenheid
      m.leesGewicht('0', 1100),
    ].map((x) => [x.gram, x.gelezenAls]);
  }, MOD);
  expect(r).toEqual([[1100, null], [1050, 'g'], [1200, 'kg'], [25000, null], [0, null]]);
});
