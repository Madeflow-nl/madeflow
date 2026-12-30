// Browser-unit-test voor batch 49T013: onderbalk en knoplabels van de checkout in de
// paginataal (checkout-drawer.js, checkout-payment-label.js). Zonder catalogus woordelijk NL.
//
// Draaien: npx playwright test --config=playwright.unit.config.js tests-browser/unit/checkout-onderbalk-talen.spec.js

const { test, expect } = require('@playwright/test');

const FR = {
  'Het minimale bestelbedrag is %(bedrag)s.': 'Le montant minimum de commande est de %(bedrag)s.',
  'Gratis download': 'Téléchargement gratuit',
  'Gratis afhalen': 'Retrait gratuit',
  'Gratis verzending': 'Livraison gratuite',
  'Incl. %(bedrag)s verzending': 'Livraison de %(bedrag)s incluse',
  'Incl. %(bedrag)s verzending en toeslag': 'Livraison et supplément de %(bedrag)s inclus',
  'Bestel mijn broodje': 'Commander mon petit pain',
  'Bestel gratis': 'Commander gratuitement',
  'Kies betaalwijze': 'Choisir le moyen de paiement',
  'Bestelling plaatsen': 'Passer la commande',
  'Betalen': 'Payer',
  'Betaal met %(methode)s': 'Payer avec %(methode)s',
  '%(prijs)s/stuk': '%(prijs)s/pièce',
};

async function teksten(page, catalogus) {
  await page.goto('/');
  await page.evaluate((catalogus) => {
    window.Alpine = { data(name, factory) { if (name === 'mobileCartDrawer') window.makeDrawer = factory; } };
    if (catalogus) {
      window.django = {
        gettext: (s) => catalogus[s] || s,
        ngettext: (s, p, n) => (n > 1 ? '%(aantal)s articles' : '%(aantal)s article'),
      };
    }
  }, catalogus);
  for (const src of ['checkout-payment-label.js', 'checkout-drawer.js']) {
    await page.addScriptTag({ url: '/static/js/webshop/' + src });
  }
  return page.evaluate(() => {
    document.dispatchEvent(new Event('alpine:init'));
    const maak = (extra) => Object.assign(window.makeDrawer('pickup_and_delivery'), {
      formatPrice: (n) => 'EUR ' + n.toFixed(2),
    }, extra);
    const ideal = [{ value: 'ideal', label: 'iDEAL' }];
    const twee = [{ value: 'ideal', label: 'iDEAL' }, { value: 'cod', label: 'Contant' }];
    return {
      aantal: [maak({ items: [{ quantity: 1 }] }).aantalTekst, maak({ items: [{ quantity: 3 }] }).aantalTekst],
      minimum: maak({ minimumOrderAmount: 15 }).minimumTekst,
      verzend: [
        maak({ alleenRecepten: true }).verzendTekst,
        maak({ fulfilmentType: 'pickup' }).verzendTekst,
        maak({ fulfilmentType: 'delivery', toeslag: 5, shippingCost: 2.5 }).verzendTekst,
        maak({ fulfilmentType: 'delivery', freeShipping: true }).verzendTekst,
        maak({ fulfilmentType: 'delivery', shippingCost: 2.5 }).verzendTekst,
        maak({ fulfilmentType: 'delivery', isBoeking: true }).verzendTekst,
      ],
      knop: [
        maak({ giftFree: true }).knopTekst,
        maak({ promoGiftFree: true }).knopTekst,
        maak({ paymentMethods: twee }).knopTekst,
        maak({ paymentMethods: ideal, paymentMethod: 'ideal' }).knopTekst,
        maak({ paymentMethods: twee, paymentMethod: 'cod' }).ctaLabel,
        maak({ paymentMethods: [], paymentMethod: 'mollie' }).ctaLabel,
      ],
      // Prijs per stuk in de lade (49T050): prijs plus opties.
      stuk: maak({}).stukPrijs({ price: '2.25', options_total: '0.25' }),
    };
  });
}

test('NL zonder catalogus: woordelijk de bestaande onderbalk', async ({ page }) => {
  expect(await teksten(page, null)).toEqual({
    aantal: ['1 item', '3 items'],
    minimum: 'Het minimale bestelbedrag is EUR 15.00.',
    verzend: ['Gratis download', 'Gratis afhalen', 'Incl. EUR 7.50 verzending en toeslag', 'Gratis verzending',
      'Incl. EUR 2.50 verzending', ''],
    knop: ['Bestel mijn broodje', 'Bestel gratis', 'Kies betaalwijze', 'Betaal met iDEAL', 'Bestelling plaatsen', 'Betalen'],
    stuk: 'EUR 2.50/stuk',
  });
});

test('FR met catalogus: hele zinnen en meervoud uit de catalogus', async ({ page }) => {
  expect(await teksten(page, FR)).toEqual({
    aantal: ['1 article', '3 articles'],
    minimum: 'Le montant minimum de commande est de EUR 15.00.',
    verzend: ['Téléchargement gratuit', 'Retrait gratuit', 'Livraison et supplément de EUR 7.50 inclus',
      'Livraison gratuite', 'Livraison de EUR 2.50 incluse', ''],
    knop: ['Commander mon petit pain', 'Commander gratuitement', 'Choisir le moyen de paiement',
      'Payer avec iDEAL', 'Passer la commande', 'Payer'],
    stuk: 'EUR 2.50/pièce',
  });
});
