// Browser-unit-test: Afhalen en Geschiedenis laden één keer per openen (PLAN_KASSA_HANDHELD C10f).
// De panelen starten pas bij het eerste openen, vlak vóór het show-signaal van de tabwissel. Eerst
// laadden init() (twee keer: Alpine zelf en x-init) en elk van de twee luisteraars: vier verzoeken.

const { test, expect } = require('@playwright/test');

test.beforeEach(async ({ page }) => {
  await page.goto('/');
  await page.addScriptTag({ url: '/static/js/kassa/pin_feedback.js' });
  await page.addScriptTag({ url: '/static/js/kassa/afhalen_pin.js' });
  await page.addScriptTag({ url: '/static/js/kassa/geschiedenis_factuur.js' });
  await page.addScriptTag({ url: '/static/js/kassa/afhalen.js' });
  await page.addScriptTag({ url: '/static/js/kassa/geschiedenis.js' });
});

for (const [factory, signaal] of [['kassaAfhalen', 'kassa:afhalen-show'], ['kassaGeschiedenis', 'kassa:geschiedenis-show']]) {
  test(`${factory}: niets bij het starten, één verzoek per openen`, async ({ page }) => {
    const telling = await page.evaluate(([f, s]) => {
      const verzoeken = [];
      window.fetch = (url) => {
        verzoeken.push(String(url));
        return Promise.resolve({ ok: true, json: () => Promise.resolve({ results: [] }) });
      };
      const ctrl = window[f]();
      ctrl.init();
      const naStart = verzoeken.length;
      window.dispatchEvent(new CustomEvent(s));
      const naEerste = verzoeken.length;
      window.dispatchEvent(new CustomEvent(s));
      return [naStart, naEerste, verzoeken.length];
    }, [factory, signaal]);
    expect(telling).toEqual([0, 1, 2]);
  });
}
