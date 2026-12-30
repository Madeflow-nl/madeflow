const { test, expect } = require('@playwright/test');
const { loadCheckoutScripts } = require('../helpers/checkout-scripts');

async function boot(page) {
  await page.goto('/');
  await page.evaluate(() => {
    window.Alpine = { data(name, factory) { if (name === 'checkout') window.makeCheckout = factory; } };
    document.body.innerHTML = '<div class="has-error"></div>';
    document.querySelector('.has-error').scrollIntoView = (options) => { window.scrolled = options; };
  });
  await page.addScriptTag({ url: '/static/js/webshop/calendar-utils.js' });
  await loadCheckoutScripts(page);
  await page.evaluate(() => {
    document.dispatchEvent(new Event('alpine:init'));
    window.form = window.makeCheckout('pickup_only');
    Object.assign(window.form, { customerName: 'Sam', customerEmail: 'sam@example.com', customerPhone: '0612345678',
      selectedDate: '2026-07-15', selectedLocationId: 5, selectedSlot: '08:00', availableSlots: [{ start: '08:00' }],
      shippingName: 'Sam', shippingAddress: 'Straat 1', shippingPostcode: '1234AB', shippingCity: 'Utrecht',
      $nextTick: (callback) => callback() });
  });
}

for (const [name, fields, errors] of [
  ['lege afhaalvelden', { customerName: '', customerPhone: '', customerEmail: '', selectedDate: '', selectedLocationId: null, selectedSlot: null },
    { selectedLocationId: 'Kies een afhaallocatie', selectedDate: 'Kies een afhaaldatum', selectedSlot: 'Kies een afhaaltijd',
      customerName: 'Vul je naam in', customerPhone: 'Vul je telefoonnummer in', customerEmail: 'Vul je e-mailadres in' }],
  ['geen tijdvakken', { availableSlots: [], selectedSlot: null }, {}],
  ['afhaalfactuur', { wantInvoice: true }, { billingName: 'Vul de naam op het factuuradres in', billingAddress: 'Vul het factuuradres in', billingPostcode: 'Vul de postcode in', billingCity: 'Vul de plaats in' }],
  ['digitale aankoop negeert adres/dag/factuur', { fulfilmentType: 'digital', selectedDate: '', selectedLocationId: null, wantInvoice: true, differentBilling: true }, {}],
  ['bezorgdatum', { fulfilmentType: 'delivery', selectedDate: '' }, { selectedDate: 'Kies een bezorgdatum' }],
  ['post zonder gekozen dag', { fulfilmentType: 'delivery', selectedDate: '', verzendtZonderDag: true }, {}],
  ['post met quoteprobleem', { fulfilmentType: 'delivery', verzendtZonderDag: true, shipError: 'Adres onbekend' }, { selectedDate: 'Adres onbekend' }],
  ['afwijkende bezorgfactuur', { fulfilmentType: 'delivery', differentBilling: true }, { billingName: 'Vul de naam op het factuuradres in', billingAddress: 'Vul het factuuradres in', billingPostcode: 'Vul de postcode in', billingCity: 'Vul de plaats in' }],
  ['korte telefoon', { customerPhone: '(01) 2-34' }, { customerPhone: 'Vul een geldig telefoonnummer in' }],
  ['ongeldige email', { customerEmail: ' verkeerd@ ' }, { customerEmail: 'Vul een geldig e-mailadres in' }],
]) {
  test(name + ': exacte veldfouten, volgorde en aangeraakte velden', async ({ page }) => {
    await boot(page);
    const result = await page.evaluate((fields) => {
      Object.assign(window.form, fields, { errors: { oudeServerfout: 'Vervallen' } });
      const valid = window.form.validateForm();
      return { valid, errors: window.form.errors, touched: window.form.touched };
    }, fields);
    expect(result.valid).toBe(Object.keys(errors).length === 0);
    expect(result.errors).toEqual(errors);
    expect(Object.keys(result.errors)).toEqual(Object.keys(errors));
    for (const field of Object.keys(errors)) expect(result.touched[field]).toBe(true);
  });
}

test('alleen geldige email wordt getrimd; fout tonen en wissen volgt touched', async ({ page }) => {
  await boot(page);
  const result = await page.evaluate(() => {
    const f = window.form;
    f.customerEmail = ' fout@ '; f.validateField('customerEmail');
    const invalid = f.customerEmail, hidden = f.fieldError('customerEmail');
    f.touched.customerEmail = true;
    const shown = f.fieldError('customerEmail');
    f.customerEmail = ' sam@example.com '; f.validateField('customerEmail');
    f.errors.anders = 'Bewaren'; f.validateField('onbekend');
    return { invalid, hidden, shown, email: f.customerEmail, valid: f.fieldValid('customerEmail'), errors: f.errors };
  });
  expect(result).toEqual({ invalid: ' fout@ ', hidden: '', shown: 'Vul een geldig e-mailadres in',
    email: 'sam@example.com', valid: true, errors: { anders: 'Bewaren' } });
});

test('adresextensie overschrijft regels en houdt huisnummer in de bezorgvalidatie', async ({ page }) => {
  await boot(page);
  const errors = await page.evaluate(() => {
    const f = window.form; f.fulfilmentType = 'delivery';
    f.adresRegels = () => ({ shippingAddress: () => 'Adresregel', shippingHouseNumber: () => 'Huisnummer' });
    f.validateForm(); return f.errors;
  });
  expect(errors).toEqual({ shippingAddress: 'Adresregel', shippingHouseNumber: 'Huisnummer' });
});

for (const kind of ['pickup', 'delivery', 'digital']) {
  test(kind + ': incassotoestemming alleen bij afhalen, focus volgt bestaande melding', async ({ page }) => {
    await boot(page);
    const result = await page.evaluate((kind) => {
      const f = window.form; let calls = 0;
      f.fulfilmentType = kind; f.recurring = { checkConsent() { calls++; return false; } };
      const valid = f.reportValidationErrors();
      return { valid, calls, formError: f.formError, scrolled: window.scrolled || null };
    }, kind);
    expect(result).toEqual(kind === 'pickup'
      ? { valid: false, calls: 1, formError: 'Vul de gemarkeerde velden in', scrolled: { behavior: 'smooth', block: 'center' } }
      : { valid: true, calls: 0, formError: '', scrolled: null });
  });
}

test('uitverkochte dag krijgt eigen focus zonder algemene veldmelding', async ({ page }) => {
  await boot(page);
  const result = await page.evaluate(() => {
    const f = window.form; let calls = 0;
    f.dagPastNiet = true; f.focusUitverkocht = () => { calls++; };
    return { valid: f.reportValidationErrors(), calls, formError: f.formError };
  });
  expect(result).toEqual({ valid: false, calls: 1, formError: '' });
});

for (const outcome of ['geldig', 'incassotoestemming ontbreekt', 'dag uitverkocht']) {
  test('na e-mailherstel volgt de algemene melding de nieuwe controle: ' + outcome, async ({ page }) => {
    await boot(page);
    const result = await page.evaluate((outcome) => {
      const f = window.form; let dayFocus = 0;
      f.customerEmail = '';
      const firstValid = f.reportValidationErrors(), firstError = f.formError;
      f.customerEmail = 'sam@example.com';
      f.dagPastNiet = outcome === 'dag uitverkocht';
      f.focusUitverkocht = () => { dayFocus++; };
      if (outcome === 'incassotoestemming ontbreekt') f.recurring = { checkConsent: () => false };
      const valid = f.reportValidationErrors();
      return { firstValid, firstError, valid, formError: f.formError, errors: f.errors, dayFocus };
    }, outcome);
    expect(result).toEqual({ firstValid: false, firstError: 'Vul de gemarkeerde velden in',
      valid: outcome === 'geldig', errors: {}, dayFocus: outcome === 'dag uitverkocht' ? 1 : 0,
      formError: outcome === 'incassotoestemming ontbreekt' ? 'Vul de gemarkeerde velden in' : '' });
  });
}

test('herstel van één veld behoudt de melding zolang een ander veld ongeldig is', async ({ page }) => {
  await boot(page);
  const result = await page.evaluate(() => {
    const f = window.form;
    f.customerEmail = ''; f.customerPhone = '';
    f.reportValidationErrors();
    f.customerEmail = 'sam@example.com';
    return { valid: f.reportValidationErrors(), formError: f.formError, errors: f.errors };
  });
  expect(result).toEqual({ valid: false, formError: 'Vul de gemarkeerde velden in',
    errors: { customerPhone: 'Vul je telefoonnummer in' } });
});

test('een uitgestelde foutweergave herleeft niet na een geldige controle', async ({ page }) => {
  await boot(page);
  const result = await page.evaluate(() => {
    const f = window.form, pending = [];
    f.$nextTick = (callback) => pending.push(callback);
    f.customerEmail = ''; f.reportValidationErrors();
    f.customerEmail = 'sam@example.com';
    const valid = f.reportValidationErrors();
    pending.forEach((callback) => callback());
    return { valid, formError: f.formError, scrolled: window.scrolled || null };
  });
  expect(result).toEqual({ valid: true, formError: '', scrolled: null });
});
