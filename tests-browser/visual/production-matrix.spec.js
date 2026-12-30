const { test, expect } = require('@playwright/test');
const { stabilizePage, awaitPageReady } = require('./fixture');

test.describe('Production matrix - visual baseline', () => {
  test('production matrix page', async ({ page }) => {
    await stabilizePage(page);
    await page.goto('/production/');
    await awaitPageReady(page);

    await expect(page.locator('h1, .page-title').first()).toBeVisible();

    await expect(page).toHaveScreenshot('production-matrix.png', { fullPage: true });
  });
});
