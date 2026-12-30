const { test, expect } = require('@playwright/test');
const { stabilizePage, awaitPageReady } = require('./fixture');

test.describe('Dashboard - visual baseline', () => {
  test('dashboard root', async ({ page }) => {
    await stabilizePage(page);
    await page.goto('/');
    await awaitPageReady(page);

    // Wacht expliciet tot de page-title gerenderd is, anders pakt het schot
    // soms de loading state.
    await expect(page.locator('h1, .page-title').first()).toBeVisible();

    await expect(page).toHaveScreenshot('dashboard.png', { fullPage: true });
  });
});
