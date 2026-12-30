const { test, expect } = require('@playwright/test');
const { stabilizePage, awaitPageReady } = require('./fixture');

// Pixel-kanarie op de levende styleguide-backoffice (/styleguide/backoffice/).
// Bewaakt onbedoelde styling-drift: elke visuele wijziging > maxDiffPixelRatio
// maakt deze test rood met een diff-beeld.
//
// SPELREGEL bij een rode kanarie:
//   - Onbedoeld? De drift is een bug; fix de CSS, niet de baseline.
//   - Bedoeld? Update de baseline (`npm run test:visual:update`, alleen deze spec),
//     leg een voor/na-beeld voor en haal het smaak-akkoord van de eigenaar. NOOIT de test
//     omzeilen of maxDiffPixelRatio verruimen om het verschil te verbergen.
//
// Auth: superuser-sessie (auth.superuser.setup.js / feature-user) - de pagina is
// superuser-only.
test.describe('Styleguide backoffice - visual baseline', () => {
  test('styleguide backoffice', async ({ page }) => {
    await stabilizePage(page);
    await page.goto('/styleguide/backoffice/');
    await awaitPageReady(page);
    // Backoffice-styleguide (C5) exteendt base.html met de kop .sgd-head h1,
    // anders dan de face-pagina's (webshop/kassa) die .sgd-face-head gebruiken.
    await expect(page.locator('.sgd-head h1').first()).toBeVisible();
    await expect(page).toHaveScreenshot('styleguide-backoffice.png', { fullPage: true });
  });
});
