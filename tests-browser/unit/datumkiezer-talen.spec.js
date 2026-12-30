// Browser-unit-test voor batch 49T001: de datumbalk op de productpagina in de paginataal
// (static/js/webshop/date-picker.js, calendar-utils.js, products/_date_bar.html).
//
// NL blijft woordelijk gelijk (ook zonder catalogus); een andere paginataal krijgt hele
// zinnen uit de catalogus met datum, maand en dagen in die taal. Productnamen blijven letterlijk.
//
// Draaien: npx playwright test --config=playwright.unit.config.js tests-browser/unit/datumkiezer-talen.spec.js

const { test, expect } = require('@playwright/test');

const ZATERDAG = '2026-10-10';

const FR = {
  'Kies een datum voor beschikbaarheid': 'Choisissez une date pour voir la disponibilité',
  'Je bestelt voor %(datum)s': 'Vous commandez pour le %(datum)s',
  'Afhalen bij %(naam)s': 'Retrait chez %(naam)s',
  'Deze producten kunnen niet op dezelfde dag worden afgehaald. Plaats ze als aparte bestellingen of haal een product weg.':
    'Ces produits ne peuvent pas être retirés le même jour. Passez des commandes séparées ou retirez un produit.',
  '%(naam)s is alleen te bestellen op %(dagen)s.': '%(naam)s n’est disponible que le %(dagen)s.',
  'Verwijder dit product uit je mandje indien je op een andere dag wil bestellen.':
    'Retirez ce produit de votre panier si vous souhaitez commander un autre jour.',
};

async function boot(page, taal, catalogus) {
  await page.route('**/api/pickup-locations/**', (r) => r.fulfill({ json: [{ id: 5, name: 'Winkel' }] }));
  await page.route('**/api/checkout-config/**', (r) => r.fulfill({ json: {} }));
  await page.route('**/api/available-dates/**', (r) => r.fulfill({ json: {
    available_dates: [{ date: ZATERDAG }], closed_dates: [],
  } }));
  await page.goto('/');
  await page.evaluate(([taal, catalogus]) => {
    localStorage.clear();
    document.documentElement.setAttribute('lang', taal);
    if (catalogus) {
      window.django = {
        gettext: (s) => catalogus[s] || s,
        pgettext: (c, s) => (c === 'dagen' && s === 'en' ? 'et' : s),
      };
    }
    document.body.innerHTML = '<div id="bar" x-data="datePicker()"></div>';
  }, [taal, catalogus]);
  for (const src of ['calendar-utils.js', 'cart-availability.js', 'date-picker.js']) {
    await page.addScriptTag({ url: '/static/js/webshop/' + src });
  }
  await page.addScriptTag({ url: '/static/vendor/alpinejs-3.14.8.min.js' });
  await page.evaluate(() => { try { if (window.Alpine) Alpine.start(); } catch (e) { /* al gestart */ } });
  await page.waitForFunction(() => window.Alpine && Alpine.$data(document.querySelector('#bar')).availableDates.length > 0);
}

function lees(page) {
  return page.evaluate(() => {
    const c = Alpine.$data(document.querySelector('#bar'));
    c.selectedDate = '';
    const leeg = c.barLabel;
    c.selectedDate = '2026-10-10';
    c.selectedLocation = '5';
    c._cutoffDateStr = '';
    c.isUrgent = false;
    const gekozen = c.barLabel;
    c.calMonth = 9; c.calYear = 2026;
    c.cartConflict = false;
    c.productBlocks = [{ date: '2026-10-09' }];
    c.cartProducts = [{ name: 'Pain aux céréales', available_days: [6] }];
    return {
      leeg, gekozen, titel: c.calTitle, banner: c.conflictBannerText,
      beperking: c.cartRestrictions.map((r) => r.tekst), hint: c.cartRemoveHint,
    };
  });
}

test('NL blijft woordelijk gelijk, ook zonder catalogus', async ({ page }) => {
  await boot(page, 'nl', null);
  expect(await lees(page)).toEqual({
    leeg: 'Kies een datum voor beschikbaarheid',
    gekozen: 'Je bestelt voor Za 10 oktober · Afhalen bij Winkel',
    titel: 'oktober 2026',
    banner: 'Deze producten kunnen niet op dezelfde dag worden afgehaald. Plaats ze als aparte bestellingen of haal een product weg.',
    beperking: ['Pain aux céréales is alleen te bestellen op zaterdag.'],
    hint: 'Verwijder dit product uit je mandje indien je op een andere dag wil bestellen.',
  });
});

test('Frans: hele zinnen met datum, maand en dag in de paginataal', async ({ page }) => {
  await boot(page, 'fr', FR);
  const uit = await lees(page);
  expect(uit.leeg).toBe('Choisissez une date pour voir la disponibilité');
  expect(uit.gekozen).toBe('Vous commandez pour le sam. 10 octobre · Retrait chez Winkel');
  expect(uit.titel).toBe('Octobre 2026');
  expect(uit.banner).toContain('Ces produits ne peuvent pas');
  expect(uit.beperking).toEqual(['Pain aux céréales n’est disponible que le samedi.']);
  expect(uit.hint).toBe('Retirez ce produit de votre panier si vous souhaitez commander un autre jour.');
});

// Datumbalk 20 dec 2026: een deadline verder weg staat niet meer in de balk ("Bestel voor
// wo 23 dec 18:00" las als tweede datum), alleen de eerste zin. De laatste vier uur blijft
// "Nog tot 18:00 te bestellen" wel staan.
test('Deadline verder weg: alleen de eerste zin; laatste vier uur wel de waarschuwing', async ({ page }) => {
  await boot(page, 'nl', null);
  const uit = await page.evaluate(() => {
    const c = Alpine.$data(document.querySelector('#bar'));
    c.selectedDate = '2026-10-10';
    c.selectedLocation = '5';
    c._orderCutoffDays = 2;
    c._cutoffTime = '18:00:00';
    c._cutoffDateStr = '2099-04-07';
    c.isUrgent = false;
    const ver = c.barLabel;
    c.isUrgent = true;
    const dichtbij = c.barLabel;
    return { ver, dichtbij };
  });
  expect(uit.ver).toBe('Je bestelt voor Za 10 oktober');
  expect(uit.dichtbij).toBe('Je bestelt voor Za 10 oktober · Nog tot 18:00 te bestellen');
});
