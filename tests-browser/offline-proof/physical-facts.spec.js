const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const { test, expect, prepare, closeProcess, SCOPE } = require('./harness');
const scope = { tenant: 'tenant-a', actor: 'actor-a', workspace: 'workspace-a' };
const id = n => `00000000-0000-4000-8000-${String(n).padStart(12, '0')}`;
const at = '1793833199999999', received = '1793833200000000'; // Amsterdam 23:59:59.999999 -> 00:00.
const cash = n => ({ id: id(n), kind: 'cash_received', order_id: 'order-1', base_order_revision: 1,
  base_payment_revision: 2, agreed_total: '9.00', currency: 'EUR', occurred_at_us: at, clock_trust: 'trusted',
  cash: { amount: '3.00', method: 'contant' }, handed_over: null });
const goods = (n, order = 'order-2') => ({ ...cash(n), kind: 'goods_handed_over', order_id: order, cash: null,
  handed_over: [{ line_id: 'line-1', product_id: 'product-1', name: 'Brood', quantity: 2 }] });
const observe = n => ({ schema: 'physical-review-proof-v1', scope, fact_id: id(n), order_id: 'order-1', received_at_us: received,
  current_order_revision: 1, current_payment_revision: 2, current_total: '9.00', current_outstanding: '3.00',
  currency: 'EUR', period_state: 'open', outcome_known: true });
test.use({ assets: Object.fromEntries(['decimal', 'money-calculation', 'account-discount', 'money-contract', 'time', 'storage', 'physical-facts']
  .map(name => [`/${name}.js`, readFileSync(join(__dirname, `${name}.js`), 'utf8')])) });
async function setup(page) {
  await page.evaluate(async scope => {
    const store = await ProofStore.open(scope); await store.begin('base-1', 1, 3);
    await store.append('base-1', [
      { id: 'order-1', data: { total: '9.00', amount_paid: '6.00', payment_method: 'mollie', status: 'processing' } },
      { id: 'order-2', data: { total: '9.00', amount_paid: '9.00', is_paid: true, status: 'processing' } },
      { id: 'order-3', data: { total: '9.00', amount_paid: '0.00', payment_method: 'on_account', status: 'processing' } },
    ]); await store.seal('base-1'); await store.activate('base-1', null); store.close();
    globalThis.rules = { ...ProofMoney.sourceHashes, 'pricing/services.py': AccountDiscountProof.sourceHash };
  }, scope);
}

test('cash, betaald afhalen en op rekening blijven afzonderlijke onveranderlijke feiten na twee procesherstarts', async ({ harness: h }) => {
  let context = await h.open(); let page = await prepare(context, h.url); await setup(page);
  const original = await page.evaluate(async ({ scope, facts }) => {
    const ledger = await PhysicalFactProof.open(scope), store = await ProofStore.open(scope);
    for (const fact of facts) await ledger.record({ schema: 'physical-fact-proof-v1', scope, rules, fact }, 'base-1');
    const result = { pending: await store.pending(), orders: await Promise.all(['order-1', 'order-2', 'order-3'].map(key => store.read(key))) };
    ledger.close(); store.close(); return result;
  }, { scope, facts: [cash(1), goods(2), goods(3, 'order-3')] });
  expect(original.pending.map(item => item.operationId)).toEqual([id(1), id(2), id(3)]);
  expect(original.pending.filter(item => item.value.fact.kind === 'cash_received')).toHaveLength(1);
  expect(original.pending[0].value.fact.cash.amount).toBe('3.00');
  await closeProcess(context); await h.stop(); context = await h.open('prepared', true); page = await context.newPage();
  await page.goto(h.url + '/orders' + SCOPE);
  const reviewed = await page.evaluate(async ({ scope, observation }) => {
    const ledger = await PhysicalFactProof.open(scope), rules = { ...ProofMoney.sourceHashes, 'pricing/services.py': AccountDiscountProof.sourceHash };
    const changes = [{}, { current_total: '10.00' }, { current_total: '8.00' }, { current_order_revision: 2 },
      { current_payment_revision: 3 }, { current_outstanding: '4.00' }, { period_state: 'closed' },
      { period_state: 'unknown' }, { outcome_known: false }, { received_at_us: '1793833199999998' }];
    const reviews = [];
    for (const change of changes) reviews.push(await ledger.review(observation.fact_id, { ...observation, rules, ...change }));
    const labels = TimeProof.calculate({ op: 'day', day: '2026-11-04', zone: 'Europe/Amsterdam',
      instants: [reviews[0].fact.occurred_at_us, reviews[0].observation.received_at_us] }).labels;
    ledger.close(); return { reviews, labels };
  }, { scope, observation: observe(1) });
  expect(reviewed.reviews.map(item => item.state)).toEqual(['awaiting_server_validation', ...new Array(9).fill('review_required')]);
  expect(reviewed.reviews.map(item => item.reasons)).toEqual([[], ['price_changed'], ['price_changed'], ['order_changed'],
    ['payment_changed'], ['cash_outstanding_mismatch'], ['period_closed'], ['period_unknown'], ['execution_unknown'], ['clock_order']]);
  for (const result of reviewed.reviews) expect(result.fact).toEqual(cash(1));
  expect(reviewed.labels.map(item => [item.day, item.clock])).toEqual([['2026-11-04', '23:59:59.999999'], ['2026-11-05', '00:00:00.000000']]);
  await closeProcess(context); context = await h.open('prepared', true); page = await context.newPage(); await page.goto(h.url + SCOPE);
  const final = await page.evaluate(async scope => {
    const store = await ProofStore.open(scope), result = { pending: await store.pending(),
      orders: await Promise.all(['order-1', 'order-2', 'order-3'].map(key => store.read(key))) }; store.close(); return result;
  }, scope);
  expect(final).toEqual(original); expect(h.requests.some(request => request.includes('/orders'))).toBe(false);
});

test('ongeldige feiten, scopewissels en reviewinvoer bewaren bestaande pending en bevestigde order', async ({ harness: h }) => {
  const context = await h.open(), page = await prepare(context, h.url); await setup(page);
  const result = await page.evaluate(async ({ scope, fact, observation }) => {
    const ledger = await PhysicalFactProof.open(scope), store = await ProofStore.open(scope);
    const envelope = { schema: 'physical-fact-proof-v1', scope, rules, fact };
    await ledger.record(envelope, 'base-1'); const before = await store.pending(), base = await store.read('order-1');
    const mutations = [e => { e.schema = 'unknown'; }, e => { e.extra = true; }, e => { e.fact.kind = 'pin_received'; },
      e => { e.fact.currency = 'USD'; }, e => { e.fact.cash.method = 'pin'; }, e => { e.fact.cash.amount = '3.001'; },
      e => { e.fact.cash.amount = '-3.00'; }, e => { e.fact.cash.amount = '0.00'; }, e => { e.fact.cash.amount = 3; },
      e => { e.fact.agreed_total = 'NaN'; }, e => { e.fact.occurred_at_us = 123; }, e => { e.fact.occurred_at_us = '1.2'; },
      e => { e.fact.base_order_revision = 0; }, e => { e.fact.base_payment_revision = -1; },
      e => { e.fact.clock_trust = 'maybe'; }, e => { e.fact.handed_over = []; }, e => { e.fact.is_paid = true; },
      ...['tenant', 'actor', 'workspace'].map(key => e => { e.scope[key] += '-other'; }),
      e => { delete e.rules['pricing/services.py']; }, e => { e.rules['pricing/utils.py'] = '0'.repeat(64); },
      e => { e.fact.id = 'not-uuid'; }, e => { delete e.fact.cash; },
    ];
    const errors = [];
    for (const change of mutations) {
      const item = structuredClone(envelope); item.fact.id = crypto.randomUUID(); change(item);
      try { await ledger.record(item, 'base-1'); errors.push('accepted'); } catch (error) { errors.push(error.name); }
    }
    const reviews = [o => { o.fact_id = crypto.randomUUID(); }, o => { o.currency = 'USD'; }, o => { o.order_id = 'order-2'; },
      o => { o.received_at_us = 'NaN'; }, o => { o.current_total = '1.001'; }, o => { o.period_state = 'maybe'; },
      o => { delete o.outcome_known; }, o => { o.outcome_known = 'true'; }, o => { o.current_payment_revision = -1; },
      o => { o.scope.actor = 'actor-b'; }, o => { o.rules['pricing/vat.py'] = '0'.repeat(64); }];
    for (const change of reviews) {
      const item = structuredClone({ ...observation, rules }); change(item);
      try { await ledger.review(fact.id, item); errors.push('accepted'); } catch (error) { errors.push(error.name); }
    }
    for (const key of ['tenant', 'actor', 'workspace']) {
      const other = await PhysicalFactProof.open({ ...scope, [key]: `${key}-other` });
      try { await other.read(fact.id); errors.push('accepted'); } catch (error) { errors.push(error.name); } finally { other.close(); }
    }
    const changed = structuredClone(envelope); changed.fact.cash.amount = '4.00';
    try { await ledger.record(changed, 'base-1'); errors.push('accepted'); } catch (error) { errors.push(error.name); }
    const after = await store.pending(), current = await store.read('order-1'); ledger.close(); store.close();
    return { errors, unchanged: JSON.stringify(before) === JSON.stringify(after), baseSame: JSON.stringify(base) === JSON.stringify(current), before, base };
  }, { scope, fact: cash(1), observation: observe(1) });
  expect(result.errors).toEqual(new Array(39).fill('FactInputError')); expect(result.unchanged && result.baseSame).toBe(true);
  await closeProcess(context); await h.stop();
  const cold = await (await h.open('prepared', true)).newPage(); await cold.goto(h.url + SCOPE);
  const after = await cold.evaluate(async scope => { const store = await ProofStore.open(scope);
    const values = { pending: await store.pending(), base: await store.read('order-1') }; store.close(); return values; }, scope);
  expect(after).toEqual({ pending: result.before, base: result.base });
});

test('onzekere klok bewaart ontvangst, caller-mutatie wordt gekopieerd en twee tabs kunnen hetzelfde feit niet vervangen', async ({ harness: h }) => {
  const context = await h.open(), page = await prepare(context, h.url); await setup(page);
  const result = await page.evaluate(async ({ scope, fact, observation }) => {
    const mutableScope = { ...scope }, opening = PhysicalFactProof.open(mutableScope); mutableScope.actor = 'actor-other';
    const ledger = await opening, input = { schema: 'physical-fact-proof-v1', scope, rules, fact: { ...fact, clock_trust: 'unverified' } };
    const recording = ledger.record(input, 'base-1'); input.fact.cash.amount = '99.00'; input.scope.tenant = 'tenant-other'; await recording;
    const freshScope = { ...scope, tenant: 'tenant-a' }, current = await ledger.read(fact.id);
    const supplied = structuredClone({ ...observation, scope: freshScope, rules });
    const reviewing = ledger.review(fact.id, supplied);
    supplied.current_total = '100.00'; supplied.received_at_us = '0'; supplied.scope.actor = 'actor-other';
    supplied.rules['pricing/utils.py'] = 'changed'; const review = await reviewing;
    current.cash.amount = '77.00'; const reread = await ledger.read(fact.id); ledger.close();
    return { review, reread };
  }, { scope, fact: cash(1), observation: observe(1) });
  expect(result.review.reasons).toEqual(['clock_unverified']); expect(result.review.fact.cash.amount).toBe('3.00');
  expect(result.review.observation.current_total).toBe('9.00'); expect(result.reread.cash.amount).toBe('3.00');
  const second = await context.newPage(); await second.goto(h.url + SCOPE);
  const start = (page, amount) => page.evaluate(async ({ scope, fact }) => {
    const ledger = await PhysicalFactProof.open(scope), probe = await ProofStore.open(scope);
    const rules = { ...ProofMoney.sourceHashes, 'pricing/services.py': AccountDiscountProof.sourceHash };
    const prototype = Object.getPrototypeOf(probe), read = prototype.read;
    // Alleen de echte readuitkomst pauzeren; beide native writes blijven ongewijzigd.
    prototype.read = async function (objectId) {
      const result = await read.call(this, objectId);
      if (objectId === `fact-${fact.id}`) {
        globalThis.factReadReady = true; await new Promise(resolve => { globalThis.releaseFactRead = resolve; });
      }
      return result;
    };
    globalThis.factAttempt = ledger.record({ schema: 'physical-fact-proof-v1', scope, rules, fact }, 'base-1')
      .then(() => 'saved', error => error.name).finally(() => { prototype.read = read; ledger.close(); probe.close(); });
  }, { scope, fact: { ...cash(2), cash: { amount, method: 'contant' } } });
  await Promise.all([start(page, '3.00'), start(second, '4.00')]);
  await Promise.all([page, second].map(tab => tab.waitForFunction(() => globalThis.factReadReady === true)));
  await Promise.all([page, second].map(tab => tab.evaluate(() => releaseFactRead())));
  const outcomes = await Promise.all([page, second].map(tab => tab.evaluate(() => factAttempt)));
  expect(outcomes.sort()).toEqual(['FactInputError', 'saved']);
  const pending = await page.evaluate(async scope => { const store = await ProofStore.open(scope); const values = await store.pending(); store.close(); return values; }, scope);
  expect(pending).toHaveLength(2); expect(pending.filter(item => item.operationId === id(2))).toHaveLength(1);
});

test('goederensnapshots zijn volledig begrensd, bestaande basisfeiten onveranderlijk en DST-identiteiten apart', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url); await setup(page);
  const result = await page.evaluate(async ({ scope, fact }) => {
    const ledger = await PhysicalFactProof.open(scope), store = await ProofStore.open(scope);
    const envelope = { schema: 'physical-fact-proof-v1', scope, rules, fact };
    const mutations = [f => { f.handed_over = []; }, f => { f.handed_over = new Array(1); },
      f => { f.handed_over = new Array(1); f.handed_over.extra = 'masked'; },
      f => { f.handed_over.push({ ...f.handed_over[0] }); }, f => { f.handed_over[0].quantity = 0; },
      f => { f.handed_over[0].quantity = 1.5; }, f => { f.handed_over[0].quantity = Number.MAX_SAFE_INTEGER + 1; },
      f => { f.handed_over[0].name = ' '; }, f => { delete f.handed_over[0].product_id; },
      f => { f.cash = { amount: '1.00', method: 'contant' }; },
      f => { f.handed_over = Array.from({ length: 65 }, (_, i) => ({ ...f.handed_over[0], line_id: `line-${i}` })); }];
    const errors = [];
    for (const mutate of mutations) {
      const input = structuredClone(envelope); input.fact.id = crypto.randomUUID(); mutate(input.fact);
      try { await ledger.record(input, 'base-1'); errors.push('accepted'); } catch (error) { errors.push(error.name); }
    }
    const first = structuredClone(envelope); first.fact.handed_over = Array.from({ length: 64 }, (_, i) =>
      ({ ...first.fact.handed_over[0], line_id: `line-${i}` }));
    first.fact.occurred_at_us = '1792888200000000'; await ledger.record(first, 'base-1');
    const second = structuredClone(envelope); second.fact.id = crypto.randomUUID(); second.fact.occurred_at_us = '1792891800000000';
    await ledger.record(second, 'base-1');
    const labels = TimeProof.calculate({ op: 'day', day: '2026-10-25', zone: 'Europe/Amsterdam',
      instants: [(await ledger.read(first.fact.id)).occurred_at_us, (await ledger.read(second.fact.id)).occurred_at_us] }).labels;
    const baseFact = structuredClone(envelope); baseFact.fact.id = crypto.randomUUID();
    await store.begin('base-2', 2, 1); await store.append('base-2', [{ id: `fact-${baseFact.fact.id}`, data: baseFact }]);
    await store.seal('base-2'); await store.activate('base-2', 'base-1');
    const before = await store.pending(), base = await store.read(`fact-${baseFact.fact.id}`);
    const changed = structuredClone(baseFact); changed.fact.handed_over[0].quantity = 99;
    try { await ledger.record(changed, 'base-2'); errors.push('accepted'); } catch (error) { errors.push(error.name); }
    try { await ledger.record({ ...envelope, fact: { ...fact, id: crypto.randomUUID() } }, 'base-1'); errors.push('accepted'); }
    catch (error) { errors.push(error.name); }
    const after = await store.pending(), unchangedBase = await store.read(`fact-${baseFact.fact.id}`);
    const length = (await ledger.read(first.fact.id)).handed_over.length; ledger.close(); store.close();
    return { errors, labels, length, preserved: JSON.stringify(before) === JSON.stringify(after)
      && JSON.stringify(base) === JSON.stringify(unchangedBase), count: after.length };
  }, { scope, fact: goods(1) });
  expect(result.errors).toEqual(new Array(13).fill('FactInputError')); expect(result.preserved).toBe(true);
  expect(result.length).toBe(64); expect(result.count).toBe(2);
  expect(result.labels.map(item => [item.clock, item.offset_seconds])).toEqual([['02:30:00.000000', 7200], ['02:30:00.000000', 3600]]);
  expect(result.labels[0].instant).not.toBe(result.labels[1].instant);
});

test('een basiswissel mag de eerdere afwezigheidscontrole van een fysiek feit niet hergebruiken', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url); await setup(page);
  const result = await page.evaluate(async ({ scope, fact }) => {
    const ledger = await PhysicalFactProof.open(scope), store = await ProofStore.open(scope);
    const input = { schema: 'physical-fact-proof-v1', scope, rules, fact }, key = `fact-${fact.id}`;
    await store.begin('base-2', 2, 1); await store.append('base-2', [{ id: key, data: input }]); await store.seal('base-2');
    const prototype = Object.getPrototypeOf(store), read = prototype.read; let observed, error;
    prototype.read = async function (objectId) {
      const result = await read.call(this, objectId);
      if (objectId === key && observed === undefined) {
        observed = result.generation; await store.activate('base-2', 'base-1');
      }
      return result;
    };
    try {
      const changed = structuredClone(input); changed.fact.cash.amount = '8.00';
      await ledger.record(changed, 'base-2'); error = 'accepted';
    } catch (caught) { error = caught.name; } finally { prototype.read = read; }
    const current = await store.read(key), pending = await store.pending(); ledger.close(); store.close();
    return { observed, error, current, pending };
  }, { scope, fact: cash(1) });
  expect(result.observed).toBe('base-1'); expect(result.error).toBe('FactInputError');
  expect(result.current.generation).toBe('base-2'); expect(result.current.localRevision).toBe(0);
  expect(result.current.value.fact).toEqual(cash(1)); expect(result.pending).toEqual([]);
});
