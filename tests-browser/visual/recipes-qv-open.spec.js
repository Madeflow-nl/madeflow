const { test, expect } = require('@playwright/test');
const { stabilizePage, awaitPageReady } = require('./fixture');

// QV-open baseline voor recipe-content. Klikt eerste recipe-rij,
// wacht tot QV-overlay zichtbaar, screenshot fullPage.
//
// Klik-trigger volgens template:
//   templates/recipes/recipe_list.html:135 (mobile: <div class="row">)
//   templates/recipes/recipe_list.html:192 (desktop: <tr> in <tbody>)
test.describe('Recipes list QV open - visual baseline', () => {
  test('recipe QV open after row click', async ({ page }) => {
    await stabilizePage(page);
    await page.goto('/recipes/');
    await awaitPageReady(page);

    const viewport = page.viewportSize();
    const isMobile = viewport && viewport.width < 768;
    const rowSelector = isMobile ? '.row' : 'tbody tr';

    await page.locator(rowSelector).first().click();

    await page.waitForSelector('.qv-overlay', { state: 'visible', timeout: 5000 });
    await page.waitForTimeout(400);

    await expect(page).toHaveScreenshot('recipes-qv-open.png', { fullPage: true });
  });
});
