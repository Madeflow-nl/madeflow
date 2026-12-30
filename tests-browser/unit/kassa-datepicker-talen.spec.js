// Browser-unit-test voor de datumkiezer van de kassa in de paginataal (BO02T031):
// static/js/kassa/datepicker.js. NL blijft woordelijk gelijk (ook zonder catalogus); een andere
// taal krijgt de teksten uit de catalogus, de dagnaam via de gedeelde CalendarUtils.

const { test, expect } = require('@playwright/test');

const EN = {
  'Kies afhaaldatum': 'Choose collection date',
  'Kies bezorgdatum': 'Choose delivery date',
  'Geen afhaaldagen beschikbaar': 'No collection days available',
  'Geen bezorgdagen beschikbaar': 'No delivery days available',
  dicht: 'closed',
  '%(datum)s (gekozen)': '%(datum)s (selected)',
  '%(datum)s (gesloten)': '%(datum)s (closed)',
  '%(datum)s (gesloten, %(reden)s)': '%(datum)s (closed, %(reden)s)',
  '%(datum)s (niet beschikbaar)': '%(datum)s (not available)',
};

async function teksten(page, catalogus, taal) {
  await page.goto('/');
  await page.evaluate(([catalogus, taal]) => {
    document.documentElement.lang = taal;
    if (catalogus) window.django = { gettext: (s) => catalogus[s] || s };
  }, [catalogus, taal]);
  await page.addScriptTag({ url: '/static/js/webshop/calendar-utils.js' });
  await page.addScriptTag({ url: '/static/js/kassa/datepicker.js' });
  return page.evaluate(() => {
    const dag = (extra) => Object.assign({ empty: false, dateStr: '2026-05-06', isAvailable: true }, extra);
    const haal = window.kassaDatePicker({ field: 'pickup' });
    const breng = window.kassaDatePicker({ field: 'delivery' });
    const gekozen = window.kassaDatePicker({ field: 'pickup' });
    gekozen.selectedDate = '2026-05-06';
    return {
      leeg: [haal.fieldLabel(), breng.fieldLabel(), haal.emptyLabel(), breng.emptyLabel()],
      gekozen: gekozen.fieldLabel(),
      tag: haal.dayTag(dag({ isClosed: true })),
      lid: haal.dayAriaLabel(dag({ isSelected: true })),
      dicht: haal.dayAriaLabel(dag({ isClosed: true })),
      dichtReden: haal.dayAriaLabel(dag({ isClosed: true, closedReason: 'Vakantie' })),
      nietBeschikbaar: haal.dayAriaLabel(dag({ isAvailable: false })),
      gewoon: haal.dayAriaLabel(dag()),
    };
  });
}

test('BO02T031 NL zonder catalogus: woordelijk gelijk', async ({ page }) => {
  const t = await teksten(page, null, 'nl');
  expect(t.leeg).toEqual([
    'Kies afhaaldatum', 'Kies bezorgdatum', 'Geen afhaaldagen beschikbaar', 'Geen bezorgdagen beschikbaar',
  ]);
  expect(t.gekozen).toBe('Wo 6 mei');
  expect(t.tag).toBe('dicht');
  expect(t.lid).toBe('Wo 6 mei (gekozen)');
  expect(t.dicht).toBe('Wo 6 mei (gesloten)');
  expect(t.dichtReden).toBe('Wo 6 mei (gesloten, Vakantie)');
  expect(t.nietBeschikbaar).toBe('Wo 6 mei (niet beschikbaar)');
  expect(t.gewoon).toBe('Wo 6 mei');
});

test('BO02T031 EN uit de catalogus: zinnen vertaald en de reden onvertaald', async ({ page }) => {
  const t = await teksten(page, EN, 'en');
  expect(t.leeg).toEqual([
    'Choose collection date', 'Choose delivery date', 'No collection days available', 'No delivery days available',
  ]);
  expect(t.gekozen).toBe('Wed 6 May');
  expect(t.tag).toBe('closed');
  expect(t.lid).toBe('Wed 6 May (selected)');
  expect(t.dicht).toBe('Wed 6 May (closed)');
  expect(t.dichtReden).toBe('Wed 6 May (closed, Vakantie)');
  expect(t.nietBeschikbaar).toBe('Wed 6 May (not available)');
});
