// La open meldt pas "De kassalade is open" als de printer de puls kreeg (productowner 30 nov):
// static/js/kassa/bonprinter.js, laOpen en _volgLa.
const { test, expect } = require('@playwright/test');

async function laad(page, standen) {
  await page.goto('/');
  await page.evaluate((s) => {
    window.__standen = s.slice();
    window.Alpine = { store: function (naam, obj) { window.__store = obj; } };
    window.fetch = function (url) {
      var body = url.indexOf('/api/la-open/') === 0
        ? { opdrachten: 1, meldingen: [], jobs: [7] }
        : url.indexOf('/api/printopdracht/7/') === 0
          ? { status: window.__standen.length > 1 ? window.__standen.shift() : window.__standen[0], printer: 'Bar' }
          : { actief: true, kan_la_open: true };
      return Promise.resolve({ ok: true, json: function () { return Promise.resolve(body); } });
    };
  }, standen);
  await page.addScriptTag({ url: '/static/js/kassa/bonprinter.js' });
  await page.evaluate(() => document.dispatchEvent(new Event('alpine:init')));
}

test('pas na geprint: de la is open', async ({ page }) => {
  await laad(page, ['wacht', 'geleased', 'geprint']);
  await page.evaluate(() => window.__store.laOpen());
  expect(await page.evaluate(() => window.__store.gemeld)).toBe('Even wachten op de printer…');
  await expect.poll(() => page.evaluate(() => window.__store.gemeld), { timeout: 5000 }).toBe('De kassalade is open.');
  expect(await page.evaluate(() => window.__store.bezig)).toBe(false);
});

test('fout: de la ging niet open, met de printernaam', async ({ page }) => {
  await laad(page, ['wacht', 'fout']);
  await page.evaluate(() => window.__store.laOpen());
  await expect.poll(() => page.evaluate(() => window.__store.gemeld), { timeout: 5000 })
    .toBe('De kassalade ging niet open: printer Bar reageert niet.');
});
