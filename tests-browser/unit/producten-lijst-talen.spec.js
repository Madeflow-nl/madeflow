// Browser-unit-test voor static/js/products-list.bundle.js (bron: static/js/products-list/) in de
// paginataal (BO05T011 en verder).
//
// NL blijft woordelijk gelijk (ook zonder catalogus); een andere taal krijgt hele zinnen uit de
// catalogus. Weekdagen en maanden volgen de paginataal via Intl en zijn in het Nederlands gelijk aan
// de oude vaste lijsten.

const { test, expect } = require('@playwright/test');

const DE = {
  'vanaf %(datum)s': 'ab %(datum)s',
  't/m %(datum)s': 'bis %(datum)s',
  'Daglimiet %(aantal)s': 'Tageslimit %(aantal)s',
  'Weeklimiet %(aantal)s': 'Wochenlimit %(aantal)s',
  'Periode %(van)s t/m %(tot)s: %(aantal)s': 'Zeitraum %(van)s bis %(tot)s: %(aantal)s',
  'Actief - online en aan de balie': 'Aktiv - online und an der Kasse',
  'Alleen kassa - niet in de webshop': 'Nur Kasse - nicht im Onlineshop',
  'Niet te koop - geen enkele prijs te koop': 'Nicht käuflich - kein Preis ist verkäuflich',
  Inactief: 'Inaktiv',
  zojuist: 'gerade eben',
  '“%(naam)s” aangemaakt': '„%(naam)s“ angelegt',
  '%(naam)s geactiveerd': '%(naam)s aktiviert',
  '%(naam)s gedeactiveerd': '%(naam)s deaktiviert',
  'Archiveren': 'Archivieren',
  'Weet je zeker dat je “%(naam)s” wilt archiveren?': 'Möchtest du „%(naam)s“ wirklich archivieren?',
  '%(naam)s gearchiveerd': '%(naam)s archiviert',
  '%(naam)s hersteld': '%(naam)s wiederhergestellt',
  'Dupliceren mislukt': 'Duplizieren fehlgeschlagen',
  Aangemaakt: 'Angelegt',
  '%(aantal)s product(en) archiveren?': '%(aantal)s Produkt(e) archivieren?',
  'Producten gearchiveerd': 'Produkte archiviert',
  'Producten zichtbaar in webshop': 'Produkte im Onlineshop sichtbar',
  '%(naam)s toegevoegd': '%(naam)s hinzugefügt',
  Categorie: 'Kategorie',
  'Product geactiveerd': 'Produkt aktiviert',
  'Product gedeactiveerd': 'Produkt deaktiviert',
  'Voorraad bijhouden aan': 'Bestandsverwaltung an',
  'van %(totaal)s, meer verkocht dan er lag': 'von %(totaal)s, mehr verkauft als vorrätig war',
  'van %(totaal)s nog beschikbaar': 'von %(totaal)s noch verfügbar',
  'Weet je zeker dat je “%(naam)s” wilt verwijderen?': 'Möchtest du „%(naam)s“ wirklich löschen?',
  'Categorie verwijderd': 'Kategorie gelöscht',
  'Categorie heeft producten en kan niet verwijderd worden': 'Die Kategorie enthält Produkte und kann nicht gelöscht werden',
  'Categorie verwijderen': 'Kategorie löschen',
  Bijgewerkt: 'Aktualisiert',
  '%(sleutel)s: %(oud)s → %(nieuw)s': '%(sleutel)s: %(oud)s → %(nieuw)s',
  '%(sleutel)s gewijzigd': '%(sleutel)s geändert',
  '+%(aantal)s meer': '+%(aantal)s weitere',
  gisteren: 'gestern',
  '%(nummer)s van %(totaal)s': '%(nummer)s von %(totaal)s',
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
    window.Alpine = { data: (naam, fn) => { window.__lijst = fn; } };
  }, [taal, catalogus, DE_PL, DE_CTX]);
  await page.addScriptTag({ url: '/static/js/backoffice/bedrag.js' });
  await page.addScriptTag({ url: '/static/js/products-list.bundle.js' });
  await page.evaluate(() => document.dispatchEvent(new Event('alpine:init')));
}

function teksten(page) {
  return page.evaluate(() => {
    const c = window.__lijst();
    Object.defineProperty(c, 'filteredProducts', { get: () => [1, 2, 3, 4, 5] });
    c.qvIndex = 1;
    const nu = Date.now();
    const product = {
      is_active: true,
      kassa_only: false,
      prices: [{ is_available: true }],
      available_days: [1, 3, 7],
      available_from: '2026-03-05',
      available_until: '2026-12-24',
      daily_capacity: 12,
      weekly_capacity: 60,
      period_limits: [{ start_date: '2026-12-01', end_date: '2026-12-31', capacity: 5 }],
      capacity_overrides: [{ date: '2026-12-25', capacity: 0 }],
    };
    return {
      beschikbaar: c._availabilityText(product),
      van: c._availabilityText({ available_from: '2026-03-05' }),
      tot: c._availabilityText({ available_until: '2026-12-24' }),
      limieten: c._capacityTip(product),
      status: [c._statusTip(product), c._statusTip({ is_active: false }), c._statusTip({ is_active: true, prices: [] }), c._statusTip({ is_active: true, kassa_only: true, prices: [{ is_available: true }] })],
      teller: c.qvCounter,
      wanneer: [
        c._timeAgo(new Date(nu - 10e3).toISOString()),
        c._timeAgo(new Date(nu - 5 * 60e3).toISOString()),
        c._timeAgo(new Date(nu - 3 * 3600e3).toISOString()),
        c._timeAgo(new Date(nu - 30 * 3600e3).toISOString()),
        c._timeAgo(new Date(nu - 5 * 86400e3).toISOString()),
      ],
      dag: c._weekdayShort('2026-11-16T12:00:00'),
    };
  });
}

test('NL blijft woordelijk gelijk, ook zonder catalogus', async ({ page }) => {
  await boot(page, 'nl', null);
  const t = await teksten(page);
  expect(t.beschikbaar).toBe('ma wo zo · 5 mrt – 24 dec');
  expect(t.van).toBe('vanaf 5 mrt');
  expect(t.tot).toBe('t/m 24 dec');
  expect(t.limieten).toBe('Daglimiet 12 - Weeklimiet 60 - Periode 1 dec t/m 31 dec: 5 - vr 25 dec: 0');
  expect(t.status).toEqual(['Actief - online en aan de balie', 'Inactief', 'Niet te koop - geen enkele prijs te koop', 'Alleen kassa - niet in de webshop']);
  expect(t.teller).toBe('2 van 5');
  expect(t.wanneer).toEqual(['zojuist', '5 min geleden', '3 uur geleden', 'gisteren', '5 dagen geleden']);
  expect(t.dag).toBe('ma');
});

test('DE krijgt hele zinnen uit de catalogus en Duitse dagen en maanden', async ({ page }) => {
  await boot(page, 'de', DE);
  const t = await teksten(page);
  expect(t.beschikbaar).toBe('Mo Mi So · 5. März – 24. Dez.');
  expect(t.van).toBe('ab 5. März');
  expect(t.tot).toBe('bis 24. Dez.');
  expect(t.limieten).toBe('Tageslimit 12 - Wochenlimit 60 - Zeitraum 1. Dez. bis 31. Dez.: 5 - Fr 25. Dez.: 0');
  expect(t.status).toEqual(['Aktiv - online und an der Kasse', 'Inaktiv', 'Nicht käuflich - kein Preis ist verkäuflich', 'Nur Kasse - nicht im Onlineshop']);
  expect(t.teller).toBe('2 von 5');
  expect(t.wanneer).toEqual(['gerade eben', 'vor 5 Min.', 'vor 3 Stunden', 'gestern', 'vor 5 Tagen']);
  expect(t.dag).toBe('Mo');
});

// Kebabmenu en geschiedenis: toasts, bevestiging en logregels.
function kebab(page) {
  return page.evaluate(async () => {
    const c = window.__lijst();
    const uit = { toasts: [], bevestig: null };
    window.showToast = (soort, t) => uit.toasts.push(t);
    window.showConfirm = (o) => { uit.bevestig = [o.title, o.desc, o.confirmText]; o.onConfirm(); };
    c.closeMenu = () => {};
    c.closeActionSheet = () => {};
    c.fetchProducts = () => {};
    c._csrfToken = () => 'x';
    const antwoord = (waarde) => () => Promise.resolve({ ok: true, json: () => Promise.resolve(waarde) });
    window.fetch = antwoord({ name: 'Desembrood' });
    c.duplicateProduct({ id: 1, name: 'Desembrood' });
    await new Promise((r) => setTimeout(r, 20));
    c.toggleActive({ id: 1, name: 'Desembrood', is_active: false });
    await new Promise((r) => setTimeout(r, 20));
    c.toggleActive({ id: 1, name: 'Desembrood', is_active: true });
    await new Promise((r) => setTimeout(r, 20));
    c.confirmArchive({ id: 1, name: 'Desembrood' });
    await new Promise((r) => setTimeout(r, 20));
    c.restoreProduct({ id: 1, name: 'Desembrood' });
    await new Promise((r) => setTimeout(r, 20));
    uit.logs = [
      c._changelogText({ action: 'created' }),
      c._changelogText({ action: 'updated', changes: {} }),
      c._changelogText({ action: 'updated', changes: { naam: { old: 'A', new: 'B' }, prijs: {}, tags: {} } }),
    ];
    return uit;
  });
}

test('NL kebabmenu en geschiedenis blijven woordelijk gelijk', async ({ page }) => {
  await boot(page, 'nl', null);
  const u = await kebab(page);
  expect(u.toasts).toEqual(['“Desembrood” aangemaakt', 'Desembrood geactiveerd', 'Desembrood gedeactiveerd', 'Desembrood gearchiveerd', 'Desembrood hersteld']);
  expect(u.bevestig).toEqual(['Archiveren', 'Weet je zeker dat je “Desembrood” wilt archiveren?', 'Archiveren']);
  expect(u.logs).toEqual(['Aangemaakt', 'Bijgewerkt', 'naam: A → B, prijs gewijzigd, +1 meer']);
});

test('DE kebabmenu en geschiedenis in de catalogustaal', async ({ page }) => {
  await boot(page, 'de', DE);
  const u = await kebab(page);
  expect(u.toasts).toEqual(['„Desembrood“ angelegt', 'Desembrood aktiviert', 'Desembrood deaktiviert', 'Desembrood archiviert', 'Desembrood wiederhergestellt']);
  expect(u.bevestig).toEqual(['Archivieren', 'Möchtest du „Desembrood“ wirklich archivieren?', 'Archivieren']);
  expect(u.logs).toEqual(['Angelegt', 'Aktualisiert', 'naam: A → B, prijs geändert, +1 weitere']);
});

// Bulkbalk en categorieën: bevestigingen en toasts.
function bulkEnCategorie(page) {
  return page.evaluate(async () => {
    const c = window.__lijst();
    const uit = { toasts: [], bevestig: [] };
    window.showToast = (soort, t) => uit.toasts.push(t);
    window.showConfirm = (o) => { uit.bevestig.push([o.title, o.desc, o.confirmText]); o.onConfirm(); };
    c.fetchProducts = () => {};
    c._csrfToken = () => 'x';
    const wacht = () => new Promise((r) => setTimeout(r, 20));
    window.fetch = (url, opties) => Promise.resolve({ ok: true, status: opties && opties.method === 'DELETE' ? 204 : 409, json: () => Promise.resolve({}) });
    c.selectedIds = [1, 2];
    c.categories = [{ id: 7, name: 'Brood' }];
    c.products = [{ id: 1, category_ids: [] }, { id: 2, category_ids: [] }];
    c.bulkArchive(); await wacht();
    c.bulkWebshop(true); await wacht();
    c.selectedIds = [1];
    c.bulkAddCategory(7); await wacht();
    c.catItems = [{ id: 7, name: 'Brood', product_count: 0 }];
    c.catDelete(c.catItems[0]); await wacht();
    window.fetch = () => Promise.resolve({ ok: false, status: 409 });
    c.catItems = [{ id: 7, name: 'Brood', product_count: 0 }];
    c.catDelete(c.catItems[0]); await wacht();
    return uit;
  });
}

test('NL bulkbalk en categorieën blijven woordelijk gelijk', async ({ page }) => {
  await boot(page, 'nl', null);
  const u = await bulkEnCategorie(page);
  expect(u.bevestig[0]).toEqual(['Archiveren', '2 product(en) archiveren?', 'Archiveren']);
  expect(u.bevestig[1]).toEqual(['Categorie verwijderen', 'Weet je zeker dat je “Brood” wilt verwijderen?', 'Verwijderen']);
  expect(u.toasts).toEqual(['Producten gearchiveerd', 'Producten zichtbaar in webshop', 'Brood toegevoegd', 'Categorie verwijderd', 'Categorie heeft producten en kan niet verwijderd worden']);
});

test('DE bulkbalk en categorieën in de catalogustaal', async ({ page }) => {
  await boot(page, 'de', DE);
  const u = await bulkEnCategorie(page);
  expect(u.bevestig[0]).toEqual(['Archivieren', '2 Produkt(e) archivieren?', 'Archivieren']);
  expect(u.bevestig[1]).toEqual(['Kategorie löschen', 'Möchtest du „Brood“ wirklich löschen?', 'Löschen']);
  expect(u.toasts).toEqual(['Produkte archiviert', 'Produkte im Onlineshop sichtbar', 'Brood hinzugefügt', 'Kategorie gelöscht', 'Die Kategorie enthält Produkte und kann nicht gelöscht werden']);
});

// Snelpaneel: toasts bij de schakelaars, voorraadregel en weekdagpillen.
function snelpaneel(page) {
  return page.evaluate(async () => {
    const c = window.__lijst();
    const uit = { toasts: [] };
    window.showToast = (soort, t) => uit.toasts.push(t);
    c._csrfToken = () => 'x';
    const wacht = () => new Promise((r) => setTimeout(r, 20));
    window.fetch = () => Promise.resolve({ ok: true, json: () => Promise.resolve({ is_active: true }) });
    c.qvData = { id: 1, is_active: false };
    c.products = [{ id: 1 }];
    c.qvToggleActive(); await wacht();
    uit.suffix = [
      c.qvVoorraadSuffix({ voorraad_beschikbaar: 2, voorraad_totaal: 5 }),
      c.qvVoorraadSuffix({ voorraad_beschikbaar: -2, voorraad_totaal: 5 }),
    ];
    uit.dagen = [1, 2, 3, 4, 5, 6, 7].map((d) => c._qvDayLabel(d));
    return uit;
  });
}

test('NL snelpaneel blijft woordelijk gelijk', async ({ page }) => {
  await boot(page, 'nl', null);
  const u = await snelpaneel(page);
  expect(u.toasts).toEqual(['Product geactiveerd']);
  expect(u.suffix).toEqual(['van 5 nog beschikbaar', 'van 5, meer verkocht dan er lag']);
  expect(u.dagen).toEqual(['ma', 'di', 'wo', 'do', 'vr', 'za', 'zo']);
});

test('DE snelpaneel in de catalogustaal', async ({ page }) => {
  await boot(page, 'de', DE);
  const u = await snelpaneel(page);
  expect(u.toasts).toEqual(['Produkt aktiviert']);
  expect(u.suffix).toEqual(['von 5 noch verfügbar', 'von 5, mehr verkauft als vorrätig war']);
  expect(u.dagen).toEqual(['Mo', 'Di', 'Mi', 'Do', 'Fr', 'Sa', 'So']);
});

// NL-23e: prijzen in dezelfde notatie als het filter `bedrag` (duizendpunt in nl).
function prijzen(page) {
  return page.evaluate(() => {
    const c = window.__lijst();
    const prijs = (incl, excl, toonIncl) => ({ is_default: true, display_incl_vat: toonIncl, price_incl: incl, price_excl: excl });
    return {
      product: [
        c._formatPrice({ prices: [prijs('1128.55', '1035.37', true)] }),
        c._formatPrice({ prices: [prijs('1128.55', '1035.37', false)] }),
        c._formatPrice({ prices: [prijs('-5.00', '-4.59', true)] }),
        c._formatPrice({ prices: [] }),
      ],
      variant: [
        c._formatVariantPrice({ display_incl_vat: true, default_price_incl: '1250.00', default_price: '1146.79' }),
        c._formatVariantPrice({ display_incl_vat: false, default_price_incl: '1250.00', default_price: '1146.79' }),
        c._formatVariantPrice({ display_incl_vat: true, default_price_incl: null }),
      ],
      waarde: ['1128.55', '-1128.55', '4.5', '', null].map((v) => c._formatPriceValue(v)),
    };
  });
}

test('NL-23e NL: prijzen met duizendpunt, minteken vooraan, streepje zonder prijs', async ({ page }) => {
  await boot(page, 'nl', null);
  const u = await prijzen(page);
  expect(u.product).toEqual(['€ 1.128,55', '€ 1.035,37', '-€ 5,00', '\u2014']);
  expect(u.variant).toEqual(['€ 1.250,00', '€ 1.146,79', '\u2014']);
  expect(u.waarde).toEqual(['€ 1.128,55', '-€ 1.128,55', '€ 4,50', '\u2014', '\u2014']);
});

test('NL-23e DE en EN: prijzen volgen de paginataal', async ({ page }) => {
  await boot(page, 'de', DE);
  expect((await prijzen(page)).waarde.slice(0, 3)).toEqual(['1.128,55\u00a0€', '-1.128,55\u00a0€', '4,50\u00a0€']);
  await boot(page, 'en', null);
  expect((await prijzen(page)).product.slice(0, 3)).toEqual(['€1,128.55', '€1,035.37', '-€5.00']);
});
