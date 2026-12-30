// Browser-unit-test voor de zoekbalk bovenin: static/js/globaal-zoeken.js
// (PLAN_BACKOFFICE_OPRUIMEN COMMIT_22). Wacht 250 ms, toont groepen, pijltjes en Enter,
// "/" alleen buiten invoervelden, recent gezocht zonder storage-fout.

const { test, expect } = require('@playwright/test');

const ANTWOORD = {
  groepen: [
    { label: 'Bestellingen', treffers: [{ titel: 'KRS-1', sub: 'Jansen', href: '/orders/1/' }] },
    { label: 'Klanten', treffers: [{ titel: 'Marieke Jansen', sub: 'm@example.com', href: '/customers/1/' }] },
  ],
};

async function boot(page) {
  await page.goto('/');
  await page.evaluate((antwoord) => {
    window.__vragen = [];
    window.fetch = (url) => { window.__vragen.push(url); return Promise.resolve({ ok: true, json: () => Promise.resolve(antwoord) }); };
    const el = document.createElement('div');
    el.dataset.url = '/zoeken/';
    el.dataset.tekstNiets = 'Niets gevonden';
    el.dataset.tekstRecent = 'Recent gezocht';
    const veld = document.createElement('input');
    document.body.append(el, veld);
    window.__veld = veld;
    window.Alpine = { data(naam, fabriek) {
      const z = fabriek();
      z.$el = el;
      z.$refs = { veld };
      z.init();
      // In een event-handler wijst Alpine's $el naar het invoerveld, niet naar de zoekbalk.
      z.$el = veld;
      window.__zb = z;
    } };
  }, ANTWOORD);
  await page.addScriptTag({ url: '/static/js/globaal-zoeken.js' });
  await page.evaluate(() => document.dispatchEvent(new Event('alpine:init')));
}

test('zoekt pas na 250 ms en toont de groepen', async ({ page }) => {
  await boot(page);
  await page.evaluate(() => { window.__zb.q = 'jansen'; window.__zb.typ(); });
  expect(await page.evaluate(() => window.__vragen.length)).toBe(0);
  await page.waitForTimeout(350);
  expect(await page.evaluate(() => window.__vragen[0])).toBe('/zoeken/?q=jansen');
  expect(await page.evaluate(() => window.__zb.getoond().map((g) => g.label))).toEqual(['Bestellingen', 'Klanten']);
});

test('pijltjes lopen over alle groepen heen', async ({ page }) => {
  await boot(page);
  await page.evaluate(() => { window.__zb.q = 'jansen'; window.__zb.typ(); });
  await page.waitForTimeout(350);
  const href = await page.evaluate(() => { window.__zb.volgende(1); return window.__zb.gekozenHref(); });
  expect(href).toBe('/customers/1/');
});

test('onder twee tekens geen zoekvraag', async ({ page }) => {
  await boot(page);
  await page.evaluate(() => { window.__zb.q = 'j'; window.__zb.typ(); });
  await page.waitForTimeout(350);
  expect(await page.evaluate(() => window.__vragen.length)).toBe(0);
});

test('slash zet de cursor in de zoekbalk, maar niet vanuit een ander veld', async ({ page }) => {
  await boot(page);
  const buiten = await page.evaluate(() => {
    let gericht = false;
    window.__veld.focus = () => { gericht = true; };
    window.__zb.sneltoets({ key: '/', target: document.body, preventDefault() {} });
    return gericht;
  });
  expect(buiten).toBe(true);
  const binnen = await page.evaluate(() => {
    let gericht = false;
    window.__veld.focus = () => { gericht = true; };
    window.__zb.sneltoets({ key: '/', target: document.createElement('textarea'), preventDefault() {} });
    return gericht;
  });
  expect(binnen).toBe(false);
});

test('recent gezocht werkt ook als opslag ontbreekt', async ({ page }) => {
  await boot(page);
  await page.evaluate(() => {
    Object.defineProperty(window, 'localStorage', { get() { throw new Error('geblokkeerd'); } });
    window.__zb.bewaar({ titel: 'X', sub: '', href: '/x/' });
  });
  expect(await page.evaluate(() => window.__zb.getoond())).toEqual([]);
});
