// Browser-unit-test voor batch 51T014: de open-orderkaart in de checkout (checkout-open-order.js)
// volgt de statische taalcatalogus; zonder catalogus blijft alles woordelijk NL.
//
// Draaien: npx playwright test --config=playwright.unit.config.js tests-browser/unit/checkout-open-order-taal.spec.js

const { test, expect } = require('@playwright/test');

async function zinnen(page, catalogus) {
  await page.goto('/');
  await page.evaluate((c) => {
    if (c) window.django = { gettext: (s) => c[s] || s };
  }, catalogus);
  await page.addScriptTag({ url: '/static/js/webshop/checkout-open-order.js' });
  return page.evaluate(async () => {
    const c = window.CheckoutOpenOrder.extend({ formatPrice: (n) => '€ ' + n.toFixed(2) });
    const uit = [];
    c.openOrder = { bestelnummer: 'PP-1', totaal: '13.9', datum_voorbij: false };
    uit.push(c.openOrderWaarom, c.openOrderWelke);
    c.openOrder = { bestelnummer: 'PP-$&', totaal: '1', datum_voorbij: true };
    uit.push(c.openOrderWaarom, c.openOrderWelke);
    localStorage.setItem('open_order', JSON.stringify({ token: '12345678-1234-1234-1234-123456789abc' }));
    window.fetch = () => Promise.reject(new Error('net'));
    await c.pasOpenOrderAan();
    uit.push(c.openOrderFout);
    return uit;
  });
}

test('NL: zinnen ongewijzigd zonder catalogus', async ({ page }) => {
  expect(await zinnen(page, null)).toEqual([
    'Je hebt nog niet betaald. We houden hem voor je klaar.',
    'Bestelling PP-1, totaal € 13.90',
    'Voor deze dag kun je niet meer bestellen. Pas je bestelling aan om hem opnieuw te plaatsen.',
    'Bestelling PP-$&, totaal € 1.00',
    'Dat lukte nu niet. Probeer het zo nog eens.',
  ]);
});

test('met catalogus: hele zinnen vertaald, waarden letterlijk', async ({ page }) => {
  const de = {
    'Je hebt nog niet betaald. We houden hem voor je klaar.': 'Du hast noch nicht bezahlt. Wir halten sie für dich bereit.',
    'Bestelling %(nummer)s, totaal %(bedrag)s': 'Bestellung %(nummer)s, gesamt %(bedrag)s',
    'Voor deze dag kun je niet meer bestellen. Pas je bestelling aan om hem opnieuw te plaatsen.': 'Für diesen Tag kannst du nicht mehr bestellen. Passe deine Bestellung an, um sie neu aufzugeben.',
    'Dat lukte nu niet. Probeer het zo nog eens.': 'Das hat gerade nicht geklappt. Versuch es gleich noch einmal.',
  };
  expect(await zinnen(page, de)).toEqual([
    'Du hast noch nicht bezahlt. Wir halten sie für dich bereit.',
    'Bestellung PP-1, gesamt € 13.90',
    'Für diesen Tag kannst du nicht mehr bestellen. Passe deine Bestellung an, um sie neu aufzugeben.',
    'Bestellung PP-$&, gesamt € 1.00',
    'Das hat gerade nicht geklappt. Versuch es gleich noch einmal.',
  ]);
});
