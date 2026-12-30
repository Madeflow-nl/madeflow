const { test, expect, prepare, closeProcess, SCOPE } = require('./harness');

test.use({ assets: { '/probe.js': 'globalThis.proofAsset = "synthetische-module-v1";' } });

test('de voorbereide module start zelf na procesexit zonder server', async ({ harness: h }) => {
  const context = await h.open();
  const page = await prepare(context, h.url);
  expect(await page.evaluate(() => globalThis.proofAsset)).toBe('synthetische-module-v1');
  await closeProcess(context);
  await h.stop();
  const restarted = await h.open('prepared', true);
  const reopened = await restarted.newPage();
  await reopened.goto(`${h.url}/orders${SCOPE}`);
  await expect(reopened.locator('#status')).toHaveText('Proef gereed');
  expect(await reopened.evaluate(() => globalThis.proofAsset)).toBe('synthetische-module-v1');
});

for (const corrupt of [false, true]) {
  test(`een ${corrupt ? 'beschadigde' : 'ontbrekende'} module blokkeert voorbereiding`, async ({ harness: h }) => {
    const context = await h.open();
    const page = await prepare(context, h.url);
    await page.evaluate(async corrupt => {
      const cache = await caches.open('offline-proof-c08-v1');
      if (corrupt) await cache.put('/probe.js', new Response('globalThis.fout = true;'));
      else await cache.delete('/probe.js');
      await refresh();
    }, corrupt);
    await expect(page.locator('#status')).toHaveText('Niet voorbereid');
    await context.setOffline(true);
    const rejected = await context.newPage();
    expect((await rejected.goto(`${h.url}/orders${SCOPE}`)).status()).toBe(503);
    await expect(rejected.locator('body')).toHaveText('Niet voorbereid');
    expect(await rejected.evaluate(() => globalThis.fout)).toBeUndefined();
  });
}
