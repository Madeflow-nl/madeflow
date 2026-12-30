// Browser-unit-test voor de teksten van het zaal bewerken in de paginataal (BO02T079):
// static/js/kassa/zaal_bewerken.js. NL blijft woordelijk gelijk (ook zonder catalogus); een andere
// taal krijgt de teksten uit de catalogus. Standaardnamen die de software voorstelt ("Tafel 1")
// volgen de taal; namen die de bakkerij zelf typt blijven zoals ze zijn.

const { test, expect } = require('@playwright/test');

const EN = {
  'Zet een deur op een muur.': 'Put a door on a wall.',
  'Zet een raam op een muur.': 'Put a window on a wall.',
  'Sla de zaal eerst op.': 'Save the room first.',
  '%(naam)s is vrij. Zet er iets op met "Tafel opslaan" op de Kassa-tab.':
    '%(naam)s is free. Put something on it with "Save table" on the Till tab.',
  'Zaalmaat opslaan mislukt.': 'Saving the room size failed.',
  '%(naam)s heeft een lopende bestelling.': '%(naam)s has an order in progress.',
};
const EN_CTX = { standaardnaam: { Zone: 'Zone', 'Tafel %(nummer)s': 'Table %(nummer)s' } };

async function uitkomst(page, catalogus) {
  await page.goto('/');
  await page.evaluate(([catalogus, ctx]) => {
    if (catalogus) {
      window.django = {
        gettext: (s) => catalogus[s] || s,
        pgettext: (c, s) => (ctx[c] && ctx[c][s]) || s,
      };
    }
  }, [catalogus, EN_CTX]);
  await page.addScriptTag({ url: '/static/js/kassa/zaal_bouw.js' });
  await page.addScriptTag({ url: '/static/js/kassa/zaal_bewerken.js' });
  return page.evaluate(async () => {
    const toasts = [];
    window.showToast = (soort, tekst) => toasts.push(tekst);
    const z = Object.assign(window.kassaZaalBewerkMixin(), {
      zaalElementen: [],
      zaalTafels: [{ naam: 'Terras 1' }],
      zaalWijzigingen: false,
      zaalEdit: false,
      zaalHint: '',
      zaalBezig: false,
      zaalVerhuis: null,
      zaalSelectie: null,
      zaalBreedte: 1000,
      zaalDiepte: 900,
      zaalVorm: 'rechthoek',
      openTafel: () => {},
      _errText: () => '',
      _postZaal: () => Promise.resolve({ ok: false, data: null }),
    });
    const punt = { x: 100, y: 100 };
    z._plaatsInMuur(punt, 'deur');
    z._plaatsInMuur(punt, 'raam');
    z._plaatsTafel(punt, 'rond');
    z._plaatsTafel(punt, 'vierkant');
    z._plaatsBlok(punt, 'zonelabel');
    z.tikTafel({ naam: 'Nieuw', id: null }, null);
    z.tikTafel({ naam: 'Terras 1', id: 4, bezet: false }, null);
    await z._zaalMaatToepassen();
    await new Promise((r) => setTimeout(r, 10));
    z.zaalSelectie = { naam: 'Terras 2', bezet: true };
    z.selectieIsTafel = () => true;
    z.verwijderSelectie();
    return {
      toasts,
      namen: z.zaalTafels.map((t) => t.naam),
      zone: z.zaalElementen.map((e) => e.label),
      hint: z.zaalHint,
    };
  });
}

test('BO02T079 NL zonder catalogus: woordelijk gelijk', async ({ page }) => {
  const u = await uitkomst(page, null);
  expect(u.toasts).toEqual([
    'Zet een deur op een muur.',
    'Zet een raam op een muur.',
    'Sla de zaal eerst op.',
    'Zaalmaat opslaan mislukt.',
    'Terras 2 heeft een lopende bestelling.',
  ]);
  expect(u.namen).toEqual(['Terras 1', 'Tafel 2', 'Tafel 3']);
  expect(u.zone).toEqual(['Zone']);
  expect(u.hint).toBe('Terras 1 is vrij. Zet er iets op met "Tafel opslaan" op de Kassa-tab.');
});

test('BO02T079 EN uit de catalogus', async ({ page }) => {
  const u = await uitkomst(page, EN);
  expect(u.toasts).toEqual([
    'Put a door on a wall.',
    'Put a window on a wall.',
    'Save the room first.',
    'Saving the room size failed.',
    'Terras 2 has an order in progress.',
  ]);
  expect(u.namen).toEqual(['Terras 1', 'Table 2', 'Table 3']);
  expect(u.hint).toBe('Terras 1 is free. Put something on it with "Save table" on the Till tab.');
});
