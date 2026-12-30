const { test, expect } = require('@playwright/test');

test.describe('Smoke - basis backoffice bereikbaarheid', () => {
  test('dashboard laadt na login', async ({ page }) => {
    const response = await page.goto('/');
    expect(response?.status(), 'HTTP status').toBeLessThan(400);
    await expect(page).toHaveURL(/^(?!.*\/login\/?$).*$/);
  });

  test('recipes index laadt', async ({ page }) => {
    const response = await page.goto('/recipes/');
    expect(response?.status()).toBeLessThan(400);
  });
});
