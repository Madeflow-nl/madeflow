// Browser-unit-test voor het rekenscript van de kassatelling in de paginataal (BO02T017):
// static/js/kassa/kastelling.js. NL blijft woordelijk gelijk (ook zonder catalogus); een andere
// taal krijgt hele zinnen uit de catalogus, het opgemaakte bedrag staat er één keer in.

const { test, expect } = require('@playwright/test');

async function uitleg(page, catalogus, aantal20) {
  await page.goto('/');
  await page.evaluate(([catalogus, aantal20]) => {
    if (catalogus) {
      window.django = { gettext: (s) => catalogus[s] || s };
    }
    document.body.innerHTML = `
      <form id="kt-form" data-startbedrag="0" data-kasgeld="100" data-meldgrens="1">
        <input type="number" data-centen="2000" data-groep="briefjes" value="${aantal20}">
        <div data-verschil-blok></div><span data-verschil></span><p data-verschil-uitleg></p>
      </form>`;
  }, [catalogus, aantal20]);
  await page.addScriptTag({ url: '/static/js/kassa/kastelling.js' });
  return page.locator('[data-verschil-uitleg]').textContent();
}

const EN = {
  'Klopt precies met de kassa.': 'Matches the till exactly.',
  'Er ligt %(bedrag)s minder in de kassalade dan verwacht. Geef een reden op.':
    'There is %(bedrag)s less in the cash drawer than expected. Please give a reason.',
  'Er ligt %(bedrag)s meer in de kassalade dan verwacht. Geef een reden op.':
    'There is %(bedrag)s more in the cash drawer than expected. Please give a reason.',
  'Klopt met de kassa.': 'Matches the till.',
};

test('BO02T017 NL zonder catalogus: uitleg bij het verschil woordelijk gelijk', async ({ page }) => {
  expect(await uitleg(page, null, 5)).toBe('Klopt precies met de kassa.');
  expect(await uitleg(page, null, 4)).toBe('Er ligt € 20,00 minder in de kassalade dan verwacht. Geef een reden op.');
  expect(await uitleg(page, null, 6)).toBe('Er ligt € 20,00 meer in de kassalade dan verwacht. Geef een reden op.');
});

test('BO02T017 EN uit de catalogus: bedrag opgemaakt en één keer ingevuld', async ({ page }) => {
  expect(await uitleg(page, EN, 5)).toBe('Matches the till exactly.');
  expect(await uitleg(page, EN, 4)).toBe(
    'There is € 20,00 less in the cash drawer than expected. Please give a reason.'
  );
  expect(await uitleg(page, EN, 6)).toBe(
    'There is € 20,00 more in the cash drawer than expected. Please give a reason.'
  );
});

test('BO02T017 EN: verschil onder de meldgrens (80 geteld, 100 verwacht, grens 50)', async ({ page }) => {
  await page.goto('/');
  await page.evaluate((catalogus) => {
    window.django = { gettext: (s) => catalogus[s] || s };
    document.body.innerHTML = `
      <form id="kt-form" data-startbedrag="0" data-kasgeld="100" data-meldgrens="50">
        <input type="number" data-centen="2000" data-groep="briefjes" value="4">
        <div data-verschil-blok></div><span data-verschil></span><p data-verschil-uitleg></p>
      </form>`;
  }, EN);
  await page.addScriptTag({ url: '/static/js/kassa/kastelling.js' });
  await expect(page.locator('[data-verschil-uitleg]')).toHaveText('Matches the till.');
});
