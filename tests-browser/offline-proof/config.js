// Zelfstandig harnas: geen rootconfig, dotenv, login, bestaande server of auth-state.
const { defineConfig } = require('@playwright/test');
const { mkdtempSync } = require('node:fs');
const { tmpdir } = require('node:os');
const { join } = require('node:path');

if (require('@playwright/test/package.json').version !== '1.64.0') {
  throw new Error('C08 vereist Playwright 1.64.0 als afzonderlijk proefhulpmiddel');
}

module.exports = defineConfig({
  testDir: __dirname,
  testMatch: '*.spec.js',
  testIgnore: ['duurproef.spec.js', 'volume-large.spec.js', 'encrypted-volume.spec.js', 'bulk-work-export.spec.js', 'work-frames.spec.js', 'reserve-volume.spec.js',
    'transfer-e2e.spec.js'].filter(name =>
    !process.argv.some(arg => arg === name || arg.endsWith('/' + name))),
  outputDir: mkdtempSync(join(tmpdir(), 'offline-c08-results-')),
  workers: 1,
  retries: 0,
  forbidOnly: true,
  timeout: 30_000,
  expect: { timeout: 5_000 },
  reporter: [['list']],
  projects: [{ name: 'chromium' }, { name: 'webkit' }],
});
