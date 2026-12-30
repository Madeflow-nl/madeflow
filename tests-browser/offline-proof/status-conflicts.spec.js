// C17d: conflicten in de compacte status uit echte native basisrijen; lokale invoer blijft altijd staan.
const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const { test, expect, prepare, closeProcess, SCOPE } = require('./harness');
const assets = Object.fromEntries(['storage', 'status'].map(n => ['/' + n + '.js', readFileSync(join(__dirname, n + '.js'), 'utf8')]));
test.use({ assets, resources: { '/documents/status-probe': Buffer.from([79, 75]) } });
const A = { tenant: 'tenant-a', actor: 'actor-a', workspace: 'workspace-a' };
const BASE = [{ id: 'order-1', data: { quantity: 10 } }, { id: 'order-2', data: { quantity: 5, note: 'vast' } }];
async function mount(page, rows) {
  await page.evaluate(async ({ rows, A }) => {
    window.statusStore = await ProofStore.open(A);
    if (rows) { await statusStore.begin('base-1', 1, rows.length); await statusStore.append('base-1', rows); await statusStore.seal('base-1'); await statusStore.activate('base-1', null); }
    const host = document.createElement('header'); document.body.prepend(host);
    const form = document.createElement('section'); form.style.paddingTop = '80px';
    form.innerHTML = '<label for="native-quantity">Aantal lokaal</label><input id="native-quantity" value="10"><p id="native-error" role="alert"></p>';
    document.body.append(form);
    window.indicator = ProofStatus.mount({ host, store: statusStore, input: document.querySelector('#native-quantity'), error: document.querySelector('#native-error') });
    await indicator.refresh(); await indicator.probe();
  }, { rows, A });
}
const base = (p, generation, cursor, previous, rows) => p.evaluate(async ({ generation, cursor, previous, rows }) => {
  await statusStore.begin(generation, cursor, rows.length); await statusStore.append(generation, rows); await statusStore.seal(generation);
  await statusStore.activate(generation, previous); await indicator.refresh();
}, { generation, cursor, previous, rows });
const button = p => p.getByRole('button', { name: /^Verbindingsstatus/ });
const panel = p => p.getByRole('region', { name: 'Verbinding en lokaal werk' });
const state = p => p.evaluate(async () => ({ conflicts: await statusStore.conflicts(), pending: (await statusStore.pending()).map(r => [r.operationId, r.value]).sort() }));

test('afwijkende nieuwe basis toont conflict met aandacht, ook koud offline, en lokale invoer blijft', async ({ harness: h }) => {
  const warm = await h.open(), page = await prepare(warm, h.url); await mount(page, BASE);
  await page.evaluate(async () => {
    await statusStore.edit('order-1', 'base-1', 0, 'operation-1', { quantity: 12 });
    await statusStore.edit('order-2', 'base-1', 0, 'operation-2', { quantity: 6, note: 'vast' }); await indicator.refresh();
  });
  await button(page).click(); await expect(panel(page)).toContainText('2 wijzigingen op dit apparaat');
  await expect(panel(page)).toContainText('Geen conflicten'); await expect(button(page)).toHaveAttribute('data-attention', 'false');
  // Online wijzigde alleen order-1; order-2 is gelijk, alleen met andere sleutelvolgorde.
  await base(page, 'base-2', 2, 'base-1', [{ id: 'order-1', data: { quantity: 11 } }, { id: 'order-2', data: { note: 'vast', quantity: 5 } }]);
  await expect(panel(page)).toContainText('1 conflict vraagt een keuze; je lokale invoer blijft bewaard');
  await expect(button(page)).toHaveAttribute('data-attention', 'true'); await expect(panel(page)).toBeVisible();
  const before = await state(page);
  expect(before).toEqual({ conflicts: [{ operationId: 'operation-1', objectId: 'order-1' }],
    pending: [['operation-1', { quantity: 12 }], ['operation-2', { quantity: 6, note: 'vast' }]] });
  await closeProcess(warm); await h.stop(); const requests = h.requests.length;
  const cold = await (await h.open('prepared', true)).newPage(); await cold.goto(h.url + '/orders' + SCOPE); await mount(cold, null);
  await expect(button(cold)).toContainText('Offline'); await expect(button(cold)).toHaveAttribute('data-attention', 'true');
  await button(cold).click(); await expect(panel(cold)).toContainText('1 conflict vraagt een keuze');
  expect(await state(cold)).toEqual(before); expect(h.requests).toHaveLength(requests);
  // Online verwijderd telt ook als afwijking; een refresh wist niets.
  await base(cold, 'base-3', 3, 'base-2', [{ id: 'order-9', data: { quantity: 1 } }]);
  await expect(panel(cold)).toContainText('2 conflicten vragen een keuze'); expect((await state(cold)).pending).toEqual(before.pending);
});

test('online aangemaakt object is een conflict, lokaal-only niet; een leesfout wordt onbekend met aandacht', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url); await mount(page, BASE);
  await page.evaluate(async () => {
    await statusStore.edit('order-5', 'base-1', 0, 'operation-5', { quantity: 3 });
    await statusStore.edit('order-6', 'base-1', 0, 'operation-6', { quantity: 4 });
  });
  await base(page, 'base-2', 2, 'base-1', [{ id: 'order-5', data: { quantity: 2 } }, { id: 'order-1', data: { quantity: 10 } }]);
  await button(page).click(); await expect(panel(page)).toContainText('1 conflict vraagt een keuze');
  expect((await state(page)).conflicts).toEqual([{ operationId: 'operation-5', objectId: 'order-5' }]);
  await page.evaluate(async () => { window.nativeConflicts = statusStore.conflicts; statusStore.conflicts = async () => { throw new Error('leesfout'); }; await indicator.refresh(); });
  await expect(panel(page)).toContainText('Conflicten: onbekend'); await expect(button(page)).toHaveAttribute('data-attention', 'true');
  await page.evaluate(async () => { statusStore.conflicts = nativeConflicts; await indicator.refresh(); });
  await expect(panel(page)).toContainText('1 conflict vraagt een keuze'); expect((await state(page)).pending).toHaveLength(2);
});
