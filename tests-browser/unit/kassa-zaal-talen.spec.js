// Browser-unit-test voor de teksten van de zaal van de kassa in de paginataal (BO02T077):
// static/js/kassa/zaal.js. NL blijft woordelijk gelijk (ook zonder catalogus); een andere taal
// krijgt de teksten uit de catalogus. De foutreden van de server blijft zoals hij komt.

const { test, expect } = require('@playwright/test');

const EN = {
  'De zaal kon niet geladen worden.': 'The room could not be loaded.',
  'Zaal opgeslagen': 'Room saved',
  '%(aantal)s regel(s) naar %(naam)s (bijbestellen)': '%(aantal)s line(s) to %(naam)s (add items)',
  '%(aantal)s regel(s) naar %(naam)s': '%(aantal)s line(s) to %(naam)s',
  '%(naam)s is inmiddels bezet. Toch bijbestellen?': '%(naam)s is occupied now. Add items anyway?',
  'Op %(naam)s gezet': 'Put on %(naam)s',
  '%(naam)s is inmiddels vrij.': '%(naam)s is free now.',
  'Vrijgeven mislukt.': 'Releasing failed.',
  '%(naam)s vrijgegeven': '%(naam)s released',
  'Pin starten mislukt.': 'Starting the card payment failed.',
  '%(naam)s afgerekend (pinterminal)': '%(naam)s paid (card terminal)',
  'Pinbetaling mislukt of afgebroken.': 'Card payment failed or cancelled.',
  'Afrekenen mislukt.': 'Checkout failed.',
  '%(naam)s afgerekend (contant)': '%(naam)s paid (cash)',
  '%(naam)s afgerekend (pin)': '%(naam)s paid (card)',
  '%(breedte)s bij %(diepte)s cm': '%(breedte)s by %(diepte)s cm',
  'Netwerkfout, probeer opnieuw.': 'Network error, please try again.',
  'Niet gelukt.': 'That did not work.',
  'Opslaan mislukt.': 'Saving failed.',
  'Afbreken mislukt.': 'Cancelling failed.',
};

async function uitkomst(page, catalogus) {
  await page.goto('/');
  await page.evaluate((catalogus) => {
    if (catalogus) window.django = { gettext: (s) => catalogus[s] || s };
  }, catalogus);
  await page.addScriptTag({ url: '/static/js/kassa/zaal_bouw.js' });
  await page.addScriptTag({ url: '/static/js/kassa/zaal.js' });
  return page.evaluate(async () => {
    const toasts = [];
    window.showToast = (soort, tekst) => toasts.push(tekst);
    let antwoord = { ok: false, data: null };
    const t1 = { id: 1, naam: 'Terras 1', bezet: true, pos_x: 0, pos_y: 0, shape: 'rond' };
    const z = Object.assign(window.kassaZaalMixin(), {
      orderLines: [{}, {}],
      zaalActief: t1,
      zaalBezig: false,
      zaalVraag: null,
      zaalVraagReden: '',
      zaalTafels: [{ id: 1, naam: 'Terras 1', bezet: true }],
      zaalPin: null,
      _csrf: () => 't',
      cartLinesPayload: () => [],
      clearCart: () => {},
      laadZaal: () => Promise.resolve(),
      _rekVerversActief: () => {},
      _errText: () => '',
      _tafelPayload: () => [],
      _elementPayload: () => [],
      _postZaal: () => Promise.resolve(antwoord),
    });
    const stil = () => new Promise((r) => setTimeout(r, 10));
    const stap = async (res, f) => { antwoord = res; await f(); await stil(); };
    const fout = { ok: false, data: null };
    const goed = { ok: true, data: { tafels: [], elementen: [] } };
    z.zaalVraag = { tafel: t1 };
    const vraag = [z.vraagTekst()];
    z.zaalVraag = { tafel: { naam: 'Vrij', bezet: false } };
    vraag.push(z.vraagTekst());
    await stap(goed, () => z.bewaarZaal());
    await stap(fout, () => z.bewaarZaal());
    await stap(fout, () => z.stuurNaarTafel(t1));
    await stap(goed, () => z.stuurNaarTafel(t1));
    await stap(goed, () => z.opentAfrekenen({ id: 9, naam: 'Terras 9' }));
    await stap(fout, () => z.geefTafelVrij());
    await stap(goed, () => z.geefTafelVrij());
    z.zaalActief = t1;
    await stap(fout, () => z.startTafelPin());
    z.zaalPin = { tafel: t1, order_id: 1 };
    await stap(fout, () => z.afbrekenTafelPin());
    z.zaalActief = t1;
    await stap(fout, () => z.rekenTafelAf('pin'));
    await stap(goed, () => z.rekenTafelAf('contant'));
    z.zaalActief = t1;
    await stap(goed, () => z.rekenTafelAf('pin'));
    const maat = z.maatTekst({ size_x: 2, size_y: 1, shape: 'rond' });
    window.fetch = () => Promise.reject(new Error('offline'));
    await window.kassaZaalMixin()._postZaal.call({ _csrf: () => 't' }, '/x/', {});
    return { toasts, vraag, maat };
  });
}

const NL = [
  'Zaal opgeslagen',
  'Opslaan mislukt.',
  'Niet gelukt.',
  'Op Terras 1 gezet',
  'Terras 9 is inmiddels vrij.',
  'Vrijgeven mislukt.',
  'Terras 1 vrijgegeven',
  'Pin starten mislukt.',
  'Afbreken mislukt.',
  'Afrekenen mislukt.',
  'Terras 1 afgerekend (contant)',
  'Terras 1 afgerekend (pin)',
  'Netwerkfout, probeer opnieuw.',
];

test('BO02T077 NL zonder catalogus: woordelijk gelijk', async ({ page }) => {
  const u = await uitkomst(page, null);
  expect(u.vraag).toEqual(['2 regel(s) naar Terras 1 (bijbestellen)', '2 regel(s) naar Vrij']);
  expect(u.toasts).toEqual(NL);
  expect(u.maat).toBe('2 bij 1 cm');
});

test('BO02T077 EN uit de catalogus', async ({ page }) => {
  const u = await uitkomst(page, EN);
  expect(u.vraag).toEqual(['2 line(s) to Terras 1 (add items)', '2 line(s) to Vrij']);
  expect(u.toasts).toEqual([
    'Room saved',
    'Saving failed.',
    'That did not work.',
    'Put on Terras 1',
    'Terras 9 is free now.',
    'Releasing failed.',
    'Terras 1 released',
    'Starting the card payment failed.',
    'Cancelling failed.',
    'Checkout failed.',
    'Terras 1 paid (cash)',
    'Terras 1 paid (card)',
    'Network error, please try again.',
  ]);
  expect(u.maat).toBe('2 by 1 cm');
});
