// Render-check config - APART van playwright.visual.config.js, bewust.
// Verschil: deze config maakt RUWE screenshots zodat Claude een pagina kan zien
// (de Read-tool leest PNG's), GEEN pixel-vergelijking (geen toHaveScreenshot),
// en draait standaard LOKAAL (localhost:8000) i.p.v. de feature-server. Een
// gedeelde base zou met if-takken vol lopen; los is duidelijker. Zie
// docs/features/render-check.md.
const { defineConfig, devices } = require('@playwright/test');
require('dotenv').config({ path: '.env.playwright' });

const BASE_URL = process.env.RENDER_BASE_URL || 'http://localhost:8000';
const STORAGE_STATE = 'tests-browser/.render-checks/.auth/user.json';

module.exports = defineConfig({
  testDir: './tests-browser/render',
  fullyParallel: false,
  forbidOnly: !!process.env.CI,
  retries: 0,
  workers: 1,
  reporter: [['list']],
  timeout: 45_000,

  use: {
    baseURL: BASE_URL,
    trace: 'off',
    screenshot: 'off',
    video: 'off',
    actionTimeout: 10_000,
    navigationTimeout: 30_000,
  },

  projects: [
    {
      name: 'render-setup',
      testMatch: /render-auth\.setup\.js/,
    },
    {
      name: 'render-desktop',
      use: { ...devices['Desktop Chrome'], storageState: STORAGE_STATE },
      dependencies: ['render-setup'],
      testIgnore: /render-auth\.setup\.js/,
    },
    {
      name: 'render-mobile',
      use: { ...devices['Pixel 5'], storageState: STORAGE_STATE },
      dependencies: ['render-setup'],
      testIgnore: /render-auth\.setup\.js/,
    },
  ],
});
