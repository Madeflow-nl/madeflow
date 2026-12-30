// Browser-unit-test voor de verzendacties van de bestellijst in de paginataal (BO04T010):
// static/js/orders-list-verzenden.js. NL blijft woordelijk gelijk (ook zonder catalogus).

const { test, expect } = require('@playwright/test');

const DE = {
  'Er mist een deel van het adres.': 'Ein Teil der Adresse fehlt.',
  'Label en pakbon printen': 'Versandetikett und Lieferschein drucken',
  'Pakbon printen': 'Lieferschein drucken',
  'Ingepakt melden': 'Als verpackt melden',
  'Ja, ingepakt': 'Ja, verpackt',
  'Bestelling als ingepakt melden? De klant krijgt hier geen mail over.': 'Bestellung als verpackt melden? Der Kunde erhält dazu keine E-Mail.',
  '%(aantal)s bestellingen als ingepakt melden? %(mail)s van hen krijgen een mail dat hun bestelling is ingepakt.': '%(aantal)s Bestellungen als verpackt melden? %(mail)s davon erhalten eine E-Mail, dass ihre Bestellung verpackt wurde.',
  'Bezorgd melden': 'Als zugestellt melden',
  'Gelukt.': 'Geschafft.',
  '%(aantal)s bestellingen bijgewerkt.': '%(aantal)s Bestellungen aktualisiert.',
  '%(reden)s (en %(aantal)s meer, zie "!")': '%(reden)s (und %(aantal)s weitere, siehe „!“)',
  'Er ging iets mis': 'Etwas ist schiefgelaufen',
};

async function boot(page, catalogus) {
  await page.goto('/');
  await page.evaluate((catalogus) => {
    if (catalogus) {
      window.django = { gettext: (s) => catalogus[s] || s };
    }
    window.__toasts = [];
    window.__confirms = [];
    window.showToast = (soort, tekst) => window.__toasts.push([soort, tekst]);
    window.showConfirm = (opties) => window.__confirms.push(opties);
  }, catalogus);
  await page.addScriptTag({ url: '/static/js/orders-list-verzenden.js' });
}

function teksten(page) {
  return page.evaluate(() => {
    const c = Object.assign({
      selectedIds: [1, 2],
      verzendMeldingen: {},
      items: [
        { id: 1, verzend: { stap: 'adres', gekoppeld: true, acties: ['ingepakt'], ingepakt_mail: true } },
        { id: 2, verzend: { stap: 'ingepakt', gekoppeld: false, acties: ['ingepakt'], ingepakt_mail: true } },
      ],
      startPolling() {},
    }, window.ordersListVerzenden);
    const uit = {
      adres: c.verzendProbleem(c.items[0]),
      print: [c.printTekst(c.items[0]), c.printTekst(c.items[1])],
    };
    c._start('bezorgd', [1]);
    c._start('ingepakt', [1, 2]);
    c._start('ingepakt', [1]);
    uit.bevestigingen = window.__confirms.map((o) => [o.title, o.desc, o.confirmText]);
    c._verwerkVerzend({});
    c._verwerkVerzend({ gelukt: 1, rijen: { 1: { reden: 'Mislukt A' } } });
    c._verwerkVerzend({ gelukt: 3, rijen: { 1: { reden: 'Mislukt A' }, 2: { reden: 'Mislukt B' } } });
    uit.toasts = window.__toasts.map((t) => t[1]);
    return uit;
  });
}

test('BO04T010 NL zonder catalogus: teksten woordelijk gelijk', async ({ page }) => {
  await boot(page, null);
  const t = await teksten(page);
  expect(t.adres).toBe('Er mist een deel van het adres.');
  expect(t.print).toEqual(['Label en pakbon printen', 'Pakbon printen']);
  expect(t.bevestigingen).toEqual([
    ['Bezorgd melden', 'Bestelling als bezorgd afronden? Zonder koppeling hoor je het niet van PostNL.', 'Ja, bezorgd'],
    ['Ingepakt melden', '2 bestellingen als ingepakt melden? 2 van hen krijgen een mail dat hun bestelling is ingepakt.', 'Ja, ingepakt'],
    ['Ingepakt melden', 'Bestelling als ingepakt melden? De klant krijgt een mail dat de bestelling is ingepakt.', 'Ja, ingepakt'],
  ]);
  expect(t.toasts).toEqual([
    'Er ging iets mis',
    'Gelukt.',
    'Mislukt A',
    '3 bestellingen bijgewerkt.',
    'Mislukt A (en 1 meer, zie "!")',
  ]);
});

test('BO04T010 DE: hele zinnen uit de catalogus', async ({ page }) => {
  await boot(page, DE);
  const t = await teksten(page);
  expect(t.adres).toBe('Ein Teil der Adresse fehlt.');
  expect(t.print).toEqual(['Versandetikett und Lieferschein drucken', 'Lieferschein drucken']);
  expect(t.bevestigingen[0][0]).toBe('Als zugestellt melden');
  expect(t.bevestigingen[1]).toEqual([
    'Als verpackt melden',
    '2 Bestellungen als verpackt melden? 2 davon erhalten eine E-Mail, dass ihre Bestellung verpackt wurde.',
    'Ja, verpackt',
  ]);
  expect(t.toasts).toEqual([
    'Etwas ist schiefgelaufen',
    'Geschafft.',
    'Mislukt A',
    '3 Bestellungen aktualisiert.',
    'Mislukt A (und 1 weitere, siehe „!“)',
  ]);
});
