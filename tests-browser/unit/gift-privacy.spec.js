// Cadeaucodes en tokens uit browsertelemetrie (cadeau spec 40).
//
// Draait de echte vendored Sentry- en PostHog-bundles met de echte inline
// snippets uit de templates en static/js/telemetry-scrub.js, vangt het
// netwerkverkeer naar beide ingest-hosts af en pakt het uit (Sentry-envelope,
// replay-deflate, PostHog-gzip). Bewijs per kanaal met een canarytoken en een
// canarycode: pageview, autocapture, error, breadcrumbs, referrer, replay.
// Positieve controle: er gaat echt iets weg, met [token]/[code] erin, en
// gewone checkoutklikken houden hun tekst.

const fs = require('fs');
const path = require('path');
const zlib = require('zlib');
const { test, expect } = require('@playwright/test');

const ROOT = path.resolve(__dirname, '..', '..');
const TOKEN = 'CANARYtok3n:1sX9aB:abcDEF';
const CODE = 'KRS-CANA-RYXZ';
const SENTRY_HOST = 'https://o1.ingest.sentry.test';
const POSTHOG_HOST = 'https://eu.i.posthog.test';

// Bots worden door PostHog genegeerd; de test moet als gewone browser tellen.
test.use({
  userAgent:
    'Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36',
});

function inlineScript(template) {
  const source = fs.readFileSync(path.join(ROOT, 'templates', template), 'utf8');
  const match = source.match(/<script>([\s\S]*?)<\/script>/);
  return match[1];
}

function page_html({ sentry = false, posthog = false, scrub = true, giftLink = false, body = '' }) {
  const parts = [];
  if (giftLink) parts.push('<script src="/static/js/webshop/gift-link.js"></script>');
  if (scrub) parts.push('<script src="/static/js/telemetry-scrub.js"></script>');
  if (sentry) {
    parts.push(
      `<script id="sentry-config" type="application/json">${JSON.stringify({
        dsn: 'https://pubkey@o1.ingest.sentry.test/1',
        release: 'test',
        environment: 'test',
      })}</script>`,
      '<script defer src="/static/vendor/sentry-8.55.2.replay.min.js"></script>',
      `<script>${inlineScript('webshop/includes/_sentry_sdk.html')}</script>`
    );
  }
  if (posthog) {
    parts.push(
      `<script id="posthog-config" type="application/json">${JSON.stringify({
        key: 'phc_test',
        host: POSTHOG_HOST,
        tenant: 'korenschoof',
      })}</script>`,
      '<script defer src="/static/vendor/posthog-1.386.6.array.full.no-external.min.js"></script>',
      `<script>${inlineScript('webshop/includes/_posthog_snippet.html')}</script>`
    );
  }
  return `<!doctype html><html><head><title>Cadeau</title>${parts.join('\n')}</head><body>${body}</body></html>`;
}

/** Sentry-envelope uit elkaar: items met type en (voor replay) uitgepakte payload. */
function envelopeItems(buffer) {
  const items = [];
  let pos = buffer.indexOf(0x0a) + 1; // envelope-header overslaan
  while (pos > 0 && pos < buffer.length) {
    const headerEnd = buffer.indexOf(0x0a, pos);
    if (headerEnd === -1) break;
    const header = JSON.parse(buffer.slice(pos, headerEnd).toString('utf8'));
    let start = headerEnd + 1;
    let end = header.length !== undefined ? start + header.length : buffer.indexOf(0x0a, start);
    if (end === -1) end = buffer.length;
    let payload = buffer.slice(start, end);
    if (header.type === 'replay_recording') {
      const split = payload.indexOf(0x0a);
      const data = payload.slice(split + 1);
      let text;
      try {
        text = zlib.inflateSync(data).toString('utf8');
      } catch (e) {
        text = data.toString('utf8');
      }
      payload = Buffer.from(payload.slice(0, split + 1).toString('utf8') + text);
    }
    items.push({ type: header.type, text: payload.toString('utf8') });
    pos = end + 1;
  }
  return items;
}

function posthogBody(request) {
  const buffer = request.postDataBuffer() || Buffer.alloc(0);
  if (request.url().includes('compression=gzip-js')) return zlib.gunzipSync(buffer).toString('utf8');
  const text = buffer.toString('utf8');
  if (text.startsWith('data=')) {
    return Buffer.from(decodeURIComponent(text.slice(5)), 'base64').toString('utf8');
  }
  return text;
}

async function capture(page) {
  const sentry = [];
  const posthog = [];
  await page.route(`${SENTRY_HOST}/**`, async (route) => {
    sentry.push(...envelopeItems(route.request().postDataBuffer() || Buffer.alloc(0)));
    await route.fulfill({ status: 200, contentType: 'application/json', body: '{}' });
  });
  await page.route(`${POSTHOG_HOST}/**`, async (route) => {
    posthog.push({ url: route.request().url(), text: posthogBody(route.request()) });
    await route.fulfill({ status: 200, contentType: 'application/json', body: '{}' });
  });
  // PostHog negeert bots (webdriver, HeadlessChrome in UA of userAgentData).
  await page.addInitScript(() => {
    Object.defineProperty(Navigator.prototype, 'webdriver', { get: () => false });
    Object.defineProperty(Navigator.prototype, 'userAgentData', {
      get: () => ({ brands: [{ brand: 'Chromium', version: '124' }], mobile: false, platform: 'macOS' }),
    });
  });
  return { sentry, posthog };
}

async function serve(page, pathname, html) {
  await page.route(
    (url) => url.pathname === pathname,
    (route) => route.fulfill({ status: 200, contentType: 'text/html', body: html })
  );
}

function expectNoSecret(text) {
  expect(text).not.toContain('CANARY');
  expect(text.toUpperCase()).not.toContain('CANA-RYXZ');
  expect(text).not.toContain('CANARYtok3n%3A');
}

const TOKEN_PAGE_BODY = `
  <form method="post" action="/cadeau/doorgeven/${TOKEN}/"><input id="naam" name="naam"></form>
  <a id="aanpassen" href="/cadeau/doorgeven/${TOKEN}/">Iets aanpassen</a>
  <input id="code" name="gift_code" type="text">
  <button id="gewoon">Afrekenen</button>`;

test('Sentry op een tokenpagina: error, breadcrumbs en referrer zonder geheim, geen replay', async ({ page, browserName }) => {
  test.setTimeout(30_000);
  const seen = await capture(page);
  const url = `/cadeau/doorgeven/${TOKEN}/`;
  await serve(page, url, page_html({ sentry: true, body: TOKEN_PAGE_BODY }));
  await page.goto(url, { referer: `https://shop.example/vaste-bestelling/activeren/${TOKEN}/` });
  await page.waitForFunction(() => window.Sentry && window.Sentry.getClient && window.Sentry.getClient());

  await page.fill('#code', CODE.toLowerCase());
  await page.evaluate(({ token, code }) => {
    document.getElementById('aanpassen').addEventListener('click', (e) => e.preventDefault());
    document.getElementById('aanpassen').click();
    console.log('open /cadeau/bevestigen/' + token + '/ met ' + code);
    history.pushState({}, '', '/bestellen/?gift_code=' + code + '&next=%2Fcadeau%2Fbevestigen%2F' + token);
    return fetch('/cadeau/doorgeven/' + token + '/voorbeeld/').catch(() => null);
  }, { token: TOKEN, code: CODE });
  await page.evaluate(({ token, code }) => {
    setTimeout(() => { throw new Error('kapot op /cadeau/doorgeven/' + token + '/ met ' + code); });
  }, { token: TOKEN, code: CODE });

  await expect.poll(() => seen.sentry.filter((i) => i.type === 'event').length).toBeGreaterThan(0);
  await page.waitForTimeout(500);
  const all = seen.sentry.map((i) => i.text).join('\n');
  expectNoSecret(all);
  const event = JSON.parse(seen.sentry.find((i) => i.type === 'event').text);
  expect(event.exception.values[0].value).toContain('/cadeau/doorgeven/[token]');
  expect(event.exception.values[0].value).toContain('[code]');
  // WebKit kort een cross-origin referrer zelf in tot de origin; Chromium geeft hem heel.
  if (browserName === 'chromium') {
    expect(event.request.headers.Referer).toContain('/vaste-bestelling/activeren/[token]');
  }
  expect(all).toContain('/cadeau/bevestigen/[token]');
  // Formulier-action en links dragen hier het token en DOM-attributen worden in
  // replay niet gemaskeerd: op een tokenpagina start replay dus helemaal niet.
  expect(await page.evaluate(() => !!window.Sentry.getReplay())).toBe(false);
  expect(seen.sentry.some((i) => i.type.indexOf('replay') === 0)).toBe(false);
});

test('Sentry-replay na een #cadeau=-link: fragment weg, invoer gemaskeerd, spans zonder token', async ({ page }) => {
  test.setTimeout(30_000);
  const seen = await capture(page);
  const body = `
    <label for="code">Cadeaucode</label><input id="code" name="gift_code" type="text">
    <p id="uitleg">Je code ${CODE} is geldig.</p>
    <button id="gewoon">Afrekenen</button>`;
  await serve(page, '/bestellen/start/', page_html({ sentry: true, giftLink: true, body }));
  await page.goto(`/bestellen/start/?x=1#cadeau=${encodeURIComponent(TOKEN)}&bevestig=CANARYconf`);
  expect(page.url()).not.toContain('cadeau=');
  await page.waitForFunction(() => window.Sentry && window.Sentry.getReplay && window.Sentry.getReplay());

  await page.fill('#code', CODE);
  await page.click('#gewoon');
  await page.evaluate(() => {
    history.pushState({}, '', '/bestellen/?stap=2');
    setTimeout(() => { throw new Error('checkout kapot'); });
  });

  await expect.poll(() => seen.sentry.filter((i) => i.type === 'replay_recording').length, {
    timeout: 15_000,
  }).toBeGreaterThan(0);
  await page.waitForTimeout(500);
  const all = seen.sentry.map((i) => i.text).join('\n');
  expectNoSecret(all);
  // De navigation-timing van de pagina onthoudt de oorspronkelijke URL mét fragment,
  // ook na replaceState; die span gaat door beforeAddRecordingEvent.
  expect(all).toContain('#cadeau=[token]');
  expect(all).toContain('*************'); // ingetypte code gemaskeerd
  expect(seen.sentry.some((i) => i.type === 'replay_event')).toBe(true);
});

test('PostHog: pageview, autocapture en referrer zonder geheim; gewone klik blijft leesbaar', async ({ page, browserName }) => {
  test.setTimeout(30_000);
  const seen = await capture(page);
  const url = `/cadeau/doorgeven/${TOKEN}/`;
  await serve(page, url, page_html({ posthog: true, body: TOKEN_PAGE_BODY }));
  await page.goto(url, { referer: `https://shop.example/account/auto-login/${TOKEN}/` });
  await page.waitForFunction(() => window.posthog && window.posthog.__loaded);

  await page.evaluate(() =>
    document.getElementById('aanpassen').addEventListener('click', (e) => e.preventDefault())
  );
  await page.click('#aanpassen');
  await page.fill('#code', CODE);
  await page.click('#gewoon');
  await page.evaluate((code) => {
    history.pushState({}, '', '/bestellen/?gift_code=' + code);
    window.posthog.capture('$pageview');
  }, CODE);

  await expect.poll(() => seen.posthog.map((r) => r.text).join('\n'), { timeout: 15_000 }).toContain(
    '$autocapture'
  );
  await expect.poll(() => seen.posthog.map((r) => r.text).join('\n'), { timeout: 15_000 }).toContain(
    'gift_code=[token]'
  );
  const all = seen.posthog.map((r) => r.url + '\n' + r.text).join('\n');
  expectNoSecret(all);
  expect(all).toContain('/cadeau/doorgeven/[token]');
  if (browserName === 'chromium') expect(all).toContain('/account/auto-login/[token]');
  expect(all).toContain('Afrekenen');
  expect(all).toContain('"tenant":"korenschoof"');
});

test('fail-closed: zonder scrubber starten Sentry en PostHog niet', async ({ page }) => {
  const seen = await capture(page);
  const url = `/cadeau/doorgeven/${TOKEN}/`;
  await serve(page, url, page_html({ sentry: true, posthog: true, scrub: false, body: TOKEN_PAGE_BODY }));
  await page.goto(url);
  await page.waitForFunction(() => window.Sentry && window.posthog);
  await page.evaluate(() => setTimeout(() => { throw new Error('zonder scrubber'); }));
  await page.waitForTimeout(1500);
  const state = await page.evaluate(() => ({
    sentry: !!window.Sentry.getClient(),
    posthog: !!window.posthog.__loaded,
  }));
  expect(state).toEqual({ sentry: false, posthog: false });
  expect(seen.sentry).toEqual([]);
  expect(seen.posthog).toEqual([]);
});
