const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const { randomUUID } = require('node:crypto');
const { test: base, expect, prepare, closeProcess, SCOPE } = require('./harness');
const test = base.extend({ assets: async ({}, use) => use({
  '/upgrade-calibration.js': readFileSync(join(__dirname, 'upgrade-calibration.js'), 'utf8'),
}) });
const existing = { version: 1, stores: [{ name: 'kept', keyPath: 'id', autoIncrement: false,
  indexes: [{ name: 'label', keyPath: 'label', unique: true, multiEntry: false }],
  keys: [7], values: [{ id: 7, label: 'kept', value: 'before' }] }] };
const inspect = page => page.evaluate(() => UpgradeCalibration.inspect());
for (const mode of ['fresh', 'upgrade']) for (const point of ['store', 'index'])
  test(`native versionchange ${mode}/${point} blijft actief na dialoog en rolt schema koud terug`, async ({ harness: h }) => {
    test.setTimeout(30_000); const browser = await h.open(), page = await prepare(browser, h.url);
    if (mode === 'upgrade') await page.evaluate(() => UpgradeCalibration.seed());
    const before = mode === 'fresh' ? null : existing; expect(await inspect(page)).toEqual(before);
    const nonce = 'upgrade-' + randomUUID(); let dialog, finished = false;
    const arriving = page.waitForEvent('dialog', { timeout: 5000 });
    const running = page.evaluate(({ mode, point, nonce }) => UpgradeCalibration.run(mode, point, nonce), { mode, point, nonce })
      .then(value => { finished = true; return { value }; }, error => { finished = true; return { error: error.message }; });
    try {
      dialog = await arriving; expect(dialog.page()).toBe(page); expect(dialog.type()).toBe('alert'); expect(dialog.message()).toBe(nonce);
      await new Promise(resolve => setTimeout(resolve, 120)); expect(finished).toBe(false);
      const dismissedAt = Date.now(); await dialog.dismiss(); dialog = null;
      const outcome = await running; expect(outcome.error).toBeUndefined();
      const { heldMs, returnedAt, ...proof } = outcome.value;
      expect(heldMs).toBeGreaterThanOrEqual(100); expect(returnedAt).toBeGreaterThanOrEqual(dismissedAt);
      expect(proof).toEqual({ mode, point, oldVersion: mode === 'fresh' ? 0 : 1, newVersion: mode === 'fresh' ? 1 : 2,
        steps: point === 'store' ? ['store'] : ['store', 'index'], schemaProbe: true, indexProbe: true, requestProbe: true,
        manualAbort: true, error: null, aborts: 1, completes: 0, outcome: 'aborted-open', openError: 'AbortError' });
      console.info('UPGRADE CALIBRATION EVIDENCE ' + JSON.stringify({ ...proof, heldMs, returnedAt, dismissedAt }));
    } finally { if (dialog) await dialog.dismiss().catch(() => {}); }
    expect(await inspect(page)).toEqual(before); await closeProcess(browser); await h.stop(); const count = h.requests.length;
    const cold = await (await h.open('prepared', true)).newPage(); await cold.goto(h.url + '/orders' + SCOPE);
    expect(await inspect(cold)).toEqual(before); expect(h.requests).toHaveLength(count);
  });
