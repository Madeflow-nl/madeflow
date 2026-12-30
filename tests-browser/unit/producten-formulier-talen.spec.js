// Browser-unit-test voor static/js/products-form.bundle.js (bron: static/js/products-form/) in de
// paginataal (BO05T041 en verder).
//
// NL blijft woordelijk gelijk (ook zonder catalogus); een andere taal krijgt hele zinnen uit de
// catalogus. Weekdagen en datums volgen de paginataal via Intl en zijn in het Nederlands gelijk aan
// de oude vaste lijsten.

const { test, expect } = require('@playwright/test');

const DE = {
  Naam: 'Name',
  'Korte beschrijving': 'Kurzbeschreibung',
  'BTW-categorie': 'MwSt.-Kategorie',
  "Drempel 'bijna op'": 'Schwelle für „fast ausverkauft“',
  'Max. per dag': 'Max. pro Tag',
  'Besteld op maandag vóór %(tijd)s → vroegste datum %(dag)s. Ná %(tijd)s → %(daarna)s.': 'Bestellt am Montag vor %(tijd)s → frühestes Datum %(dag)s. Nach %(tijd)s → %(daarna)s.',
  'Besteld op maandag → vroegste datum %(dag)s (%(aantal)s dagen later).': 'Bestellt am Montag → frühestes Datum %(dag)s (%(aantal)s Tage später).',
  'van %(totaal)s, meer verkocht dan er lag': 'von %(totaal)s, mehr verkauft als vorrätig war',
  'van %(totaal)s nog beschikbaar': 'von %(totaal)s noch verfügbar',
  'Naam is verplicht': 'Name ist erforderlich',
  'Kies een btw-categorie; zonder tarief kan niemand dit bestellen': 'Wähle eine MwSt.-Kategorie; ohne Steuersatz kann niemand dies bestellen',
  'Afbeelding mag maximaal 5 MB zijn': 'Das Bild darf höchstens 5 MB groß sein',
  '%(naam)s (kopie)': '%(naam)s (Kopie)',
  Archiveren: 'Archivieren',
  'Weet je zeker dat je “%(naam)s” wilt archiveren?': 'Möchtest du „%(naam)s“ wirklich archivieren?',
  'Archiveren mislukt': 'Archivieren fehlgeschlagen',
  'Variant naam is verplicht': 'Der Variantenname ist erforderlich',
  'Optie naam is verplicht': 'Der Optionsname ist erforderlich',
  'Sla het product eerst op': 'Speichere das Produkt zuerst',
  'Variant verwijderen': 'Variante löschen',
  'Optie verwijderen': 'Option löschen',
  'Weet je zeker dat je “%(naam)s” wilt verwijderen?': 'Möchtest du „%(naam)s“ wirklich löschen?',
  'Variant verwijderd': 'Variante gelöscht',
  'Optie verwijderd': 'Option gelöscht',
  '%(beschikbaar)s van %(totaal)s nog beschikbaar': '%(beschikbaar)s von %(totaal)s noch verfügbar',
  '%(beschikbaar)s van %(totaal)s, meer verkocht dan er lag': '%(beschikbaar)s von %(totaal)s, mehr verkauft als vorrätig war',
  'Beschikbaar op alle bakdagen': 'An allen Backtagen verfügbar',
  '%(van)s t/m %(tot)s': '%(van)s bis %(tot)s',
  'Geen beschikbaarheid ingesteld': 'Keine Verfügbarkeit festgelegt',
  zojuist: 'gerade eben',
  gisteren: 'gestern',
  Aangemaakt: 'Angelegt',
  Bijgewerkt: 'Aktualisiert',
  '%(sleutel)s gewijzigd': '%(sleutel)s geändert',
  '+%(aantal)s meer': '+%(aantal)s weitere',
  '%(sleutel)s: %(oud)s → %(nieuw)s': '%(sleutel)s: %(oud)s → %(nieuw)s',
};
const DE_PL = {
  '%(aantal)s min geleden': ['vor %(aantal)s Minute', 'vor %(aantal)s Min.'],
  '%(aantal)s uur geleden': ['vor %(aantal)s Stunde', 'vor %(aantal)s Stunden'],
  '%(aantal)s dagen geleden': ['vor %(aantal)s Tag', 'vor %(aantal)s Tagen'],
};
const DE_CTX = { 'definitief verwijderen\u0004Verwijderen': 'Löschen' };

async function boot(page, taal, catalogus) {
  await page.goto('/');
  await page.evaluate(([taal, catalogus, DE_PL, ctx]) => {
    document.documentElement.setAttribute('lang', taal);
    if (catalogus) {
      window.django = {
        gettext: (s) => catalogus[s] || s,
        pgettext: (c, s) => ctx[c + '\u0004' + s] || s,
        ngettext: (een, meer, n) => (DE_PL[een] ? DE_PL[een][n === 1 ? 0 : 1] : n === 1 ? een : meer),
      };
    }
    window.showToast = () => {};
    window.Alpine = { data: (naam, fn) => { window.__form = fn; } };
  }, [taal, catalogus, DE_PL, DE_CTX]);
  await page.addScriptTag({ url: '/static/js/products-form.bundle.js' });
  await page.evaluate(() => document.dispatchEvent(new Event('alpine:init')));
}

// Foutsamenvatting, besteltijdvoorbeeld, voorraadregel en beschikbaarheidsregel.
function toestand(page) {
  return page.evaluate(() => {
    const c = window.__form();
    const nu = Date.now();
    c.errors = { name: ['verplicht'], low_stock_threshold: 'te hoog' };
    c.tenantOrderCutoffDays = 1;
    c.product.min_order_cutoff_days = 3;
    c.tenantCutoffTime = '10:00';
    const metTijd = c.cutoffPreviewText;
    c.tenantCutoffTime = '';
    const zonderTijd = c.cutoffPreviewText;
    c.voorraadTotaal = 5;
    c.voorraadBeschikbaar = 2;
    const naStand = c.voorraadStandSuffix;
    c.voorraadBeschikbaar = -2;
    const meerVerkocht = c.voorraadStandSuffix;
    c.availabilityMode = 'always';
    const altijd = c.availabilityStatusText;
    c.availabilityMode = 'days';
    c.product.available_days = [1, 3];
    c.product.available_from = '2026-03-05';
    c.product.available_until = '2026-12-24';
    const dagen = c.availabilityStatusText;
    c.product.available_days = [];
    c.product.available_from = '';
    c.product.available_until = '';
    const leeg = c.availabilityStatusText;
    return {
      datum: c._formatDutchDate('2026-03-05'),
      wanneer: [
        c._timeAgo(new Date(nu - 10e3).toISOString()),
        c._timeAgo(new Date(nu - 5 * 60e3).toISOString()),
        c._timeAgo(new Date(nu - 3 * 3600e3).toISOString()),
        c._timeAgo(new Date(nu - 30 * 3600e3).toISOString()),
        c._timeAgo(new Date(nu - 5 * 86400e3).toISOString()),
      ],
      logs: [
        c._changelogText({ action: 'created' }),
        c._changelogText({ action: 'updated', changes: {} }),
        c._changelogText({ action: 'updated', changes: { naam: { old: 'A', new: 'B' }, prijs: {}, tags: {} } }),
      ],
      labels: c.errorList.map((e) => e.label),
      metTijd, zonderTijd, naStand, meerVerkocht, altijd, dagen, leeg,
    };
  });
}

test('NL blijft woordelijk gelijk, ook zonder catalogus', async ({ page }) => {
  await boot(page, 'nl', null);
  const t = await toestand(page);
  expect(t.labels).toEqual(['Naam', "Drempel 'bijna op'"]);
  expect(t.metTijd).toBe('Besteld op maandag vóór 10:00 → vroegste datum donderdag. Ná 10:00 → vrijdag.');
  expect(t.zonderTijd).toBe('Besteld op maandag → vroegste datum donderdag (3 dagen later).');
  expect(t.naStand).toBe('van 5 nog beschikbaar');
  expect(t.meerVerkocht).toBe('van 5, meer verkocht dan er lag');
  expect(t.altijd).toBe('Beschikbaar op alle bakdagen');
  expect(t.dagen).toBe('2026-03-05 t/m 2026-12-24 — ma + wo');
  expect(t.leeg).toBe('Geen beschikbaarheid ingesteld');
  expect(t.datum).toBe('5 maart 2026');
  expect(t.wanneer).toEqual(['zojuist', '5 min geleden', '3 uur geleden', 'gisteren', '5 dagen geleden']);
  expect(t.logs).toEqual(['Aangemaakt', 'Bijgewerkt', 'naam: A → B, prijs gewijzigd, +1 meer']);
});

test('DE krijgt hele zinnen uit de catalogus en Duitse dagnamen', async ({ page }) => {
  await boot(page, 'de', DE);
  const t = await toestand(page);
  expect(t.labels).toEqual(['Name', 'Schwelle für „fast ausverkauft“']);
  expect(t.metTijd).toBe('Bestellt am Montag vor 10:00 → frühestes Datum Donnerstag. Nach 10:00 → Freitag.');
  expect(t.zonderTijd).toBe('Bestellt am Montag → frühestes Datum Donnerstag (3 Tage später).');
  expect(t.naStand).toBe('von 5 noch verfügbar');
  expect(t.meerVerkocht).toBe('von 5, mehr verkauft als vorrätig war');
  expect(t.altijd).toBe('An allen Backtagen verfügbar');
  expect(t.dagen).toBe('2026-03-05 bis 2026-12-24 — Mo + Mi');
  expect(t.leeg).toBe('Keine Verfügbarkeit festgelegt');
  expect(t.datum).toBe('5. März 2026');
  expect(t.wanneer).toEqual(['gerade eben', 'vor 5 Min.', 'vor 3 Stunden', 'gestern', 'vor 5 Tagen']);
  expect(t.logs).toEqual(['Angelegt', 'Aktualisiert', 'naam: A → B, prijs geändert, +1 weitere']);
});

// Opslaan, afbeelding en dialogen: veldfouten, toasts en bevestiging.
function acties(page) {
  return page.evaluate(async () => {
    const c = window.__form();
    const uit = { toasts: [], bevestig: null };
    window.showToast = (soort, t) => uit.toasts.push(t);
    window.showConfirm = (o) => { uit.bevestig = [o.title, o.desc, o.confirmText]; o.onConfirm(); };
    c._scrollToError = () => {};
    c._csrfToken = () => 'x';
    c.product.name = '';
    c.save();
    uit.naam = c.errors.name;
    c.product.name = 'Desembrood';
    c.product.vat_category = '';
    c.save();
    uit.btw = c.errors.vat_category;
    c.handleImageUpload({ target: { files: [{ size: 6 * 1024 * 1024 }] } });
    c.openDuplicateDialog();
    uit.kopie = c.duplicateName;
    window.fetch = () => Promise.reject(new Error('netwerk'));
    c.confirmArchive();
    await new Promise((r) => setTimeout(r, 30));
    return uit;
  });
}

test('NL opslaan, afbeelding en dialogen blijven woordelijk gelijk', async ({ page }) => {
  await boot(page, 'nl', null);
  const u = await acties(page);
  expect(u.naam).toBe('Naam is verplicht');
  expect(u.btw).toBe('Kies een btw-categorie; zonder tarief kan niemand dit bestellen');
  expect(u.kopie).toBe('Desembrood (kopie)');
  expect(u.bevestig).toEqual(['Archiveren', 'Weet je zeker dat je “Desembrood” wilt archiveren?', 'Archiveren']);
  expect(u.toasts).toEqual(['Afbeelding mag maximaal 5 MB zijn', 'Archiveren mislukt']);
});

test('DE opslaan, afbeelding en dialogen in de catalogustaal', async ({ page }) => {
  await boot(page, 'de', DE);
  const u = await acties(page);
  expect(u.naam).toBe('Name ist erforderlich');
  expect(u.btw).toBe('Wähle eine MwSt.-Kategorie; ohne Steuersatz kann niemand dies bestellen');
  expect(u.kopie).toBe('Desembrood (Kopie)');
  expect(u.bevestig).toEqual(['Archivieren', 'Möchtest du „Desembrood“ wirklich archivieren?', 'Archivieren']);
  expect(u.toasts).toEqual(['Das Bild darf höchstens 5 MB groß sein', 'Archivieren fehlgeschlagen']);
});

// Varianten en opties: validatie, bevestigingen, toasts en voorraadregel.
function variantenEnOpties(page) {
  return page.evaluate(async () => {
    const c = window.__form();
    const uit = { toasts: [], bevestig: [] };
    window.showToast = (soort, t) => uit.toasts.push(t);
    window.showConfirm = (o) => { uit.bevestig.push([o.title, o.desc, o.confirmText]); o.onConfirm(); };
    c._csrfToken = () => 'x';
    const wacht = () => new Promise((r) => setTimeout(r, 30));
    c.newVariant.variant_name = '';
    c.saveVariant();
    c.newOption.name = '';
    c.saveOption();
    c.product.id = 0;
    c.productId = 0;
    c.newOption.name = 'Gesneden';
    c.saveOption();
    window.fetch = () => Promise.resolve({ ok: true, status: 204, json: () => Promise.resolve({}) });
    c.variants = [{ id: 5, variant_name: 'Groot' }];
    c.confirmDeleteVariant(c.variants[0]); await wacht();
    c.options = [{ id: 9, name: 'Gesneden' }];
    c.confirmDeleteOption(0); await wacht();
    c.editingVariant = { voorraad_beschikbaar: 2, voorraad_totaal: 5 };
    uit.voorraad = [c.variantVoorraadTekst()];
    c.editingVariant = { voorraad_beschikbaar: -2, voorraad_totaal: 5 };
    uit.voorraad.push(c.variantVoorraadTekst());
    return uit;
  });
}

test('NL varianten en opties blijven woordelijk gelijk', async ({ page }) => {
  await boot(page, 'nl', null);
  const u = await variantenEnOpties(page);
  expect(u.bevestig).toEqual([
    ['Variant verwijderen', 'Weet je zeker dat je “Groot” wilt verwijderen?', 'Verwijderen'],
    ['Optie verwijderen', 'Weet je zeker dat je “Gesneden” wilt verwijderen?', 'Verwijderen'],
  ]);
  expect(u.toasts).toEqual(['Variant naam is verplicht', 'Optie naam is verplicht', 'Sla het product eerst op', 'Variant verwijderd', 'Optie verwijderd']);
  expect(u.voorraad).toEqual(['2 van 5 nog beschikbaar', '-2 van 5, meer verkocht dan er lag']);
});

test('DE varianten en opties in de catalogustaal', async ({ page }) => {
  await boot(page, 'de', DE);
  const u = await variantenEnOpties(page);
  expect(u.bevestig).toEqual([
    ['Variante löschen', 'Möchtest du „Groot“ wirklich löschen?', 'Löschen'],
    ['Option löschen', 'Möchtest du „Gesneden“ wirklich löschen?', 'Löschen'],
  ]);
  expect(u.toasts).toEqual(['Der Variantenname ist erforderlich', 'Der Optionsname ist erforderlich', 'Speichere das Produkt zuerst', 'Variante gelöscht', 'Option gelöscht']);
  expect(u.voorraad).toEqual(['2 von 5 noch verfügbar', '-2 von 5, mehr verkauft als vorrätig war']);
});
