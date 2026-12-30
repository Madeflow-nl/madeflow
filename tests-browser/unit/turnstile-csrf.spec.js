const { test, expect } = require('@playwright/test');

for (const retry of [false, true]) {
  test('CSRF-token bij checkout' + (retry ? ' en herkansing' : ''), async ({ page }) => {
    await page.goto('/');
    await page.setContent('<input name="csrfmiddlewaretoken" value="synthetic-csrf">');
    await page.addScriptTag({ url: '/static/js/webshop/turnstile-retry.js' });
    const calls = await page.evaluate(async (retry) => {
      const calls = [];
      window.fetch = async (url, options) => {
        calls.push({ headers: options.headers, credentials: options.credentials });
        if (retry && calls.length === 1) {
          return new Response(JSON.stringify({ code: 'turnstile_failed' }), { status: 403 });
        }
        return new Response('{}', { status: 201 });
      };
      window.TurnstileRetry._refresh = () => Promise.resolve('fresh-bot-token');
      await window.TurnstileRetry.postJson('/api/orders/', {});
      return calls;
    }, retry);
    expect(calls).toHaveLength(retry ? 2 : 1);
    for (const call of calls) {
      expect(call.headers['X-CSRFToken']).toBe('synthetic-csrf');
      expect(call.credentials).toBe('same-origin');
    }
  });
}

test('CSRF-weigering herhaalt de bestelling niet', async ({ page }) => {
  await page.goto('/');
  await page.setContent('<input name="csrfmiddlewaretoken" value="synthetic-csrf">');
  await page.addScriptTag({ url: '/static/js/webshop/turnstile-retry.js' });
  const count = await page.evaluate(async () => {
    let count = 0;
    window.fetch = async () => {
      count += 1;
      return new Response(JSON.stringify({ detail: 'CSRF geweigerd' }), { status: 403 });
    };
    await window.TurnstileRetry.postJson('/api/orders/', {});
    return count;
  });
  expect(count).toBe(1);
});
