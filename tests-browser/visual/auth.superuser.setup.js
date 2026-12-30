const { test } = require('@playwright/test');
const fs = require('fs');
const path = require('path');

// Tweede auth-setup, los van auth.setup.js (visualtest-bot). De drie styleguide-
// pagina's zijn superuser-only (core/views_styleguide.py); visualtest-bot is GEEN
// superuser en zou 403 fotograferen. Hem superuser maken zou de andere baselines
// laten schuiven (superuser ziet extra UI), dus de styleguide-kanarie krijgt zijn
// eigen superuser-sessie. feature-user is al een globale superuser (samen met
// het eigen beheeraccount); zijn wachtwoord staat al als FEATURE_USER_PASSWORD in .env.playwright.
// De storageState gaat naar een EIGEN bestand zodat user.json onaangeroerd blijft.

// Tweestapsverificatie: een superuser moet na de login een 6-cijfercode invullen. Die rekenen we
// uit de TOTP-sleutel in .env.playwright (FEATURE_USER_TOTP_SECRET, base32), zoals een
// authenticator-app dat doet (RFC 6238: HMAC-SHA1, 30 seconden, 6 cijfers). Geen extra pakket.
function totpCode(base32Secret, now = Date.now()) {
  const alfabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567';
  let bits = '';
  for (const c of base32Secret.replace(/[\s=-]/g, '').toUpperCase()) {
    const v = alfabet.indexOf(c);
    if (v < 0) throw new Error('FEATURE_USER_TOTP_SECRET is geen geldige base32-sleutel');
    bits += v.toString(2).padStart(5, '0');
  }
  const sleutel = Buffer.from(bits.match(/.{8}/g).map((b) => parseInt(b, 2)));
  const teller = Buffer.alloc(8);
  teller.writeBigUInt64BE(BigInt(Math.floor(now / 1000 / 30)));
  const hmac = require('crypto').createHmac('sha1', sleutel).update(teller).digest();
  const start = hmac[hmac.length - 1] & 0xf;
  const getal = (hmac.readUInt32BE(start) & 0x7fffffff) % 1000000;
  return String(getal).padStart(6, '0');
}

const AUTH_DIR = path.join(__dirname, '..', '.visual-auth');
const AUTH_FILE = path.join(AUTH_DIR, 'superuser.json');

test('authenticate feature-user (superuser)', async ({ page }) => {
  if (!fs.existsSync(AUTH_DIR)) fs.mkdirSync(AUTH_DIR, { recursive: true });

  // feature-user is de superuser; FEATURE_USER_USERNAME is een gewone testgebruiker (geen superuser).
  const username = process.env.VISUAL_SUPERUSER_USERNAME || 'feature-user';
  const password = process.env.VISUAL_SUPERUSER_PASSWORD || process.env.FEATURE_USER_PASSWORD;
  if (!password) {
    throw new Error('VISUAL_SUPERUSER_PASSWORD of FEATURE_USER_PASSWORD ontbreekt in .env.playwright');
  }

  await page.goto('/login/');
  await page.locator('input[name="username"]').fill(username);
  await page.locator('input[name="password"]').fill(password);
  await page.locator('button[type="submit"]').click();

  await page.waitForURL((url) => !url.pathname.startsWith('/login'), { timeout: 15_000 });

  // Tweede stap: alleen als de server om een code vraagt (/account/2fa/verifieren/).
  if (new URL(page.url()).pathname.startsWith('/account/2fa/')) {
    const geheim = process.env.FEATURE_USER_TOTP_SECRET;
    if (!geheim) {
      throw new Error('De server vraagt een 2FA-code, maar FEATURE_USER_TOTP_SECRET ontbreekt in .env.playwright');
    }
    // De code gaat in zes vakjes (static/js/code-vakjes.js); het veld `code` zelf is dan verborgen.
    // Zonder script (of op een oudere versie) staat er nog het gewone veld.
    const vakjes = page.locator('.code-vakje');
    if (await vakjes.count()) {
      await vakjes.first().click();
      await page.keyboard.type(totpCode(geheim));
    } else {
      await page.locator('input[name="code"]').fill(totpCode(geheim));
    }
    await page.locator('button[type="submit"]').first().click();
    await page.waitForURL((url) => !url.pathname.startsWith('/account/2fa/'), { timeout: 15_000 });
  }

  await page.context().storageState({ path: AUTH_FILE });
});
