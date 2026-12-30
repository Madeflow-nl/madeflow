const { test, expect } = require('@playwright/test');
const fs = require('fs');
const path = require('path');

const AUTH_DIR = path.join(__dirname, '.auth');
const AUTH_FILE = path.join(AUTH_DIR, 'user.json');

test('authenticate', async ({ page }) => {
  if (!fs.existsSync(AUTH_DIR)) fs.mkdirSync(AUTH_DIR, { recursive: true });

  const username = process.env.FEATURE_USER_USERNAME || 'feature-user';
  const password = process.env.FEATURE_USER_PASSWORD;
  if (!password) throw new Error('FEATURE_USER_PASSWORD ontbreekt in .env.playwright');

  await page.goto('/login/');
  await page.locator('input[name="username"]').fill(username);
  await page.locator('input[name="password"]').fill(password);
  await page.locator('button[type="submit"]').click();

  await page.waitForURL((url) => !url.pathname.startsWith('/login'), { timeout: 10_000 });

  await page.context().storageState({ path: AUTH_FILE });
});
