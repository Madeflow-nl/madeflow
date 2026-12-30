// C17b: de compacte status toont offline toegang uitsluitend uit een native geverifieerde lease.
const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const { test, expect, prepare } = require('./harness');
const { issuer } = require('./access-issuer');
const assets = Object.fromEntries(['storage', 'status', 'access'].map(n => ['/' + n + '.js', readFileSync(join(__dirname, n + '.js'), 'utf8')]));
test.use({ assets, resources: { '/documents/status-probe': Buffer.from([79, 75]) } });
const day = 86400000, T0 = Date.UTC(2026, 10, 8, 9), A = { tenant: 'tenant-a', actor: 'actor-a', workspace: 'workspace-a' };
const context = origin => ({ ...A, installation: 'installation-a', origin, scope_version: 1, challenge: 'ab'.repeat(32) });
async function mount(page, { trust, expected, lease, seed = true }) {
  await page.evaluate(async ({ trust, expected, lease, seed, T0 }) => {
    window.clock = T0; window.lease = lease; window.statusStore = await ProofStore.open({ tenant: 'tenant-a', actor: 'actor-a', workspace: 'workspace-a' });
    if (seed) {
      await statusStore.begin('base-1', 1, 1); await statusStore.append('base-1', [{ id: 'order-1', data: { quantity: 10 } }]);
      await statusStore.seal('base-1'); await statusStore.activate('base-1', null);
    }
    const host = document.createElement('header'); document.body.prepend(host);
    const form = document.createElement('section'); form.style.paddingTop = '80px';
    form.innerHTML = '<label for="native-quantity">Aantal lokaal</label><input id="native-quantity" value="10"><p id="native-error" role="alert"></p>';
    document.body.append(form);
    window.verifier = await AccessProof.create(trust, expected);
    const access = { verifier: { verify: (...a) => (window.hold ?? verifier.verify)(...a), status: (...a) => verifier.status(...a) }, lease: () => window.lease, now: () => window.clock };
    window.indicator = ProofStatus.mount({ host, store: statusStore, input: document.querySelector('#native-quantity'), error: document.querySelector('#native-error'), access });
    await indicator.refresh(); await indicator.probe();
  }, { trust, expected, lease, seed, T0 });
}
const button = p => p.getByRole('button', { name: /^Verbindingsstatus/ });
const panel = p => p.getByRole('region', { name: 'Verbinding en lokaal werk' });
const HOLD = `window.holdOnce = () => new Promise(entered => { window.hold = (...a) => { window.hold = null;
  return new Promise(r => entered(() => r(verifier.verify(...a)))); }; });`;
const at = (p, time) => p.evaluate(async t => { window.clock = t; await indicator.check(); }, time);

test('geldige lease toont resterende toegang; onder zeven dagen en verloop vragen aandacht zonder werkverlies', async ({ harness: h }, info) => {
  const signing = issuer(), expected = context(h.url), page = await prepare(await h.open(), h.url);
  await mount(page, { trust: signing.trust, expected, lease: signing.issue(expected, T0, T0, T0 + 30 * day) });
  await expect(button(page)).toHaveAttribute('data-attention', 'false'); await button(page).click();
  await expect(panel(page)).toContainText(/Offline toegang tot 22 november( om)? 10:00 \(nog 14 dagen\)/);
  await expect(panel(page)).not.toContainText('verlengen'); await page.keyboard.press('Escape');
  await page.locator('#native-quantity').fill('12'); expect(await page.evaluate(() => indicator.save('order-1', 'base-1', 0, 'operation-1'))).toBe(true);
  await h.stop(); await page.evaluate(() => indicator.probe()); const requests = h.requests.length;
  await expect(button(page)).toContainText('Offline'); await expect(button(page)).toHaveAttribute('data-attention', 'false');
  await at(page, T0 + 7 * day + 1); await expect(button(page)).toHaveAttribute('data-attention', 'true');
  await button(page).click(); await expect(panel(page)).toContainText('(nog 6 dagen). Ga online om te verlengen.');
  await page.setViewportSize({ width: 375, height: 720 }); const box = await panel(page).boundingBox();
  expect(box.x).toBeGreaterThanOrEqual(0); expect(box.x + box.width).toBeLessThanOrEqual(375);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  const shot = info.outputPath('status-access-375.png'); await page.screenshot({ path: shot }); console.info('STATUS ACCESS RENDER ' + shot);
  for (const time of [T0 + 14 * day, T0 - 1]) {
    await at(page, time); await expect(panel(page)).toContainText('Offline toegang niet geldig. Ga online en log opnieuw in.');
    await expect(button(page)).toHaveAttribute('data-attention', 'true');
  }
  await at(page, T0 + day); await expect(panel(page)).toContainText('(nog 13 dagen)'); await expect(panel(page)).toBeVisible();
  expect(await page.evaluate(async () => (await statusStore.pending()).length)).toBe(1);
  await expect(page.locator('#native-quantity')).toHaveValue('12'); expect(h.requests).toHaveLength(requests);
});

test('vervalste of vreemde lease, onvolledige basis en een late oude controle tonen nooit geldige toegang', async ({ harness: h }) => {
  const signing = issuer(), other = issuer(), expected = context(h.url), good = signing.issue(expected, T0, T0, T0 + 30 * day);
  const wrong = { forged: { ...good, payload: good.payload.replace('actor-a', 'actor-b') }, otherKey: other.issue(expected, T0, T0, T0 + 30 * day),
    otherTenant: signing.issue({ ...expected, tenant: 'tenant-b' }, T0, T0, T0 + 30 * day), missing: null, text: JSON.stringify(good) };
  const page = await prepare(await h.open(), h.url); await mount(page, { trust: signing.trust, expected, lease: good });
  await button(page).click();
  for (const lease of Object.values(wrong)) {
    await page.evaluate(async l => { window.lease = l; await indicator.check(); }, lease);
    await expect(panel(page)).toContainText('Offline toegang niet geldig'); await expect(button(page)).toHaveAttribute('data-attention', 'true');
  }
  // Een trage oudere geldige controle mag een nieuwere afwijzing niet overschrijven.
  await page.addScriptTag({ content: HOLD });
  const late = await page.evaluate(async good => {
    const gate = holdOnce(); window.lease = good; const old = indicator.check(), release = await gate;
    window.lease = null; await indicator.check(); release(); await old; return document.querySelector('.proof-status section').textContent;
  }, good);
  expect(late).toContain('Offline toegang niet geldig');
  // Eigen profiel zonder lokale basis: geldige lease, maar onvolledige voorbereiding vraagt aandacht.
  const empty = await prepare(await h.open('empty'), h.url); await mount(empty, { trust: signing.trust, expected, lease: good, seed: false });
  await expect(button(empty)).toHaveAttribute('data-attention', 'true'); await button(empty).click();
  await expect(panel(empty)).toContainText('(nog 14 dagen)'); await expect(panel(empty)).toContainText('Voorbereiding niet bevestigd');
  await expect(panel(empty)).not.toContainText('verlengen'); await empty.addScriptTag({ content: HOLD });
  const after = await empty.evaluate(async () => {
    const gate = holdOnce(), old = indicator.check(), release = await gate; indicator.destroy(); release(); await old;
    return document.querySelectorAll('.proof-status').length;
  });
  expect(after).toBe(0);
});
