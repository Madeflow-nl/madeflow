// Browser-unit-test voor batch 61T010: de meldingen na opslaan in het bewerkpaneel
// (static/js/webshop/recurring_edit.js) volgen de paginataal; zonder catalogus blijft alles
// woordelijk NL. `datum_tekst` en `reden` komen al in de taal van de klant van de server.
//
// Draaien: npx playwright test --config=playwright.unit.config.js tests-browser/unit/recurring-edit-opslaan-taal.spec.js

const { test, expect } = require('@playwright/test');

async function meldingen(page, taal, catalogus) {
  await page.goto('/');
  await page.evaluate(([t, c]) => {
    document.documentElement.setAttribute('lang', t);
    if (c) {
      window.django = {
        gettext: (s) => c[s] || s,
        pgettext: (ctx, s) => c[ctx + '|' + s] || s,
      };
    }
  }, [taal, catalogus]);
  await page.addScriptTag({ url: '/static/js/webshop/calendar-utils.js' });
  await page.addScriptTag({ url: '/static/js/webshop/_add_product_mixin.js' });
  await page.addScriptTag({ url: '/static/js/webshop/recurring_edit.js' });
  return page.evaluate(([dag, reden]) => {
    const e = window.recurringEdit(7, [], false, {
      currentNextRunDate: '2026-10-16', currentLocationId: 10,
      locations: [{ id: 10, name: 'Bakkerij', open_days: [] }],
      currentFrequency: 'weekly', currentWeekdayMask: [], pendingRuns: [],
    });
    return [
      e.saveToast(null),
      e.saveToast({ moved_order: { pickup_date: '2026-10-17' } }),
      e.saveToast({ stuck_order: { pickup_date: '2026-10-09' } }),
      e.vervallenZin(['2026-10-17']),
      e.vervallenZin(['2026-10-17', '2026-10-24', '2026-10-31']),
      e.klaarstaandeToast({ toegepast: true, datum_tekst: dag }),
      e.klaarstaandeToast({ toegepast: false, datum_tekst: dag, reden: reden }, '2026-10-16'),
      e.klaarstaandeToast({ toegepast: false, datum_tekst: dag, reden: reden }, null),
    ];
  }, taal === 'nl' ? ['vrijdag 09 oktober', 'Winkel is op vrijdag 09 oktober dicht of vol']
    : ['Freitag, 9. Oktober', 'Laden $& ist am Freitag, 9. Oktober geschlossen oder voll']);
}

test('NL: meldingen ongewijzigd zonder catalogus', async ({ page }) => {
  expect(await meldingen(page, 'nl', null)).toEqual([
    'Wijzigingen opgeslagen',
    'Opgeslagen. Je bestelling staat nu op Za 17 oktober.',
    'Opgeslagen. Je bestelling van Vr 9 oktober was al in de maak en blijft op die dag.',
    'Je eenmalige aanpassing voor za 17 oktober vervalt, want die dag is geen levering meer.',
    'Je eenmalige aanpassingen voor za 17 oktober, za 24 oktober en za 31 oktober vervallen, want die dagen zijn geen levering meer.',
    'Opgeslagen. Ook je bestelling van vrijdag 09 oktober is aangepast.',
    'Opgeslagen. Je bestelling van vrijdag 09 oktober blijft zoals hij was (Winkel is op vrijdag 09 oktober dicht of vol). Dit geldt vanaf vr 16 oktober.',
    'Opgeslagen. Je bestelling van vrijdag 09 oktober blijft zoals hij was (Winkel is op vrijdag 09 oktober dicht of vol). Dit geldt vanaf de keer erna.',
  ]);
});

test('met catalogus: hele zinnen, opsomming en datum in de paginataal', async ({ page }) => {
  const de = {
    'Wijzigingen opgeslagen': 'Änderungen gespeichert',
    'Opgeslagen. Je bestelling staat nu op %(dag)s.': 'Gespeichert. Deine Bestellung ist jetzt am %(dag)s.',
    'Opgeslagen. Je bestelling van %(dag)s was al in de maak en blijft op die dag.':
      'Gespeichert. Deine Bestellung für %(dag)s war schon in Arbeit und bleibt an diesem Tag.',
    'Je eenmalige aanpassing voor %(dag)s vervalt, want die dag is geen levering meer.':
      'Deine einmalige Änderung für %(dag)s entfällt, weil an diesem Tag keine Lieferung mehr ist.',
    'Je eenmalige aanpassingen voor %(dagen)s vervallen, want die dagen zijn geen levering meer.':
      'Deine einmaligen Änderungen für %(dagen)s entfallen, weil an diesen Tagen keine Lieferung mehr ist.',
    'opsomming|%(reeks)s en %(laatste)s': '%(reeks)s und %(laatste)s',
    'Opgeslagen. Ook je bestelling van %(dag)s is aangepast.': 'Gespeichert. Auch deine Bestellung für %(dag)s wurde angepasst.',
    'Opgeslagen. Je bestelling van %(dag)s blijft zoals hij was (%(reden)s). Dit geldt vanaf %(vanaf)s.':
      'Gespeichert. Deine Bestellung für %(dag)s bleibt, wie sie war (%(reden)s). Das gilt ab %(vanaf)s.',
    'Opgeslagen. Je bestelling van %(dag)s blijft zoals hij was (%(reden)s). Dit geldt vanaf de keer erna.':
      'Gespeichert. Deine Bestellung für %(dag)s bleibt, wie sie war (%(reden)s). Das gilt ab dem nächsten Mal.',
  };
  const uit = await meldingen(page, 'de', de);
  expect(uit[0]).toBe('Änderungen gespeichert');
  expect(uit[1]).toBe('Gespeichert. Deine Bestellung ist jetzt am Sa., 17. Oktober.');
  expect(uit[2]).toBe('Gespeichert. Deine Bestellung für Fr., 9. Oktober war schon in Arbeit und bleibt an diesem Tag.');
  expect(uit[3]).toBe('Deine einmalige Änderung für Sa., 17. Oktober entfällt, weil an diesem Tag keine Lieferung mehr ist.');
  expect(uit[4]).toBe('Deine einmaligen Änderungen für Sa., 17. Oktober, Sa., 24. Oktober und Sa., 31. Oktober entfallen, weil an diesen Tagen keine Lieferung mehr ist.');
  expect(uit[5]).toBe('Gespeichert. Auch deine Bestellung für Freitag, 9. Oktober wurde angepasst.');
  // "$&" uit de reden blijft letterlijk (vervangfunctie).
  expect(uit[6]).toBe('Gespeichert. Deine Bestellung für Freitag, 9. Oktober bleibt, wie sie war (Laden $& ist am Freitag, 9. Oktober geschlossen oder voll). Das gilt ab Fr., 16. Oktober.');
  expect(uit[7]).toBe('Gespeichert. Deine Bestellung für Freitag, 9. Oktober bleibt, wie sie war (Laden $& ist am Freitag, 9. Oktober geschlossen oder voll). Das gilt ab dem nächsten Mal.');
});
