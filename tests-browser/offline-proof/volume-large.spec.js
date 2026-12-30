// Uitsluitend expliciet: de gewone snelle suite materialiseert geen M/L-volumes.
const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const { test, expect, prepare } = require('./harness');
const { spec } = require('./volume-fixture');
const { runVolume } = require('./volume-runner');
test.use({ assets: Object.fromEntries(['storage', 'capacity', 'volume-storage'].map(name =>
  [`/${name}.js`, readFileSync(join(__dirname, `${name}.js`), 'utf8')])) });

test('L past met alleen zijn documentondergrens al niet binnen het gemeten originbudget', async ({ harness: h }, info) => {
  const page = await prepare(await h.open(), h.url);
  const before = await page.evaluate(() => CapacityProof.inspect());
  const plan = spec('L'), lowerBound = 4 * plan.documentBytes;
  const budget = await page.evaluate(({ plan, estimate }) => CapacityProof.initialBudget({
    base: 2 * plan.documentBytes, pending: 0, crypto: 0, export: 0, update: 0,
  }, estimate), { plan, estimate: before.estimate });
  expect(lowerBound).toBe(35429285888);
  expect(budget.sufficient).toBe(false);
  expect(budget.required).toBe(lowerBound);
  expect(await page.evaluate(() => indexedDB.databases())).toEqual([]);
  const evidence = { name: 'L', engine: info.project.name, before, budget, phase: 'preflight_rejected',
    reason: 'document_lower_bound_exceeds_available_origin_budget', plannedDocumentBytes: lowerBound,
    recordsMaterialized: 0, documentBytesWritten: 0, nativeQuotaExceededTest: false };
  await info.attach('volume-l-preflight.json', { body: JSON.stringify(evidence, null, 2), contentType: 'application/json' });
  console.info('VOLUME PREFLIGHT', JSON.stringify(evidence));
});

test('M bewaart zijn volledige vaste belasting en herleest die na een echte koude start', async ({ harness: h }, info) => {
  test.setTimeout(1800000); // Afzonderlijke meetrun, geen verhoging van de gewone testtimeout.
  await runVolume(h, info, 'M');
});
