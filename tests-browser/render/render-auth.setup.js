// Lokale demo-login voor de render-check, zodat ingelogde backoffice-pagina's
// gerenderd kunnen worden. Patroon van tests-browser/auth.setup.js, maar tegen
// de lokale devserver met de gedocumenteerde demo-credentials (overschrijfbaar
// via env). De sessie wordt opgeslagen in de gitignored .render-checks/.auth/.
const { test } = require('@playwright/test');
const fs = require('fs');
const path = require('path');

const AUTH_FILE = path.join(__dirname, '..', '.render-checks', '.auth', 'user.json');

test('render-auth', async ({ page }) => {
  fs.mkdirSync(path.dirname(AUTH_FILE), { recursive: true });

  const username = process.env.RENDER_USER || 'demo';
  const password = process.env.RENDER_PASS || 'demo1234';

  await page.goto('/login/');
  await page.locator('input[name="username"]').fill(username);
  await page.locator('input[name="password"]').fill(password);
  await page.locator('button[type="submit"]').click();

  // Geslaagde login = weg van /login/. Faalt de login, dan blijft de URL hier
  // en gooit waitForURL een timeout - precies wat we willen zien.
  await page.waitForURL((url) => !url.pathname.startsWith('/login'), { timeout: 10_000 });

  await page.context().storageState({ path: AUTH_FILE });
});
