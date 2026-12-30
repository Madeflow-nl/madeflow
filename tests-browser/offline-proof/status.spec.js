const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const { test, expect, prepare, closeProcess, SCOPE } = require('./harness');
const A = { tenant: 'tenant-a', actor: 'actor-a', workspace: 'workspace-a' };
const assets = Object.fromEntries(['storage', 'status'].map(n => ['/' + n + '.js', readFileSync(join(__dirname, n + '.js'), 'utf8')]));
test.use({ assets, resources: { '/documents/status-probe': Buffer.from([79, 75]) } });
async function mount(page, seed = true, scope = A) {
  await page.evaluate(async ({ seed, scope }) => {
    window.statusStore = await ProofStore.open(scope);
    if (seed) {
      await statusStore.begin('base-1', 1, 1); await statusStore.append('base-1', [{ id: 'order-1', data: { quantity: 10 } }]);
      await statusStore.seal('base-1'); await statusStore.activate('base-1', null);
    }
    const host = document.createElement('header'); host.id = 'proof-header'; document.body.prepend(host);
    const form = document.createElement('section'); form.id = 'status-editor'; form.style.paddingTop = '80px';
    form.innerHTML = '<label for="native-quantity">Aantal lokaal</label><input id="native-quantity" value="10"><p id="native-error" role="alert"></p>';
    document.body.append(form);
    window.indicator = ProofStatus.mount({ host, store: statusStore, input: document.querySelector('#native-quantity'), error: document.querySelector('#native-error') });
    await indicator.refresh(); await indicator.probe();
  }, { seed, scope });
}
const button = p => p.getByRole('button', { name: /^Verbindingsstatus/ });
const panel = p => p.getByRole('region', { name: 'Verbinding en lokaal werk' });
const save = (p, revision, operationId = 'operation-1') => p.evaluate(async ({ revision, operationId }) => indicator.save('order-1', 'base-1', revision, operationId), { revision, operationId });

test('native commit, late rollback en koude offline terugkeer tonen echte lokale toestand', async ({ harness: h }) => {
  const warm = await h.open(), page = await prepare(warm, h.url); await mount(page);
  await button(page).click(); await expect(panel(page)).toContainText('0 wijzigingen op dit apparaat');
  await page.keyboard.press('Escape'); await page.locator('#native-quantity').fill('12');
  await expect(button(page)).toHaveAttribute('data-attention', 'true'); expect(await save(page, 0)).toBe(true);
  await expect(button(page)).toHaveAttribute('data-attention', 'false'); await button(page).click();
  await expect(panel(page)).toContainText('Lokaal bewaard'); await expect(panel(page)).toContainText('1 wijziging op dit apparaat');
  await page.locator('#native-quantity').fill('13'); expect(await save(page, 1)).toBe(false);
  await expect(page.locator('#native-error')).toContainText('Lokaal bewaren is niet gelukt');
  await expect(page.locator('#native-quantity')).toHaveValue('13'); await expect(button(page)).toHaveAttribute('data-attention', 'true');
  await page.evaluate(() => indicator.refresh()); await expect(page.locator('#native-error')).toContainText('niet gelukt');
  const before = await page.evaluate(async () => ({ view: await statusStore.read('order-1'), pending: await statusStore.pending() }));
  expect(before.view.localRevision).toBe(1); expect(before.pending).toHaveLength(1); expect(before.pending[0].value.quantity).toBe(12);
  await closeProcess(warm); await h.stop(); const requests = h.requests.length;
  const cold = await (await h.open('prepared', true)).newPage(); await cold.goto(h.url + '/orders' + SCOPE); await mount(cold, false);
  await expect(button(cold)).toContainText('Offline'); await button(cold).click(); await expect(panel(cold)).toContainText('1 wijziging op dit apparaat');
  await expect(panel(cold)).toContainText('Bewaarstatus van deze invoer: onbekend');
  const after = await cold.evaluate(async () => ({ view: await statusStore.read('order-1'), pending: await statusStore.pending() }));
  expect(after).toEqual(before); expect(h.requests).toHaveLength(requests);
});

test('werkelijke uitval met navigator online verandert binnen twee seconden de knop zonder focusverlies', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url); await mount(page);
  await expect(button(page)).toHaveAttribute('data-network', 'reachable'); await page.locator('#native-quantity').focus();
  expect(await page.evaluate(() => navigator.onLine)).toBe(true); const began = Date.now(); await h.stop();
  await expect(button(page)).toContainText('Offline', { timeout: 1900 }); expect(Date.now() - began).toBeLessThan(2000);
  await expect(panel(page)).toBeHidden(); await expect(page.locator('#native-quantity')).toBeFocused();
  await h.start(); await expect(button(page)).toHaveAttribute('data-network', 'reachable', { timeout: 1900 });
  await expect(panel(page)).toBeHidden(); await expect(page.locator('#native-quantity')).toBeFocused();
  for (const fault of ['status', 'range', 'held']) {
    if (fault === 'held') h.holdResource('/documents/status-probe'); else h.faultResource(fault);
    await page.evaluate(() => indicator.probe()); await expect(button(page)).toHaveAttribute('data-network', 'offline');
    await page.evaluate(() => indicator.probe()); await expect(button(page)).toHaveAttribute('data-network', 'reachable');
  }
  await button(page).click(); await expect(panel(page)).toContainText('Online toegang: onbekend');
  await expect(panel(page)).toContainText('Gegevensouderdom: onbekend'); await expect(panel(page)).not.toContainText('Alles gesynchroniseerd');
});

test('falende opslag wordt onbekend en late oudere resultaten verdwijnen na refresh of scopewissel', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url); await mount(page);
  await page.evaluate(async () => {
    const native = statusStore.pending.bind(statusStore); let announce;
    const ready = new Promise(r => { announce = r; });
    statusStore.pending = async () => { const rows = await native(); announce(); return new Promise(r => { window.releaseOld = () => r(rows); }); };
    window.oldRead = indicator.refresh(); await ready; statusStore.pending = native; statusStore.close(); await indicator.refresh();
    releaseOld(); await oldRead;
  });
  await button(page).click(); await expect(panel(page)).toContainText('Aantal wijzigingen: onbekend');
  await expect(panel(page)).toContainText('Voorbereiding niet bevestigd'); await expect(panel(page)).not.toContainText('0 wijzigingen');
  await page.evaluate(() => { indicator.destroy(); document.querySelector('#proof-header').remove(); document.querySelector('#status-editor').remove(); });
  await mount(page, false); await page.locator('#native-quantity').fill('12'); expect(await save(page, 0)).toBe(true);
  await page.evaluate(async () => {
    window.oldStore = statusStore; const native = statusStore.pending.bind(statusStore); let announce;
    const ready = new Promise(r => { announce = r; });
    statusStore.pending = async () => { const rows = await native(); announce(); return new Promise(r => { window.releaseScopeRead = () => r(rows); }); };
    window.scopeRead = indicator.refresh(); await ready; indicator.destroy();
    document.querySelector('#proof-header').remove(); document.querySelector('#status-editor').remove();
  });
  await mount(page, true, { tenant: 'tenant-b', actor: 'actor-b', workspace: 'workspace-b' });
  await page.evaluate(async () => { releaseScopeRead(); await scopeRead; oldStore.close(); });
  await button(page).click(); await expect(panel(page)).toContainText('0 wijzigingen');
  expect(await page.locator('.proof-status').count()).toBe(1);
});

test('latere invoer krijgt geen bewaardclaim van een al voltooide oudere native transactie', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url); await mount(page); await page.locator('#native-quantity').fill('12');
  await page.evaluate(() => {
    const native = IDBDatabase.prototype.transaction, setter = Object.getOwnPropertyDescriptor(IDBTransaction.prototype, 'oncomplete').set;
    window.restoreTransaction = () => { IDBDatabase.prototype.transaction = native; };
    IDBDatabase.prototype.transaction = function (...args) {
      const tx = native.apply(this, args);
      if (args[1] === 'readwrite' && Array.from(args[0]).includes('pending')) Object.defineProperty(tx, 'oncomplete', { set(fn) {
        setter.call(tx, event => { window.nativeCompleteSeen = true; window.releaseComplete = () => fn.call(tx, event); });
      } });
      return tx;
    };
    window.pendingSave = indicator.save('order-1', 'base-1', 0, 'operation-1');
  });
  await expect.poll(() => page.evaluate(() => window.nativeCompleteSeen)).toBe(true);
  await page.locator('#native-quantity').fill('14');
  expect(await page.evaluate(async () => { restoreTransaction(); releaseComplete(); return pendingSave; })).toBe(true);
  await button(page).click(); await expect(panel(page)).toContainText('Nieuwe invoer nog niet bewaard');
  await expect(button(page)).toHaveAttribute('data-attention', 'true'); await expect(panel(page)).not.toContainText('Lokaal bewaard'); await expect(page.locator('#native-quantity')).toHaveValue('14');
  await page.locator('#native-quantity').fill('geen aantal'); expect(await save(page, 1, 'operation-2')).toBe(false);
  await expect(page.locator('#native-error')).toContainText('heel aantal');
  expect(await page.evaluate(async () => (await statusStore.pending()).length)).toBe(1);
  await page.locator('#native-quantity').fill('14'); expect(await save(page, 1, 'operation-2')).toBe(true);
  await expect(button(page)).toHaveAttribute('data-attention', 'false');
});

test('compact paneel heeft 44px bediening, toetsenbordfocus en passende mobiele renders', async ({ harness: h }, info) => {
  const page = await prepare(await h.open(), h.url); await mount(page); await h.stop(); await page.evaluate(() => indicator.probe());
  for (const width of [375, 768, 1280]) {
    await page.setViewportSize({ width, height: 720 });
    for (const b of [button(page), page.getByRole('button', { name: 'Meldingen', exact: true })]) {
      const rect = await b.boundingBox(); expect(rect.width).toBeGreaterThanOrEqual(44); expect(rect.height).toBeGreaterThanOrEqual(44);
    }
    await button(page).focus(); await page.keyboard.press('Enter'); await expect(panel(page)).toBeFocused();
    await expect(button(page)).toHaveAttribute('aria-expanded', 'true');
    const rect = await panel(page).boundingBox(); expect(rect.x).toBeGreaterThanOrEqual(0); expect(rect.x + rect.width).toBeLessThanOrEqual(width);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    const path = info.outputPath('status-' + width + '.png'); await page.screenshot({ path }); console.info('STATUS RENDER ' + path);
    await page.keyboard.press('Escape'); await expect(panel(page)).toBeHidden(); await expect(button(page)).toBeFocused();
    const outline = await button(page).evaluate(e => getComputedStyle(e).outlineWidth); expect(parseFloat(outline)).toBeGreaterThanOrEqual(2);
    await button(page).click(); await page.locator('#native-quantity').click(); await expect(panel(page)).toBeHidden(); await expect(page.locator('#native-quantity')).toBeFocused();
    await button(page).click(); await page.getByRole('button', { name: 'Meldingen', exact: true }).click(); await expect(panel(page)).toBeHidden();
  }
});
