const { test, expect } = require('@playwright/test');
const { stabilizePage, awaitPageReady } = require('./fixture');

test.describe('Settings - visual baseline', () => {
  test('settings page', async ({ page }) => {
    await stabilizePage(page);
    await page.goto('/settings/');
    await awaitPageReady(page);

    await expect(page.locator('h1, .page-title').first()).toBeVisible();

    await expect(page).toHaveScreenshot('settings.png', { fullPage: true });
  });
});
