// Browser-unit-test voor batch 61T012: de pauzeknop en de ook-niet-zin uit
// static/js/webshop/recurring_confirm.js volgen de paginataal; zonder catalogus woordelijk NL.
// De dagen komen al in de taal van de klant van de server.
//
// Draaien: npx playwright test --config=playwright.unit.config.js tests-browser/unit/recurring-confirm-pauze-taal.spec.js

const { test, expect } = require('@playwright/test');

async function zinnen(page, catalogus, dagen) {
  await page.goto('/');
  await page.evaluate((c) => {
    if (c) {
      window.django = {
        gettext: (s) => c[s] || s,
        ngettext: (een, meer, n) => (c[n === 1 ? een : meer] || (n === 1 ? een : meer)),
      };
    }
  }, catalogus);
  await page.addScriptTag({ url: '/static/js/webshop/recurring_confirm.js' });
  return page.evaluate((d) => {
    const m = window.recurringConfirmMixin();
    const uit = [];
    m.pauseModal = { data: null };
    uit.push(m.pauzeKnop(), m.pauzeOokNiet());
    m.pauseModal = { data: { tot_tekst: d[0], ook_niet: [d[1]] } };
    uit.push(m.pauzeKnop(), m.pauzeOokNiet());
    m.pauseModal.data.ook_niet = [d[1], d[2]];
    uit.push(m.pauzeOokNiet());
    return uit;
  }, dagen);
}

test('NL: zinnen ongewijzigd zonder catalogus', async ({ page }) => {
  expect(await zinnen(page, null, ['woensdag 20 mei', 'vrijdag 15 mei', 'vrijdag 22 mei'])).toEqual([
    'Pauzeer',
    '',
    'Pauzeer tot en met woensdag 20 mei',
    'Ook vrijdag 15 mei komt niet.',
    'Ook vrijdag 15 mei, vrijdag 22 mei komen niet.',
  ]);
});

test('met catalogus: knop en meervoud in de paginataal, "$&" letterlijk', async ({ page }) => {
  const de = {
    'Pauzeer': 'Pausieren',
    'Pauzeer tot en met %(datum)s': 'Pausieren bis einschließlich %(datum)s',
    'Ook %(dagen)s komt niet.': 'Auch %(dagen)s entfällt.',
    'Ook %(dagen)s komen niet.': 'Auch %(dagen)s entfallen.',
  };
  expect(await zinnen(page, de, ['Mittwoch, 20. Mai $&', 'Freitag, 15. Mai', 'Freitag, 22. Mai'])).toEqual([
    'Pausieren',
    '',
    'Pausieren bis einschließlich Mittwoch, 20. Mai $&',
    'Auch Freitag, 15. Mai entfällt.',
    'Auch Freitag, 15. Mai, Freitag, 22. Mai entfallen.',
  ]);
});
