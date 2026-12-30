// Browser-unit-test voor het zoekveld op het instellingen-overzicht: static/js/settings-zoeken.js
// (PLAN_BACKOFFICE_OPRUIMEN COMMIT_18). Zoekt zonder hoofdletters en accenten, alle woorden
// moeten passen, hooguit acht treffers, pijltjes lopen rond.

const { test, expect } = require('@playwright/test');

const INDEX = [
  { titel: 'Betalingen', pad: 'Betalen & factureren', href: '/settings/betalingen/' },
  { titel: 'Mollie koppelen', pad: 'Betalen & factureren › Betalingen', href: '/settings/betalingen/#:~:text=Mollie' },
  { titel: 'Mollie-uitbetalingen', pad: 'Betalen & factureren › Betalingen', href: '/settings/betalingen/#:~:text=uit' },
  { titel: 'Bonprinters', pad: 'Kassa & printers', href: '/settings/bonprinters/' },
  { titel: 'Receptcategorieën', pad: 'Productie', href: '/settings/receptcategorieen/' },
];

async function boot(page) {
  await page.goto('/');
  await page.evaluate((index) => {
    const bron = document.createElement('script');
    bron.id = 'instellingen-zoekindex';
    bron.type = 'application/json';
    bron.textContent = JSON.stringify(index);
    document.body.appendChild(bron);
    window.Alpine = { data(naam, fabriek) { window.__zoek = fabriek(); } };
  }, INDEX);
  await page.addScriptTag({ url: '/static/js/settings-zoeken.js' });
  await page.evaluate(() => { document.dispatchEvent(new Event('alpine:init')); window.__zoek.init(); });
}

const treffers = (page, q) => page.evaluate((q) => { window.__zoek.q = q; return window.__zoek.treffers.map((r) => r.titel); }, q);

test('mollie vindt de twee Mollie-kaarten', async ({ page }) => {
  await boot(page);
  expect(await treffers(page, 'mollie')).toEqual(['Mollie koppelen', 'Mollie-uitbetalingen']);
});

test('zonder accenten en hoofdletters, alle woorden moeten passen', async ({ page }) => {
  await boot(page);
  expect(await treffers(page, 'RECEPTCATEGORIEEN')).toEqual(['Receptcategorieën']);
  expect(await treffers(page, 'mollie koppelen')).toEqual(['Mollie koppelen']);
  expect(await treffers(page, 'kassa printers')).toEqual(['Bonprinters']);
});

test('leeg veld geeft geen treffers', async ({ page }) => {
  await boot(page);
  expect(await treffers(page, '   ')).toEqual([]);
});

test('pijltjes lopen rond en Enter opent de gekozen treffer', async ({ page }) => {
  await boot(page);
  const href = await page.evaluate(() => {
    const z = window.__zoek;
    z.q = 'mollie';
    z.volgende(1);
    z.volgende(1);
    z.volgende(-1);
    return z.treffers[z.gekozen].href;
  });
  expect(href).toBe('/settings/betalingen/#:~:text=uit');
});
