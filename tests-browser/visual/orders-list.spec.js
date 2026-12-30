const { test, expect } = require('@playwright/test');
const { stabilizePage, awaitPageReady } = require('./fixture');

test.describe('Orders list - visual baseline', () => {
  test('order list page', async ({ page }) => {
    await stabilizePage(page);
    await page.goto('/orders/');
    await awaitPageReady(page);

    await expect(page.locator('h1, .page-title').first()).toBeVisible();

    await expect(page).toHaveScreenshot('orders-list.png', { fullPage: true });
  });
});
