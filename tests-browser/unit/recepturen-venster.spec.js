// Browser-unit-test: een venster met het hidden-attribuut blijft dicht.
// .bo-modal-overlay zet display: flex en won daarmee van hidden; het venster "Standaard verlies
// gewijzigd" (Instellingen, Recepturen) stond daardoor open bij het laden van de pagina.
// Echte bo-modal.css; settings-recepturen.js opent en sluit alleen via modal.hidden.
//
// Draaien: npx playwright test --config=playwright.unit.config.js tests-browser/unit/recepturen-venster.spec.js

const { test, expect } = require('@playwright/test');

test('Venster met hidden is dicht, opent zonder hidden en sluit weer met hidden', async ({ page }) => {
  await page.goto('/');
  await page.evaluate(() => {
    document.body.innerHTML = '<div id="verlies-modal" class="bo-modal-overlay" hidden>'
      + '<div class="bo-modal-card"><h2 class="bo-modal-title">Standaard verlies gewijzigd</h2></div></div>';
  });
  await page.addStyleTag({ url: '/static/css/backoffice/bo-modal.css' });
  const venster = page.locator('#verlies-modal');

  await expect(venster).toBeHidden();

  await venster.evaluate((el) => { el.hidden = false; });
  await expect(venster).toBeVisible();
  expect(await venster.evaluate((el) => getComputedStyle(el).display)).toBe('flex');

  await venster.evaluate((el) => { el.hidden = true; });
  await expect(venster).toBeHidden();
});
