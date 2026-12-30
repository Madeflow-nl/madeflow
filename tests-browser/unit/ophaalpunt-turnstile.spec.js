// Browser-unit-test: het ophaalpunt wacht op de botcontrole (static/js/webshop/selfservice_pickup.js).
//
// Korenschoof, 21 nov 2026: een klant tikte op Afrekenen voordat Turnstile een token had. Het scherm
// stuurde een leeg token mee en de server weigerde zes keer met 403.

const { test, expect } = require('@playwright/test');

async function laad(page) {
  await page.goto('/');
  await page.setContent('<div class="cf-turnstile"><input type="hidden" name="turnstile_token" value=""></div>');
  await page.evaluate(() => {
    window.Alpine = { data: function (naam, maak) { window.__maak = maak; } };
  });
  await page.addScriptTag({ url: '/static/js/webshop/turnstile-retry.js' });
  await page.addScriptTag({ url: '/static/js/webshop/selfservice_pickup.js' });
  await page.evaluate(() => {
    document.dispatchEvent(new Event('alpine:init'));
    var c = window.__maak();
    c.products = [{ id: 7, name: 'Zondagsbrood', price: 5.5 }];
    c.qty = { 7: 1 };
    Object.defineProperty(c, 'hasItems', { get: function () { return true; } });
    window.__c = c;
    window.__calls = [];
    window.alert = function (m) { window.__alert = m; };
  });
}

test('afrekenen wacht tot de botcontrole een token heeft', async ({ page }) => {
  await laad(page);
  const calls = await page.evaluate(async () => {
    window.fetch = function (url, opts) {
      window.__calls.push(JSON.parse(opts.body));
      return Promise.resolve(new Response(JSON.stringify({ checkout_url: '#betalen' }), { status: 201 }));
    };
    setTimeout(function () {
      document.querySelector('input[name="turnstile_token"]').value = 'token-na-wachten';
    }, 500);
    window.__c.checkout();
    await new Promise(function (r) { setTimeout(r, 1200); });
    return window.__calls;
  });
  expect(calls).toHaveLength(1);
  expect(calls[0].turnstile_token).toBe('token-na-wachten');
  expect(calls[0].lines).toEqual([{ product_id: 7, quantity: 1 }]);
  expect(calls[0].idempotency_key).toBeTruthy();
});

test('geweigerde botcontrole krijgt een herkansing met dezelfde bestelsleutel', async ({ page }) => {
  await laad(page);
  const uit = await page.evaluate(async () => {
    document.querySelector('input[name="turnstile_token"]').value = 'oud-token';
    window.TurnstileRetry._refresh = function () { return Promise.resolve('vers-token'); };
    window.fetch = function (url, opts) {
      window.__calls.push(JSON.parse(opts.body));
      if (window.__calls.length === 1) {
        return Promise.resolve(new Response(JSON.stringify({ code: 'turnstile_failed', error: 'x' }), { status: 403 }));
      }
      return Promise.resolve(new Response(JSON.stringify({ checkout_url: '#betalen' }), { status: 201 }));
    };
    window.__c.checkout();
    await new Promise(function (r) { setTimeout(r, 600); });
    return { calls: window.__calls, alert: window.__alert || null, hash: location.hash };
  });
  expect(uit.calls).toHaveLength(2);
  expect(uit.calls[1].turnstile_token).toBe('vers-token');
  expect(uit.calls[1].idempotency_key).toBe(uit.calls[0].idempotency_key);
  expect(uit.alert).toBeNull();
  expect(uit.hash).toBe('#betalen');
});
