const { test, expect, prepare, closeProcess, SCOPE } = require('./harness');
const { readFileSync } = require('node:fs');
const { createHash } = require('node:crypto');
const { join } = require('node:path');
const PENDING = '{"tenant":"tenant-a","actor":"actor-a","quantity":12}';

test.beforeAll(() => {
  for (const file of ['config.js', 'harness.js', 'cold-start.spec.js', 'fixture.html', 'worker.js']) {
    console.info(`SHA256 ${file} ${createHash('sha256').update(readFileSync(join(__dirname, file))).digest('hex')}`);
  }
});

test('een nooit bezochte deeplink start na procesexit met de server uit', async ({ harness: h }) => {
  const context = await h.open();
  await prepare(context, h.url);
  expect(h.requests.some(r => r.includes('/orders'))).toBe(false);
  await closeProcess(context);
  await h.stop();
  await expect(fetch(h.url)).rejects.toThrow();
  const restarted = await h.open();
  const page = await restarted.newPage();
  await page.goto(`${h.url}/orders${SCOPE}`);
  await expect(page.locator('#status')).toHaveText('Proef gereed');
  await expect(page.locator('h1')).toHaveText('Ordersproef');
  await expect(page.evaluate(() => navigator.onLine)).resolves.toBe(true);
});

test('netwerkoffline blijft afzonderlijk bruikbaar bij een draaiende server', async ({ harness: h }) => {
  const context = await h.open();
  const page = await prepare(context, h.url);
  await context.setOffline(true);
  await expect(page.evaluate(() => navigator.onLine)).resolves.toBe(false);
  expect((await fetch(h.url)).ok).toBe(true);
  await page.goto(`${h.url}/klanten${SCOPE}`);
  await expect(page.locator('#status')).toHaveText('Proef gereed');
  await expect(page.locator('h1')).toHaveText('Klantenproef');
});

test('een koud browserproces start ook met netwerkoffline en de server uit', async ({ harness: h }) => {
  const context = await h.open();
  await prepare(context, h.url);
  await closeProcess(context);
  await h.stop();
  const restarted = await h.open('prepared', true);
  const page = await restarted.newPage();
  await page.goto(`${h.url}/orders${SCOPE}`);
  await expect(page.locator('#status')).toHaveText('Proef gereed');
  await expect(page.evaluate(() => navigator.onLine)).resolves.toBe(false);
});

test('een leeg profiel krijgt offline geen gereedclaim', async ({ harness: h }) => {
  await h.stop();
  const context = await h.open('empty', true);
  const page = await context.newPage();
  await expect(page.goto(`${h.url}/orders${SCOPE}`)).rejects.toThrow();
  await expect(page.locator('#status')).toHaveCount(0);
});

for (const query of ['?tenant=tenant-b&actor=actor-a', '?tenant=tenant-a&actor=actor-b',
  '?tenant=tenant-a', '?tenant=tenant-a&actor=actor-a&actor=actor-b']) {
  test(`scope ${query} weigert toegang en behoudt wachtend werk`, async ({ harness: h }) => {
    const context = await h.open();
    const page = await prepare(context, h.url);
    await page.evaluate(value => localStorage.setItem('pending', value), PENDING);
    await context.setOffline(true);
    await page.goto(`${h.url}/orders${query}`);
    await expect(page.locator('#status')).toHaveText('Niet voorbereid');
    await expect(page.locator('#workspace')).toBeHidden();
    await page.locator('#prepare').click();
    await expect(page.locator('#status')).toHaveText('Niet voorbereid');
    expect(await page.evaluate(() => localStorage.getItem('pending'))).toBe(PENDING);
  });
}

test('ontbrekend of ongeldig voorbereidingsbewijs bewaart pending', async ({ harness: h }) => {
  const context = await h.open();
  const page = await prepare(context, h.url);
  await page.evaluate(value => localStorage.setItem('pending', value), PENDING);
  const original = await page.evaluate(() => localStorage.getItem('prepared'));
  for (const value of [null, '{', '{}', original.replace('c08-v1', 'c08-v0'),
    original.replace('tenant-a', 'tenant-b'), original.replace('actor-a', 'actor-b')]) {
    await page.evaluate(value => value === null ? localStorage.removeItem('prepared')
      : localStorage.setItem('prepared', value), value);
    await page.goto(`${h.url}/orders${SCOPE}`);
    await expect(page.locator('#status')).toHaveText('Niet voorbereid');
    await expect(page.locator('#workspace')).toBeHidden();
    expect(await page.evaluate(() => localStorage.getItem('pending'))).toBe(PENDING);
  }
});

test('ontbrekende en beschadigde shell tellen niet als voorbereid', async ({ harness: h }) => {
  const context = await h.open();
  const page = await prepare(context, h.url);
  await page.evaluate(value => localStorage.setItem('pending', value), PENDING);
  await context.setOffline(true);
  for (const corrupt of [true, false]) {
    await page.evaluate(async corrupt => {
      const cache = await caches.open('offline-proof-c08-v1');
      if (corrupt) await cache.put('/fixture.html', new Response('beschadigd', {
        headers: { 'X-Proof-Shell': 'c08-v1' },
      }));
      else await cache.delete('/fixture.html');
      await refresh();
    }, corrupt);
    await expect(page.locator('#status')).toHaveText('Niet voorbereid');
    await expect(page.locator('#workspace')).toBeHidden();
    expect(await page.evaluate(() => localStorage.getItem('pending'))).toBe(PENDING);
    const rejected = await context.newPage();
    const response = await rejected.goto(`${h.url}/orders${SCOPE}`);
    expect(response.status()).toBe(503);
    await expect(rejected.locator('body')).toHaveText('Niet voorbereid');
    expect(await rejected.evaluate(() => localStorage.getItem('pending'))).toBe(PENDING);
    await rejected.close();
  }
});

test('shellfallback bedient geen API, login, onbekende route of schrijfactie', async ({ harness: h }) => {
  const context = await h.open();
  const page = await prepare(context, h.url);
  const requestsBefore = h.requests.length;
  for (const [path, method] of [['/login/', 'GET'], ['/api/private', 'GET'],
    ['/onbekend', 'GET'], ['/orders', 'POST'], ['/klanten', 'GET']]) {
    const result = await page.evaluate(async ([path, method]) => {
      const response = await fetch(path, { method });
      return { status: response.status, body: await response.text() };
    }, [path, method]);
    expect(result).toEqual({ status: 503, body: 'Niet beschikbaar in deze proef.' });
  }
  for (const path of ['/login/', '/api/private', '/onbekend']) {
    const rejected = await context.newPage();
    expect((await rejected.goto(h.url + path)).status()).toBe(503);
    await expect(rejected.locator('body')).toHaveText('Niet beschikbaar in deze proef.');
    await rejected.close();
  }
  expect(h.requests.length).toBe(requestsBefore);
  expect(await page.evaluate(async () => (await (await caches.open('offline-proof-c08-v1')).keys())
    .map(request => new URL(request.url).pathname).sort())).toEqual(['/fixture.html', '/manifest']);
});

test('lokale invoer overleeft koude start en ongeldige opvolger', async ({ harness: h }, info) => {
  const context = await h.open();
  const page = await prepare(context, h.url);
  await context.setOffline(true);
  await page.locator('#quantity').fill('12');
  await page.locator('#save').click();
  await expect(page.locator('#saved')).toHaveText('Lokaal bewaard: 12');
  for (const value of ['', '-1', '1.5', 'NaN', '1000000']) {
    await page.locator('#quantity').fill(value);
    await page.locator('#save').click();
    await expect(page.locator('#input-error')).toHaveText('Voer een heel aantal van 0 tot 999999 in.');
    expect(await page.evaluate(() => localStorage.getItem('pending'))).toBe(PENDING);
  }
  await closeProcess(context);
  await h.stop();
  const restarted = await h.open('prepared', true);
  const reopened = await restarted.newPage();
  await reopened.goto(`${h.url}/orders${SCOPE}`);
  await expect(reopened.locator('#saved')).toHaveText('Lokaal bewaard: 12');
  await expect(reopened.locator('#quantity')).toHaveValue('12');
  await reopened.setViewportSize({ width: 375, height: 750 });
  await reopened.screenshot({ path: info.outputPath('synthetische-proef-375.png') });
});
