// Browser-unit-test voor static/js/settings/locatie-extra-dagen.js in de paginataal (BO08T013).
//
// NL blijft woordelijk gelijk (ook zonder catalogus); een andere taal krijgt de zin uit de catalogus.

const { test, expect } = require('@playwright/test');

const DE = { 'Deze extra dag verwijderen': 'Diesen zusätzlichen Tag entfernen' };

async function arialabel(page, taal, catalogus) {
  await page.goto('/');
  await page.evaluate(([taal, catalogus]) => {
    document.documentElement.setAttribute('lang', taal);
    if (catalogus) {
      window.django = { gettext: (s) => catalogus[s] || s };
    }
    document.body.innerHTML =
      '<div data-extra-days data-extra-prefix="t"><div data-extra-rows>' +
      '<div data-extra-row><label for="d1">Datum</label><input id="d1" name="extra_date">' +
      '<button type="button" data-extra-remove aria-label="x">Verwijderen</button></div></div>' +
      '<button type="button" data-extra-add>+</button></div>';
  }, [taal, catalogus]);
  await page.addScriptTag({ url: '/static/js/settings/locatie-extra-dagen.js' });
  await page.click('[data-extra-add]');
  return page.evaluate(() =>
    Array.from(document.querySelectorAll('[data-extra-remove]')).map((k) => k.getAttribute('aria-label')),
  );
}

test('NL blijft woordelijk gelijk, ook zonder catalogus', async ({ page }) => {
  expect(await arialabel(page, 'nl', null)).toEqual(['x', 'Deze extra dag verwijderen']);
});

test('DE krijgt de zin uit de catalogus', async ({ page }) => {
  expect(await arialabel(page, 'de', DE)).toEqual(['x', 'Diesen zusätzlichen Tag entfernen']);
});
