// De tabbalk met subpagina's (templates/components/subnav_tabs.html + static/css/components/_tabs.css)
// op een telefoon: geen tab half buiten beeld. Bakkersproef f87a5ff34 (10 dec 2026, 390 px): op de
// massabalans viel "Trace" half buiten beeld; de rij scrollde zelf, maar dat zag de bakker niet.

const { test, expect } = require('@playwright/test');

const TABS = ['Wachtrij', 'Alle leveringen', 'Massabalans', 'Certificaten', 'Trace'];

async function scherm(page, breedte) {
  await page.setViewportSize({ width: breedte, height: 844 });
  await page.goto('/static/js/');
  const basis = await page.evaluate(() => fetch('/templates/base.html').then((r) => r.text()));
  const sheets = [...basis.matchAll(/\{% static '(css\/[^']+\.css)' %\}/g)].map((m) => '/static/' + m[1]);
  const tabs = TABS.map((t, n) => `<a href="#" class="tab${n === 2 ? ' is-active' : ''}"><span>${t}</span></a>`).join('');
  await page.evaluate(([sheets, html]) => {
    document.head.innerHTML = '<meta name="viewport" content="width=device-width, initial-scale=1">'
      + sheets.map((s) => `<link rel="stylesheet" href="${s}">`).join('');
    document.body.innerHTML = html;
  }, [sheets, `<main style="padding: 16px"><nav class="tab-bar subnav"><div class="tab-bar-tabs">${tabs}</div></nav></main>`]);
  await page.waitForLoadState('networkidle');
}

for (const breedte of [390, 1256]) {
  test(`subnav ${breedte} breed: elke tab helemaal in beeld`, async ({ page }) => {
    await scherm(page, breedte);
    const rand = await page.evaluate(() => {
      const balk = document.querySelector('.subnav .tab-bar-tabs').getBoundingClientRect();
      return [...document.querySelectorAll('.subnav .tab')].map((t) => {
        const r = t.getBoundingClientRect();
        return { tab: t.textContent.trim(), binnen: r.left >= balk.left - 0.5 && r.right <= balk.right + 0.5 };
      });
    });
    expect(rand.filter((t) => !t.binnen)).toEqual([]);
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(breedte);
  });
}
