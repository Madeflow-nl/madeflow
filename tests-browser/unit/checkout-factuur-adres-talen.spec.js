// Browser-unit-test voor batch 49T010: factuurveldfouten, formuliermelding, huisnummerregels en
// adresvraag van de checkout in de paginataal (checkout-validation.js, checkout-adres.js).
// Zonder catalogus woordelijk NL; met een catalogus uit die catalogus, met ingevulde straat en plaats.
//
// Draaien: npx playwright test --config=playwright.unit.config.js tests-browser/unit/checkout-factuur-adres-talen.spec.js

const { test, expect } = require('@playwright/test');
const { loadCheckoutScripts } = require('../helpers/checkout-scripts');

const DE = {
  'Vul de naam op het factuuradres in': 'Gib den Namen für die Rechnungsadresse ein',
  'Vul het factuuradres in': 'Gib die Rechnungsadresse ein',
  'Vul de postcode in': 'Gib die Postleitzahl ein',
  'Vul de plaats in': 'Gib den Ort ein',
  'Vul de gemarkeerde velden in': 'Bitte fülle die markierten Felder aus',
  'Vul je huisnummer in': 'Gib deine Hausnummer ein',
  'Vul alleen het huisnummer in, bijvoorbeeld 12': 'Gib nur die Hausnummer ein, zum Beispiel 12',
  'Automatisch ingevuld. Klopt het niet? Tik erop om het aan te passen.': 'Automatisch ausgefüllt. Stimmt etwas nicht? Tippe darauf, um es zu ändern.',
  'We vonden dit adres niet. Vul straat en plaats zelf in.': 'Wir haben diese Adresse nicht gefunden. Gib Straße und Ort selbst ein.',
  'Bij deze postcode vonden we %(straat)s in %(plaats)s. Wat je zelf aanpaste, lieten we staan. Klopt het adres?':
    'Zu dieser Postleitzahl haben wir %(straat)s in %(plaats)s gefunden. Was du selbst geändert hast, haben wir gelassen. Stimmt die Adresse?',
};

async function teksten(page, catalogus) {
  await page.goto('/');
  await page.evaluate((catalogus) => {
    window.Alpine = { data(name, factory) { if (name === 'checkout') window.makeCheckout = factory; } };
    if (catalogus) window.django = { gettext: (s) => catalogus[s] || s };
    document.body.innerHTML = '<div></div>';
  }, catalogus);
  await page.addScriptTag({ url: '/static/js/webshop/calendar-utils.js' });
  await page.addScriptTag({ url: '/static/js/webshop/checkout-adres.js' });
  await loadCheckoutScripts(page);
  return page.evaluate(() => {
    document.dispatchEvent(new Event('alpine:init'));
    const form = window.makeCheckout('pickup_only');
    Object.assign(form, { fulfilmentType: 'pickup', wantInvoice: true, customerName: 'Sam', customerEmail: 'sam@example.com',
      customerPhone: '0612345678', selectedDate: '2026-07-15', selectedLocationId: 5, selectedSlot: '08:00',
      availableSlots: [{ start: '08:00' }], billingName: '', billingAddress: '', billingPostcode: '', billingCity: '',
      $nextTick: (cb) => cb() });
    form.reportValidationErrors(form, document.body);
    const factuur = Object.values(form.errors).concat([form.formError]);
    const adres = window.CheckoutAdres.extend({ verzendtZonderDag: true, shippingHouseNumber: '' });
    const regels = adres.adresRegels();
    const huis = [regels.shippingHouseNumber()];
    adres.shippingHouseNumber = '12a';
    huis.push(regels.shippingHouseNumber());
    const vraag = [];
    for (const zoek of ['gevonden', 'niet', 'afwijkend']) {
      adres.adresZoek = zoek;
      adres._adresGevonden = { straat: 'Mariënhoven', plaats: '$& Bennekom' };
      vraag.push(adres.adresZoekTekst);
    }
    return { factuur, huis, vraag };
  });
}

test('NL zonder catalogus: woordelijk de bestaande teksten', async ({ page }) => {
  const uit = await teksten(page, null);
  expect(uit.factuur).toEqual(['Vul de naam op het factuuradres in', 'Vul het factuuradres in', 'Vul de postcode in',
    'Vul de plaats in', 'Vul de gemarkeerde velden in']);
  expect(uit.huis).toEqual(['Vul je huisnummer in', 'Vul alleen het huisnummer in, bijvoorbeeld 12']);
  expect(uit.vraag).toEqual(['Automatisch ingevuld. Klopt het niet? Tik erop om het aan te passen.',
    'We vonden dit adres niet. Vul straat en plaats zelf in.',
    'Bij deze postcode vonden we Mariënhoven in $& Bennekom. Wat je zelf aanpaste, lieten we staan. Klopt het adres?']);
});

test('DE met catalogus: elke tekst uit de catalogus, straat en plaats letterlijk ingevuld', async ({ page }) => {
  const uit = await teksten(page, DE);
  expect(uit.factuur).toEqual(['Gib den Namen für die Rechnungsadresse ein', 'Gib die Rechnungsadresse ein',
    'Gib die Postleitzahl ein', 'Gib den Ort ein', 'Bitte fülle die markierten Felder aus']);
  expect(uit.huis).toEqual(['Gib deine Hausnummer ein', 'Gib nur die Hausnummer ein, zum Beispiel 12']);
  expect(uit.vraag).toEqual(['Automatisch ausgefüllt. Stimmt etwas nicht? Tippe darauf, um es zu ändern.',
    'Wir haben diese Adresse nicht gefunden. Gib Straße und Ort selbst ein.',
    'Zu dieser Postleitzahl haben wir Mariënhoven in $& Bennekom gefunden. Was du selbst geändert hast, haben wir gelassen. Stimmt die Adresse?']);
});
