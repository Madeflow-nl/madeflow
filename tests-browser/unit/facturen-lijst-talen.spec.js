// Browser-unit-test voor static/js/invoices-list.js in de paginataal (BO04T096 en verder).
//
// NL blijft woordelijk gelijk (ook zonder catalogus); een andere taal krijgt hele zinnen
// uit de catalogus. Alpine en de lijstbesturing zijn hier minimale stubs.

const { test, expect } = require('@playwright/test');
const { zetLijstOp, lijstAntwoord, stand } = require('../helpers/lijst-sjabloon');

const DE = {
  'Te laat, nog niet herinnerd': 'Überfällig, noch nicht erinnert',
  'Maak %(bedrag)s over naar de klant': 'Überweise %(bedrag)s an den Kunden',
  'Via Mollie, u hoeft niets te doen': 'Über Mollie, du musst nichts tun',
  'Heeft u %(bedrag)s overgemaakt naar %(naam)s?': 'Hast du %(bedrag)s an %(naam)s überwiesen?',
  'Heeft u %(bedrag)s overgemaakt naar de klant?': 'Hast du %(bedrag)s an den Kunden überwiesen?',
  '%(dagen)s dg te laat': '%(dagen)s T. überfällig',
  'Loopt nog': 'Noch nicht fällig',
  '%(label)s: vandaag': '%(label)s: heute',
  '%(label)s: over %(dagen)s dg': '%(label)s: in %(dagen)s T.',
  'Sync mislukt': 'Synchronisierung fehlgeschlagen',
  'Factuur gemarkeerd als betaald': 'Rechnung als bezahlt markiert',
  'Factuur verstuurd naar %(email)s': 'Rechnung an %(email)s gesendet',
  'Herinnering sturen naar %(email)s? Dit wordt herinnering #%(nummer)s.': 'Zahlungserinnerung an %(email)s senden? Das wird Erinnerung Nr. %(nummer)s.',
  'Herinnering verstuurd (%(nummer)se)': 'Zahlungserinnerung gesendet (Nr. %(nummer)s)',
  'Versturen mislukt.': 'Senden fehlgeschlagen.',
  '%(bestellingen)s bestellingen bij %(klanten)s klanten': '%(bestellingen)s Bestellungen von %(klanten)s Kunden',
  'Aanmaning versturen aan %(naam)s voor EUR %(bedrag)s?\n\nControleer eerst of er echt niets betaald is.': 'Mahnung an %(naam)s über EUR %(bedrag)s senden?\n\nPrüfe zuerst, ob wirklich nichts bezahlt wurde.',
  'Aanmaning verstuurd': 'Mahnung gesendet',
  'Geen openstaande bestellingen gevonden': 'Keine offenen Bestellungen gefunden',
};
const DE_PL = {
  '%(aantal)s bestelling bij 1 klant': ['%(aantal)s Bestellung von 1 Kunde', '%(aantal)s Bestellungen von 1 Kunde'],
  '%(aantal)s bestelling': ['%(aantal)s Bestellung', '%(aantal)s Bestellungen'],
  '%(aantal)s herinnering, laatste %(datum)s': ['%(aantal)s Erinnerung, zuletzt am %(datum)s', '%(aantal)s Erinnerungen, zuletzt am %(datum)s'],
  '%(aantal)s factuur aangemaakt': ['%(aantal)s Rechnung erstellt', '%(aantal)s Rechnungen erstellt'],
};
const DE_CTX = {
  'factuurtab\u0004Betaald': 'Bezahlt',
  'factuurstatus\u0004Betaald': 'Bezahlt',
  'factuurtab\u0004Niet verstuurd': 'Nicht versendet',
};

async function boot(page, catalogus) {
  await page.goto('/');
  await page.evaluate(([catalogus, ctx, DE_PL]) => {
    if (catalogus) {
      window.django = {
        gettext: (s) => catalogus[s] || s,
        pgettext: (c, s) => ctx[c + '\u0004' + s] || s,
        ngettext: (een, meer, n) => (DE_PL[een] ? DE_PL[een][n === 1 ? 0 : 1] : (n === 1 ? een : meer)),
      };
    }
    window.__tekst = [];
    window.confirm = (t) => { window.__tekst.push(t); return false; };
    window.showToast = (soort, t) => { window.__tekst.push(t); };
    window.createListController = () => ({ items: [] });
    window.Alpine = { data: (naam, fn) => { window.__lijst = fn; } };
  }, [catalogus, DE_CTX, DE_PL]);
  await page.addScriptTag({ url: '/static/js/invoices-list.js' });
  await page.evaluate(() => document.dispatchEvent(new Event('alpine:init')));
}

function teksten(page) {
  return page.evaluate(() => {
    const l = window.__lijst();
    l.items = [
      { is_credit_note: false, is_paid: true, days_overdue: 0 },
      { is_credit_note: false, is_paid: false, days_overdue: 4, reminder_stage: 0, sent_at: '2026-03-01T09:00:00' },
    ];
    l.formatAmount = (v) => '€ ' + v;
    const uit = {
      groepen: l.urgencyGroups().map((g) => g.label),
      chips: l.items.map((i) => l.lateChipText(i)).concat(l.lateChipText({ days_overdue: 0, sent_at: '2026-03-01T09:00:00' })),
      credit: [
        l.creditNextText({ status: 'refund_open', total_incl_vat: '-12.50' }),
        l.creditNextText({ status: 'refund_running' }),
      ],
    };
    l.creditRefundAction({ id: 1, status: 'refund_open', total_incl_vat: '-12.50', customer_name: 'Bakker' }, 'terugbetaald');
    l.creditRefundAction({ id: 1, status: 'refund_open', total_incl_vat: '-12.50', customer_name: '' }, 'terugbetaald');
    uit.vragen = window.__tekst;
    return uit;
  });
}

test('BO04T096 NL zonder catalogus: teksten woordelijk gelijk', async ({ page }) => {
  await boot(page, null);
  const t = await teksten(page);
  expect(t.groepen).toEqual(['Te laat, nog niet herinnerd', 'Betaald']);
  expect(t.chips).toEqual(['Betaald', '4 dg te laat', 'Loopt nog']);
  expect(t.credit).toEqual(['Maak € 12.5 over naar de klant', 'Via Mollie, u hoeft niets te doen']);
  expect(t.vragen).toEqual(['Heeft u € 12.5 overgemaakt naar Bakker?', 'Heeft u € 12.5 overgemaakt naar de klant?']);
});

test('BO04T096 DE: hele zinnen uit de catalogus', async ({ page }) => {
  await boot(page, DE);
  const t = await teksten(page);
  expect(t.groepen).toEqual(['Überfällig, noch nicht erinnert', 'Bezahlt']);
  expect(t.chips).toEqual(['Bezahlt', '4 T. überfällig', 'Noch nicht fällig']);
  expect(t.credit).toEqual(['Überweise € 12.5 an den Kunden', 'Über Mollie, du musst nichts tun']);
  expect(t.vragen).toEqual(['Hast du € 12.5 an Bakker überwiesen?', 'Hast du € 12.5 an den Kunden überwiesen?']);
});

// NL-8: een factuur die nog niet verstuurd is hoort in een eigen groep, niet onder "Te laat".
function conceptGroepen(page) {
  return page.evaluate(() => {
    const l = window.__lijst();
    l.items = [
      { id: 1, is_credit_note: false, is_paid: false, days_overdue: 0, reminder_stage: 0, sent_at: '2026-03-01T09:00:00' },
      { id: 2, is_credit_note: false, is_paid: false, days_overdue: 12, reminder_stage: 0, sent_at: null },
      { id: 3, is_credit_note: false, is_paid: true, days_overdue: 0, sent_at: null },
      { id: 4, is_credit_note: true, status: 'refund_open', is_paid: false, days_overdue: 0, sent_at: null },
      { id: 5, is_credit_note: true, status: 'refunded', is_paid: false, days_overdue: 0, sent_at: null },
      { id: 6, is_credit_note: false, is_paid: false, days_overdue: 3, reminder_stage: 0, sent_at: '2026-03-01T09:00:00' },
    ];
    return l.urgencyGroups().map((g) => ({ key: g.key, label: g.label, ids: g.rows.map((r) => r.item.id) }));
  });
}

test('NL-8 NL: een concept over datum heet in de rij Niet verstuurd, niet te laat', async ({ page }) => {
  await boot(page, null);
  expect(await page.evaluate(() => {
    const l = window.__lijst();
    const concept = { is_credit_note: false, is_paid: false, days_overdue: 12, sent_at: null };
    const verstuurd = { is_credit_note: false, is_paid: false, days_overdue: 12, sent_at: '2026-03-01T09:00:00' };
    const zwaar = { is_credit_note: false, is_paid: false, days_overdue: 40, sent_at: null };
    return [l.lateChipText(concept), l.lateChipClass(concept), l.lateChipText(verstuurd), l.lateChipClass(verstuurd), l.lateChipClass(zwaar)];
  })).toEqual(['Niet verstuurd', 'is-quiet', '12 dg te laat', '', 'is-quiet']);
});

test('NL-8 NL: concept over datum valt in Niet verstuurd, tussen Te laat en Nog niet over datum', async ({ page }) => {
  await boot(page, null);
  const g = await conceptGroepen(page);
  expect(g.map((x) => x.key)).toEqual(['refund', 'late', 'concept', 'open', 'done']);
  expect(g.find((x) => x.key === 'concept')).toEqual({ key: 'concept', label: 'Niet verstuurd', ids: [2] });
  expect(g.find((x) => x.key === 'late').ids).toEqual([6]);
  expect(g.find((x) => x.key === 'refund').ids).toEqual([4]);
  expect(g.find((x) => x.key === 'done').ids).toEqual([3, 5]);
});

test('NL-8 DE: de groep Niet verstuurd komt uit de catalogus', async ({ page }) => {
  await boot(page, DE);
  const g = await conceptGroepen(page);
  expect(g.find((x) => x.key === 'concept').label).toBe('Nicht versendet');
});

function acties(page) {
  return page.evaluate(async () => {
    const wacht = () => new Promise((r) => setTimeout(r, 50));
    const l = window.__lijst();
    l.closeMenus = () => {};
    l.fetchItems = () => {};
    l._csrfToken = () => 't';
    const morgen = new Date(Date.now() + 3 * 86400000);
    const iso = morgen.getFullYear() + '-' + String(morgen.getMonth() + 1).padStart(2, '0') + '-' + String(morgen.getDate()).padStart(2, '0');
    const uit = {
      volgende: [l.nextActionText({ next_action: { label: '1e herinnering', on: null } }), l.nextActionText({ next_action: { label: '1e herinnering', on: iso } })],
      sync: l.syncLabel('failed'),
    };
    window.confirm = (t) => { window.__tekst.push(t); return true; };
    window.fetch = () => Promise.resolve({ ok: true, json: () => Promise.resolve({ success: true, recipient_email: 'a@b.nl', reminder_count: 2 }) });
    l.markPaid(1);
    await wacht();
    l.sendInvoice(1);
    await wacht();
    l.qvData = { reminder_count: 1, recipient_email: 'a@b.nl' };
    l.sendReminder(1);
    await wacht();
    window.fetch = () => Promise.resolve({ ok: false, json: () => Promise.resolve({}) });
    l.sendInvoice(1);
    await wacht();
    uit.meldingen = window.__tekst;
    return uit;
  });
}

test('BO04T098 NL zonder catalogus: acties en meldingen woordelijk gelijk', async ({ page }) => {
  await boot(page, null);
  const t = await acties(page);
  expect(t.volgende).toEqual(['1e herinnering: vandaag', '1e herinnering: over 3 dg']);
  expect(t.sync).toBe('Sync mislukt');
  expect(t.meldingen).toEqual([
    'Factuur gemarkeerd als betaald',
    'Factuur verstuurd naar a@b.nl',
    'Herinnering sturen naar a@b.nl? Dit wordt herinnering #2.',
    'Herinnering verstuurd (2e)',
    'Versturen mislukt.',
  ]);
});

test('BO04T098 DE: acties en meldingen uit de catalogus', async ({ page }) => {
  await boot(page, DE);
  const t = await acties(page);
  expect(t.volgende).toEqual(['1e herinnering: heute', '1e herinnering: in 3 T.']);
  expect(t.sync).toBe('Synchronisierung fehlgeschlagen');
  expect(t.meldingen).toEqual([
    'Rechnung als bezahlt markiert',
    'Rechnung an a@b.nl gesendet',
    'Zahlungserinnerung an a@b.nl senden? Das wird Erinnerung Nr. 2.',
    'Zahlungserinnerung gesendet (Nr. 2)',
    'Senden fehlgeschlagen.',
  ]);
});

function samenvatting(page) {
  return page.evaluate(async () => {
    const wacht = () => new Promise((r) => setTimeout(r, 50));
    const l = window.__lijst();
    l.closeMenus = () => {};
    l.fetchItems = () => {};
    l.fetchPending = () => {};
    l._csrfToken = () => 't';
    const uit = {};
    l.pendingData = { order_count: 3, customer_count: 2 };
    uit.vele = l.pendingSummary();
    l.pendingData = { order_count: 1, customer_count: 1 };
    uit.een = l.pendingSummary();
    uit.klant = [l.orderCountText(1), l.orderCountText(4)];
    uit.herinnering = l.reminderInfoText({ reminder_count: 2, last_reminder_sent_at: '2026-03-04T10:00:00' });
    l.qvData = { id: 5, customer_name: 'Bakker', total_incl_vat: '10.00' };
    window.confirm = (t) => { window.__tekst.push(t); return true; };
    window.fetch = () => Promise.resolve({ ok: true, json: () => Promise.resolve({ created: 2 }) });
    l.sendDunning(5);
    await wacht();
    l.generateAll();
    await wacht();
    window.fetch = () => Promise.resolve({ ok: true, json: () => Promise.resolve({ created: 0 }) });
    l.generateAll();
    await wacht();
    uit.meldingen = window.__tekst;
    return uit;
  });
}

test('BO04T100 NL zonder catalogus: samenvatting, aanmaning en genereren', async ({ page }) => {
  await boot(page, null);
  const t = await samenvatting(page);
  expect([t.vele, t.een]).toEqual(['3 bestellingen bij 2 klanten', '1 bestelling bij 1 klant']);
  expect(t.klant).toEqual(['1 bestelling', '4 bestellingen']);
  expect(t.herinnering).toMatch(/^2 herinneringen, laatste /);
  expect(t.meldingen).toEqual([
    'Aanmaning versturen aan Bakker voor EUR 10.00?\n\nControleer eerst of er echt niets betaald is.',
    'Aanmaning verstuurd',
    'Facturen aanmaken voor alle klanten met openstaande bestellingen?',
    '2 facturen aangemaakt',
    'Facturen aanmaken voor alle klanten met openstaande bestellingen?',
    'Geen openstaande bestellingen gevonden',
  ]);
});

test('BO04T100 DE: samenvatting, aanmaning en genereren uit de catalogus', async ({ page }) => {
  await boot(page, DE);
  const t = await samenvatting(page);
  expect([t.vele, t.een]).toEqual(['3 Bestellungen von 2 Kunden', '1 Bestellung von 1 Kunde']);
  expect(t.klant).toEqual(['1 Bestellung', '4 Bestellungen']);
  expect(t.herinnering).toMatch(/^2 Erinnerungen, zuletzt am /);
  expect(t.meldingen.filter((x, i) => i < 2 || i > 2)).toEqual([
    'Mahnung an Bakker über EUR 10.00 senden?\n\nPrüfe zuerst, ob wirklich nichts bezahlt wurde.',
    'Mahnung gesendet',
    '2 Rechnungen erstellt',
    'Facturen aanmaken voor alle klanten met openstaande bestellingen?',
    'Keine offenen Bestellungen gefunden',
  ]);
});

// NL-11b: tijdens het ophalen staat er een laadregel, geen lege kaartlijst en geen lege staat.
const FACTUREN = {
  sjabloon: 'orders/invoice_list.html',
  script: '/static/js/invoices-list.js',
  lijstUrl: '/orders/facturen/api/list/',
};
const FACTUUR = { id: 1, invoice_number: 'F-1', customer_name: 'Anna Proef', total_incl_vat: '10.00', is_paid: false, is_credit_note: false, days_overdue: 0, sent_at: '2026-03-01T09:00:00' };

test('NL-11b Facturen: laadregel tijdens het laden, lege staat pas daarna', async ({ page }) => {
  await zetLijstOp(page, FACTUREN);
  expect(await page.locator('.inv-laadregel').innerText()).toBe('Laden...');
  expect(await stand(page, '.inv-laadregel')).toEqual({ laadregels: 1, leeg: false, laadt: true, verzoeken: 1 });
  await lijstAntwoord(page, { items: [], counts: {}, total: 0 });
  expect(await stand(page, '.inv-laadregel')).toEqual({ laadregels: 0, leeg: true, laadt: false, verzoeken: 1 });
});

test('NL-11b Facturen: na het laden is de laadregel weg en staan de facturen er', async ({ page }) => {
  await zetLijstOp(page, FACTUREN);
  await lijstAntwoord(page, { items: [FACTUUR], counts: { alle: 1 }, total: 1 });
  expect(await stand(page, '.inv-laadregel')).toEqual({ laadregels: 0, leeg: false, laadt: false, verzoeken: 1 });
  expect(await page.locator('.inv-row').count()).toBe(1);
  // Opnieuw ophalen met facturen in beeld: de lijst blijft staan, er komt geen laadregel boven.
  await page.evaluate(() => Alpine.$data(document.querySelector('[x-data]')).fetchItems());
  expect(await stand(page, '.inv-laadregel')).toEqual({ laadregels: 0, leeg: false, laadt: true, verzoeken: 2 });
  expect(await page.locator('.inv-row').count()).toBe(1);
});

// NL-23b: bedragen uit het script in dezelfde notatie als het filter `bedrag` (duizendpunt in nl).
async function bedragen(page, lang) {
  await boot(page, null);
  await page.evaluate((lang) => document.documentElement.setAttribute('lang', lang), lang);
  await page.addScriptTag({ url: '/static/js/backoffice/bedrag.js' });
  return page.evaluate(() => {
    const l = window.__lijst();
    return {
      plat: ['1128.55', '-1128.55', '12.5', 1234567.8, '0.00', '', null].map((v) => l.formatAmount(v)),
      credit: l.creditNextText({ status: 'refund_open', total_incl_vat: '-1128.55' }),
    };
  });
}

test('NL-23b NL: formatAmount met duizendpunt, minteken vooraan, streepje bij nul', async ({ page }) => {
  const t = await bedragen(page, 'nl');
  expect(t.plat).toEqual(['€ 1.128,55', '-€ 1.128,55', '€ 12,50', '€ 1.234.567,80', '\u2014', '\u2014', '\u2014']);
  expect(t.credit).toBe('Maak € 1.128,55 over naar de klant');
});

test('NL-23b EN en DE: formatAmount volgt de paginataal', async ({ page }) => {
  expect((await bedragen(page, 'en')).plat.slice(0, 2)).toEqual(['€1,128.55', '-€1,128.55']);
  expect((await bedragen(page, 'de')).plat.slice(0, 2)).toEqual(['1.128,55\u00a0€', '-1.128,55\u00a0€']);
});

test('NL-23b Te factureren: totaal en klantregel in de template via de hulp', async ({ page }) => {
  await zetLijstOp(page, FACTUREN);
  await lijstAntwoord(page, { items: [], counts: {}, total: 0 });
  const lees = (lang) => page.evaluate(async (lang) => {
    document.documentElement.setAttribute('lang', lang);
    const d = Alpine.$data(document.querySelector('[x-data]'));
    d.pendingData = null;
    await Alpine.nextTick();
    d.pendingData = { customer_count: 1, order_count: 2, grand_total: '1128.55', items: [{ customer_name: 'Anna Proef', order_count: 2, total: '-1128.55' }] };
    await Alpine.nextTick();
    const blok = document.querySelector('[x-show^="pendingData"]');
    return [blok.querySelector('div[x-text^="pendingData"]').textContent, blok.querySelector('td:last-child').textContent];
  }, lang);
  expect(await lees('nl')).toEqual(['€ 1.128,55', '-€ 1.128,55']);
  expect(await lees('en')).toEqual(['€1,128.55', '-€1,128.55']);
});
