const { test, expect } = require('@playwright/test');
const { stabilizePage, awaitPageReady } = require('./fixture');

test.describe('Products list - visual baseline', () => {
  test('products list page', async ({ page }) => {
    await stabilizePage(page);
    await page.goto('/products/');
    await awaitPageReady(page);

    await expect(page.locator('h1, .page-title').first()).toBeVisible();

    await expect(page).toHaveScreenshot('products-list.png', { fullPage: true });
  });
});
