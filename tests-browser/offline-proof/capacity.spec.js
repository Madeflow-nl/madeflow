const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const { test, expect, prepare, closeProcess, SCOPE } = require('./harness');
const scope = { tenant: 'tenant-a', actor: 'actor-a', workspace: 'workspace-a' };
test.use({ assets: Object.fromEntries(['storage', 'capacity'].map(name => [`/${name}.js`, readFileSync(join(__dirname, `${name}.js`), 'utf8')])) });

async function setup(page, duplicate = false) {
  await page.evaluate(async ({ scope, duplicate }) => {
    window.store = await ProofStore.open(scope);
    await store.begin('base-a', 1, 1);
    await store.append('base-a', [{ id: 'order-a', data: { note: 'Bevestigde notitie' } }]);
    await store.seal('base-a');
    await store.activate('base-a', null);
    await store.edit('order-a', 'base-a', 0, 'operation-a', { note: 'Eerder lokaal bewaard' });
    await CapacityProof.mount(store, { objectId: 'order-a', generation: 'base-a',
      operationId: duplicate ? 'operation-a' : 'operation-b' });
  }, { scope, duplicate });
}

test('ruimtebegroting reserveert beide bases, pending, crypto, export en update', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url);
  const input = { base: 100, pending: 30, crypto: 40, export: 150, update: 20 };
  expect(await page.evaluate(input => CapacityProof.initialBudget(input, { quota: 540, usage: 100 }), input))
    .toEqual({ required: 440, available: 440, sufficient: true });
  expect(await page.evaluate(input => CapacityProof.initialBudget(input, { quota: 539, usage: 100 }), input))
    .toEqual({ required: 440, available: 439, sufficient: false });
  for (const bad of [-1, NaN, Infinity, '100', Number.MAX_SAFE_INTEGER]) {
    await expect(page.evaluate(input => CapacityProof.initialBudget(input, { quota: 1000, usage: 0 }), { ...input, base: bad }))
      .rejects.toThrow('Ongeldige opslagbegroting');
  }
  await expect(page.evaluate(input => CapacityProof.initialBudget(input, {}), input)).rejects.toThrow('Opslagruimte onbekend');
});

test('echte opslaginschatting en persistentieresultaat worden afzonderlijk vastgelegd', async ({ harness: h }, info) => {
  const page = await prepare(await h.open(), h.url);
  const result = await page.evaluate(() => CapacityProof.inspect());
  console.info('NATIVE STORAGE', JSON.stringify({ engine: info.project.name, ...result }));
  expect(result.estimate.quota).toBeGreaterThan(0);
  expect(result.estimate.usage).toBeGreaterThanOrEqual(0);
  expect(typeof result.persistedBefore).toBe('boolean');
  expect(typeof result.granted).toBe('boolean');
  expect(typeof result.persistedAfter).toBe('boolean');
  expect(result.persistedAfter).toBe(result.granted);
});

test('native transactieafwijzing bewaart invoer en meldt geen geslaagde opslag', async ({ harness: h }, info) => {
  const page = await prepare(await h.open(), h.url);
  await setup(page, true);
  const before = await page.evaluate(async () => ({ row: await store.read('order-a'), pending: await store.pending() }));
  await page.getByLabel('Proefnotitie').fill('Deze invoer mag niet verdwijnen.');
  await page.getByRole('button', { name: 'Notitie lokaal bewaren' }).click();
  await expect(page.locator('#capacity-status')).toHaveText('Opslaan is mislukt. Je invoer blijft staan.');
  await expect(page.locator('#capacity-status')).toHaveAttribute('data-error', 'ConstraintError');
  await expect(page.getByLabel('Proefnotitie')).toHaveValue('Deze invoer mag niet verdwijnen.');
  expect(await page.evaluate(async () => ({ row: await store.read('order-a'), pending: await store.pending() }))).toEqual(before);
  await page.setViewportSize({ width: 375, height: 812 });
  const screenshot = info.outputPath('input-behouden.png');
  await page.screenshot({ path: screenshot });
  console.info('FIXTURE SCREENSHOT', screenshot);
});

test('native Chromium-quotaweigering behoudt invoer en herstel bewaart precies eenmaal', async ({ harness: h }, info) => {
  test.skip(info.project.name !== 'chromium', 'CDP-quotaoverride bestaat uitsluitend in Chromium; geen WebKit-quotaresultaat claimen.');
  const initial = await h.open();
  const prepared = await prepare(initial, h.url);
  await setup(prepared);
  const before = await prepared.evaluate(async () => ({ row: await store.read('order-a'), pending: await store.pending() }));
  await closeProcess(initial);
  // Nieuw proces wist Chromiums tijdelijke IDB-ruimtebudget; quota instellen voor de eerste IDB-open/write.
  const context = await h.open();
  const page = await context.newPage();
  await page.goto(h.url + SCOPE);
  const cdp = await context.newCDPSession(page);
  await cdp.send('Storage.overrideQuotaForOrigin', { origin: h.url, quotaSize: 1 });
  const measurement = await cdp.send('Storage.getUsageAndQuota', { origin: h.url });
  console.info('NATIVE QUOTA OVERRIDE', JSON.stringify(measurement));
  expect(measurement.overrideActive).toBe(true);
  await page.evaluate(async scope => {
    window.store = await ProofStore.open(scope);
    await CapacityProof.mount(store, { objectId: 'order-a', generation: 'base-a', operationId: 'operation-b' });
  }, scope);
  const input = 'Nieuwe invoer die bewaard moet blijven. '.repeat(2048);
  await page.getByLabel('Proefnotitie').fill(input);
  try {
    await page.getByRole('button', { name: 'Notitie lokaal bewaren' }).click();
    await expect(page.locator('#capacity-status')).toHaveText('Opslaan lukt niet: opslag vol. Je invoer blijft staan.');
    await expect(page.locator('#capacity-status')).toHaveAttribute('data-error', 'QuotaExceededError');
    await expect(page.getByLabel('Proefnotitie')).toHaveValue(input);
    await page.setViewportSize({ width: 375, height: 812 });
    const screenshot = info.outputPath('quota-invoer-behouden.png');
    await page.screenshot({ path: screenshot });
    console.info('QUOTA SCREENSHOT', screenshot);
    expect(await page.evaluate(async () => ({ row: await store.read('order-a'), pending: await store.pending() }))).toEqual(before);
  } finally { await cdp.send('Storage.overrideQuotaForOrigin', { origin: h.url }); }
  await page.getByRole('button', { name: 'Notitie lokaal bewaren' }).click();
  await expect(page.locator('#capacity-status')).toHaveText('Lokaal bewaard.');
  expect(await page.evaluate(async () => ({ row: await store.read('order-a'), pending: await store.pending() }))).toEqual({
    row: { generation: 'base-a', cursor: 1, base: { note: 'Bevestigde notitie' }, value: { note: input }, localRevision: 2 },
    pending: [...before.pending, { scope: JSON.stringify(['tenant-a', 'actor-a', 'workspace-a']),
      operationId: 'operation-b', objectId: 'order-a', value: { note: input }, baseGeneration: 'base-a', localRevision: 2 }],
  });
});

test('invoer tijdens en na bewaren krijgt geen succesmelding voor nog niet opgeslagen tekst', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url);
  await setup(page);
  await page.evaluate(() => {
    const edit = store.edit.bind(store);
    window.saveStarted = 0;
    const gate = new Promise(resolve => { window.finishSave = resolve; });
    store.edit = async (...args) => { window.saveStarted++; await gate; return edit(...args); };
  });
  await page.getByLabel('Proefnotitie').fill('Eerste invoer');
  await page.getByRole('button', { name: 'Notitie lokaal bewaren' }).click();
  await expect.poll(() => page.evaluate(() => window.saveStarted)).toBe(1);
  await page.getByLabel('Proefnotitie').fill('Nieuwere invoer');
  await page.evaluate(() => document.querySelector('#capacity-input').form.dispatchEvent(new Event('submit', { cancelable: true })));
  expect(await page.evaluate(() => window.saveStarted)).toBe(1);
  await page.evaluate(() => window.finishSave());
  await expect(page.locator('#capacity-status')).toHaveText('De vorige invoer is bewaard. Bewaar ook je nieuwe invoer.');
  await expect(page.getByLabel('Proefnotitie')).toHaveValue('Nieuwere invoer');
  expect(await page.evaluate(() => store.read('order-a'))).toMatchObject({ value: { note: 'Eerste invoer' }, localRevision: 2 });
  await page.getByRole('button', { name: 'Notitie lokaal bewaren' }).click();
  await expect(page.locator('#capacity-status')).toHaveText('Lokaal bewaard.');
  expect(await page.evaluate(() => store.read('order-a'))).toMatchObject({ value: { note: 'Nieuwere invoer' }, localRevision: 3 });
  const operations = await page.evaluate(() => store.pending());
  expect(operations).toHaveLength(3);
  expect(new Set(operations.map(operation => operation.operationId)).size).toBe(3);
  expect(operations.find(operation => operation.localRevision === 2).value).toEqual({ note: 'Eerste invoer' });
  expect(operations.find(operation => operation.localRevision === 3).value).toEqual({ note: 'Nieuwere invoer' });
  await page.getByLabel('Proefnotitie').fill('Nog een onbewaarde wijziging');
  await expect(page.locator('#capacity-status')).toHaveText('Nog niet lokaal bewaard.');
  expect(await page.evaluate(() => store.read('order-a'))).toMatchObject({ value: { note: 'Nieuwere invoer' }, localRevision: 3 });
  expect(await page.evaluate(() => store.pending())).toEqual(operations);
});
