// De dagkeuze telt het actiecode-cadeau uit de deeplink mee (static/js/webshop/cart-availability.js,
// docs/features/actiecodes.md, besluit 15 okt 1a).

const { test, expect } = require('@playwright/test');

test('cadeau in het mandje telt mee voor products en aantallen, eruit niet', async ({ page }) => {
  await page.goto('/');
  await page.addScriptTag({ url: '/static/js/webshop/cart-availability.js' });
  const r = await page.evaluate(() => {
    const store = { inCart: true, productName: 'Desembrood', quote: { product_id: 7 } };
    window.Alpine = { store: () => store };
    localStorage.setItem('cart', JSON.stringify([{ product_id: 10, quantity: 2 }]));
    const out = { met: [CartAvailability.productsParam(), CartAvailability.aantallenParam()] };
    localStorage.setItem('cart', JSON.stringify([]));
    out.alleen = [CartAvailability.appendProducts('/api/available-dates/?with_closed=1')];
    localStorage.setItem('cart', JSON.stringify([{ product_id: 7, quantity: 1 }]));
    out.zelfde = [CartAvailability.productsParam(), CartAvailability.aantallenParam()];
    store.inCart = false;
    out.eruit = [CartAvailability.productsParam()];
    localStorage.removeItem('cart');
    return out;
  });
  expect(r.met).toEqual(['10,7', '10:2,7:1']);
  expect(r.alleen).toEqual(['/api/available-dates/?with_closed=1&products=7&aantallen=7%3A1']);
  expect(r.zelfde).toEqual(['7', '7:2']);
  expect(r.eruit).toEqual(['7']);
});
