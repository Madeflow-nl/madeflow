// Cadeaulink uit de mail (static/js/webshop/gift-link.js en gift-cart.js).
// Borgt: fragment meteen uit de URL en alleen in sessionStorage van de tab;
// geen bevestiging op laden of op een nagemaakt (scanner)event, wel precies
// één POST bij de eerste echte handeling; onzeker antwoord = later opnieuw,
// definitief antwoord = token weg; ontvangerslink bevestigt nooit.

const { test, expect } = require('@playwright/test');

const SIGNUP_HASH = '#cadeau=abc%3Adef&bevestig=conf%3A1';

async function open(page, hash, { cookie = true, responses = [204] } = {}) {
  const calls = [];
  await page.route('**/cadeau/bevestig/', async (route) => {
    const req = route.request();
    calls.push({ method: req.method(), headers: req.headers(), body: req.postData() });
    if (req.method() === 'GET') {
      await route.fulfill({ status: 204, headers: { 'Set-Cookie': 'csrftoken=fromserver; Path=/' } });
      return;
    }
    await route.fulfill({ status: responses.length > 1 ? responses.shift() : responses[0], body: '' });
  });
  await page.goto('/?x=1' + (hash || ''));
  if (cookie) await page.evaluate(() => { document.cookie = 'csrftoken=tok123; path=/'; });
  await page.evaluate(() => { document.body.innerHTML = '<button id="b">Kies locatie</button>'; });
  await page.addScriptTag({ url: '/static/js/webshop/gift-link.js' });
  return calls;
}

const posts = (calls) => calls.filter((c) => c.method === 'POST');

test('fragment: beide tokens alleen in sessionStorage, URL meteen schoon', async ({ page }) => {
  await open(page, SIGNUP_HASH);
  const r = await page.evaluate(() => ({
    url: location.href,
    gift: sessionStorage.getItem('checkout_gift'),
    confirm: sessionStorage.getItem('gift_confirm'),
    local: JSON.stringify(localStorage),
    first: GiftLink.initialToken(),
    second: GiftLink.initialToken(),
  }));
  expect(r.url).not.toContain('cadeau');
  expect(r.url).not.toContain('bevestig');
  expect(r.url).toContain('?x=1');
  expect(JSON.parse(r.gift)).toEqual({ gift_token: 'abc:def' });
  expect(r.confirm).toBe('conf:1');
  expect(r.local).not.toContain('abc');
  expect([r.first, r.second]).toEqual(['abc:def', '']);
});

test('laden en een nagemaakt event bevestigen niets; een echte klik precies één keer', async ({ page }) => {
  const calls = await open(page, SIGNUP_HASH);
  await page.waitForTimeout(150);
  await page.evaluate(() => {
    document.dispatchEvent(new Event('pointerdown'));
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'a' }));
  });
  await page.waitForTimeout(150);
  expect(calls).toEqual([]);

  await page.click('#b');
  await expect.poll(() => posts(calls).length).toBe(1);
  const post = posts(calls)[0];
  expect(JSON.parse(post.body)).toEqual({ token: 'conf:1' });
  expect(post.headers['x-csrftoken']).toBe('tok123');
  expect(post.headers['content-type']).toBe('application/json');
  await expect.poll(() => page.evaluate(() => sessionStorage.getItem('gift_confirm'))).toBe(null);

  await page.click('#b');
  await page.keyboard.press('a');
  await page.waitForTimeout(200);
  expect(posts(calls).length).toBe(1);
});

test('zonder csrf-cookie eerst een GET voor de cookie, daarna de POST', async ({ page }) => {
  const calls = await open(page, SIGNUP_HASH, { cookie: false });
  await page.click('#b');
  await expect.poll(() => posts(calls).length).toBe(1);
  expect(calls[0].method).toBe('GET');
  expect(posts(calls)[0].headers['x-csrftoken']).toBe('fromserver');
});

test('onzeker antwoord houdt het token, definitief antwoord wist het', async ({ page }) => {
  const calls = await open(page, SIGNUP_HASH, { responses: [503, 429, 204] });
  await page.click('#b');
  await expect.poll(() => posts(calls).length).toBe(1);
  await page.waitForTimeout(100);
  expect(await page.evaluate(() => sessionStorage.getItem('gift_confirm'))).toBe('conf:1');
  await page.click('#b');
  await expect.poll(() => posts(calls).length).toBe(2);
  await page.waitForTimeout(100);
  await page.click('#b');
  await expect.poll(() => posts(calls).length).toBe(3);
  await expect.poll(() => page.evaluate(() => sessionStorage.getItem('gift_confirm'))).toBe(null);
});

test('een geweigerd token (400) wordt niet eindeloos opnieuw gestuurd', async ({ page }) => {
  const calls = await open(page, SIGNUP_HASH, { responses: [400] });
  await page.click('#b');
  await expect.poll(() => posts(calls).length).toBe(1);
  await page.click('#b');
  await page.waitForTimeout(200);
  expect(posts(calls).length).toBe(1);
  expect(await page.evaluate(() => sessionStorage.getItem('gift_confirm'))).toBe(null);
});

test('onzichtbare pagina bevestigt niet', async ({ page }) => {
  const calls = await open(page, SIGNUP_HASH);
  await page.evaluate(() => Object.defineProperty(document, 'visibilityState', { get: () => 'hidden' }));
  await page.click('#b');
  await page.waitForTimeout(200);
  expect(calls).toEqual([]);
});

test('ontvangerslink (zonder bevestig) doet nooit een bevestiging', async ({ page }) => {
  const calls = await open(page, '#cadeau=abc%3Adef');
  await page.click('#b');
  await page.keyboard.press('a');
  await page.waitForTimeout(200);
  expect(calls).toEqual([]);
  expect(await page.evaluate(() => sessionStorage.getItem('gift_confirm'))).toBe(null);
  expect(await page.evaluate(() => sessionStorage.getItem('checkout_gift'))).toContain('abc:def');
});

test('volgende pagina in dezelfde tab: bewaard token wacht weer op een echte handeling', async ({ page }) => {
  const calls = await open(page, SIGNUP_HASH, { responses: [503, 204] });
  await page.click('#b');
  await expect.poll(() => posts(calls).length).toBe(1);
  await page.goto('/?pagina=2');
  await page.evaluate(() => { document.body.innerHTML = '<button id="b">Kies datum</button>'; });
  await page.addScriptTag({ url: '/static/js/webshop/gift-link.js' });
  await page.waitForTimeout(150);
  expect(posts(calls).length).toBe(1);
  await page.click('#b');
  await expect.poll(() => posts(calls).length).toBe(2);
  await expect.poll(() => page.evaluate(() => sessionStorage.getItem('gift_confirm'))).toBe(null);
});

test('gift-cart: alleen afhalen, geen mandregels, locatie uit de URL', async ({ page }) => {
  await page.goto('/');
  await page.addScriptTag({ url: '/static/js/webshop/gift-cart.js' });
  const r = await page.evaluate(() => {
    const quotes = [];
    const stub = (booted) => ({ boot: () => booted, requote: (ctx, force) => quotes.push([ctx, force]) });
    return {
      withLoc: GiftCart.context('?date=2026-10-01&location=5'),
      without: GiftCart.context(''),
      bogus: GiftCart.context('?location=abc'),
      started: GiftCart.start(stub(true), '?location=7'),
      idle: GiftCart.start(stub(false), '?location=7'),
      quotes,
    };
  });
  expect(r.withLoc).toEqual({ lines: [], fulfilment_type: 'pickup', pickup_location_id: 5 });
  expect(r.without.pickup_location_id).toBe(null);
  expect(r.bogus.pickup_location_id).toBe(null);
  expect([r.started, r.idle]).toEqual([true, false]);
  expect(r.quotes).toEqual([[{ lines: [], fulfilment_type: 'pickup', pickup_location_id: 7 }, true]]);
});
