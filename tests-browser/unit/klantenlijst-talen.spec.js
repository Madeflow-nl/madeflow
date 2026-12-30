// Browser-unit-test voor static/js/customers-list.js en static/js/list-controller.js in de
// paginataal (BO06T004 en verder). NL blijft woordelijk gelijk (ook zonder catalogus); een
// andere taal krijgt hele zinnen uit de catalogus. Alpine en createListController zijn stubs.

const { test, expect } = require('@playwright/test');
const { zetLijstOp, lijstAntwoord, stand } = require('../helpers/lijst-sjabloon');

const DE = {
  'Webshop-account actief': 'Onlineshop-Konto aktiv',
  'Webshop-account inactief': 'Onlineshop-Konto inaktiv',
  'Wijkt af van klantgroep: %(velden)s': 'Weicht von der Kundengruppe ab: %(velden)s',
  'Afwijkers (%(aantal)s)': 'Abweichende Kunden (%(aantal)s)',
  'Afwijkers in %(categorie)s (%(aantal)s)': 'Abweichende Kunden in %(categorie)s (%(aantal)s)',
  'Klanten (%(aantal)s)': 'Kunden (%(aantal)s)',
  'Klanten in %(categorie)s (%(aantal)s)': 'Kunden in %(categorie)s (%(aantal)s)',
  'vandaag': 'heute',
  'gisteren': 'gestern',
  'Klant dearchiveren?': 'Kunde dearchivieren?',
  'Klant archiveren?': 'Kunde archivieren?',
  '"%(naam)s" wordt weer zichtbaar in de klantenlijst.': '„%(naam)s“ wird in der Kundenliste wieder angezeigt.',
  '"%(naam)s" wordt verborgen uit de klantenlijst.': '„%(naam)s“ wird in der Kundenliste ausgeblendet.',
  'Dearchiveren': 'Dearchivieren',
  'Archiveren': 'Archivieren',
  'Klant verwijderen?': 'Kunde löschen?',
  'Dit kan niet ongedaan worden.': 'Das kann nicht rückgängig gemacht werden.',
  'Klant verwijderd': 'Kunde gelöscht',
  'Verwijderen mislukt': 'Löschen fehlgeschlagen',
  'Archiveren mislukt': 'Archivieren fehlgeschlagen',
  'Categorie kon niet gewijzigd worden': 'Die Kategorie konnte nicht geändert werden',
  '%(aantal)s resultaten': '%(aantal)s Ergebnisse',
  '%(getoond)s van %(totaal)s': '%(getoond)s von %(totaal)s',
};
const DE_PL = {
  '%(aantal)s bestelling': ['%(aantal)s Bestellung', '%(aantal)s Bestellungen'],
  '%(aantal)s dagen geleden': ['vor %(aantal)s Tag', 'vor %(aantal)s Tagen'],
};

async function boot(page, catalogus, lang) {
  await page.goto('/');
  await page.evaluate(([catalogus, DE_PL, lang]) => {
    document.documentElement.setAttribute('lang', lang);
    if (catalogus) {
      window.django = {
        gettext: (s) => catalogus[s] || s,
        pgettext: (c, s) => (c === 'klant verwijderen' && s === 'Verwijderen' ? 'Löschen' : s),
        ngettext: (een, meer, n) => (DE_PL[een] ? DE_PL[een][n === 1 ? 0 : 1] : (n === 1 ? een : meer)),
      };
    }
    window.createListController = () => ({ items: [], totalCount: 0 });
    window.__bevestig = [];
    window.__meldingen = [];
    window.showConfirm = (o) => { window.__bevestig.push([o.title, o.desc, o.confirmText]); o.onConfirm(); };
    window.showToast = (soort, tekst) => { window.__meldingen.push(tekst); };
    window.loadWeetje = () => Promise.resolve(null);
    window.Alpine = { data: (naam, fn) => { window.__lijst = fn; } };
  }, [catalogus, DE_PL, lang]);
  await page.addScriptTag({ url: '/static/js/customers-list.js' });
  await page.evaluate(() => document.dispatchEvent(new Event('alpine:init')));
}

function teksten(page) {
  return page.evaluate(() => {
    const l = window.__lijst();
    const dagGeleden = (n) => {
      const d = new Date(Date.now() - n * 86400000);
      const p = (x) => String(x).padStart(2, '0');
      return d.getFullYear() + '-' + p(d.getMonth() + 1) + '-' + p(d.getDate());
    };
    l.categories = [{ id: 1, name: 'Retail' }];
    l.totalCount = 3;
    const label = [];
    l.alleenAfwijkend = true;
    label.push(l.deepFilterLabel());
    l.filterCategoryId = 1;
    label.push(l.deepFilterLabel());
    l.alleenAfwijkend = false;
    label.push(l.deepFilterLabel());
    l.filterCategoryId = null;
    label.push(l.deepFilterLabel());
    return {
      label,
      account: [
        l.accountTooltip({ has_account: true, account_is_active: true }),
        l.accountTooltip({ has_account: true, account_is_active: false }),
        l.accountTooltip({ has_account: false }),
      ],
      afwijkt: l.overrideTooltip({ deviating_fields: ['Bezorgmodus', 'Besteltijd'] }),
      bestellingen: [0, 1, 2].map((n) => l.orderCountText(n)),
      laatst: [0, 1, 3].map((n) => l.formatLastOrder(dagGeleden(n))),
      leeg: l.formatLastOrder(''),
    };
  });
}

function acties(page) {
  return page.evaluate(async () => {
    const wacht = () => new Promise((r) => setTimeout(r, 50));
    window.fetch = () => Promise.resolve({ ok: false, status: 500, json: () => Promise.resolve({}) });
    const l = window.__lijst();
    l._csrfToken = () => 'x';
    l.items = [{ id: 1, is_archived: false }, { id: 2, is_archived: true }];
    l.archiveCustomer(1, 'Anna Proef');
    await wacht();
    l.archiveCustomer(2, 'Anna Proef');
    await wacht();
    window.fetch = () => Promise.resolve({ ok: false, status: 500, json: () => Promise.resolve({}) });
    l.deleteCustomer(3);
    await wacht();
    l.setCategory(1, 2);
    await wacht();
    return { bevestig: window.__bevestig, meldingen: window.__meldingen };
  });
}

function datums(page) {
  return page.evaluate(() => {
    const l = window.__lijst();
    return {
      order: l.formatOrderDate('2026-03-05'),
      oud: l.formatLastOrder('2026-01-05'),
      verwacht: (loc) => new Date('2026-03-05T00:00:00').toLocaleDateString(loc, { day: 'numeric', month: 'short' }),
      verwachtOud: (loc) => new Date('2026-01-05T00:00:00').toLocaleDateString(loc, { day: 'numeric', month: 'short' }),
      lang: document.documentElement.getAttribute('lang'),
      nl: new Date('2026-03-05T00:00:00').toLocaleDateString('nl-NL', { day: 'numeric', month: 'short' }),
      de: new Date('2026-03-05T00:00:00').toLocaleDateString('de-DE', { day: 'numeric', month: 'short' }),
    };
  });
}

function telling(page, lang) {
  return page.evaluate(async () => {
    window.showToast = () => {};
    const s = document.createElement('script');
    s.src = '/static/js/list-controller.js';
    document.head.appendChild(s);
    await new Promise((r) => { s.onload = r; });
    const c = window.createListController({ tabs: [{ key: 'alle' }], defaultSort: { key: 'name', order: 'asc' } });
    c.items = [{}, {}];
    c.totalCount = 2;
    const klaar = c.itemCountText();
    c.totalCount = 50;
    return [klaar, c.itemCountText()];
  });
}

test('BO06T004 NL zonder catalogus: teksten woordelijk gelijk', async ({ page }) => {
  await boot(page, null, 'nl');
  const t = await teksten(page);
  expect(t.label).toEqual(['Afwijkers (3)', 'Afwijkers in Retail (3)', 'Klanten in Retail (3)', 'Klanten (3)']);
  expect(t.account).toEqual(['Webshop-account actief', 'Webshop-account inactief', '']);
  expect(t.afwijkt).toBe('Wijkt af van klantgroep: Bezorgmodus, Besteltijd');
  expect(t.bestellingen).toEqual(['0 bestellingen', '1 bestelling', '2 bestellingen']);
  expect(t.laatst).toEqual(['vandaag', 'gisteren', '3 dagen geleden']);
  expect(t.leeg).toBe('—');
  const d = await datums(page);
  expect(d.order).toBe(d.nl);
});

test('BO06T004 DE: hele zinnen uit de catalogus en datums in de paginataal', async ({ page }) => {
  await boot(page, DE, 'de');
  const t = await teksten(page);
  expect(t.label).toEqual(['Abweichende Kunden (3)', 'Abweichende Kunden in Retail (3)', 'Kunden in Retail (3)', 'Kunden (3)']);
  expect(t.account).toEqual(['Onlineshop-Konto aktiv', 'Onlineshop-Konto inaktiv', '']);
  expect(t.afwijkt).toBe('Weicht von der Kundengruppe ab: Bezorgmodus, Besteltijd');
  expect(t.bestellingen).toEqual(['0 Bestellungen', '1 Bestellung', '2 Bestellungen']);
  expect(t.laatst).toEqual(['heute', 'gestern', 'vor 3 Tagen']);
  const d = await datums(page);
  expect(d.order).toBe(d.de);
  expect(d.order).not.toBe(d.nl);
});

test('BO06T004 de teller onder de lijst volgt de paginataal', async ({ page }) => {
  await boot(page, null, 'nl');
  expect(await telling(page)).toEqual(['2 resultaten', '2 van 50']);
  await boot(page, DE, 'de');
  expect(await telling(page)).toEqual(['2 Ergebnisse', '2 von 50']);
});

test('BO06T005 NL zonder catalogus: bevestigingen en meldingen woordelijk gelijk', async ({ page }) => {
  await boot(page, null, 'nl');
  const u = await acties(page);
  expect(u.bevestig).toEqual([
    ['Klant archiveren?', '"Anna Proef" wordt verborgen uit de klantenlijst.', 'Archiveren'],
    ['Klant dearchiveren?', '"Anna Proef" wordt weer zichtbaar in de klantenlijst.', 'Dearchiveren'],
    ['Klant verwijderen?', 'Dit kan niet ongedaan worden.', 'Verwijderen'],
  ]);
  expect(u.meldingen).toEqual(['Archiveren mislukt', 'Archiveren mislukt', 'Verwijderen mislukt', 'Categorie kon niet gewijzigd worden']);
});

test('BO06T005 DE: bevestigingen en meldingen uit de catalogus', async ({ page }) => {
  await boot(page, DE, 'de');
  const u = await acties(page);
  expect(u.bevestig).toEqual([
    ['Kunde archivieren?', '„Anna Proef“ wird in der Kundenliste ausgeblendet.', 'Archivieren'],
    ['Kunde dearchivieren?', '„Anna Proef“ wird in der Kundenliste wieder angezeigt.', 'Dearchivieren'],
    ['Kunde löschen?', 'Das kann nicht rückgängig gemacht werden.', 'Löschen'],
  ]);
  expect(u.meldingen).toEqual(['Archivieren fehlgeschlagen', 'Archivieren fehlgeschlagen', 'Löschen fehlgeschlagen', 'Die Kategorie konnte nicht geändert werden']);
});

// NL-11b: tijdens het ophalen staat er een laadregel, geen lege tabel en geen lege staat.
const KLANTEN = {
  sjabloon: 'customers/customer_list.html',
  partials: 'customers/_partials/',
  script: '/static/js/customers-list.js',
  lijstUrl: '/customers/api/list/',
};
const KLANT = { id: 1, name: 'Anna Proef', price_category_name: 'Retail', order_count: 0, outstanding_amount: '0.00', total_spent: '0.00' };

test('NL-11b Klanten: laadregel tijdens het laden, lege staat pas daarna', async ({ page }) => {
  await zetLijstOp(page, KLANTEN);
  // Eén laadregel in de tabel en één in de mobiele rijen (de css toont er steeds één van).
  expect(await page.locator('.desktop-table tbody tr.cl-laadregel').count()).toBe(1);
  expect(await page.locator('.mobile-rows .cl-laadregel').count()).toBe(1);
  expect(await page.locator('.cl-laadregel').first().innerText()).toBe('Laden...');
  expect(await stand(page, '.cl-laadregel')).toEqual({ laadregels: 2, leeg: false, laadt: true, verzoeken: 1 });
  await lijstAntwoord(page, { items: [], counts: {}, total: 0 });
  expect(await stand(page, '.cl-laadregel')).toEqual({ laadregels: 0, leeg: true, laadt: false, verzoeken: 1 });
});

test('NL-11b Klanten: na het laden is de laadregel weg en staan de klanten er', async ({ page }) => {
  await zetLijstOp(page, KLANTEN);
  await lijstAntwoord(page, { items: [KLANT], counts: { alle: 1 }, total: 1 });
  expect(await stand(page, '.cl-laadregel')).toEqual({ laadregels: 0, leeg: false, laadt: false, verzoeken: 1 });
  expect(await page.locator('.desktop-table tbody tr').count()).toBe(1);
  // Opnieuw ophalen met klanten in beeld: de lijst blijft staan, er komt geen laadregel boven.
  await page.evaluate(() => Alpine.$data(document.querySelector('[x-data]')).fetchItems());
  expect(await stand(page, '.cl-laadregel')).toEqual({ laadregels: 0, leeg: false, laadt: true, verzoeken: 2 });
  expect(await page.locator('.desktop-table tbody tr').count()).toBe(1);
});

// NL-23c: besteed en openstaand in dezelfde notatie als het filter `bedrag` (duizendpunt in nl).
async function bedragen(page, lang) {
  await boot(page, null, lang);
  await page.addScriptTag({ url: '/static/js/backoffice/bedrag.js' });
  return page.evaluate(() => {
    const l = window.__lijst();
    const waarden = ['1128.55', '-1128.55', '12.5', '0.00', '', null];
    return { besteed: waarden.map((v) => l.formatTotalSpent(v)), open: waarden.map((v) => l.formatOutstanding(v)) };
  });
}

test('NL-23c NL: besteed en openstaand met duizendpunt, minteken vooraan, streepje bij nul', async ({ page }) => {
  const t = await bedragen(page, 'nl');
  const verwacht = ['€ 1.128,55', '-€ 1.128,55', '€ 12,50', '\u2014', '\u2014', '\u2014'];
  expect(t.besteed).toEqual(verwacht);
  expect(t.open).toEqual(verwacht);
});

test('NL-23c FR en EN: besteed en openstaand volgen de paginataal', async ({ page }) => {
  expect((await bedragen(page, 'fr')).besteed.slice(0, 2)).toEqual(['1\u00a0128,55\u00a0€', '-1\u00a0128,55\u00a0€']);
  expect((await bedragen(page, 'en')).open.slice(0, 2)).toEqual(['€1,128.55', '-€1,128.55']);
});

test('NL-23c Klanten: de rij in de echte template toont het bedrag van de hulp', async ({ page }) => {
  await zetLijstOp(page, KLANTEN);
  // De testpagina zelf heeft lang="en"; het echte scherm krijgt de taal van de medewerker.
  await page.evaluate(() => document.documentElement.setAttribute('lang', 'nl'));
  await lijstAntwoord(page, { items: [{ ...KLANT, outstanding_amount: '1128.55', total_spent: '23456.70' }], counts: { alle: 1 }, total: 1 });
  expect(await page.locator('.desktop-table tbody tr [x-text^="formatTotalSpent"]').first().textContent()).toBe('€ 23.456,70');
  expect(await page.locator('.desktop-table tbody tr [x-text^="formatOutstanding"]').first().textContent()).toBe('€ 1.128,55');
});
