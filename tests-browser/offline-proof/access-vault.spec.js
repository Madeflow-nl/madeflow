const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const { test, expect, prepare, closeProcess, SCOPE } = require('./harness');
const { issuer } = require('./access-issuer');
const signing = issuer();
const now = Date.UTC(2026, 10, 4, 12), day = 86400000, phrase = 'Exacte passphrase voor toegangsproef';
const scope = { tenant: 'tenant-a', actor: 'actor-a', workspace: 'workspace-a', scope_version: 1 };
const operation = '37c2e9cd-eb02-4f81-befb-949e9696d9ca';
test.use({ assets: { ...Object.fromEntries(['access', 'access-state', 'vault-crypto', 'vault-package', 'vault-store', 'vault-lifecycle', 'access-vault'].map(name =>
  [`/${name}.js`, readFileSync(join(__dirname, `${name}.js`), 'utf8')])),
  '/access-config.js': `globalThis.ProofAccessTrust = Object.freeze(${JSON.stringify(signing.trust)});` } });
async function seed(page, selectedScope = scope, quantity = 12) {
  return page.evaluate(async ({ scope, phrase, operation, quantity }) => {
    const { scope_version, ...selected } = scope, made = await VaultCrypto.create(selected, phrase);
    const meta = { kind: 'operation', id: operation, revision: 1, index: 0, total: 1, binding: null };
    const archive = await VaultPackage.seal(made.session, made.header, [{ meta, links: [], bytes: new Uint8Array([quantity]) }]);
    made.session.lock(); const store = await VaultStore.open(selected); await store.saveInitial(archive, { passphrase: phrase }); store.close();
    return archive;
  }, { scope: selectedScope, phrase, operation, quantity });
}
async function mount(page, trust, broadcast = true, nativeMono = false) {
  return page.evaluate(async ({ trust, scope, now, broadcast, nativeMono }) => {
    globalThis.wall = now; globalThis.mono = 0; globalThis.reports = []; globalThis.view = document.createElement('output'); document.body.append(view);
    globalThis.runtime = await AccessVault.open(trust || ProofAccessTrust, scope, { wall: () => wall, mono: nativeMono ? () => performance.now() : () => mono,
      clear: () => { view.textContent = ''; }, report: value => reports.push(value), broadcast });
    return runtime.authorization();
  }, { trust, scope, now, broadcast, nativeMono });
}
async function authorize(page, signing, context, expiry = now + 14 * day) {
  await page.evaluate(envelope => runtime.authorize(envelope), signing.issue(context, now, now, expiry));
}
async function unlock(page) {
  return page.evaluate(async ({ phrase, operation }) => {
    const status = await runtime.unlock({ passphrase: phrase }); globalThis.held = await runtime.read(operation); view.textContent = String(held[0]);
    return { status, value: [...held] };
  }, { phrase, operation });
}
async function raw(page) {
  return page.evaluate(async scope => { const { scope_version, ...selected } = scope, store = await VaultStore.open(selected);
    const value = await store.readEncrypted(); store.close(); return value; }, scope);
}
async function read(page) { return page.evaluate(id => runtime.read(id).then(value => [...value], error => error.name), operation); }

test('koude start vraagt passphrase; zestien minuten idle en minder dan zeven dagen blijven bruikbaar, expiry wist alleen runtime', async ({ harness: h }) => {
  const browser = await h.open(), page = await prepare(browser, h.url); const archive = await seed(page);
  const context = await mount(page, signing.trust); await authorize(page, signing, context); expect((await unlock(page)).value).toEqual([12]);
  await closeProcess(browser); await h.stop(); const cold = await (await h.open('prepared', true)).newPage(); await cold.goto(h.url + SCOPE);
  await mount(cold); expect(await read(cold)).toBe('RuntimeAccessError'); expect((await unlock(cold)).status.ready).toBe(true);
  await cold.evaluate(value => { wall += value; mono += value; }, 16 * 60000); expect(await read(cold)).toEqual([12]);
  await cold.evaluate(({ now, day }) => { wall = now + 8 * day; mono = 8 * day; }, { now, day });
  expect(await cold.evaluate(() => runtime.refresh().then(status => status.ready))).toBe(false); expect(await read(cold)).toEqual([12]);
  await cold.evaluate(({ now, day }) => { wall = now + 14 * day; mono = 14 * day; }, { now, day });
  expect(await read(cold)).toBe('RuntimeAccessError'); expect(await cold.evaluate(() => ({ value: [...held], text: view.textContent }))).toEqual({ value: [0], text: '' });
  expect((await raw(cold)).archive).toEqual(archive);
});

test('mislukte duurzame logout sluit huidigeruntime blijvend; gemiste broadcast is eerlijk geen globale intrekking', async ({ harness: h }) => {
  const browser = await h.open(), first = await prepare(browser, h.url), archive = await seed(first);
  const context = await mount(first, signing.trust, false); await authorize(first, signing, context); await unlock(first);
  const second = await prepare(browser, h.url); await mount(second, signing.trust, false); await unlock(second);
  const failed = await first.evaluate(async phrase => {
    const put = IDBObjectStore.prototype.put;
    IDBObjectStore.prototype.put = function(...args) { const request = put.apply(this, args); if (this.name === 'metadata') request.onsuccess = () => this.transaction.abort(); return request; };
    let result; try { await runtime.logout(); result = 'success'; } catch (error) { result = error.name; } finally { IDBObjectStore.prototype.put = put; }
    let reopen; try { await runtime.unlock({ passphrase: phrase }); reopen = 'open'; } catch (error) { reopen = error.name; }
    return { result, reopen, value: [...held], text: view.textContent, reports };
  }, phrase);
  expect(failed).toEqual({ result: 'RuntimeAccessError', reopen: 'RuntimeAccessError', value: [0], text: '',
    reports: ['Uitloggen kon niet worden opgeslagen. De kluis blijft gesloten.'] });
  expect(await read(second)).toEqual([12]); // Niet-bereikbare tab plus mislukte write kan niet als ingetrokken gelden.
  await first.evaluate(() => runtime.logout()); expect(await read(second)).toBe('RuntimeAccessError');
  expect(await second.evaluate(() => ({ value: [...held], text: view.textContent }))).toEqual({ value: [0], text: '' });
  expect((await raw(first)).archive).toEqual(archive);
});

test('native broadcast sluit zichtbare inhoud en loanbuffers in andere tab zonder volgende read', async ({ harness: h }) => {
  const browser = await h.open(), first = await prepare(browser, h.url); await seed(first);
  const context = await mount(first, signing.trust); await authorize(first, signing, context); await unlock(first);
  const second = await prepare(browser, h.url); await mount(second, signing.trust); await unlock(second);
  await first.evaluate(() => runtime.logout());
  await expect.poll(() => second.evaluate(() => ({ value: [...held], text: view.textContent }))).toEqual({ value: [0], text: '' });
});

test('echte expiry-timer sluit zonder klik; monotone tijd voorkomt verlenging bij stilstaande wallklok', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url); await seed(page);
  const context = await mount(page, signing.trust, true, true); await authorize(page, signing, context, now + 2500);
  expect((await unlock(page)).value).toEqual([12]);
  await expect.poll(() => page.evaluate(() => ({ value: [...held], text: view.textContent }))).toEqual({ value: [0], text: '' });
  expect(await read(page)).toBe('RuntimeAccessError');
});

test('logout tijdens decryptie geeft niets vrij en wist reeds ontsleutelde tijdelijke buffers', async ({ harness: h }) => {
  const browser = await h.open(), first = await prepare(browser, h.url), archive = await seed(first);
  const context = await mount(first, signing.trust, false); await authorize(first, signing, context);
  const second = await prepare(browser, h.url); await mount(second, signing.trust, false);
  await first.evaluate(() => {
    const decrypt = crypto.subtle.decrypt.bind(crypto.subtle); let release;
    const barrier = new Promise(resolve => { release = resolve; }); globalThis.release = release; globalThis.ready = false; globalThis.buffers = [];
    crypto.subtle.decrypt = async (...args) => { const value = await decrypt(...args); buffers.push(new Uint8Array(value)); if (buffers.length === 2) { ready = true; await barrier; } return value; };
  });
  const opening = first.evaluate(phrase => runtime.unlock({ passphrase: phrase }).then(() => 'open', error => error.name), phrase);
  await expect.poll(() => first.evaluate(() => ready)).toBe(true); await second.evaluate(() => runtime.logout()); await first.evaluate(() => release());
  expect(await opening).toBe('RuntimeAccessError'); expect(await read(first)).toBe('RuntimeAccessError');
  expect(await first.evaluate(() => buffers.length > 1 && buffers.every(bytes => bytes.every(value => value === 0)))).toBe(true);
  expect((await raw(first)).archive).toEqual(archive);
});

test('mislukte niet-clonebare gebruikerwissel kan de vorige scope niet opnieuw ontgrendelen', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url); await seed(page);
  const context = await mount(page, signing.trust); await authorize(page, signing, context); await unlock(page);
  const result = await page.evaluate(async ({ scope, phrase }) => {
    let select, reopen;
    try { await runtime.select({ ...scope, invalid: () => {} }); select = 'open'; } catch (error) { select = error.name; }
    try { await runtime.unlock({ passphrase: phrase }); reopen = 'open'; } catch (error) { reopen = error.name; }
    return { select, reopen, bytes: [...held], text: view.textContent };
  }, { scope, phrase });
  expect(result).toEqual({ select: 'RuntimeAccessError', reopen: 'RuntimeAccessError', bytes: [0], text: '' });
});

test('wall- of monotone terugloop sluit blijvend zonder versleuteld werk te wissen', async ({ harness: h }) => {
  for (const field of ['wall', 'mono']) {
    const page = await prepare(await h.open(field), h.url), archive = await seed(page), context = await mount(page, signing.trust);
    await authorize(page, signing, context); await unlock(page); await page.evaluate(() => { wall += 10; mono += 10; }); expect(await read(page)).toEqual([12]);
    await page.evaluate(field => { globalThis[field]--; }, field); expect(await read(page)).toBe('RuntimeAccessError');
    expect(await page.evaluate(() => ({ value: [...held], text: view.textContent }))).toEqual({ value: [0], text: '' });
    expect((await raw(page)).archive).toEqual(archive);
  }
});

test('late A-ontgrendeling na gebruikerwissel laat de inmiddels geopende B-inhoud intact', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url); await seed(page);
  const scopeB = { ...scope, actor: 'actor-b' }; await seed(page, scopeB, 22);
  const contextA = await mount(page, signing.trust, false); await authorize(page, signing, contextA); await unlock(page);
  await page.evaluate(() => {
    globalThis.heldA = held; const decrypt = crypto.subtle.decrypt.bind(crypto.subtle); let release, calls = 0;
    const barrier = new Promise(resolve => { release = resolve; }); globalThis.release = release; globalThis.ready = false;
    crypto.subtle.decrypt = async (...args) => { if (++calls === 2) { ready = true; await barrier; } return decrypt(...args); };
  });
  const old = page.evaluate(phrase => runtime.unlock({ passphrase: phrase }).then(() => 'open', error => error.name), phrase);
  await expect.poll(() => page.evaluate(() => ready)).toBe(true);
  const contextB = await page.evaluate(async scope => { await runtime.select(scope); return runtime.authorization(); }, scopeB);
  await authorize(page, signing, contextB); expect((await unlock(page)).value).toEqual([22]);
  await page.evaluate(() => release()); expect(await old).toBe('RuntimeAccessError'); expect(await read(page)).toEqual([22]);
  expect(await page.evaluate(() => ({ old: [...heldA], current: [...held], text: view.textContent }))).toEqual({ old: [0], current: [22], text: '22' });
});

test('autorisatieantwoord van voor mislukte logout heft de lokale blokkade niet op', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url); await seed(page); await mount(page, signing.trust, false);
  const oldContext = await page.evaluate(() => runtime.requestAuthorization()), oldEnvelope = signing.issue(oldContext, now, now, now + 14 * day);
  await page.evaluate(async () => {
    const put = IDBObjectStore.prototype.put;
    IDBObjectStore.prototype.put = function(...args) { const request = put.apply(this, args); if (this.name === 'metadata') request.onsuccess = () => this.transaction.abort(); return request; };
    try { await runtime.logout(); } catch { /* Verwachte native writefout. */ } finally { IDBObjectStore.prototype.put = put; }
  });
  expect(await page.evaluate(envelope => runtime.authorize(envelope).then(() => 'open', error => error.name), oldEnvelope)).toBe('RuntimeAccessError');
  const fresh = await page.evaluate(() => runtime.requestAuthorization()); expect(fresh.challenge).not.toBe(oldContext.challenge);
  await authorize(page, signing, fresh); expect((await unlock(page)).value).toEqual([12]);
});

test('expiry of leasewissel tijdens decryptie geeft geen oude grant vrij en bewaart het lokale werk', async ({ harness: h }) => {
  for (const cause of ['expiry', 'lease']) {
    const browser = await h.open(cause), first = await prepare(browser, h.url), archive = await seed(first);
    const context = await mount(first, signing.trust, false); await authorize(first, signing, context);
    const second = await prepare(browser, h.url); await mount(second, signing.trust, false);
    await first.evaluate(() => {
      const decrypt = crypto.subtle.decrypt.bind(crypto.subtle); let release, calls = 0;
      const barrier = new Promise(resolve => { release = resolve; }); globalThis.release = release; globalThis.ready = false;
      crypto.subtle.decrypt = async (...args) => { const value = await decrypt(...args); if (++calls === 2) { ready = true; await barrier; } return value; };
    });
    const opening = first.evaluate(phrase => runtime.unlock({ passphrase: phrase }).then(() => 'open', error => error.name), phrase);
    await expect.poll(() => first.evaluate(() => ready)).toBe(true);
    if (cause === 'expiry') await first.evaluate(({ now, day }) => { wall = now + 14 * day; mono = 14 * day; }, { now, day });
    else { const fresh = await second.evaluate(() => runtime.requestAuthorization()); await authorize(second, signing, fresh); }
    await first.evaluate(() => release()); expect(await opening).toBe('RuntimeAccessError'); expect(await read(first)).toBe('RuntimeAccessError');
    expect((await raw(first)).archive).toEqual(archive);
    if (cause === 'lease') expect((await unlock(first)).value).toEqual([12]);
  }
});

test('hervatting schermt direct af tijdens verificatie en vraagt bij geldige toegang geen nieuwe passphrase', async ({ harness: h }) => {
  for (const revoked of [false, true]) {
    const browser = await h.open(String(revoked)), first = await prepare(browser, h.url); await seed(first);
    const context = await mount(first, signing.trust, false); await authorize(first, signing, context); await unlock(first);
    const second = await prepare(browser, h.url); await mount(second, signing.trust, false);
    const hidden = await first.evaluate(() => {
      const verify = crypto.subtle.verify.bind(crypto.subtle); let release;
      const barrier = new Promise(resolve => { release = resolve; }); globalThis.release = release; globalThis.ready = false;
      crypto.subtle.verify = async (...args) => { ready = true; await barrier; return verify(...args); };
      dispatchEvent(new Event('pageshow')); return { value: [...held], text: view.textContent };
    });
    expect(hidden).toEqual({ value: [0], text: '' });
    await expect.poll(() => first.evaluate(() => ready)).toBe(true);
    if (revoked) await second.evaluate(() => runtime.logout());
    await first.evaluate(() => release()); expect(await read(first)).toEqual(revoked ? 'RuntimeAccessError' : [12]);
  }
});

test('overgedragen uitleenbuffer verhindert eigen cleanup of een nieuwe gecontroleerde uitleen niet', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url), archive = await seed(page), context = await mount(page, signing.trust);
  await authorize(page, signing, context); await unlock(page);
  const locked = await page.evaluate(() => {
    const moved = structuredClone(held, { transfer: [held.buffer] }); let result;
    try { runtime.lock(); result = 'locked'; } catch (error) { result = error.name; }
    return { result, detached: held.byteLength, moved: [...moved], text: view.textContent };
  });
  expect(locked).toEqual({ result: 'locked', detached: 0, moved: [12], text: '' });
  expect(await read(page)).toBe('RuntimeAccessError'); await unlock(page);
  await page.evaluate(() => { structuredClone(held, { transfer: [held.buffer] }); });
  expect(await read(page)).toEqual([12]); await page.evaluate(() => runtime.logout());
  expect(await read(page)).toBe('RuntimeAccessError'); expect((await raw(page)).archive).toEqual(archive);
});
