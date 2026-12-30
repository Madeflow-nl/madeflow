const { test, expect } = require('@playwright/test');
const { stabilizePage, awaitPageReady } = require('./fixture');

test.describe('Customers list - visual baseline', () => {
  test('customers list page', async ({ page }) => {
    await stabilizePage(page);
    await page.goto('/customers/');
    await awaitPageReady(page);

    await expect(page.locator('h1, .page-title').first()).toBeVisible();

    await expect(page).toHaveScreenshot('customers-list.png', { fullPage: true });
  });
});
