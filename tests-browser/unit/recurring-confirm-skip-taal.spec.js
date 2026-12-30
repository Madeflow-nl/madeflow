// Browser-unit-test voor batch 61T013: titel en knoppen van de Sla-over-bevestiging uit
// static/js/webshop/recurring_confirm.js volgen de paginataal; zonder catalogus woordelijk NL.
// `datum_tekst` komt al in de taal van de klant van de server.
//
// Draaien: npx playwright test --config=playwright.unit.config.js tests-browser/unit/recurring-confirm-skip-taal.spec.js

const { test, expect } = require('@playwright/test');

async function zinnen(page, catalogus, dag) {
  await page.goto('/');
  await page.evaluate((c) => {
    if (c) window.django = { gettext: (s) => c[s] || s };
  }, catalogus);
  await page.addScriptTag({ url: '/static/js/webshop/recurring_confirm.js' });
  return page.evaluate((d) => {
    const m = window.recurringConfirmMixin();
    const uit = [];
    for (const data of [
      { soort: 'klaarstaand', datum_tekst: d },
      { soort: 'vast', vast_betaald: true, datum_tekst: d },
      { soort: 'vast', vast_betaald: false, datum_tekst: d },
      { soort: 'run', datum_tekst: d },
    ]) {
      m.skipModal = { data: data };
      uit.push([m.skipTitel(), m.skipKnop(), m.skipTerug()]);
    }
    return uit;
  }, dag);
}

test('NL: titel en knoppen ongewijzigd zonder catalogus', async ({ page }) => {
  expect(await zinnen(page, null, 'vrijdag 08 mei')).toEqual([
    ['Deze levering overslaan?', 'Sla vrijdag 08 mei over', 'Niet overslaan'],
    ['Deze levering is al betaald', 'Sla vrijdag 08 mei over', 'Terug'],
    ['Deze levering ligt al vast', 'Sla vrijdag 08 mei over', 'Terug'],
    ['Vrijdag 08 mei overslaan?', 'Sla vrijdag 08 mei over', 'Niet overslaan'],
  ]);
});

test('met catalogus: hele zinnen in de paginataal, "$&" letterlijk', async ({ page }) => {
  const fr = {
    'Deze levering overslaan?': 'Passer cette livraison ?',
    'Deze levering is al betaald': 'Cette livraison est déjà payée',
    'Deze levering ligt al vast': 'Cette livraison est déjà définitive',
    '%(dag)s overslaan?': 'Passer le %(dag)s ?',
    'Sla %(dag)s over': 'Passer le %(dag)s',
    'Terug': 'Retour',
    'Niet overslaan': 'Ne pas passer',
  };
  expect(await zinnen(page, fr, 'vendredi 8 mai $&')).toEqual([
    ['Passer cette livraison ?', 'Passer le vendredi 8 mai $&', 'Ne pas passer'],
    ['Cette livraison est déjà payée', 'Passer le vendredi 8 mai $&', 'Retour'],
    ['Cette livraison est déjà définitive', 'Passer le vendredi 8 mai $&', 'Retour'],
    ['Passer le vendredi 8 mai $& ?', 'Passer le vendredi 8 mai $&', 'Ne pas passer'],
  ]);
});
