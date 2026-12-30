// Browser-unit-test voor batch 61T009: de datumhint, de datumknop en de meldingen van het
// bewerkpaneel (static/js/webshop/recurring_edit.js) volgen de paginataal; zonder catalogus
// blijft alles woordelijk NL.
//
// Draaien: npx playwright test --config=playwright.unit.config.js tests-browser/unit/recurring-edit-taal.spec.js

const { test, expect } = require('@playwright/test');

async function zinnen(page, taal, catalogus) {
  await page.goto('/');
  await page.evaluate(([t, c]) => {
    document.documentElement.setAttribute('lang', t);
    if (c) window.django = { gettext: (s) => c[s] || s };
  }, [taal, catalogus]);
  await page.addScriptTag({ url: '/static/js/webshop/calendar-utils.js' });
  await page.addScriptTag({ url: '/static/js/webshop/_add_product_mixin.js' });
  await page.addScriptTag({ url: '/static/js/webshop/recurring_edit.js' });
  return page.evaluate(async () => {
    const e = window.recurringEdit(7, [], false, {
      currentNextRunDate: '2026-10-16', currentLocationId: 10,
      locations: [{ id: 10, name: 'Bakkerij', open_days: [] }],
      currentFrequency: 'weekly', currentWeekdayMask: [],
      pendingRuns: [{ run_date: '2026-10-09', order_number: 'KRS-1', movable: true }],
    });
    const uit = [];
    e.selectedDate = '';
    uit.push(e.dateHint());
    e.selectedDate = '2026-10-10';
    uit.push(e.selectedDateLabel());
    uit.push(e.dateHint());
    e.pendingRuns[0].movable = false;
    uit.push(e.dateHint());
    e.selectedDate = '2026-10-09';
    uit.push(e.dateHint());
    e.selectedDate = '2026-10-23';
    uit.push(e.dateHint());
    e.selectedFrequency = 'biweekly';
    uit.push(e.dateHint());
    uit.push(await window._recFormatError({ status: 502, text: () => Promise.resolve('<html>') }));
    return uit;
  });
}

test('NL: zinnen ongewijzigd zonder catalogus', async ({ page }) => {
  expect(await zinnen(page, 'nl', null)).toEqual([
    'Kies een geldige dag',
    'Za 10 oktober',
    'Je bestelling van Vr 9 oktober verhuist mee naar Za 10 oktober. Vanaf nu is zaterdag je vaste dag.',
    'Je bestelling van Vr 9 oktober staat al in de bakkerij en blijft op die dag. Vanaf de keer erna is zaterdag je vaste dag.',
    'Je bestelling van Vr 9 oktober staat al klaar op deze dag. Vanaf nu is vrijdag je vaste dag.',
    'Geldt vanaf Vr 23 oktober',
    'Je nieuwe ritme begint op Vr 23 oktober. Een bestelling die al klaarstaat blijft gewoon staan.',
    'Server-fout (status 502).',
  ]);
});

test('met catalogus: hele zinnen, datum en weekdag in de paginataal', async ({ page }) => {
  const de = {
    'Kies een geldige dag': 'Wähle einen gültigen Tag',
    'Je bestelling van %(oud)s verhuist mee naar %(nieuw)s. Vanaf nu is %(dag)s je vaste dag.':
      'Deine Bestellung für %(oud)s zieht mit auf %(nieuw)s um. Ab jetzt ist %(dag)s dein fester Tag.',
    'Je bestelling van %(oud)s staat al in de bakkerij en blijft op die dag. Vanaf de keer erna is %(dag)s je vaste dag.':
      'Deine Bestellung für %(oud)s ist schon in der Bäckerei und bleibt an diesem Tag. Ab dem nächsten Mal ist %(dag)s dein fester Tag.',
    'Je bestelling van %(oud)s staat al klaar op deze dag. Vanaf nu is %(dag)s je vaste dag.':
      'Deine Bestellung für %(oud)s ist schon für diesen Tag angelegt. Ab jetzt ist %(dag)s dein fester Tag.',
    'Geldt vanaf %(datum)s': 'Gilt ab %(datum)s',
    'Je nieuwe ritme begint op %(datum)s. Een bestelling die al klaarstaat blijft gewoon staan.':
      'Dein neuer Rhythmus beginnt am %(datum)s. Eine Bestellung, die schon angelegt ist, bleibt bestehen.',
    'Server-fout (status %(status)s).': 'Serverfehler (Status %(status)s).',
  };
  expect(await zinnen(page, 'de', de)).toEqual([
    'Wähle einen gültigen Tag',
    'Sa., 10. Oktober',
    'Deine Bestellung für Fr., 9. Oktober zieht mit auf Sa., 10. Oktober um. Ab jetzt ist Samstag dein fester Tag.',
    'Deine Bestellung für Fr., 9. Oktober ist schon in der Bäckerei und bleibt an diesem Tag. Ab dem nächsten Mal ist Samstag dein fester Tag.',
    'Deine Bestellung für Fr., 9. Oktober ist schon für diesen Tag angelegt. Ab jetzt ist Freitag dein fester Tag.',
    'Gilt ab Fr., 23. Oktober',
    'Dein neuer Rhythmus beginnt am Fr., 23. Oktober. Eine Bestellung, die schon angelegt ist, bleibt bestehen.',
    'Serverfehler (Status 502).',
  ]);
});
