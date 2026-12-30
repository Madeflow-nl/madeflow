// Browser-unit-test: de lijst Producten toont een laadregel zolang de eerste gegevens onderweg zijn
// (nalooplijst punt 4). Voorheen stond er "0 totaal" boven een lege tabel tot het antwoord er was.
//
// De test draait de echte template (templates/backoffice/products/list.html, Django-tags eruit) met
// Alpine en de echte bundel; het antwoord van de api houdt de test zelf vast.
//
// Draaien: npx playwright test --config=playwright.unit.config.js tests-browser/unit/producten-laden.spec.js

const { test, expect } = require('@playwright/test');

const PRODUCT = { is_active: true, prices: [], variants: [], category_ids: [], sku: '' };

async function open(page) {
  const fouten = [];
  page.on('pageerror', (e) => fouten.push(e.message));
  await page.goto('/');
  await page.evaluate(async () => {
    const bron = await (await fetch('/templates/backoffice/products/list.html')).text();
    document.body.innerHTML = bron
      .replace(/\{% blocktranslate asvar[\s\S]*?\{% endblocktranslate %\}/g, '')
      .replace(/\{\{ t_totaal\|escapejs \}\}/g, '%(aantal)s totaal')
      .replace(/\{% translate "([^"]*)" %\}/g, '$1')
      .replace(/\{%[\s\S]*?%\}/g, '')
      .replace(/\{#[\s\S]*?#\}/g, '')
      .replace(/\{\{[\s\S]*?\}\}/g, '');
    window.__verzoeken = 0;
    window.showToast = () => {};
    window.loadWeetje = () => Promise.resolve(null);
    window.fetch = (url) => {
      if (String(url).indexOf('/api/products/manage/') === -1) {
        return Promise.resolve({ ok: true, json: () => Promise.resolve({ categories: [], alles_order: 0 }) });
      }
      window.__verzoeken += 1;
      return new Promise((klaar) => {
        window.__antwoord = (producten) => klaar({ ok: true, json: () => Promise.resolve(producten) });
      });
    };
  });
  await page.addStyleTag({ content: '[x-cloak] { display: none !important; }' });
  await page.addScriptTag({ url: '/static/js/products-list.bundle.js' });
  await page.addScriptTag({ url: '/static/vendor/alpinejs-3.14.8.min.js' });
  await page.waitForFunction(() => window.__verzoeken === 1);
  return fouten;
}

const laadregel = (page) => page.locator('.pl-lijst [role="status"]');
const teller = (page) => page.locator('.header-count');
const leeg = (page) => page.locator('.pl-lijst .empty-state');
const antwoord = (page, producten) => page.evaluate((p) => window.__antwoord(p), producten);

test('tijdens het ophalen: één laadregel, geen teller en geen lege staat', async ({ page }) => {
  const fouten = await open(page);
  await expect(laadregel(page)).toHaveCount(1);
  await expect(laadregel(page)).toBeVisible();
  await expect(laadregel(page)).toHaveText('Laden...');
  await expect(teller(page)).toBeHidden();
  await expect(leeg(page)).toBeHidden();
  expect(fouten).toEqual([]);
});

test('na de gegevens: laadregel weg, teller klopt, geen extra verzoek', async ({ page }) => {
  await open(page);
  await antwoord(page, [{ ...PRODUCT, id: 1, name: 'Appelkruimel' }, { ...PRODUCT, id: 2, name: 'Boerenwit' }]);
  await expect(laadregel(page)).toBeHidden();
  await expect(teller(page)).toBeVisible();
  await expect(teller(page)).toHaveText('2 totaal');
  await expect(leeg(page)).toBeHidden();
  expect(await page.evaluate(() => window.__verzoeken)).toBe(1);
});

test('nul producten: de lege staat verschijnt pas na het laden', async ({ page }) => {
  await open(page);
  await expect(leeg(page)).toBeHidden();
  await antwoord(page, []);
  await expect(leeg(page)).toBeVisible();
  await expect(laadregel(page)).toBeHidden();
  await expect(teller(page)).toHaveText('0 totaal');
});

test('opnieuw ophalen met regels in beeld: geen laadregel erbij, de teller blijft staan', async ({ page }) => {
  await open(page);
  await antwoord(page, [{ ...PRODUCT, id: 1, name: 'Appelkruimel' }]);
  await expect(teller(page)).toHaveText('1 totaal');
  await page.locator('.tab-bar-tabs .tab').nth(1).click();
  await page.waitForFunction(() => window.__verzoeken === 2);
  await expect(laadregel(page)).toBeHidden();
  await expect(teller(page)).toBeVisible();
});
