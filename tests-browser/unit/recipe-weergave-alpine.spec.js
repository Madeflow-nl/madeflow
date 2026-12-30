// Browser-unit-test: de weergave-keuze (weergave.js) met het echte sjabloon _weergave.html en de
// echte Alpine. Klikproef 9 dec 2026 (~/madeflow-mockups/klikproef-rekenweg-9dec.html), hoog a en b:
// het aantal werd in een x-effect geschreven terwijl Alpine al aan het verversen was, en de tabel
// bleef op een ander aantal staan dan de knop. Besluit productowner 9 dec: Nx is N keer het recept, van de
// server; de knop die aan staat is het aantal van het antwoord, 1x is het recept zelf.

const fs = require('fs');
const path = require('path');
const { test, expect } = require('@playwright/test');

const MOD = '/static/js/sheets/recipe-detail/weergave.js';
const ALPINE = '/static/vendor/alpinejs-3.14.8.min.js';
const SJABLOON = fs.readFileSync(path.join(__dirname, '..', '..', 'templates', 'recipes', 'detail', '_weergave.html'), 'utf8')
  .replace(/\{#[\s\S]*?#\}/g, '')
  .replace(/\{% translate "([^"]*)" %\}/g, '$1')
  .replace(/\{%[\s\S]*?%\}/g, '');

// Klikproef stuk B (recept 25): per stuk, 20 bolletjes, batch 1.680 g met 1.000 g Tarwebloem.
async function scherm(page, begin) {
  await page.goto('/static/js/sheets/');
  await page.evaluate(async ([mod, sjabloon, begin]) => {
    const w = await import(mod);
    try { window.localStorage.clear(); } catch (e) { /* geen opslag */ }
    window.verzoeken = [];
    window.scherm = function () {
      const s = {
        recipeId: 25, quantity: '20', batchInvoer: !!begin.batch, rekenbladBatch: 1680,
        ing: { uid: 'bloem', amount_grams: 1000 },
        doelGram() { return 1680; },
        // De server: N keer het recept, na een korte pauze (zoals een echt antwoord).
        calculateResult() {
          const vraag = this.weergaveVraag();
          window.verzoeken.push(vraag);
          const self = this;
          setTimeout(() => {
            if (!vraag) { self.rekenbladWeergave = null; self._toonOp = {}; return; }
            self.rekenbladWeergave = { aantal: vraag.keer, gelijk: false, deeg: 1680 * vraag.keer, meel: 1000 * vraag.keer, kostprijs: null };
            self._toonOp = { bloem: 1000 * vraag.keer };
          }, 30);
        },
      };
      w.weergaveState(s);
      return Object.assign(s, w.weergaveMixin);
    };
    document.body.innerHTML = '<div id="root" x-data="scherm()"><span id="vak" x-text="toonGram(ing)"></span>' + sjabloon + '</div>';
  }, [MOD, SJABLOON, begin]);
  await page.addScriptTag({ url: ALPINE });
  await page.waitForFunction(() => window.Alpine && document.querySelector('#vak').textContent !== '');
}

const lees = (page) => page.evaluate(() => ({
  vak: document.querySelector('#vak').textContent,
  som: document.querySelector('.rd-weergave__som').textContent,
  eenheid: document.querySelector('.rd-weergave__eenheid').textContent,
  actief: [...document.querySelectorAll('.rd-weergave .is-active')].map((b) => b.textContent || b.value),
}));

test('per stuk opent op 1x: het recept zelf, niet het aantal stuks van het recept', async ({ page }) => {
  await scherm(page, {});
  expect(await lees(page)).toEqual({ vak: '1000', som: '1,680 kg deeg', eenheid: 'keer het recept', actief: ['1x'] });
  expect(await page.evaluate(() => window.verzoeken)).toEqual([]);
});

test('20x: de server rekent, de knop gaat pas aan met het antwoord (hoog b)', async ({ page }) => {
  await scherm(page, {});
  await page.click('.rd-weergave__knop >> text=20x');
  // Nog geen antwoord: de knop die aan staat is wat de tabel toont.
  expect((await lees(page)).actief).toEqual(['1x']);
  await page.waitForFunction(() => document.querySelector('#vak').textContent === '20000');
  expect(await lees(page)).toEqual({ vak: '20000', som: '33,600 kg deeg', eenheid: 'keer het recept', actief: ['20x'] });
  expect(await page.evaluate(() => window.verzoeken)).toEqual([{ keer: 20 }]);
});

test('terug naar 1x: meteen het recept, zonder verzoek', async ({ page }) => {
  await scherm(page, {});
  await page.click('.rd-weergave__knop >> text=50x');
  await page.waitForFunction(() => document.querySelector('#vak').textContent === '50000');
  await page.click('.rd-weergave__knop >> text=1x');
  expect(await lees(page)).toEqual({ vak: '1000', som: '1,680 kg deeg', eenheid: 'keer het recept', actief: ['1x'] });
  expect(await page.evaluate(() => window.verzoeken)).toEqual([{ keer: 50 }]);
});

test('per batch: batches, en een aantal buiten de knoppen staat in het eigen vakje', async ({ page }) => {
  await scherm(page, { batch: true });
  expect(await lees(page)).toEqual({ vak: '1000', som: '1,680 kg deeg', eenheid: 'batch', actief: ['1x'] });
  await page.fill('.rd-weergave__knop--eigen', '37');
  await page.press('.rd-weergave__knop--eigen', 'Enter');
  await page.waitForFunction(() => document.querySelector('#vak').textContent === '37000');
  expect(await lees(page)).toEqual({ vak: '37000', som: '62,160 kg deeg', eenheid: 'batches', actief: ['37x'] });
});
