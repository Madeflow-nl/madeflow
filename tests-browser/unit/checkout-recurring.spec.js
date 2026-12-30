const { test, expect } = require('@playwright/test');

async function loadHelper(page) {
  await page.goto('/');
  await page.addScriptTag({ url: '/static/js/webshop/checkout-recurring.js' });
}

test('bouwt geneste checkoutinput zonder klant- of order-id', async ({ page }) => {
  await loadHelper(page);
  const payload = await page.evaluate(() => {
    const state = window.CheckoutRecurring.createState({ canStart: true, customerId: 42 });
    state.toggle('2026-09-01');
    state.frequency = 'biweekly';
    state.startDate = '2026-09-15';
    return state.buildIntentPayload();
  });

  expect(payload).toEqual({
    frequency: 'biweekly',
    weekday_mask: [],
    interval_days: null,
    start_date: '2026-09-15',
    payment_method: '',
  });
});

test('formatteert de productopsomming voor het uitlegblok', async ({ page }) => {
  await loadHelper(page);
  const text = await page.evaluate(() => window.CheckoutRecurring.itemsText([
    { quantity: 2, name: 'Desembrood' },
    { quantity: 1, name: 'Krentenbol' },
  ]));

  expect(text).toBe('2x Desembrood en 1x Krentenbol.');
});

test('neemt als eerste herhaaldatum de afhaaldatum plus zeven dagen', async ({ page }) => {
  await loadHelper(page);
  const startDate = await page.evaluate(() => {
    const state = window.CheckoutRecurring.createState({ canStart: true, customerId: 42 });
    state.toggle('2026-09-12');
    return state.startDate;
  });

  expect(startDate).toBe('2026-09-19');
});

test('schuift de automatische startdatum mee met een andere afhaaldatum', async ({ page }) => {
  await loadHelper(page);
  const startDate = await page.evaluate(() => {
    const state = window.CheckoutRecurring.createState({ canStart: true, customerId: 42 });
    state.toggle('2026-09-12');
    state.syncOrderDate('2026-09-20');
    return state.startDate;
  });

  expect(startDate).toBe('2026-09-27');
});

test('bewaart een handmatig gekozen startdatum bij een andere afhaaldatum', async ({ page }) => {
  await loadHelper(page);
  const startDate = await page.evaluate(() => {
    const state = window.CheckoutRecurring.createState({ canStart: true, customerId: 42 });
    state.toggle('2026-09-12');
    state.startDate = '2026-10-01';
    state.markStartDateEdited();
    state.syncOrderDate('2026-09-20');
    return state.startDate;
  });

  expect(startDate).toBe('2026-10-01');
});

test('biedt geen client-side scheduletransport of herstelstatus meer aan', async ({ page }) => {
  await loadHelper(page);
  const result = await page.evaluate(() => {
    let calls = 0;
    window.fetch = () => {
      calls += 1;
      return Promise.resolve({ status: 500 });
    };
    const state = window.CheckoutRecurring.createState({
      canStart: true,
      customerId: 42,
      allowsOnAccount: true,
      directDebitAvailable: false,
    });
    state.toggle('2026-09-01');
    state.startDate = '2026-09-08';
    const payload = state.buildIntentPayload();
    return {
      payload,
      calls,
      startBeforeRedirect: typeof window.CheckoutRecurring.startBeforeRedirect,
      confirmationState: typeof window.CheckoutRecurring.createConfirmationState,
      attempt: sessionStorage.getItem('checkout_recurring_attempt'),
    };
  });

  expect(result.payload.start_date).toBe('2026-09-08');
  expect(result.calls).toBe(0);
  expect(result.startBeforeRedirect).toBe('undefined');
  expect(result.confirmationState).toBe('undefined');
  expect(result.attempt).toBe(null);
});

// Eenmalig / vaste bestelling als radiogroep (13 sep 2026). De keuze stuurt
// uitsluitend `checked` via de bestaande toggle; toelating (enabled, available,
// customerId) blijft ongemoeid, en de actieve keuze nogmaals kiezen doet niets.
test('choose zet een vaste bestelling aan en is idempotent', async ({ page }) => {
  await loadHelper(page);
  const r = await page.evaluate(() => {
    const state = window.CheckoutRecurring.createState({ canStart: true, customerId: 42 });
    const before = { enabled: state.enabled, available: state.available, customerId: state.customerId };
    const standaard = state.checked;
    state.choose(true, '2026-09-12');
    const naEerste = { checked: state.checked, startDate: state.startDate };
    state.choose(true, '2026-09-12');
    const naTweede = state.checked;
    const after = { enabled: state.enabled, available: state.available, customerId: state.customerId };
    return { standaard, naEerste, naTweede, before, after };
  });
  expect(r.standaard).toBe(false);
  expect(r.naEerste).toEqual({ checked: true, startDate: '2026-09-19' });
  expect(r.naTweede).toBe(true);
  expect(r.after).toEqual(r.before);
});

test('terug naar eenmalig levert geen herhaalintentie', async ({ page }) => {
  await loadHelper(page);
  const r = await page.evaluate(() => {
    const state = window.CheckoutRecurring.createState({ canStart: true, customerId: 42 });
    state.choose(true, '2026-09-12');
    state.choose(false, '2026-09-12');
    const eerst = state.buildIntentPayload();
    state.choose(false, '2026-09-12');
    return { payload: eerst, checked: state.checked };
  });
  expect(r.payload).toBe(null);
  expect(r.checked).toBe(false);
});

test('handmatige startdatum blijft staan bij opnieuw aanzetten', async ({ page }) => {
  await loadHelper(page);
  const startDate = await page.evaluate(() => {
    const state = window.CheckoutRecurring.createState({ canStart: true, customerId: 42 });
    state.choose(true, '2026-09-12');
    state.startDate = '2026-10-01';
    state.markStartDateEdited();
    state.choose(false, '2026-09-12');
    state.choose(true, '2026-09-12');
    return state.startDate;
  });
  expect(startDate).toBe('2026-10-01');
});

test('stuurt de incasso-toestemming alleen mee bij incasso', async ({ page }) => {
  await loadHelper(page);
  const payloads = await page.evaluate(() => {
    const perKeer = window.CheckoutRecurring.createState({ canStart: true, customerId: 42, allowsOnAccount: true, directDebitAvailable: true });
    perKeer.toggle('2026-09-01');
    const incasso = window.CheckoutRecurring.createState({ canStart: true, customerId: 42, directDebitAvailable: true });
    incasso.toggle('2026-09-01');
    const zonderVinkje = incasso.buildIntentPayload();
    incasso.setConsent(true);
    return { perKeer: perKeer.buildIntentPayload(), zonderVinkje: zonderVinkje, metVinkje: incasso.buildIntentPayload() };
  });

  expect('direct_debit_consent' in payloads.perKeer).toBe(false);
  expect(payloads.zonderVinkje.direct_debit_consent).toBe(false);
  expect(payloads.metVinkje.payment_method).toBe('direct_debit');
  expect(payloads.metVinkje.direct_debit_consent).toBe(true);
});

test('houdt de checkout tegen zonder vinkje en zet de melding bij het vinkje', async ({ page }) => {
  await loadHelper(page);
  const result = await page.evaluate(() => {
    const state = window.CheckoutRecurring.createState({ canStart: true, customerId: 42, directDebitAvailable: true });
    state.toggle('2026-09-01');
    const zonder = state.checkConsent();
    const melding = state.consentError;
    state.setConsent(true);
    return { zonder: zonder, melding: melding, met: state.checkConsent(), naVinkje: state.consentError };
  });

  expect(result.zonder).toBe(false);
  expect(result.melding).toBe('Vink dit aan om je vaste bestelling te starten.');
  expect(result.met).toBe(true);
  expect(result.naVinkje).toBe('');
});

test('zet de melding zonder vinkje in de paginataal (61T031)', async ({ page }) => {
  await loadHelper(page);
  const melding = await page.evaluate(() => {
    window.django = {
      gettext: (s) => (s === 'Vink dit aan om je vaste bestelling te starten.' ? 'Tick this box to start your recurring order.' : s),
    };
    const state = window.CheckoutRecurring.createState({ canStart: true, customerId: 42, directDebitAvailable: true });
    state.toggle('2026-09-01');
    state.checkConsent();
    return state.consentError;
  });

  expect(melding).toBe('Tick this box to start your recurring order.');
});

test('vraagt geen vinkje bij eenmalig of per keer betalen', async ({ page }) => {
  await loadHelper(page);
  const result = await page.evaluate(() => {
    const eenmalig = window.CheckoutRecurring.createState({ canStart: true, customerId: 42, directDebitAvailable: true });
    const perKeer = window.CheckoutRecurring.createState({ canStart: true, customerId: 42, allowsOnAccount: true, directDebitAvailable: true });
    perKeer.toggle('2026-09-01');
    return { eenmalig: eenmalig.checkConsent(), perKeer: perKeer.checkConsent() };
  });

  expect(result).toEqual({ eenmalig: true, perKeer: true });
});

test('zet het vinkje nooit vanzelf aan, ook niet na opnieuw kiezen', async ({ page }) => {
  await loadHelper(page);
  const consent = await page.evaluate(() => {
    const state = window.CheckoutRecurring.createState({ canStart: true, customerId: 42, directDebitAvailable: true });
    const bijLaden = state.consent;
    state.choose(true, '2026-09-01');
    state.setConsent(true);
    state.choose(false, '2026-09-01');
    state.choose(true, '2026-09-01');
    return { bijLaden: bijLaden, naOpnieuwKiezen: state.consent };
  });

  expect(consent).toEqual({ bijLaden: false, naOpnieuwKiezen: false });
});

test('biedt een gast de keuze alleen met incasso en activatievlag', async ({ page }) => {
  await loadHelper(page);
  const result = await page.evaluate(() => {
    const gast = window.CheckoutRecurring.createState({ canStart: true, customerId: null, requiresActivation: true, directDebitAvailable: true, allowsOnAccount: true });
    const zonderPoort = window.CheckoutRecurring.createState({ canStart: true, customerId: null, requiresActivation: true, directDebitAvailable: false });
    const zonderVlag = window.CheckoutRecurring.createState({ canStart: true, customerId: null, directDebitAvailable: true });
    gast.choose(true, '2026-09-01');
    return {
      gast: gast.available,
      betaalwijze: gast.paymentMethod,
      opRekening: gast.allowsOnAccount,
      zonderPoort: zonderPoort.available,
      zonderVlag: zonderVlag.available,
    };
  });

  expect(result).toEqual({ gast: true, betaalwijze: 'direct_debit', opRekening: false, zonderPoort: false, zonderVlag: false });
});

test('bouwt een relatieve inloglink die dag, locatie en ritme terugbrengt', async ({ page }) => {
  await loadHelper(page);
  const url = await page.evaluate(() => window.CheckoutRecurring.loginUrl('2026-09-20', 7, 'biweekly'));

  expect(url.startsWith('/account/login/?next=')).toBe(true);
  const next = decodeURIComponent(url.split('next=')[1]);
  expect(next).toBe('/bestellen/?date=2026-09-20&location=7&ritme=biweekly');
});

test('valt terug op elke week bij een onbekend ritme in de inloglink', async ({ page }) => {
  await loadHelper(page);
  const url = await page.evaluate(() => window.CheckoutRecurring.loginUrl('2026-09-20', null, 'javascript:alert(1)'));

  expect(decodeURIComponent(url.split('next=')[1])).toBe('/bestellen/?date=2026-09-20&ritme=weekly');
});

test('zet na inloggen de vaste bestelling terug met het ritme uit de URL', async ({ page }) => {
  await loadHelper(page);
  const result = await page.evaluate(() => {
    const state = window.CheckoutRecurring.createState({ canStart: true, customerId: 42, allowsOnAccount: true, directDebitAvailable: true });
    const ok = state.applyRhythmFromUrl('monthly', '2026-09-20');
    const onzin = window.CheckoutRecurring.createState({ canStart: true, customerId: 42 });
    return { ok: ok, checked: state.checked, frequency: state.frequency, startDate: state.startDate, onzin: onzin.applyRhythmFromUrl('elke-dag', '2026-09-20') };
  });

  expect(result).toEqual({ ok: true, checked: true, frequency: 'monthly', startDate: '2026-09-27', onzin: false });
});

test('kent een gast nooit een bestaande machtiging toe', async ({ page }) => {
  await loadHelper(page);
  const result = await page.evaluate(() => ({
    ingelogd: window.CheckoutRecurring.createState({ canStart: true, customerId: 42, hasValidMandate: true }).hasValidMandate,
    gast: window.CheckoutRecurring.createState({ canStart: true, requiresActivation: true, hasValidMandate: true, directDebitAvailable: true }).hasValidMandate,
  }));

  expect(result).toEqual({ ingelogd: true, gast: false });
});

test('kent een gast nooit een wachtende bakkersaanvraag toe', async ({ page }) => {
  await loadHelper(page);
  const result = await page.evaluate(() => ({
    ingelogd: window.CheckoutRecurring.createState({ canStart: true, customerId: 42, hasPendingMandate: true }).hasPendingMandate,
    gast: window.CheckoutRecurring.createState({ canStart: true, requiresActivation: true, hasPendingMandate: true, directDebitAvailable: true }).hasPendingMandate,
  }));

  expect(result).toEqual({ ingelogd: true, gast: false });
});
