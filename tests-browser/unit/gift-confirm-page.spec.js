// Bedankpagina uit de bevestigmail (static/js/webshop/gift-confirm-page.js).
// Borgt: token meteen uit de URL (gift-link.js), één POST bij laden in een
// gewone zichtbare browser; een geautomatiseerde browser krijgt eerst de knop
// en alleen een echte klik bevestigt; 4xx = link werkt niet meer, 5xx = opnieuw
// proberen; herladen gebruikt het token uit sessionStorage van de tab.

const { test, expect } = require('@playwright/test');

const PAGE = '/cadeau/aangemeld/';
const TOKEN = 'conf%3A1';

const BODY = `
<section data-gift-confirm aria-live="polite">
  <div data-state="busy" hidden>Even geduld</div>
  <div data-state="done" hidden>Dank je wel, je bent aangemeld</div>
  <div data-state="ask" hidden><button id="ja" type="button" data-confirm-send>Ja, ik meld me aan</button></div>
  <div data-state="invalid" hidden>Deze link werkt niet meer</div>
  <div data-state="unsubscribed" hidden>Je had je eerder afgemeld</div>
  <div data-state="error" hidden><button id="retry" type="button" data-confirm-send>Opnieuw proberen</button></div>
</section>`;

async function open(page, hash, { human = true, responses = [204], hidden = false } = {}) {
  const calls = [];
  if (human) {
    // Playwright meldt zich als webdriver; een gewone browser niet.
    await page.addInitScript(() => Object.defineProperty(navigator, 'webdriver', { get: () => false }));
  }
  if (hidden) {
    await page.addInitScript(() => {
      window.__visible = 'hidden';
      Object.defineProperty(document, 'visibilityState', { get: () => window.__visible });
    });
  }
  await page.route('**/cadeau/aangemeld/**', (route) => route.fulfill({
    status: 200,
    contentType: 'text/html',
    body: `<!doctype html><html><head><script src="/static/js/webshop/gift-link.js"></script></head>
      <body>${BODY}<script src="/static/js/webshop/gift-confirm-page.js"></script></body></html>`,
  }));
  await page.route('**/cadeau/bevestig/', async (route) => {
    const req = route.request();
    calls.push({ method: req.method(), headers: req.headers(), body: req.postData() });
    if (req.method() === 'GET') {
      await route.fulfill({ status: 204, headers: { 'Set-Cookie': 'csrftoken=fromserver; Path=/' } });
      return;
    }
    await route.fulfill({ status: responses.length > 1 ? responses.shift() : responses[0], body: '' });
  });
  await page.goto(PAGE + (hash || ''));
  return calls;
}

const posts = (calls) => calls.filter((c) => c.method === 'POST');
const visible = (page) => page.evaluate(() => Array.from(document.querySelectorAll('[data-state]'))
  .filter((el) => !el.hidden).map((el) => el.dataset.state));

test('gewone browser: token uit de URL, precies één POST, dan "Dank je wel"', async ({ page }) => {
  const calls = await open(page, '#bevestig=' + TOKEN);
  await expect.poll(() => visible(page)).toEqual(['done']);
  expect(posts(calls).length).toBe(1);
  const post = posts(calls)[0];
  expect(JSON.parse(post.body)).toEqual({ token: 'conf:1' });
  expect(post.headers['x-csrftoken']).toBe('fromserver');
  const state = await page.evaluate(() => ({
    url: location.href,
    giftConfirm: sessionStorage.getItem('gift_confirm'),
  }));
  expect(state.url).not.toContain('bevestig');
  // gift-link.js bewaart het niet voor zijn eigen klik-bevestiging: geen tweede POST.
  expect(state.giftConfirm).toBe(null);
  await page.mouse.click(5, 5);
  await page.waitForTimeout(200);
  expect(posts(calls).length).toBe(1);
});

test('geautomatiseerde browser: eerst de knop, nagemaakte klik doet niets', async ({ page }) => {
  const calls = await open(page, '#bevestig=' + TOKEN, { human: false });
  await expect.poll(() => visible(page)).toEqual(['ask']);
  await page.evaluate(() => document.getElementById('ja').dispatchEvent(new MouseEvent('click')));
  await page.waitForTimeout(200);
  expect(posts(calls)).toEqual([]);
  await page.click('#ja');
  await expect.poll(() => visible(page)).toEqual(['done']);
  expect(posts(calls).length).toBe(1);
});

test('verborgen tabblad wacht tot het zichtbaar wordt', async ({ page }) => {
  const calls = await open(page, '#bevestig=' + TOKEN, { hidden: true });
  await page.waitForTimeout(200);
  expect(posts(calls)).toEqual([]);
  await page.evaluate(() => {
    window.__visible = 'visible';
    document.dispatchEvent(new Event('visibilitychange'));
  });
  await expect.poll(() => visible(page)).toEqual(['done']);
  expect(posts(calls).length).toBe(1);
});

test('400 = link werkt niet meer, zonder nieuwe poging', async ({ page }) => {
  const calls = await open(page, '#bevestig=' + TOKEN, { responses: [400] });
  await expect.poll(() => visible(page)).toEqual(['invalid']);
  expect(posts(calls).length).toBe(1);
});

test('409 = eerder afgemeld: eerlijke tekst, geen "Dank je wel"', async ({ page }) => {
  const calls = await open(page, '#bevestig=' + TOKEN, { responses: [409] });
  await expect.poll(() => visible(page)).toEqual(['unsubscribed']);
  expect(posts(calls).length).toBe(1);
});

test('serverfout toont opnieuw proberen; de klik bevestigt alsnog', async ({ page }) => {
  const calls = await open(page, '#bevestig=' + TOKEN, { responses: [503, 204] });
  await expect.poll(() => visible(page)).toEqual(['error']);
  await page.click('#retry');
  await expect.poll(() => visible(page)).toEqual(['done']);
  expect(posts(calls).length).toBe(2);
});

test('zonder token: link werkt niet meer, geen POST', async ({ page }) => {
  const calls = await open(page, '');
  await expect.poll(() => visible(page)).toEqual(['invalid']);
  expect(posts(calls)).toEqual([]);
});

test('herladen na bevestigen gebruikt het token uit de tab en blijft "Dank je wel"', async ({ page }) => {
  const calls = await open(page, '#bevestig=' + TOKEN);
  await expect.poll(() => visible(page)).toEqual(['done']);
  await page.reload();
  await expect.poll(() => visible(page)).toEqual(['done']);
  expect(posts(calls).length).toBe(2);
  expect(JSON.parse(posts(calls)[1].body)).toEqual({ token: 'conf:1' });
});

test('telemetrie behandelt de bedankpagina als tokenpagina', async ({ page }) => {
  await page.goto('/static/js/telemetry-scrub.js');
  await page.addScriptTag({ url: '/static/js/telemetry-scrub.js' });
  const result = await page.evaluate(() => [
    window.MadeFlowScrub.isTokenPage({ pathname: '/cadeau/aangemeld/', hash: '#bevestig=abc' }),
    window.MadeFlowScrub.isTokenPage({ pathname: '/cadeau/aangemeld/', hash: '' }),
  ]);
  expect(result).toEqual([true, true]);
});
