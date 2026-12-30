// Browser-unit-test voor de tekst in static/js/settings-recepturen.js (BO08T128).
//
// NL blijft woordelijk gelijk (ook zonder catalogus); een andere taal krijgt de zin uit de catalogus.

const { test, expect } = require('@playwright/test');

const DE = { '%(waarde)s (ongewijzigd)': '%(waarde)s (unverändert)' };

async function verschil(page, taal, catalogus) {
  await page.goto('/');
  await page.evaluate(([taal, catalogus]) => {
    document.documentElement.setAttribute('lang', taal);
    window.django = catalogus ? { gettext: (s) => catalogus[s] || s } : undefined;
    document.body.insertAdjacentHTML('beforeend', `
      <form id="recepturen-form"><input id="default_production_loss" value="3,5"><input id="default_bake_loss" value="12"></form>
      <div id="verlies-modal" data-has-recipes="true" hidden>
        <div class="vm-rec" data-recipe-id="1" data-production-loss="3.5" data-bake-loss="">
          <span class="vm-diff-item" data-field="production"><span class="vm-diff-value"></span></span>
        </div>
      </div>
      <button id="verlies-modal-cancel"></button><button id="verlies-modal-apply"></button>`);
  }, [taal, catalogus]);
  await page.addScriptTag({ url: '/static/js/settings-recepturen.js' });
  await page.evaluate(() => {
    document.getElementById('default_production_loss').value = '3,5';
    document.getElementById('default_bake_loss').value = '13';
    document.getElementById('recepturen-form').dispatchEvent(new Event('submit', { cancelable: true }));
  });
  return page.evaluate(() => document.querySelector('.vm-diff-value').textContent);
}

test('NL blijft woordelijk gelijk, ook zonder catalogus', async ({ page }) => {
  expect(await verschil(page, 'nl', null)).toBe('3,5% (ongewijzigd)');
});

test('DE: de zin komt uit de catalogus', async ({ page }) => {
  expect(await verschil(page, 'de', DE)).toBe('3,5% (unverändert)');
});
