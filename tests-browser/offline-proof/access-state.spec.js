const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const { test, expect, prepare, closeProcess, SCOPE } = require('./harness');
const { issuer } = require('./access-issuer');
const now = Date.UTC(2026, 10, 4, 12), day = 86400000;
const scope = { tenant: 'tenant-a', actor: 'actor-a', workspace: 'workspace-a', scope_version: 1 };
test.use({ assets: Object.fromEntries(['access', 'access-state'].map(name =>
  [`/${name}.js`, readFileSync(join(__dirname, `${name}.js`), 'utf8')])) });
async function open(page, trust, selected = scope, time = now) {
  return page.evaluate(async ({ trust, selected, time }) => {
    globalThis.wall = time; globalThis.accessState = await AccessState.open(trust, selected, () => wall);
    return accessState.authorization();
  }, { trust, selected, time });
}
async function authorize(page, signing, context, until = now + 14 * day) {
  const envelope = signing.issue(context, now, now, until);
  await page.evaluate(envelope => accessState.authorize(envelope), envelope); return envelope;
}
async function check(page) {
  return page.evaluate(() => accessState.check(true).then(value => value.status.ready, error => error.name));
}
async function raw(page) {
  return page.evaluate(() => new Promise((resolve, reject) => {
    const request = indexedDB.open('offline-access-proof-v1'); request.onerror = () => reject(request.error);
    request.onsuccess = () => { const db = request.result, tx = db.transaction(['metadata', 'states']), result = {};
      for (const name of ['metadata', 'states']) { const get = tx.objectStore(name).getAll(); get.onsuccess = () => { result[name] = get.result; }; }
      tx.oncomplete = () => { db.close(); resolve(result); }; tx.onabort = () => { db.close(); reject(tx.error); };
    };
  }));
}

test('twee tabs delen installatie; duurzame globale logout blokkeert alle scopes zonder broadcast, ook koud', async ({ harness: h }) => {
  const signing = issuer(), browser = await h.open(), pages = [await prepare(browser, h.url), await prepare(browser, h.url)];
  const contexts = await Promise.all(pages.map(page => open(page, signing.trust)));
  expect(contexts[0]).toEqual(contexts[1]);
  const envelope = await authorize(pages[0], signing, contexts[0]); expect(await check(pages[1])).toBe(true);
  const secondScope = { ...scope, actor: 'actor-b' }, third = await prepare(browser, h.url);
  const otherContext = await open(third, signing.trust, secondScope); await authorize(third, signing, otherContext);
  const before = await raw(pages[0]); await pages[0].evaluate(() => accessState.logout());
  expect(await check(pages[1])).toBe('AccessStateError'); expect(await check(third)).toBe('AccessStateError');
  const after = await raw(pages[0]); expect(after.states).toEqual(before.states); expect(after.metadata[0].epoch).toBe(before.metadata[0].epoch + 1);
  await closeProcess(browser); await h.stop(); const cold = await (await h.open('prepared', true)).newPage(); await cold.goto(h.url + SCOPE);
  await open(cold, signing.trust); expect(await check(cold)).toBe('AccessStateError');
  expect(await cold.evaluate(envelope => accessState.authorize(envelope).then(() => 'open', error => error.name), envelope)).toBe('AccessStateError');
  const fresh = await cold.evaluate(() => accessState.requestAuthorization()); expect(fresh.challenge).not.toBe(contexts[0].challenge);
  await authorize(cold, signing, fresh); expect(await check(cold)).toBe(true);
  await h.start(); const empty = await prepare(await h.open('independent'), h.url), independent = await open(empty, signing.trust);
  expect(independent.installation).not.toBe(contexts[0].installation);
  expect(await empty.evaluate(envelope => accessState.authorize(envelope).then(() => 'open', error => error.name), envelope)).toBe('AccessStateError');
});

test('expiry-waarneming blijft koud bewaard en scopewissel of nieuwe challenge wist de klokgrens niet', async ({ harness: h }) => {
  const signing = issuer(), browser = await h.open(), page = await prepare(browser, h.url), context = await open(page, signing.trust);
  await authorize(page, signing, context, now + day); await page.evaluate(value => { wall = value; }, now + day);
  expect(await check(page)).toBe('AccessStateError'); expect((await raw(page)).metadata[0].highWater).toBe(now + day);
  await closeProcess(browser); await h.stop(); const cold = await (await h.open('prepared', true)).newPage(); await cold.goto(h.url + SCOPE);
  const result = await cold.evaluate(async ({ trust, scope, time }) => {
    globalThis.wall = time; const outcomes = [];
    for (const selected of [scope, { ...scope, actor: 'actor-b' }, { ...scope, workspace: 'workspace-b' }, { ...scope, scope_version: 2 }]) {
      try { const store = await AccessState.open(trust, selected, () => wall); await store.requestAuthorization(); store.close(); outcomes.push('open'); }
      catch (error) { outcomes.push(error.name); }
    }
    return outcomes;
  }, { trust: signing.trust, scope, time: now + day - 1 });
  expect(result).toEqual(new Array(4).fill('AccessStateError'));
  expect((await raw(cold)).metadata[0].highWater).toBe(now + day);
});

test('gelijktijdige autorisaties hebben één winnaar en logout tijdens verificatie weigert het late antwoord', async ({ harness: h }) => {
  const signing = issuer(), browser = await h.open(), first = await prepare(browser, h.url), second = await prepare(browser, h.url);
  const context = await open(first, signing.trust); await open(second, signing.trust); const envelope = signing.issue(context, now, now, now + 14 * day);
  for (const page of [first, second]) await page.evaluate(() => {
    const verify = crypto.subtle.verify.bind(crypto.subtle); let release;
    const barrier = new Promise(resolve => { release = resolve; }); globalThis.release = release; globalThis.ready = false;
    crypto.subtle.verify = async (...args) => { ready = true; await barrier; return verify(...args); };
  });
  const runs = [first, second].map(page => page.evaluate(envelope => accessState.authorize(envelope).then(() => 'committed', error => error.name), envelope));
  await expect.poll(() => Promise.all([first, second].map(page => page.evaluate(() => ready)))).toEqual([true, true]);
  await Promise.all([first, second].map(page => page.evaluate(() => release())));
  expect((await Promise.all(runs)).sort()).toEqual(['AccessStateError', 'committed']);
  const fresh = await first.evaluate(() => accessState.requestAuthorization()), newer = signing.issue(fresh, now, now, now + 14 * day);
  await first.evaluate(() => {
    const verify = crypto.subtle.verify.bind(crypto.subtle); let release;
    const barrier = new Promise(resolve => { release = resolve; }); globalThis.release = release; ready = false;
    crypto.subtle.verify = async (...args) => { ready = true; await barrier; return verify(...args); };
  });
  const late = first.evaluate(envelope => accessState.authorize(envelope).then(() => 'open', error => error.name), newer);
  await expect.poll(() => first.evaluate(() => ready)).toBe(true); await second.evaluate(() => accessState.logout());
  await first.evaluate(() => release()); expect(await late).toBe('AccessStateError'); expect(await check(second)).toBe('AccessStateError');
});

test('verse tijd wordt na crypto opnieuw getoetst; native write-abort meldt geen succes', async ({ harness: h }) => {
  const signing = issuer(), page = await prepare(await h.open(), h.url), context = await open(page, signing.trust);
  await authorize(page, signing, context, now + day);
  const expired = await page.evaluate(async expiry => {
    const verify = crypto.subtle.verify.bind(crypto.subtle);
    crypto.subtle.verify = async (...args) => { const value = await verify(...args); wall = expiry; return value; };
    try { await accessState.check(true); return 'open'; } catch (error) { return error.name; } finally { crypto.subtle.verify = verify; }
  }, now + day);
  expect(expired).toBe('AccessStateError'); expect((await raw(page)).metadata[0].highWater).toBe(now + day);
  const before = await raw(page), aborted = await page.evaluate(async () => {
    const put = IDBObjectStore.prototype.put;
    IDBObjectStore.prototype.put = function(...args) { const request = put.apply(this, args); if (this.name === 'metadata') request.onsuccess = () => this.transaction.abort(); return request; };
    try { await accessState.logout(); return 'committed'; } catch (error) { return error.name; } finally { IDBObjectStore.prototype.put = put; }
  });
  expect(aborted).toBe('AccessStateError'); expect(await raw(page)).toEqual(before);
});

test('native synchrone state-writefout draait de eerder gequeue metadatawrite ook terug', async ({ harness: h }) => {
  const signing = issuer(), page = await prepare(await h.open(), h.url); await open(page, signing.trust);
  const before = await raw(page), outcome = await page.evaluate(async value => {
    wall = value; const put = IDBObjectStore.prototype.put;
    IDBObjectStore.prototype.put = function(...args) {
      return this.name === 'states' ? put.call(this, () => {}, args[1]) : put.apply(this, args);
    };
    try { await accessState.requestAuthorization(); return 'committed'; } catch (error) { return error.name; }
    finally { IDBObjectStore.prototype.put = put; }
  }, now + 1);
  expect(outcome).toBe('AccessStateError'); expect(await raw(page)).toEqual(before);
});

test('gewijzigde lease zonder revisiewijziging tijdens verificatie wordt niet vrijgegeven', async ({ harness: h }) => {
  const signing = issuer(), page = await prepare(await h.open(), h.url), context = await open(page, signing.trust);
  await authorize(page, signing, context); const before = await raw(page);
  const result = await page.evaluate(async scope => {
    const verify = crypto.subtle.verify.bind(crypto.subtle);
    crypto.subtle.verify = async (...args) => {
      const valid = await verify(...args);
      await new Promise((resolve, reject) => {
        const request = indexedDB.open('offline-access-proof-v1'); request.onerror = () => reject(request.error);
        request.onsuccess = () => { const db = request.result, tx = db.transaction('states', 'readwrite'), store = tx.objectStore('states');
          const key = JSON.stringify([scope.tenant, scope.actor, scope.workspace]), get = store.get(key);
          get.onsuccess = () => { const state = get.result; state.lease.signature = '00'.repeat(64); store.put(state, key); };
          tx.oncomplete = () => { db.close(); resolve(); }; tx.onabort = () => { db.close(); reject(tx.error); };
        };
      });
      return valid;
    };
    try { await accessState.check(true); return 'open'; } catch (error) { return error.name; }
    finally { crypto.subtle.verify = verify; }
  }, scope);
  expect(result).toBe('AccessStateError'); const after = await raw(page);
  expect(after.states[0].revision).toBe(before.states[0].revision); expect(after.states[0].lease.signature).toBe('00'.repeat(64));
});

test('ontbrekende installatiemetadata met bestaande andere scope maakt geen nieuwe identiteit', async ({ harness: h }) => {
  const signing = issuer(), page = await prepare(await h.open(), h.url), context = await open(page, signing.trust);
  await authorize(page, signing, context);
  await page.evaluate(() => new Promise((resolve, reject) => {
    const request = indexedDB.open('offline-access-proof-v1'); request.onerror = () => reject(request.error);
    request.onsuccess = () => { const db = request.result, tx = db.transaction('metadata', 'readwrite'); tx.objectStore('metadata').delete('installation');
      tx.oncomplete = () => { db.close(); resolve(); }; tx.onabort = () => { db.close(); reject(tx.error); };
    };
  }));
  const before = await raw(page), result = await page.evaluate(async ({ trust, scope, time }) => {
    try { const store = await AccessState.open(trust, { ...scope, actor: 'actor-b' }, () => time); store.close(); return 'open'; }
    catch (error) { return error.name; }
  }, { trust: signing.trust, scope, time: now });
  expect(result).toBe('AccessStateError'); expect(await raw(page)).toEqual(before);
});

test('scopeversiewissel vereist verse autorisatie en geconsumeerde oude lease kan niet opnieuw activeren', async ({ harness: h }) => {
  const signing = issuer(), browser = await h.open(), first = await prepare(browser, h.url), context = await open(first, signing.trust);
  const envelope = await authorize(first, signing, context), second = await prepare(browser, h.url);
  await open(second, signing.trust, { ...scope, scope_version: 2 }); expect(await check(second)).toBe('AccessStateError');
  const fresh = await second.evaluate(() => accessState.requestAuthorization()); expect(fresh.scope_version).toBe(2);
  expect(fresh.challenge).not.toBe(context.challenge);
  expect(await second.evaluate(envelope => accessState.authorize(envelope).then(() => 'open', error => error.name), envelope)).toBe('AccessStateError');
  await authorize(second, signing, fresh); expect(await check(second)).toBe(true); expect(await check(first)).toBe('AccessStateError');
});

test('uitloggen trekt alle tabs in ondanks een teruggezette of defecte lokale klok', async ({ harness: h }) => {
  const signing = issuer(), browser = await h.open(), first = await prepare(browser, h.url), second = await prepare(browser, h.url);
  const context = await open(first, signing.trust); await open(second, signing.trust); await authorize(first, signing, context);
  const before = await raw(first); await first.evaluate(value => { wall = value; }, now - 1);
  const logout = await first.evaluate(() => accessState.logout().then(() => 'revoked', error => error.name));
  expect(logout).toBe('revoked'); expect(await check(second)).toBe('AccessStateError');
  const after = await raw(first); expect(after.metadata[0].highWater).toBe(before.metadata[0].highWater);
  expect(after.metadata[0].epoch).toBe(before.metadata[0].epoch + 1); expect(after.states).toEqual(before.states);
  await first.evaluate(() => { wall = NaN; });
  expect(await first.evaluate(() => accessState.logout().then(() => 'revoked', error => error.name))).toBe('revoked');
});
