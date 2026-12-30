// Browser-unit-test voor de meldingen van het overzicht Leveringen, Levering invoeren en de factuuruploader in de
// paginataal (BO16T025): pakbon_overzicht.js, levering_invoeren.js en factuur.js. NL blijft woordelijk gelijk
// (ook zonder catalogus); een andere taal krijgt hele zinnen uit de catalogus.

const { test, expect } = require('@playwright/test');

const DE = {
  gettext: {
    'Actie mislukt - probeer opnieuw.': 'Aktion fehlgeschlagen - versuche es erneut.',
    'Netwerkfout - probeer opnieuw.': 'Netzwerkfehler - versuche es erneut.',
    'Deze pakbon annuleren? De foto blijft bewaard als bewijs.':
      'Diesen Lieferschein stornieren? Das Foto bleibt als Nachweis erhalten.',
    'De leveranciers konden niet geladen worden.': 'Die Lieferanten konnten nicht geladen werden.',
    'Netwerkfout bij het laden.': 'Netzwerkfehler beim Laden.',
    'Voeg minstens één regel toe.': 'Füge mindestens eine Position hinzu.',
    'Opslaan mislukt.': 'Speichern fehlgeschlagen.',
    'Netwerkfout bij opslaan.': 'Netzwerkfehler beim Speichern.',
    'Versturen mislukt.': 'Senden fehlgeschlagen.',
    'De factuur wordt gelezen. Even geduld, dan verschijnt hij hieronder.':
      'Die Rechnung wird gelesen. Einen Moment Geduld, sie erscheint gleich unten.',
    'Netwerkfout bij versturen.': 'Netzwerkfehler beim Senden.',
  },
};

async function boot(page, catalogus, taal) {
  await page.goto('/');
  await page.evaluate(
    ({ catalogus, taal }) => {
      delete window.django;
      document.documentElement.lang = taal;
      if (catalogus) {
        window.django = { gettext: (s) => catalogus.gettext[s] || s };
      }
    },
    { catalogus, taal },
  );
  for (const bron of ['pakbon_overzicht', 'levering_invoeren', 'factuur']) {
    await page.addScriptTag({ url: `/static/js/sourcing/${bron}.js` });
  }
}

// Draait de fout- en meldingspaden van de drie schermen met een nepserver en geeft de teksten terug.
function meldingen(page) {
  return page.evaluate(async () => {
    const uit = {};
    const antwoord = (ok, data) => () => Promise.resolve({ ok, json: () => Promise.resolve(data || {}) });
    const stuk = () => Promise.reject(new Error('uit'));

    // Overzicht: annuleren en opnieuw lezen via knoppen met data-attributen.
    const meldingen = [];
    window.alert = (tekst) => meldingen.push(tekst);
    let gevraagd = '';
    window.confirm = (tekst) => {
      gevraagd = tekst;
      return false;
    };
    const annuleer = document.createElement('button');
    annuleer.dataset.annuleerUrl = '/a';
    const herlees = document.createElement('button');
    herlees.dataset.herleesUrl = '/h';
    document.body.append(annuleer, herlees);
    annuleer.click();
    uit.annuleerVraag = gevraagd;
    window.fetch = antwoord(false);
    herlees.click();
    await new Promise((klaar) => setTimeout(klaar, 50));
    herlees.disabled = false;
    window.fetch = stuk;
    herlees.click();
    await new Promise((klaar) => setTimeout(klaar, 50));
    uit.overzicht = meldingen.slice();

    // Levering invoeren.
    const lv = window.leveringInvoeren('/o', '/m', '/z', '/l');
    lv.csrf = () => 'x';
    window.fetch = antwoord(false);
    await lv.init();
    uit.invoerLaden = lv.fout;
    window.fetch = stuk;
    await lv.init();
    uit.invoerLadenNetwerk = lv.fout;
    await lv.opslaan();
    uit.invoerLeeg = lv.fout;
    lv.regels = [{ ingredient_id: 1, naam: 'Bloem', hoeveelheid: '1', eenheid: 'kg' }];
    lv.datum = '2026-05-14';
    lv.supplier = { id: 1 };
    window.fetch = antwoord(false);
    await lv.opslaan();
    uit.invoerOpslaan = lv.fout;
    window.fetch = stuk;
    await lv.opslaan();
    uit.invoerOpslaanNetwerk = lv.fout;
    lv.vandaag = '2026-05-14';
    uit.datum = lv.datumLabel('2026-05-14');

    // Factuur uploaden.
    const fc = window.factuurUpload('/u');
    fc.csrf = () => 'x';
    fc.bestand = new Blob(['x']);
    window.fetch = antwoord(false);
    await fc.verstuur();
    uit.factuurFout = fc.fout;
    window.fetch = stuk;
    await fc.verstuur();
    uit.factuurNetwerk = fc.fout;
    window.setTimeout = () => 0;
    window.fetch = antwoord(true);
    await fc.verstuur();
    uit.factuurMelding = fc.melding;
    return uit;
  });
}

test('BO16T025 NL zonder catalogus: meldingen woordelijk gelijk', async ({ page }) => {
  await boot(page, null, 'nl');
  expect(await meldingen(page)).toEqual({
    annuleerVraag: 'Deze pakbon annuleren? De foto blijft bewaard als bewijs.',
    overzicht: ['Actie mislukt - probeer opnieuw.', 'Netwerkfout - probeer opnieuw.'],
    invoerLaden: 'De leveranciers konden niet geladen worden.',
    invoerLadenNetwerk: 'Netwerkfout bij het laden.',
    invoerLeeg: 'Voeg minstens één regel toe.',
    invoerOpslaan: 'Opslaan mislukt.',
    invoerOpslaanNetwerk: 'Netwerkfout bij opslaan.',
    datum: 'do 14 mei',
    factuurFout: 'Versturen mislukt.',
    factuurNetwerk: 'Netwerkfout bij versturen.',
    factuurMelding: 'De factuur wordt gelezen. Even geduld, dan verschijnt hij hieronder.',
  });
});

test('BO16T025 DE: hele zinnen uit de catalogus en datum in de paginataal', async ({ page }) => {
  await boot(page, DE, 'de');
  expect(await meldingen(page)).toEqual({
    annuleerVraag: 'Diesen Lieferschein stornieren? Das Foto bleibt als Nachweis erhalten.',
    overzicht: ['Aktion fehlgeschlagen - versuche es erneut.', 'Netzwerkfehler - versuche es erneut.'],
    invoerLaden: 'Die Lieferanten konnten nicht geladen werden.',
    invoerLadenNetwerk: 'Netzwerkfehler beim Laden.',
    invoerLeeg: 'Füge mindestens eine Position hinzu.',
    invoerOpslaan: 'Speichern fehlgeschlagen.',
    invoerOpslaanNetwerk: 'Netzwerkfehler beim Speichern.',
    datum: 'Do., 14. Mai',
    factuurFout: 'Senden fehlgeschlagen.',
    factuurNetwerk: 'Netzwerkfehler beim Senden.',
    factuurMelding: 'Die Rechnung wird gelesen. Einen Moment Geduld, sie erscheint gleich unten.',
  });
});
