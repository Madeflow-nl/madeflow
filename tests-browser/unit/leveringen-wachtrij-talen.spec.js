// Browser-unit-test voor de meldingen van het scherm Leveringen controleren in de paginataal (BO16T008, BO16T009):
// static/js/sourcing/pakbon_review.js. NL blijft woordelijk gelijk (ook zonder catalogus); een andere taal
// krijgt hele zinnen uit de catalogus.

const { test, expect } = require('@playwright/test');

const DE = {
  gettext: {
    'Kon de wachtrij niet laden.': 'Die Warteschlange konnte nicht geladen werden.',
    'Netwerkfout - ververs de pagina.': 'Netzwerkfehler - lade die Seite neu.',
    'Koppelen mislukt.': 'Zuordnen fehlgeschlagen.',
    'Netwerkfout bij koppelen.': 'Netzwerkfehler beim Zuordnen.',
    'Aanmaken mislukt.': 'Anlegen fehlgeschlagen.',
    'Netwerkfout bij aanmaken.': 'Netzwerkfehler beim Anlegen.',
    'Opslaan mislukt.': 'Speichern fehlgeschlagen.',
    'Deze regel verwijderen?': 'Diese Zeile löschen?',
    'Verwijderen mislukt.': 'Löschen fehlgeschlagen.',
    'Netwerkfout bij verwijderen.': 'Netzwerkfehler beim Löschen.',
    'Bevestigen mislukt.': 'Bestätigen fehlgeschlagen.',
    'Netwerkfout bij bevestigen.': 'Netzwerkfehler beim Bestätigen.',
    'Pakbon ontvangen - wordt gelezen...': 'Lieferschein empfangen - wird gelesen...',
    'Netwerkfout - probeer opnieuw.': 'Netzwerkfehler - versuche es erneut.',
    'Versturen mislukt.': 'Senden fehlgeschlagen.',
  },
  context: { 'eenheid\u0004stuks': 'Stück' },
};

async function boot(page, catalogus) {
  await page.goto('/');
  await page.evaluate((catalogus) => {
    delete window.django;
    if (catalogus) {
      window.django = {
        gettext: (s) => catalogus.gettext[s] || s,
        pgettext: (c, s) => catalogus.context[c + '\u0004' + s] || s,
      };
    }
  }, catalogus);
  await page.addScriptTag({ url: '/static/js/sourcing/pakbon_review.js' });
}

// Draait de fout- en meldingspaden van het scherm met een nepserver en geeft de teksten terug.
function meldingen(page) {
  return page.evaluate(async () => {
    const uit = {};
    const w = window.pakbonWachtrij('/w', '/a', '/u');
    w.csrf = () => 'x';
    const regel = { id: 1, koppel_url: '/k', nieuw_ingredient_url: '/n', verwijder_url: '/v', ruwe_naam: 'Bloem' };
    const lev = { id: 5, bevestig_url: '/b', regels: [regel] };

    const antwoord = (ok, data) => () => Promise.resolve({ ok, json: () => Promise.resolve(data || {}) });
    const stuk = () => Promise.reject(new Error('uit'));

    window.fetch = antwoord(false);
    await w.load();
    uit.laden = w.errorMsg;
    window.fetch = stuk;
    await w.load();
    uit.ladenNetwerk = w.errorMsg;

    window.fetch = antwoord(false);
    await w.koppel(regel, 3);
    uit.koppel = w.errorMsg;
    window.fetch = stuk;
    await w.koppel(regel, 3);
    uit.koppelNetwerk = w.errorMsg;

    window.fetch = antwoord(false);
    await w.maakIngredient(regel);
    uit.aanmaken = w.nieuwFout;
    window.fetch = stuk;
    await w.maakIngredient(regel);
    uit.aanmakenNetwerk = w.nieuwFout;

    regel.correctie_url = '/c';
    regel.inhoud_url = '/i';
    window.fetch = antwoord(false);
    await w.slaCorrectieOp(regel);
    uit.opslaan = regel._fout;

    let gevraagd = '';
    window.confirm = (tekst) => {
      gevraagd = tekst;
      return true;
    };
    window.fetch = antwoord(false);
    await w.verwijderRegel(lev, regel);
    uit.verwijderVraag = gevraagd;
    uit.verwijder = regel._fout;
    window.fetch = stuk;
    regel._busy = false;
    await w.verwijderRegel(lev, regel);
    uit.verwijderNetwerk = regel._fout;

    window.fetch = antwoord(false);
    await w.bevestig(lev);
    uit.bevestig = w.errorMsg;
    window.fetch = stuk;
    await w.bevestig(lev);
    uit.bevestigNetwerk = w.errorMsg;

    w.selectedFile = new Blob(['x']);
    window.fetch = antwoord(false, {});
    await w.verstuur();
    uit.versturen = w.uploadError;
    w.selectedFile = new Blob(['x']);
    window.fetch = stuk;
    await w.verstuur();
    uit.versturenNetwerk = w.uploadError;
    w.selectedFile = new Blob(['x']);
    window.fetch = (url) =>
      url === '/u'
        ? Promise.resolve({ ok: true, json: () => Promise.resolve({}) })
        : Promise.resolve({ ok: true, json: () => Promise.resolve({ leveringen: [] }) });
    await w.verstuur();
    uit.ontvangen = w.uploadDone;
    uit.eenheid = w.geleverdLabel({ hoeveelheid: '3', eenheid: '', eenheid_is_massa: false });
    return uit;
  });
}

test('BO16T008 NL zonder catalogus: meldingen woordelijk gelijk', async ({ page }) => {
  await boot(page, null);
  expect(await meldingen(page)).toEqual({
    laden: 'Kon de wachtrij niet laden.',
    ladenNetwerk: 'Netwerkfout - ververs de pagina.',
    koppel: 'Koppelen mislukt.',
    koppelNetwerk: 'Netwerkfout bij koppelen.',
    aanmaken: 'Aanmaken mislukt.',
    aanmakenNetwerk: 'Netwerkfout bij aanmaken.',
    opslaan: 'Opslaan mislukt.',
    verwijderVraag: 'Deze regel verwijderen?',
    verwijder: 'Verwijderen mislukt.',
    verwijderNetwerk: 'Netwerkfout bij verwijderen.',
    bevestig: 'Bevestigen mislukt.',
    bevestigNetwerk: 'Netwerkfout bij bevestigen.',
    versturen: 'Versturen mislukt.',
    versturenNetwerk: 'Netwerkfout - probeer opnieuw.',
    ontvangen: 'Pakbon ontvangen - wordt gelezen...',
    eenheid: '3 stuks',
  });
});

test('BO16T008 DE: hele zinnen uit de catalogus', async ({ page }) => {
  await boot(page, DE);
  expect(await meldingen(page)).toEqual({
    laden: 'Die Warteschlange konnte nicht geladen werden.',
    ladenNetwerk: 'Netzwerkfehler - lade die Seite neu.',
    koppel: 'Zuordnen fehlgeschlagen.',
    koppelNetwerk: 'Netzwerkfehler beim Zuordnen.',
    aanmaken: 'Anlegen fehlgeschlagen.',
    aanmakenNetwerk: 'Netzwerkfehler beim Anlegen.',
    opslaan: 'Speichern fehlgeschlagen.',
    verwijderVraag: 'Diese Zeile löschen?',
    verwijder: 'Löschen fehlgeschlagen.',
    verwijderNetwerk: 'Netzwerkfehler beim Löschen.',
    bevestig: 'Bestätigen fehlgeschlagen.',
    bevestigNetwerk: 'Netzwerkfehler beim Bestätigen.',
    versturen: 'Senden fehlgeschlagen.',
    versturenNetwerk: 'Netzwerkfehler - versuche es erneut.',
    ontvangen: 'Lieferschein empfangen - wird gelesen...',
    eenheid: '3 Stück',
  });
});
