// Checkout-herbevestiging bij gewijzigde optietekst (COMMIT_49C002), NL en EN.
//
// Draait vóór de merge op de feature-server tegen een webshop met vrijgegeven talenpakket
// en minstens één product met een optie. Stel FEATURE_SHOP_URL in (bijv.
// https://<testtenant>.madeflow.nl); zonder die variabele wordt de spec overgeslagen.
//
// Veiligheid: deze spec stuurt nooit een kloppende versie mee. De server weigert de
// verouderde versie met 409 vóór er een order, betaling of mail ontstaat, dus er wordt
// niets geplaatst.
const { test, expect } = require('@playwright/test');

const SHOP_URL = process.env.FEATURE_SHOP_URL || '';
const MELDING = {
  nl: 'De omschrijving van een product in je mandje is net gewijzigd. Controleer je mandje en bevestig je bestelling opnieuw.',
  en: 'The description of a product in your basket has just changed. Check your basket and confirm your order again.',
};

test.use({ baseURL: SHOP_URL || undefined, storageState: { cookies: [], origins: [] } });
test.skip(!SHOP_URL, 'FEATURE_SHOP_URL ontbreekt: alleen op de feature-server draaien.');

async function productMetOptie(request, taal) {
  const response = await request.get('/api/products/', { headers: { Cookie: `mf_language=${taal}` } });
  expect(response.status(), 'catalogus').toBe(200);
  const data = await response.json();
  const rows = Array.isArray(data) ? data : data.results || [];
  const product = rows.find((p) => (p.options || []).length > 0);
  test.skip(!product, 'Geen product met optie in deze webshop.');
  return { product, optie: product.options[0] };
}

for (const taal of ['nl', 'en']) {
  test(`server weigert verouderde getoonde versie zonder order (${taal})`, async ({ request }) => {
    const { product, optie } = await productMetOptie(request, taal);
    const locaties = await (await request.get('/api/pickup-locations/')).json();
    test.skip(!locaties.length, 'Geen ophaallocatie.');
    const datum = new Date(Date.now() + 3 * 86400000).toISOString().slice(0, 10);
    const response = await request.post('/api/orders/', {
      headers: { Cookie: `mf_language=${taal}` },
      data: {
        customer_name: 'E2E Taalproef',
        customer_email: 'e2e-taalproef@example.com',
        customer_phone: '0612345678',
        fulfilment_type: 'pickup',
        payment_method: 'cod',
        pickup_date: datum,
        pickup_location_id: locaties[0].id,
        idempotency_key: `e2e-taal-${taal}-${Date.now()}`,
        lines: [{
          product_id: product.id,
          quantity: 1,
          selected_option_ids: [optie.id],
          // Opzettelijk verouderd: deze versie bestaat niet (meer).
          shown_options: [{ option_id: optie.id, language: optie.text_language || 'nl', version: 999999 }],
        }],
      },
    });
    expect(response.status(), await response.text()).toBe(409);
    expect(await response.json()).toEqual({ code: 'shown_text_changed', lines: [0] });
  });

  test(`checkout legt uit en werkt het mandje bij (${taal})`, async ({ page, context, request, baseURL }) => {
    const { product, optie } = await productMetOptie(request, taal);
    await context.addCookies([{ name: 'mf_language', value: taal, url: baseURL }]);
    const errors = [];
    page.on('pageerror', (e) => errors.push(e.message));
    await page.goto('/');
    await page.evaluate(([pid, oid]) => {
      localStorage.setItem('cart', JSON.stringify([{
        cart_key: `${pid}:${oid}`, product_id: pid, name: 'E2E', price: '1.00', vat_slug: 'laag',
        quantity: 2, selected_option_ids: [oid], options_display: [{ name: 'Oude tekst', price: '0.00' }],
        options_total: 0, shown_options: [{ option_id: oid, language: 'nl', version: null }],
      }]));
      localStorage.setItem('cart_saved_at', String(Date.now()));
    }, [product.id, optie.id]);
    await page.goto('/bestellen/');
    const resultaat = await page.evaluate(async () => {
      const root = document.querySelector('[x-data^="checkout"]') || document.querySelector('[x-data]');
      const state = window.Alpine.$data(root);
      state.error = window.CheckoutSubmitResult.errorMessage(state, { code: 'shown_text_changed', lines: [0] });
      await new Promise((r) => setTimeout(r, 1500));
      return { error: state.error, item: state.items[0] };
    });
    expect(resultaat.error).toBe(MELDING[taal]);
    expect(resultaat.item.quantity).toBe(2);
    expect(resultaat.item.options_display[0].name).toBe(optie.name);
    expect(resultaat.item.shown_options[0]).toEqual({
      option_id: optie.id,
      language: optie.text_language || 'nl',
      version: optie.text_version == null ? null : optie.text_version,
    });
    expect(errors).toEqual([]);
  });
}
