// Contract van de werkelijk verstuurde body; valideer/initialiseer elders getest.
const { test, expect } = require('@playwright/test');
const { loadCheckoutScripts } = require('../helpers/checkout-scripts');
const BASE = {
  customer_name: 'Sam', customer_email: 'sam@example.com', customer_phone: '0612345678',
  lines: [{ product_id: 1, quantity: 2, selected_option_ids: [7], custom_text: 'Gefeliciteerd' },
    { product_id: 2, quantity: 1, selected_option_ids: [], custom_text: null }],
  fulfilment_type: 'pickup', payment_method: 'cod', notes: 'Bij de deur', wants_invoice: false,
  turnstile_token: 'bot-token', idempotency_key: 'same-key',
};
const BILLING = { billing_name: 'Factuur Sam', billing_company: 'Bedrijf', billing_address_1: 'Plein 4',
  billing_postcode: '1234AB', billing_city: 'Utrecht', billing_country: 'NL',
  billing_vat_id: 'BTW', billing_kvk_number: 'KVK' };
const PICKUP = { pickup_date: '2026-07-15', pickup_location_id: 5, billing_company: 'Werk' };
const SHIPPING = { shipping_name: 'Ontvanger', shipping_company: 'Thuis', shipping_address_1: 'Straat',
  shipping_postcode: '2345BC', shipping_city: 'Amsterdam', shipping_country: 'NL' };
const CASES = [
  ['afhalen zonder tijdvak', {}, { ...PICKUP }],
  ['factuur overschrijft gewone bedrijfsnaam', { wantInvoice: true, selectedSlot: '08:00' },
    { ...PICKUP, ...BILLING, wants_invoice: true, pickup_time_start: '08:00' }],
  ['herhaalwens en tijdvak', { intent: { frequency: 'weekly', direct_debit_consent: true }, selectedSlot: '08:00' },
    { ...PICKUP, recurring_intent: { frequency: 'weekly', direct_debit_consent: true }, pickup_time_start: '08:00' }],
  ['gratis cadeau met actiecode', { giftFree: true, gift: { gift_token: 'cadeau' }, promo: { promo_code: 'ACTIE' } },
    { ...PICKUP, gift_token: 'cadeau', promo_code: 'ACTIE', payment_method: '' }],
  ['digitale recepten zonder adres, herhaling of actiecode',
    { fulfilmentType: 'digital', alleenRecepten: true, wantInvoice: true, intent: { frequency: 'weekly' },
      gift: { gift_code: 'GIFT' }, promo: { promo_code: 'VERBORGEN' } },
    { fulfilment_type: 'digital', wants_invoice: true, gift_code: 'GIFT' }],
  ['bezorgen met dag', { fulfilmentType: 'delivery', intent: { frequency: 'weekly' } },
    { ...SHIPPING, customer_name: 'Ontvanger', fulfilment_type: 'delivery', delivery_date: '2026-07-15' }],
  ['post zonder dag, met bevestigd adres en afwijkende factuur',
    { fulfilmentType: 'delivery', verzendtZonderDag: true, differentBilling: true, adresBevestigd: true },
    { ...SHIPPING, ...BILLING, customer_name: 'Ontvanger', fulfilment_type: 'delivery',
      shipping_house_number: '12', shipping_house_number_suffix: 'A', shipping_address_bevestigd: true }],
  ['volgorde cadeau en promo blijft behouden', { gift: { notes: 'cadeau' }, promo: { notes: 'promo' } },
    { ...PICKUP, notes: 'promo' }],
];

for (const [name, options, expected] of CASES) {
  test(name + ': exacte aanvraagvelden, één transportcall en ongewijzigd mandje', async ({ page }) => {
    await page.goto('/');
    await page.evaluate(() => {
      window.Alpine = { data(name, factory) { if (name === 'checkout') window.makeCheckout = factory; } };
      document.body.innerHTML = '<input name="turnstile_token" value="bot-token">';
    });
    await page.addScriptTag({ url: '/static/js/webshop/calendar-utils.js' });
    await page.addScriptTag({ url: '/static/js/webshop/checkout-verzenden.js' });
    await loadCheckoutScripts(page);
    const result = await page.evaluate(async (options) => {
      document.dispatchEvent(new Event('alpine:init'));
      const state = window.makeCheckout('pickup_only');
      // De bezorgextensie blijft echt; alleen configuratie/validatie vallen buiten dit contract.
      Object.defineProperty(state, 'verzendtZonderDag', { value: !!options.verzendtZonderDag });
      Object.defineProperty(state, 'adresRegels', { value: true });
      const { intent, gift, promo, verzendtZonderDag, ...fields } = options;
      Object.assign(state, {
        customerName: 'Sam', customerEmail: 'sam@example.com', customerPhone: '0612345678',
        items: [{ product_id: 1, quantity: 2, selected_option_ids: [7], custom_text: 'Gefeliciteerd' },
          { product_id: 2, quantity: 1 }],
        fulfilmentType: 'pickup', paymentMethod: 'cod', paymentMethods: ['cod'], paymentConfigLoaded: true,
        notes: 'Bij de deur', _idempotencyKey: 'same-key', selectedDate: '2026-07-15', selectedLocationId: 5,
        companyName: 'Werk', billingName: 'Factuur Sam', billingCompany: 'Bedrijf', billingAddress: 'Plein 4',
        billingPostcode: '1234AB', billingCity: 'Utrecht', billingVatId: 'BTW', billingKvkNumber: 'KVK',
        shippingName: 'Ontvanger', shippingCompany: 'Thuis', shippingAddress: 'Straat', shippingPostcode: '2345BC',
        shippingCity: 'Amsterdam', shippingHouseNumber: ' 12 ', shippingHouseSuffix: ' A ',
        recurring: { buildIntentPayload() { return intent || null; } },
        $store: { gift: { payloadFields() { return gift || {}; } }, promo: { payloadFields() { return promo || {}; } } },
        reportValidationErrors() { return true; }, ...fields,
      });
      const before = JSON.stringify(state.items);
      const calls = [];
      TurnstileRetry.postJson = async (url, body) => { calls.push({ url, body });
        return { status: 200, ok: true, json: async () => ({ order_id: 123 }) }; };
      await state.submitOrder();
      return { calls, sameItems: before === JSON.stringify(state.items), error: state.error };
    }, options);
    expect(result.error).toBeNull();
    expect(result.sameItems).toBe(true);
    expect(result.calls).toEqual([{ url: '/api/orders/', body: { ...BASE, ...expected } }]);
  });
}
