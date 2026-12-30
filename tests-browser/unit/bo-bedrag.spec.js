// Browser-unit-test voor bedragen in backoffice-scripts (NL-23a): static/js/backoffice/bedrag.js.
//
// BoBedrag.bedrag geeft letterlijk dezelfde tekst als het templatefilter `bedrag`
// (core/templatetags/core_tags.py), in nl, en, de en fr. De verwachte uitkomsten staan in
// bo-bedrag.tabel.json; core/tests_template_bedrag.py toetst het filter tegen diezelfde tabel.
// Wijzigt de notatie, wijzig dan filter, script en tabel samen: beide tests moeten groen blijven.
// DE en FR hebben harde spaties (\u00a0), NL een gewone spatie na het euroteken, net als het filter.

const { test, expect } = require('@playwright/test');
const tabel = require('./bo-bedrag.tabel.json');

async function boot(page, lang) {
  await page.goto('/');
  await page.evaluate((lang) => document.documentElement.setAttribute('lang', lang), lang);
  await page.addScriptTag({ url: '/static/js/backoffice/bedrag.js' });
}

for (const lang of ['nl', 'en', 'de', 'fr']) {
  test(`${lang}: zelfde tekst als het filter, via de paginataal`, async ({ page }) => {
    await boot(page, lang);
    const uit = await page.evaluate(
      (waarden) => waarden.map((w) => window.BoBedrag.bedrag(w)),
      tabel.waarden
    );
    expect(uit).toEqual(tabel.verwacht[lang]);
    expect(await page.evaluate(() => window.BoBedrag.taal())).toBe(lang);
  });
}

test('de taal als tweede argument wint van de paginataal', async ({ page }) => {
  await boot(page, 'nl');
  const uit = await page.evaluate(() =>
    ['nl', 'en', 'de', 'fr'].map((t) => window.BoBedrag.bedrag(1128.55, t))
  );
  expect(uit).toEqual(['€ 1.128,55', '€1,128.55', '1.128,55\u00a0€', '1\u00a0128,55\u00a0€']);
});

test('onbekende of regionale taal: zoals het filter (eerste twee letters, anders nl)', async ({ page }) => {
  await boot(page, 'de-AT');
  expect(await page.evaluate(() => window.BoBedrag.bedrag(1128.55))).toBe('1.128,55\u00a0€');
  await page.evaluate(() => document.documentElement.setAttribute('lang', 'es'));
  expect(await page.evaluate(() => window.BoBedrag.bedrag(1128.55))).toBe('€ 1.128,55');
});

test('ongeldige invoer geeft een lege tekst, geen NaN en geen fout', async ({ page }) => {
  await boot(page, 'nl');
  const uit = await page.evaluate(() =>
    [undefined, null, '', 'abc', NaN, Infinity, -Infinity, {}, [], true, '12,50', '€ 5', '.'].map(
      (w) => window.BoBedrag.bedrag(w)
    )
  );
  expect(uit).toEqual(uit.map(() => ''));
});

test('afronden gaat op de decimale schrijfwijze, niet op de binaire waarde', async ({ page }) => {
  await boot(page, 'en');
  const uit = await page.evaluate(() =>
    [999.995, 1.005, 0.005, 2.675, -1.005, 1e-7, 1e21, '1e3'].map((w) => window.BoBedrag.bedrag(w))
  );
  expect(uit).toEqual([
    '€1,000.00',
    '€1.01',
    '€0.01',
    '€2.68',
    '-€1.01',
    '€0.00',
    '€1,000,000,000,000,000,000,000.00',
    '€1,000.00',
  ]);
});
