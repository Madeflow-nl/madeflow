// Lichte Playwright-config voor browser-UNIT-tests van losse JS-modules.
//
// Anders dan playwright.config.js (E2E tegen de remote feature-server met auth)
// draait deze config volledig lokaal: een tijdelijke http-server serveert de
// repo zodat de browser een ES-module via dynamic import kan laden, zonder
// login of gedeployde server. Bedoeld voor pure functie-tests zoals
// static/js/image-rotate.js.
//
// Draaien: npm run test:browser:unit

const { defineConfig, devices } = require('@playwright/test');

const PORT = 8123;

module.exports = defineConfig({
  testDir: './tests-browser/unit',
  fullyParallel: true,
  forbidOnly: !!process.env.CI,
  reporter: [['list']],
  timeout: 20_000,
  expect: { timeout: 7_000 },

  use: {
    baseURL: `http://127.0.0.1:${PORT}`,
    trace: 'retain-on-failure',
  },

  webServer: {
    command: `python3 -m http.server ${PORT}`,
    url: `http://127.0.0.1:${PORT}/static/js/image-rotate.js`,
    reuseExistingServer: !process.env.CI,
    timeout: 20_000,
  },

  projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'] } }],
});
