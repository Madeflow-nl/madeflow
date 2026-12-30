// Browser-unit-test voor recurring-wijzig.js in de paginataal (BO04T088, BO04T089): verschilregels en foutmeldingen.

const { test, expect } = require('@playwright/test');

const DE = {
  'Prijs op aanvraag': 'Preis auf Anfrage',
  '%(naam)s: %(aantal)sx erbij': '%(naam)s: %(aantal)sx dazu',
  '%(naam)s: eraf': '%(naam)s: entfällt',
  'Afhaalpunt: %(van)s → %(naar)s': 'Abholstelle: %(van)s → %(naar)s',
  'Ritme: %(van)s → %(naar)s': 'Rhythmus: %(van)s → %(naar)s',
  'Volgende keer: %(van)s → %(naar)s': 'Nächstes Mal: %(van)s → %(naar)s',
  'Geldt ook voor %(nummer)s': 'Gilt auch für %(nummer)s',
  'Opslaan lukte niet (status %(status)s).': 'Speichern fehlgeschlagen (Status %(status)s).',
  'De vaste bestelling is intussen veranderd. Laad hem opnieuw.': 'Die wiederkehrende Bestellung hat sich inzwischen geändert. Lade sie neu.',
};

const DATA = {
  schedule_id: 1,
  regels: [{ line_id: 1, product_id: 10, naam: 'Brood', variant: '', opties: [], custom_text: '', quantity: 2, stukprijs: '5.00', foto: '' }],
  locaties: [{ id: 1, name: 'Winkel', open_days: [] }, { id: 2, name: 'Markt', open_days: [] }],
  locatie_id: 1,
  ritme: { frequency: 'weekly', weekday_mask: [], interval_days: null },
  ritmes: [{ value: 'weekly', label: 'Wekelijks' }, { value: 'biweekly', label: 'Tweewekelijks' }],
  datums: {},
  volgende_keer: '2026-05-09',
  melding: { soort: 'mee', order_number: 'B-1', datum: '2026-05-08' },
  bezorging: false,
  periode_labels: {},
};

async function boot(page, catalogus, lang) {
  await page.goto('/');
  await page.evaluate(([catalogus, lang]) => {
    if (catalogus) window.django = { gettext: (s) => catalogus[s] || s };
    document.documentElement.setAttribute('lang', lang);
  }, [catalogus, lang]);
  await page.addScriptTag({ url: '/static/js/backoffice/bedrag.js' });
  await page.addScriptTag({ url: '/static/js/recurring-wijzig.js' });
}

function teksten(page) {
  return page.evaluate((data) => {
    const root = document.createElement('div');
    root.innerHTML = '<script id="rec-wijzig-data" type="application/json"></script>';
    root.querySelector('script').textContent = JSON.stringify(data);
    const c = window.recurringWijzig(root);
    c.regels.push({ key: 'x', product_id: 11, naam: 'Croissant', variant: '', opties: [], custom_text: '', quantity: 1, stukprijs: null, nieuw: true });
    c.regels.shift();
    c.locatieId = 2;
    c.ritme.frequency = 'biweekly';
    c.volgendeKeer = '2026-05-16';
    c.datumAangeraakt = true;
    const verschil = c.verschil();
    c.toonFout(409, {});
    const fout409 = c.fout;
    c.toonFout(500, {});
    return {
      verschil,
      prijs: c.regelTotaal(c.regels[0]),
      fout409,
      fout500: c.fout,
      weekdagen: c.weekdagen,
    };
  }, DATA);
}

test('BO04T088 NL zonder catalogus: teksten woordelijk gelijk', async ({ page }) => {
  await boot(page, null, 'nl');
  const t = await teksten(page);
  expect(t.verschil.slice(0, 2)).toEqual(['Croissant: 1x erbij', 'Brood: eraf']);
  expect(t.verschil[2]).toBe('Afhaalpunt: Winkel → Markt');
  expect(t.verschil[3]).toBe('Ritme: Wekelijks → Tweewekelijks');
  expect(t.verschil[4]).toMatch(/^Volgende keer: .+ → .+$/);
  expect(t.verschil[5]).toBe('Geldt ook voor B-1');
  expect(t.prijs).toBe('Prijs op aanvraag');
  expect(t.fout409).toBe('De vaste bestelling is intussen veranderd. Laad hem opnieuw.');
  expect(t.fout500).toBe('Opslaan lukte niet (status 500).');
  expect(t.weekdagen).toEqual(['ma', 'di', 'wo', 'do', 'vr', 'za', 'zo']);
});

test('BO04T088 DE: hele zinnen uit de catalogus', async ({ page }) => {
  await boot(page, DE, 'de');
  const t = await teksten(page);
  expect(t.verschil.slice(0, 2)).toEqual(['Croissant: 1x dazu', 'Brood: entfällt']);
  expect(t.verschil[2]).toBe('Abholstelle: Winkel → Markt');
  expect(t.verschil[3]).toBe('Rhythmus: Wekelijks → Tweewekelijks');
  expect(t.verschil[4]).toMatch(/^Nächstes Mal: .+ → .+$/);
  expect(t.verschil[5]).toBe('Gilt auch für B-1');
  expect(t.prijs).toBe('Preis auf Anfrage');
  expect(t.fout409).toBe('Die wiederkehrende Bestellung hat sich inzwischen geändert. Lade sie neu.');
  expect(t.fout500).toBe('Speichern fehlgeschlagen (Status 500).');
  expect(t.weekdagen).toHaveLength(7);
  expect(t.weekdagen[0]).not.toBe('ma');
});
