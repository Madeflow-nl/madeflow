// Browser-unit-test voor de wijzig-modal van een vaste bestelling in de backoffice
// (static/js/recurring-wijzig.js, PLAN_HERHALING_WIJZIGEN_BAKKER COMMIT_08).
//
// Bewaakt de staat: Opslaan pas na een wijziging, de payload naar
// POST /api/order-schedules/<id>/wijzig/ met alleen wat veranderde (bestaande
// regels zonder opties en tekst, zodat de server ze behoudt), samenvoegen bij
// toevoegen, en de foutweergave (409 = verouderd, 400 = bij het veld).

const { test, expect } = require('@playwright/test');

const DATA = {
  schedule_id: 7,
  price_category_slug: 'retail',
  incl_btw: true,
  periode_label: 'Per week',
  periode_labels: { weekly: 'Per week', biweekly: 'Per keer' },
  regels: [
    { product_id: 1, naam: 'Desem wit', variant: '', opties: [{ id: 5, name: 'Gesneden' }],
      custom_text: 'Voor Els', quantity: 2, stukprijs: '5.50', foto: '' },
    { product_id: 2, naam: 'Croissant', variant: '', opties: [], custom_text: '',
      quantity: 6, stukprijs: '2.50', foto: '' },
  ],
  bezorging: false,
  locatie_id: 10,
  locaties: [{ id: 10, name: 'Bakkerij', open_days: [] }, { id: 11, name: 'Winkel', open_days: [1, 2, 3] }],
  datums: { '10': [{ iso: '2026-10-09', label: 'Vrijdag 09 oktober' }],
            '11': [{ iso: '2026-10-10', label: 'Zaterdag 10 oktober' }] },
  ritme: { frequency: 'weekly', weekday_mask: [], interval_days: null },
  ritmes: [{ value: 'weekly', label: 'Wekelijks' }, { value: 'biweekly', label: 'Tweewekelijks' }],
  volgende_keer: '2026-10-09',
  volgende_keer_label: 'Vrijdag 09 oktober',
  melding: { soort: 'mee', order_number: 'KRS-1', tekst: '...', datum: '2026-10-08' },
  klaarstaande_order: 'KRS-1',
};

async function maak(page) {
  await page.goto('/');
  // base.html laadt de bedrag-hulp voor elk backoffice-scherm (NL-23a); de testpagina is lang="en".
  await page.evaluate(() => document.documentElement.setAttribute('lang', 'nl'));
  await page.addScriptTag({ url: '/static/js/backoffice/bedrag.js' });
  await page.addScriptTag({ url: '/static/js/recurring-wijzig.js' });
  await page.evaluate((data) => {
    const root = document.createElement('div');
    const s = document.createElement('script');
    s.type = 'application/json';
    s.id = 'rec-wijzig-data';
    s.textContent = JSON.stringify(data);
    root.appendChild(s);
    window.w = window.recurringWijzig(root);
  }, DATA);
}

test('Opslaan pas na een wijziging; aantal stuurt alleen product en aantal', async ({ page }) => {
  await maak(page);
  const uit = await page.evaluate(() => {
    const voor = window.w.isGewijzigd();
    window.w.meer(window.w.regels[0]);
    return { voor, na: window.w.isGewijzigd(), payload: window.w.payload(), totaal: window.w.totaal() };
  });
  expect(uit.voor).toBe(false);
  expect(uit.na).toBe(true);
  expect(uit.payload).toEqual({
    klaarstaande_order: 'KRS-1',
    lines: [{ product_id: 1, quantity: 3 }, { product_id: 2, quantity: 6 }],
  });
  expect(uit.totaal).toBe('€ 31,50');
});

test('terugzetten naar de begintoestand is geen wijziging', async ({ page }) => {
  await maak(page);
  const gewijzigd = await page.evaluate(() => {
    window.w.meer(window.w.regels[0]);
    window.w.minder(window.w.regels[0]);
    return window.w.isGewijzigd();
  });
  expect(gewijzigd).toBe(false);
});

test('alleen afhaalpunt: alleen dat veld in de payload', async ({ page }) => {
  await maak(page);
  const uit = await page.evaluate(() => {
    window.w.locatieId = 11;
    window.w.volgendeKeer = '2026-10-10';
    const geldig = !window.w.datumNietKiesbaar();
    window.w.volgendeKeer = '2026-10-09';
    return { geldig, ongeldig: window.w.datumNietKiesbaar(), payload: window.w.payload() };
  });
  expect(uit.geldig).toBe(true);
  // Vrijdag 9 oktober kan niet bij afhaalpunt 11: melding bij het veld.
  expect(uit.ongeldig).toBe(true);
  expect(uit.payload).toEqual({ klaarstaande_order: 'KRS-1', pickup_location_id: 11 });
});

test('datumveld: begrensd op de kiesbare dagen, de huidige afspraak is altijd goed', async ({ page }) => {
  await maak(page);
  const uit = await page.evaluate(() => {
    const begin = window.w.datumNietKiesbaar();
    window.w.volgendeKeer = '';
    const leeg = window.w.datumNietKiesbaar();
    return { begin, leeg, min: window.w.eersteDag(), max: window.w.laatsteDag() };
  });
  expect(uit).toEqual({ begin: false, leeg: true, min: '2026-10-09', max: '2026-10-09' });
});

test('toevoegen telt op bij gelijke regel, anders nieuw met opties en tekst', async ({ page }) => {
  await maak(page);
  const uit = await page.evaluate(() => {
    window.w.voegToe({ productId: 2, qty: 2, optionIds: [], customText: '', product: { name: 'Croissant' }, options: [] });
    window.w.voegToe({
      productId: 3, variantId: 4, qty: 1, optionIds: [8], customText: 'Hoera',
      product: { name: 'Taart' }, variant: { name: 'Groot' }, options: [{ id: 8, name: 'Slagroom' }],
      unitPrice: 12.5,
    });
    return { aantal: window.w.regels.length, croissant: window.w.regels[1].quantity, payload: window.w.payload() };
  });
  expect(uit.aantal).toBe(3);
  expect(uit.croissant).toBe(8);
  expect(uit.payload.lines[2]).toEqual({
    product_id: 4, quantity: 1, selected_option_ids: [8], custom_text: 'Hoera',
  });
});

test('laatste regel kan niet weg', async ({ page }) => {
  await maak(page);
  const aantal = await page.evaluate(() => {
    window.w.weg(window.w.regels[0]);
    window.w.weg(window.w.regels[0]);
    return window.w.regels.length;
  });
  expect(aantal).toBe(1);
});

test('409 maakt de modal verouderd, 400 zet de melding bij het veld', async ({ page }) => {
  await maak(page);
  const uit = await page.evaluate(() => {
    window.w.toonFout(409, { detail: 'Veranderd.' });
    const na409 = { verouderd: window.w.verouderd, fout: window.w.fout };
    window.w.verouderd = false;
    window.w.fout = '';
    window.w.toonFout(400, { detail: 'Dicht op die dag.', veld: 'pickup_date' });
    return { na409, veld: window.w.veldFout.pickup_date, fout: window.w.fout };
  });
  expect(uit.na409).toEqual({ verouderd: true, fout: 'Veranderd.' });
  expect(uit.veld).toBe('Dicht op die dag.');
  expect(uit.fout).toBe('');
});

test('mail-keuze: bevestig stuurt mail_klant mee, verschil noemt wat er verandert', async ({ page }) => {
  await maak(page);
  const uit = await page.evaluate(async () => {
    const calls = [];
    window.recurringApiCall = function (method, url, body) {
      calls.push({ method, url, body });
      return new Promise(function () {});
    };
    window.w.meer(window.w.regels[0]);
    window.w.regels = window.w.regels.filter(function (r) { return r.product_id !== 2; });
    window.w.opslaan();
    const open = window.w.mailKeuzeOpen;
    const verschil = window.w.verschil();
    window.w.bevestig(true);
    window.w.bezig = false;
    window.w.bevestig(false);
    return { open, verschil, calls, dicht: window.w.mailKeuzeOpen };
  });
  expect(uit.open).toBe(true);
  expect(uit.verschil).toEqual(['Desem wit (gesneden): 2 → 3', 'Croissant: eraf', 'Geldt ook voor KRS-1']);
  expect(uit.calls.length).toBe(2);
  expect(uit.calls[0].url).toBe('/api/order-schedules/7/wijzig/');
  expect(uit.calls[0].body.mail_klant).toBe(true);
  expect(uit.calls[1].body.mail_klant).toBe(false);
  expect(uit.dicht).toBe(false);
});

test('koude blik: aantal 0 wordt 1, ritme ongeldig blokkeert, onaangeroerde datum blijft thuis', async ({ page }) => {
  await maak(page);
  const uit = await page.evaluate(() => {
    window.w.regels[0].line_id = 41;
    window.w.regels[0].quantity = 0;
    const p1 = window.w.payload();
    const v1 = window.w.verschil();
    window.w.regels[0].quantity = 2;
    window.w.ritme.frequency = 'specific_weekdays';
    const ongeldig = window.w.ritmeOngeldig() && !window.w.kanOpslaan();
    window.w.ritme.weekday_mask.push(4);
    const p2 = window.w.payload();
    return { lijn: p1.lines[0], v1, ongeldig, p2 };
  });
  expect(uit.lijn).toEqual({ product_id: 1, quantity: 1, line_id: 41 });
  expect(uit.v1[0]).toBe('Desem wit (gesneden): 2 → 1');
  expect(uit.ongeldig).toBe(true);
  expect(uit.p2.ritme).toEqual({ frequency: 'specific_weekdays', weekday_mask: [4], interval_days: null });
  // Onaangeroerde datum gaat niet mee bij een ritmewissel (koude blik ronde 2, A).
  expect(uit.p2.pickup_date).toBeUndefined();
});

test('koude blik: opgeslagen maar klaarstaande niet meegegaan, dan melding en geen herlaad', async ({ page }) => {
  await maak(page);
  const uit = await page.evaluate(async () => {
    let herladen = false;
    window.recurringApiCall = function () {
      return Promise.resolve(new Response(JSON.stringify({
        klaarstaande: { toegepast: false, datum_tekst: 'vrijdag 09 oktober', order_number: 'KRS-1', reden: 'dicht' },
      }), { status: 200 }));
    };
    window.w.meer(window.w.regels[0]);
    window.w.bevestig(false);
    await new Promise((r) => setTimeout(r, 50));
    return { tekst: window.w.naOpslaan, kan: window.w.kanOpslaan() };
  });
  expect(uit.tekst).toContain('blijft zoals hij was (dicht)');
  expect(uit.kan).toBe(false);
});

test('E2E 3 okt: nieuw afhaalpunt dicht op de klaarstaande dag, dan geen belofte', async ({ page }) => {
  await maak(page);
  const uit = await page.evaluate(() => {
    window.w.locatieId = 11;
    window.w.volgendeKeer = '2026-10-10';
    return window.w.verschil();
  });
  // Donderdag 8 oktober; de Winkel is alleen ma t/m wo open.
  expect(uit[uit.length - 1]).toContain('KRS-1');
  expect(uit[uit.length - 1]).toContain('blijft zoals hij was: Winkel is die dag dicht');
});

// NL-23g: regeltotaal en totaal via de gedeelde hulp; de stukprijs en de payload blijven kaal.
test('NL-23g bedragen boven 999 en negatief, in nl en en; stukprijs en payload ongemoeid', async ({ page }) => {
  await maak(page);
  const uit = await page.evaluate(() => {
    const w = window.w;
    w.regels[0].stukprijs = '1128.55';
    w.regels[1].stukprijs = '-5.00';
    const nl = [w.regelTotaal(w.regels[0]), w.regelTotaal(w.regels[1]), w.totaal()];
    document.documentElement.setAttribute('lang', 'en');
    const en = [w.regelTotaal(w.regels[0]), w.regelTotaal(w.regels[1]), w.totaal()];
    return { nl, en, stukprijs: w.regels[0].stukprijs, payload: w.payload(),
      kiezer: w.kiezerPrijs({ unitPrice: 1128.55 }) };
  });
  expect(uit.nl).toEqual(['€ 2.257,10', '-€ 30,00', '€ 2.227,10']);
  expect(uit.en).toEqual(['€2,257.10', '-€30.00', '€2,227.10']);
  expect(uit.stukprijs).toBe('1128.55');
  expect(uit.kiezer).toBe('1128.55');
  expect(JSON.stringify(uit.payload)).not.toContain('€');
});
