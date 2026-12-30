const { test, expect, prepare, closeProcess, SCOPE } = require('./harness');
const { readFileSync } = require('node:fs');
const { join } = require('node:path');

test.use({ assets: { '/storage.js': readFileSync(join(__dirname, 'storage.js'), 'utf8') } });
const A = { tenant: 'tenant-a', actor: 'actor-a', workspace: 'workspace-a' };
const B = { tenant: 'tenant-b', actor: 'actor-b', workspace: 'workspace-b' };
const C = { ...A, actor: 'actor-c' };
const D = { ...A, workspace: 'workspace-d' };

async function setup(page, scope = A, value = 10) {
  await page.evaluate(async ({ scope, value }) => {
    const db = await ProofStore.open(scope);
    await db.begin('base-1', 1, 1);
    await db.append('base-1', [{ id: 'order-1', data: { quantity: value } }]);
    await db.seal('base-1');
    await db.activate('base-1', null);
    db.close();
  }, { scope, value });
}

test('basis, lokale wijziging en oorspronkelijke opdracht overleven echte koude start', async ({ harness: h }) => {
  const context = await h.open();
  const page = await prepare(context, h.url);
  await setup(page);
  await setup(page, B, 20);
  await setup(page, C, 30);
  await setup(page, D, 40);
  await page.evaluate(async scope => {
    const db = await ProofStore.open(scope);
    await db.edit('order-1', 'base-1', 0, 'operation-1', { quantity: 12 });
    db.close();
  }, A);
  await closeProcess(context);
  await h.stop();
  const restarted = await h.open('prepared', true);
  const reopened = await restarted.newPage();
  await reopened.goto(`${h.url}/orders${SCOPE}`);
  for (const [scope, quantity, count] of [[A, 12, 1], [B, 20, 0], [C, 30, 0], [D, 40, 0]]) {
    const result = await reopened.evaluate(async scope => {
      const db = await ProofStore.open(scope);
      const result = { view: await db.read('order-1'), pending: await db.pending() };
      db.close();
      return result;
    }, scope);
    expect(result.view).toEqual({ generation: 'base-1', cursor: 1, base: { quantity: count ? 10 : quantity },
      value: { quantity }, localRevision: count });
    expect(result.pending).toHaveLength(count);
    if (count) expect(result.pending[0]).toEqual({ scope: JSON.stringify(['tenant-a', 'actor-a', 'workspace-a']),
      operationId: 'operation-1', objectId: 'order-1', value: { quantity: 12 }, baseGeneration: 'base-1', localRevision: 1 });
  }
});

test('onvolledige basis blijft onzichtbaar en complete vervanging bewaart eigen werk', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url);
  await setup(page);
  const result = await page.evaluate(async scope => {
    const db = await ProofStore.open(scope);
    await db.edit('order-1', 'base-1', 0, 'operation-1', { quantity: 12 });
    await db.begin('base-2', 2, 2);
    await db.append('base-2', [{ id: 'order-1', data: { quantity: 11 } }]);
    const incomplete = await db.seal('base-2').then(() => 'accepted', e => e.message);
    const before = await db.read('order-1');
    const pending = await db.pending();
    await db.append('base-2', [{ id: 'order-2', data: { quantity: 3 } }]);
    await db.seal('base-2');
    await db.activate('base-2', 'base-1');
    const result = { incomplete, before, after: await db.read('order-1'), pending, final: await db.pending() };
    db.close();
    return result;
  }, A);
  expect(result.incomplete).toBe('Onvolledige basis');
  expect(result.before).toMatchObject({ generation: 'base-1', cursor: 1, value: { quantity: 12 } });
  expect(result.after).toMatchObject({ generation: 'base-2', cursor: 2, base: { quantity: 11 }, value: { quantity: 12 } });
  expect(result.final).toEqual(result.pending);
});

test('late pendingfout rolt ook een al geslaagde overlaywrite terug', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url);
  await setup(page);
  const result = await page.evaluate(async scope => {
    const db = await ProofStore.open(scope);
    await db.edit('order-1', 'base-1', 0, 'operation-1', { quantity: 12 });
    let overlayRequestSucceeded = false;
    const nativePut = IDBObjectStore.prototype.put;
    IDBObjectStore.prototype.put = function (...args) {
      const request = nativePut.apply(this, args);
      if (this.name === 'overlay') request.addEventListener('success', () => { overlayRequestSucceeded = true; });
      return request;
    };
    const failure = await db.edit('order-1', 'base-1', 1, 'operation-1', { quantity: 15 })
      .then(() => 'accepted', e => e.name);
    IDBObjectStore.prototype.put = nativePut;
    const result = { failure, overlayRequestSucceeded, view: await db.read('order-1'), pending: await db.pending() };
    db.close();
    return result;
  }, A);
  expect(result.failure).toBe('ConstraintError');
  expect(result.overlayRequestSucceeded).toBe(true);
  expect(result.view).toMatchObject({ localRevision: 1, value: { quantity: 12 } });
  expect(result.pending).toHaveLength(1);
  expect(result.pending[0].value).toEqual({ quantity: 12 });
});

test('twee tabs kunnen niet dezelfde lokale revisie of actieve basis overschrijven', async ({ harness: h }) => {
  const context = await h.open();
  const first = await prepare(context, h.url);
  await setup(first);
  const second = await context.newPage();
  await second.goto(h.url + SCOPE);
  const attempts = await Promise.all([first, second].map((page, i) => page.evaluate(async ({ scope, i }) => {
    const db = await ProofStore.open(scope);
    const result = await db.edit('order-1', 'base-1', 0, `operation-${i}`, { quantity: 12 + i })
      .then(() => 'accepted', e => e.message);
    db.close();
    return result;
  }, { scope: A, i })));
  const editWinner = attempts.indexOf('accepted');
  expect([...attempts].sort()).toEqual(['Verouderde lokale revisie', 'accepted'].sort());
  for (const [i, page] of [first, second].entries()) {
    await page.evaluate(async ({ scope, i }) => {
      const db = await ProofStore.open(scope);
      await db.begin(`candidate-${i}`, 2 + i, 0);
      await db.seal(`candidate-${i}`);
      db.close();
    }, { scope: A, i });
  }
  const activations = await Promise.all([first, second].map((page, i) => page.evaluate(async ({ scope, i }) => {
    const db = await ProofStore.open(scope);
    const result = await db.activate(`candidate-${i}`, 'base-1').then(() => i, () => -1);
    db.close();
    return result;
  }, { scope: A, i })));
  expect(activations.filter(i => i >= 0)).toHaveLength(1);
  const winner = activations.find(i => i >= 0);
  const final = await first.evaluate(async scope => {
    const db = await ProofStore.open(scope);
    const result = { view: await db.read('order-1'), pending: await db.pending() };
    db.close();
    return result;
  }, A);
  expect(final.view).toEqual({ generation: `candidate-${winner}`, cursor: 2 + winner, localRevision: 1,
    base: null, value: { quantity: 12 + editWinner } });
  expect(final.pending).toEqual([{ scope: JSON.stringify(['tenant-a', 'actor-a', 'workspace-a']),
    operationId: `operation-${editWinner}`, objectId: 'order-1', value: { quantity: 12 + editWinner },
    baseGeneration: 'base-1', localRevision: 1 }]);
});

test('een lege basis is compleet, onbekende basis en ongeldige scope zijn dat niet', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url);
  const result = await page.evaluate(async scope => {
    const db = await ProofStore.open(scope);
    const missing = await db.read('absent');
    await db.begin('empty', 1, 0);
    await db.seal('empty');
    await db.activate('empty', null);
    const empty = await db.read('absent');
    const invalid = await ProofStore.open({ ...scope, actor: '' }).then(() => false, () => true);
    db.close();
    return { missing, empty, invalid };
  }, A);
  expect(result.missing).toBeNull();
  expect(result.empty).toMatchObject({ generation: 'empty', cursor: 1, base: null, value: null });
  expect(result.invalid).toBe(true);
});

test('ongeldige invoer en schrijven naar een geactiveerde basis wijzigen niets', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url);
  await setup(page);
  const result = await page.evaluate(async scope => {
    const db = await ProofStore.open(scope);
    const invalid = await db.edit('order-1', 'base-1', 0, 'operation-1', { quantity: NaN })
      .then(() => false, () => true);
    const immutable = await db.append('base-1', [{ id: 'order-1', data: { quantity: 99 } }])
      .then(() => false, () => true);
    const result = { invalid, immutable, view: await db.read('order-1'), pending: await db.pending() };
    db.close();
    return result;
  }, A);
  expect(result.invalid && result.immutable).toBe(true);
  expect(result.view.value).toEqual({ quantity: 10 });
  expect(result.pending).toEqual([]);
});
