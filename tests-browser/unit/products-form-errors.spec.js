// Browser-unit-test voor de per-veld foutweergave van het productformulier
// (COMMIT_4 allergeen-codes-plan, Notion item 5).
//
// Draait lokaal via playwright.unit.config.js (geen server/auth). Navigeert
// naar de lokale http-server (zodat /static/* absolute imports resolven),
// injecteert representatieve markup + Alpine, en mount een minimale component
// die de ECHTE logica-modules gebruikt (state.js errorList-getter +
// save.js errorText/scrollToField). Zet daarna een gemockte DRF-error-state
// (arrays) en controleert dat de melding leesbaar in beeld komt.

const { test, expect } = require('@playwright/test');

const BODY_HTML = `
  <div x-data="pfErrors()">
    <div class="pf-error-summary" x-show="errorList.length > 0">
      <ul>
        <template x-for="e in errorList" :key="e.field">
          <li>
            <template x-if="!e.isNonField">
              <button type="button" class="btn-link summary-link"
                      :data-field="e.field"
                      @click="scrollToField(e.field)" x-text="e.label"></button>
            </template>
            <span class="summary-msg" x-text="e.message"></span>
          </li>
        </template>
      </ul>
    </div>

    <div class="form-group" data-error-field="allergens">
      <input id="allergen-input" type="text">
      <span id="allergen-err" class="form-error"
            x-show="errors.allergens" x-text="errorText('allergens')"></span>
    </div>

    <button id="set-errors" @click="errors = {
      allergens: ['Ongeldige allergeen-codes: tarwe'],
      vat_category: ['Dit veld is vereist.'],
      mystery_field: ['onbekend veld bericht'],
      non_field_errors: ['Algemene fout']
    }">set</button>
  </div>`;

// Navigeer naar de http-origin, injecteer markup + de echte modules + Alpine,
// trigger de error-state en wacht tot Alpine de DOM heeft bijgewerkt.
async function mount(page) {
  await page.goto('/');
  await page.evaluate(async (html) => {
    document.body.innerHTML = html;
    const state = await import('/static/js/products-form/state.js');
    const save = await import('/static/js/products-form/save.js');
    document.addEventListener('alpine:init', () => {
      // SaveMixin als source: errorText/scrollToField worden gekopieerd,
      // de errorList-getter op state (target) blijft een echte getter.
      window.Alpine.data('pfErrors', function () {
        return Object.assign(state.initialProductFormState(), save.SaveMixin);
      });
    });
    await new Promise((resolve, reject) => {
      const s = document.createElement('script');
      s.src = '/static/vendor/alpinejs-3.14.8.min.js';
      s.onload = resolve;
      s.onerror = reject;
      document.head.appendChild(s);
    });
  }, BODY_HTML);
  await page.waitForSelector('#set-errors');
  await page.click('#set-errors');
  await page.waitForSelector('#allergen-err', { state: 'visible' });
}

test('inline allergenen-fout rendert leesbaar (array -> tekst, geen brackets)', async ({ page }) => {
  await mount(page);
  const text = await page.textContent('#allergen-err');
  expect(text).toBe('Ongeldige allergeen-codes: tarwe');
  expect(text).not.toContain('[');
  expect(text).not.toContain('object');
});

test('samenvatting toont leesbare veldnamen incl. "Allergenen"', async ({ page }) => {
  await mount(page);
  const summary = await page.textContent('.pf-error-summary');
  expect(summary).toContain('Allergenen');
  expect(summary).toContain('BTW-categorie');
});

test('onbekend veld valt terug op ruwe naam (geen stille drop)', async ({ page }) => {
  await mount(page);
  const summary = await page.textContent('.pf-error-summary');
  expect(summary).toContain('mystery_field');
  expect(summary).toContain('onbekend veld bericht');
});

test('non-field error verschijnt zonder klikbare veldlink', async ({ page }) => {
  await mount(page);
  const summary = await page.textContent('.pf-error-summary');
  expect(summary).toContain('Algemene fout');
  const linkFields = await page.$$eval('.summary-link', (els) =>
    els.map((e) => e.getAttribute('data-field'))
  );
  expect(linkFields).not.toContain('non_field_errors');
  expect(linkFields).toContain('allergens');
});

test('klik op samenvatting-veld focust het bijbehorende veld', async ({ page }) => {
  await mount(page);
  await page.click('.summary-link[data-field="allergens"]');
  const focusedId = await page.evaluate(() => document.activeElement && document.activeElement.id);
  expect(focusedId).toBe('allergen-input');
});
