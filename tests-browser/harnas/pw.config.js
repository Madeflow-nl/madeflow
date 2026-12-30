// Schermharnas (ADR-0027): eigen poort, zodat een andere worktree op 8123 niet meedoet.
const { defineConfig, devices } = require('@playwright/test');
const PORT = 8139;
module.exports = defineConfig({
  testDir: __dirname,
  workers: 1,
  reporter: [['list']],
  timeout: 5_400_000,
  use: { baseURL: `http://127.0.0.1:${PORT}` },
  webServer: {
    command: `python3 -m http.server ${PORT} --bind 127.0.0.1`,
    cwd: require('path').join(__dirname, '..', '..'),
    url: `http://127.0.0.1:${PORT}/static/js/sheets/common/load.js`,
    reuseExistingServer: false,
    timeout: 20_000,
  },
  projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'] } }],
});
