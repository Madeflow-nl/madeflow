const { test, expect } = require('@playwright/test');
const { stabilizePage, awaitPageReady } = require('./fixture');

test.describe('POS / Kassa - visual baseline', () => {
  test('order create page', async ({ page }) => {
    await stabilizePage(page);
    await page.goto('/orders/create/');
    await awaitPageReady(page);

    await expect(page.locator('.pos-layout, h1, .page-title').first()).toBeVisible();

    await expect(page).toHaveScreenshot('pos-order-create.png', { fullPage: true });
  });
});
