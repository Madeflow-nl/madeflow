// Browser-unit-test voor batch 49T009: veldfouten van de checkout in de paginataal
// (static/js/webshop/checkout-validation.js). Zonder catalogus woordelijk NL; met een
// catalogus komt elke fout uit die catalogus.
//
// Draaien: npx playwright test --config=playwright.unit.config.js tests-browser/unit/checkout-veldfouten-talen.spec.js

const { test, expect } = require('@playwright/test');
const { loadCheckoutScripts } = require('../helpers/checkout-scripts');

const FR = {
  'Vul je naam in': 'Indiquez votre nom',
  'Vul je e-mailadres in': 'Indiquez votre adresse e-mail',
  'Vul een geldig e-mailadres in': 'Indiquez une adresse e-mail valide',
  'Vul je telefoonnummer in': 'Indiquez votre numéro de téléphone',
  'Vul een geldig telefoonnummer in': 'Indiquez un numéro de téléphone valide',
  'Kies een bezorgdatum': 'Choisissez une date de livraison',
  'Kies een afhaaldatum': 'Choisissez une date de retrait',
  'Kies een afhaallocatie': 'Choisissez un point de retrait',
  'Kies een afhaaltijd': 'Choisissez une heure de retrait',
  'Vul je bezorgadres in': 'Indiquez votre adresse de livraison',
  'Vul je postcode in': 'Indiquez votre code postal',
  'Vul je plaats in': 'Indiquez votre ville',
};

async function fouten(page, catalogus) {
  await page.goto('/');
  await page.evaluate((catalogus) => {
    window.Alpine = { data(name, factory) { if (name === 'checkout') window.makeCheckout = factory; } };
    if (catalogus) window.django = { gettext: (s) => catalogus[s] || s };
    document.body.innerHTML = '<div></div>';
  }, catalogus);
  await page.addScriptTag({ url: '/static/js/webshop/calendar-utils.js' });
  await loadCheckoutScripts(page);
  return page.evaluate(() => {
    document.dispatchEvent(new Event('alpine:init'));
    const form = window.makeCheckout('pickup_only');
    const leeg = { customerName: '', customerEmail: '', customerPhone: '', selectedDate: '', selectedLocationId: null,
      selectedSlot: null, availableSlots: [{ start: '08:00' }], shippingName: '', shippingAddress: '',
      shippingPostcode: '', shippingCity: '', $nextTick: (cb) => cb() };
    Object.assign(form, leeg, { fulfilmentType: 'pickup' });
    form.validateForm();
    const afhalen = Object.values(form.errors);
    Object.assign(form, { fulfilmentType: 'delivery' });
    form.validateForm();
    const bezorgen = Object.values(form.errors);
    Object.assign(form, { customerEmail: 'verkeerd@', customerPhone: '12' });
    form.validateForm();
    return { afhalen, bezorgen, ongeldig: [form.errors.customerEmail, form.errors.customerPhone] };
  });
}

test('NL zonder catalogus: woordelijk de bestaande veldfouten', async ({ page }) => {
  const uit = await fouten(page, null);
  expect(uit.afhalen).toEqual(['Kies een afhaallocatie', 'Kies een afhaaldatum', 'Kies een afhaaltijd',
    'Vul je naam in', 'Vul je telefoonnummer in', 'Vul je e-mailadres in']);
  expect(uit.bezorgen).toEqual(['Kies een bezorgdatum', 'Vul je naam in', 'Vul je telefoonnummer in',
    'Vul je e-mailadres in', 'Vul je bezorgadres in', 'Vul je postcode in', 'Vul je plaats in']);
  expect(uit.ongeldig).toEqual(['Vul een geldig e-mailadres in', 'Vul een geldig telefoonnummer in']);
});

test('FR met catalogus: elke veldfout uit de catalogus', async ({ page }) => {
  const uit = await fouten(page, FR);
  const alle = [...uit.afhalen, ...uit.bezorgen, ...uit.ongeldig];
  for (const tekst of alle) expect(Object.values(FR)).toContain(tekst);
  expect(new Set(alle)).toEqual(new Set(Object.values(FR)));
});
