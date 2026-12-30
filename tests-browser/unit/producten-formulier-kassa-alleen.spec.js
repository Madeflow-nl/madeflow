// Pain Sportif (10 dec 2026): het productformulier las hide_from_webshop nooit uit het product
// en begon dus op "zichtbaar". Elke opslag (ook na "Sync nu") stuurde false mee en haalde een
// kassa-alleen-product terug in de webshop. Het formulier moet de vlag laden en meesturen.

const { test, expect } = require('@playwright/test');

test('formulier laadt hide_from_webshop uit het product en stuurt hem zo weer mee', async ({ page }) => {
  await page.goto('/static/js/sheets/');
  const uitkomst = await page.evaluate(async () => {
    const { InitMixin } = await import('/static/js/products-form/init.js');
    window.showToast = () => {};
    window.gettext = (s) => s;
    const laad = async (hide) => {
      window.fetch = async () => ({ ok: true, json: async () => ({ id: 1, name: 'Pain Sportif', hide_from_webshop: hide }) });
      const basis = { product: {}, prices: [], variants: [], options: [], productId: 1, btwRate: 0.09 };
      const vorm = new Proxy(basis, {
        get: (t, k) => (k in t ? t[k] : (k in InitMixin ? InitMixin[k] : () => {})),
        set: (t, k, v) => { t[k] = v; return true; },
      });
      InitMixin._loadProduct.call(vorm);
      await new Promise((r) => setTimeout(r, 50));
      return basis.product.hide_from_webshop;
    };
    return [await laad(true), await laad(false)];
  });
  expect(uitkomst).toEqual([true, false]);
});
