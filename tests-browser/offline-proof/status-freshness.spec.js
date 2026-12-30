// C17c: gegevensouderdom alleen uit een native geverifieerde snapshotverklaring voor exact de actieve basis.
const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const { test, expect, prepare } = require('./harness');
const { issuer } = require('./access-issuer');
const assets = Object.fromEntries(['storage', 'status', 'freshness'].map(n => ['/' + n + '.js', readFileSync(join(__dirname, n + '.js'), 'utf8')]));
test.use({ assets, resources: { '/documents/status-probe': Buffer.from([79, 75]) } });
const hour = 3600000, T0 = Date.UTC(2026, 10, 8, 9), A = { tenant: 'tenant-a', actor: 'actor-a', workspace: 'workspace-a' };
const snapshot = (signing, extra = {}) => signing.sign(JSON.stringify({ kind: 'base-snapshot', ...A, generation: 'base-1', cursor: 1, as_of: T0 - 3 * hour, ...extra }));
async function mount(page, trust, statement) {
  await page.evaluate(async ({ trust, statement, T0, A }) => {
    window.clock = T0; window.statement = statement; window.statusStore = await ProofStore.open(A);
    await statusStore.begin('base-1', 1, 1); await statusStore.append('base-1', [{ id: 'order-1', data: { quantity: 10 } }]);
    await statusStore.seal('base-1'); await statusStore.activate('base-1', null);
    const host = document.createElement('header'); document.body.prepend(host);
    const form = document.createElement('section'); form.style.paddingTop = '80px';
    form.innerHTML = '<label for="native-quantity">Aantal lokaal</label><input id="native-quantity" value="10"><p id="native-error" role="alert"></p>';
    document.body.append(form);
    const verifier = await FreshnessProof.create(trust, A);
    window.indicator = ProofStatus.mount({ host, store: statusStore, input: document.querySelector('#native-quantity'), error: document.querySelector('#native-error'),
      freshness: { verifier, statement: () => window.statement, now: () => window.clock } });
    await indicator.refresh(); await indicator.probe();
  }, { trust, statement, T0, A });
}
const button = p => p.getByRole('button', { name: /^Verbindingsstatus/ });
const panel = p => p.getByRole('region', { name: 'Verbinding en lokaal werk' });
const show = (p, values) => p.evaluate(async v => { Object.assign(window, v); await indicator.check(); }, values);

test('getekende snapshot van de actieve basis toont van wanneer de gegevens zijn, ook offline', async ({ harness: h }) => {
  const signing = issuer(), page = await prepare(await h.open(), h.url); await mount(page, signing.trust, snapshot(signing));
  await button(page).click(); await expect(panel(page)).toContainText(/Gegevens van 8 november( om)? 07:00 \(3 uur oud\)/);
  await expect(button(page)).toHaveAttribute('data-attention', 'false');
  await h.stop(); await page.evaluate(() => indicator.probe()); const requests = h.requests.length;
  await show(page, { clock: T0 - 3 * hour + 1 }); await expect(panel(page)).toContainText('(minder dan een uur oud)');
  await expect(button(page)).toHaveAttribute('data-attention', 'false');
  // Drempel 24 uur (2026-11-08): exact op de grens aandacht met bijwerkadvies, één ms ervoor niet.
  await show(page, { clock: T0 + 21 * hour - 1 }); await expect(panel(page)).toContainText('(23 uur oud)');
  await expect(button(page)).toHaveAttribute('data-attention', 'false'); await expect(panel(page)).not.toContainText('bij te werken');
  await show(page, { clock: T0 + 21 * hour }); await expect(panel(page)).toContainText('(24 uur oud). Ga online om bij te werken.');
  await expect(button(page)).toHaveAttribute('data-attention', 'true');
  await show(page, { clock: T0 + 2 * 24 * hour }); await expect(panel(page)).toContainText('(2 dagen oud). Ga online om bij te werken.');
  await show(page, { clock: T0 - 4 * hour }); await expect(panel(page)).toContainText('Gegevensouderdom: onbekend');
  await expect(button(page)).toHaveAttribute('data-attention', 'true');
  await expect(button(page)).toContainText('Offline'); expect(h.requests).toHaveLength(requests);
});

test('vreemde of afwijkende verklaring en een nieuwe basis tonen nooit een schijnversheid', async ({ harness: h }) => {
  const signing = issuer(), other = issuer(), good = snapshot(signing), page = await prepare(await h.open(), h.url);
  await mount(page, signing.trust, good); await button(page).click(); await expect(panel(page)).toContainText('(3 uur oud)');
  const wrong = { generation: snapshot(signing, { generation: 'base-2' }), cursor: snapshot(signing, { cursor: 2 }),
    tenant: snapshot(signing, { tenant: 'tenant-b' }), kind: snapshot(signing, { kind: 'lease' }), extra: snapshot(signing, { extra: true }),
    otherKey: snapshot(other), forged: { ...good, payload: good.payload.replace('"cursor":1', '"cursor":2') },
    duplicate: signing.sign(good.payload.replace(/}$/, ',"as_of":' + T0 + '}')), spaced: signing.sign(good.payload.replace(':', ': ')),
    future: snapshot(signing, { as_of: T0 + 1 }), missing: null };
  for (const [name, statement] of Object.entries(wrong)) {
    await show(page, { statement }); await expect(panel(page), name).toContainText('Gegevensouderdom: onbekend');
    await expect(button(page), name).toHaveAttribute('data-attention', 'true');
    await show(page, { statement: good }); await expect(panel(page), name).toContainText('(3 uur oud)');
  }
  // Nieuwe actieve basis: de oude verklaring geldt niet meer, alleen die voor base-2 met eigen cursor.
  await page.evaluate(async () => {
    await statusStore.begin('base-2', 2, 1); await statusStore.append('base-2', [{ id: 'order-1', data: { quantity: 11 } }]);
    await statusStore.seal('base-2'); await statusStore.activate('base-2', 'base-1');
  });
  await show(page, { statement: good }); await expect(panel(page)).toContainText('Gegevensouderdom: onbekend');
  await show(page, { statement: snapshot(signing, { generation: 'base-2', cursor: 2, as_of: T0 - 30 * hour }) });
  await expect(panel(page)).toContainText(/Gegevens van 7 november( om)? 04:00 \(30 uur oud\)/);
});
