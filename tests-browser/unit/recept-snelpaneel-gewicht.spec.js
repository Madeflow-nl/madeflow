// Browser-unit-test voor de gewichten in het snelpaneel van de receptenlijst
// (static/js/recipe-list.js::_formatWeight, commitplan backoffice_nalooplijst COMMIT_22b).
//
// De regel: grammen zoals het receptscherm (sheets/recipe-detail/schermgram.js): onder 20 g een
// decimaal, daarboven hele grammen, halven naar boven; vanaf 1 kg in kilo's. Altijd een komma,
// in elke schermtaal, net als het receptscherm zelf.

const { test, expect } = require('@playwright/test');

const SCHERMGRAM = '/static/js/sheets/recipe-detail/schermgram.js';

// [invoer, zo staat het in het paneel]
const VOORBEELDEN = [
  [0, '0 g'],
  [0.3, '0,3 g'],
  [2.44, '2,4 g'],
  [10.85, '10,9 g'],
  [19.94, '19,9 g'],
  [20, '20 g'],
  [20.5, '21 g'],
  [450, '450 g'],
  [999.4, '999 g'],
  [1000, '1,00 kg'],
  [1250, '1,25 kg'],
  [9999, '10,00 kg'],
  [12000, '12,0 kg'],
  [12345, '12,3 kg'],
  // De api geeft het stuksgewicht als tekst.
  ['780.00', '780 g'],
  ['1250.00', '1,25 kg'],
  [-3.26, '-3,3 g'],
];
const LEEG = [null, undefined, '', 'abc', NaN];

async function boot(page, taal) {
  await page.goto('/');
  await page.evaluate((taal) => {
    document.documentElement.setAttribute('lang', taal);
    window.Alpine = { data: (naam, fn) => { window.__lijst = fn; } };
  }, taal);
  await page.addScriptTag({ url: '/static/js/recipe-list.js' });
  await page.evaluate(() => document.dispatchEvent(new Event('alpine:init')));
}

function gewichten(page, waarden) {
  return page.evaluate((waarden) => {
    const c = window.__lijst();
    return waarden.map((w) => c._formatWeight(w));
  }, waarden);
}

for (const taal of ['nl', 'en']) {
  test(`gewichten met een komma, onder 20 g een decimaal, vanaf 1 kg in kilo's (${taal})`, async ({ page }) => {
    await boot(page, taal);
    const uit = await gewichten(page, VOORBEELDEN.map((v) => v[0]));
    expect(uit).toEqual(VOORBEELDEN.map((v) => v[1]));
    // Geen punt als decimaalteken.
    expect(uit.filter((tekst) => tekst.includes('.'))).toEqual([]);
  });
}

test('leeg of geen getal geeft een lege tekst, geen NaN', async ({ page }) => {
  await boot(page, 'nl');
  // NaN overleeft de overdracht naar de pagina niet als waarde; daar wordt het null.
  expect(await gewichten(page, LEEG)).toEqual(['', '', '', '', '']);
});

test('onder 1 kg hetzelfde getal als het receptscherm', async ({ page }) => {
  await boot(page, 'nl');
  const grammen = [0, 0.3, 2.44, 2.45, 10.85, 19.94, 19.95, 20, 20.5, 123.5, 450, 999.4];
  const paneel = await gewichten(page, grammen);
  const scherm = await page.evaluate(async ([mod, grammen]) => {
    const m = await import(mod);
    return grammen.map((g) => m.gramTekst(g) + ' g');
  }, [SCHERMGRAM, grammen]);
  expect(paneel).toEqual(scherm);
});

test('het paneel toont elk gewicht via dezelfde functie', async ({ page }) => {
  await page.goto('/');
  const paneel = await page.evaluate(() => fetch('/templates/recipes/_qv_recipe.html').then((r) => r.text()));
  // Opbrengst = de batch (R16h), niet het stuksgewicht van het recept.
  expect(paneel).toContain("qvData.batch_g ? _formatWeight(qvData.batch_g) : '\\u2014'");
  expect(paneel).not.toContain('final_weight');
  expect(paneel).toContain("qvCalc?.pieceWeight ? _formatWeight(qvCalc.pieceWeight) : '-'");
  expect(paneel).toContain("'+' + _formatWeight(qvCalc.lossWeight)");  // verlies van de server (R9d)
  // De losse plekken die zelf een eenheid plakten zijn weg.
  expect(paneel).not.toContain("final_weight + 'g'");
  expect(paneel).not.toContain("pieceWeight + ' g'");
  expect(paneel).not.toContain(".toFixed(0) + ' g'");
});


test('percentages in het snelpaneel krijgen een komma (bakkersprocent, deegdeel, verlies)', async ({ page }) => {
  await page.goto('/');
  const bron = await page.evaluate(() => fetch('/templates/recipes/_qv_recipe.html').then((r) => r.text()));
  // Geen procent meer dat rechtstreeks uit toFixed komt: dat geeft een punt ("75.0%").
  expect(bron.match(/toFixed\(1\) \+ '%'/g)).toBeNull();
  expect(bron.match(/toFixed\(1\)\.replace\('\.', ','\) \+ '%'/g).length).toBe(7);
  expect(bron).toContain("String(qvData.production_loss).replace('.', ',') + '%'");
  expect(bron).toContain("String(qvData.bake_loss).replace('.', ',') + '%'");
  // De uitdrukking zelf, zoals het paneel hem uitvoert.
  expect(await page.evaluate(() => [(75).toFixed(1).replace('.', ',') + '%', String('3.5').replace('.', ',') + '%']))
    .toEqual(['75,0%', '3,5%']);
});
