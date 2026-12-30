// Browser-unit-test voor static/js/webshop/checkout-digitaal.js (COMMIT_12,
// docs/features/digitale-download.md): alleen recepten = digital, gratis, één knop.

const { test, expect } = require('@playwright/test');

async function laad(page) {
  await page.goto('/');
  await page.addScriptTag({ url: '/static/js/webshop/checkout-digitaal.js' });
}

test('alleen recepten wordt digital met "Bestel gratis" en zonder betaalkeuze', async ({ page }) => {
  await laad(page);
  const r = await page.evaluate(() => {
    const basis = {
      items: [{ product_id: 1, is_digitaal: true }],
      fulfilmentType: 'pickup',
      paymentMethods: [{ value: 'mollie' }, { value: 'cod' }],
      paymentConfigLoaded: true,
      get noPaymentMethods() { return true; },
      get hasMultiplePaymentMethods() { return this.paymentMethods.length > 1; },
      get belowMinimum() { return true; },
      get payButtonLabel() { return 'Kies betaalwijze'; },
    };
    const c = window.CheckoutDigitaal.extendCheckout(basis);
    c.zetDigitaal();
    return [c.alleenRecepten, c.fulfilmentType, c.payButtonLabel, c.hasMultiplePaymentMethods,
            c.noPaymentMethods, c.belowMinimum];
  });
  expect(r).toEqual([true, 'digital', 'Bestel gratis', false, false, false]);
});

test('gemengd mandje blijft de gewone checkout, ook na eerst alleen recepten', async ({ page }) => {
  await laad(page);
  const r = await page.evaluate(() => {
    const c = window.CheckoutDigitaal.extendCheckout({
      items: [{ product_id: 1, is_digitaal: true }],
      fulfilmentType: 'pickup',
      get payButtonLabel() { return 'Betaal'; },
    });
    c.zetDigitaal();
    const eerst = c.fulfilmentType;
    c.items.push({ product_id: 2 });
    c.zetDigitaal();
    return [eerst, c.fulfilmentType, c.payButtonLabel, c.alleenRecepten];
  });
  expect(r).toEqual(['digital', 'pickup', 'Betaal', false]);
});

test('onderbalk zegt "Bestel gratis" en opent geen betaalkeuze', async ({ page }) => {
  await laad(page);
  const r = await page.evaluate(() => {
    const d = window.CheckoutDigitaal.extendDrawer({
      items: [{ product_id: 1, is_digitaal: true }],
      paymentMethods: [{ value: 'mollie' }, { value: 'cod' }],
      get hasMultiplePaymentMethods() { return this.paymentMethods.length > 1; },
      get ctaLabel() { return 'Betaal met iDEAL'; },
    });
    return [d.ctaLabel, d.hasMultiplePaymentMethods];
  });
  expect(r).toEqual(['Bestel gratis', false]);
});

test('lege mand is geen recepten-bestelling', async ({ page }) => {
  await laad(page);
  expect(await page.evaluate(() => window.CheckoutDigitaal.alleenRecepten([]))).toBe(false);
});
