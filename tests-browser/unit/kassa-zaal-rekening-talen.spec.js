// Browser-unit-test voor de teksten van de rekening aan tafel in de paginataal (BO02T070):
// static/js/kassa/zaal_rekening.js. NL blijft woordelijk gelijk (ook zonder catalogus); een andere
// taal krijgt de teksten uit de catalogus. De foutreden van de server blijft zoals hij komt.

const { test, expect } = require('@playwright/test');

const EN = {
  'Annuleren mislukt.': 'Cancelling failed.',
  '%(naam)s geannuleerd': '%(naam)s cancelled',
  'Een tafel zonder regels: reken hem af of geef hem vrij.': 'A table without lines: check it out or release it.',
  'Regels bijgewerkt': 'Lines updated',
  'Deelbetaling mislukt.': 'Part payment failed.',
  'Rekening voldaan': 'Bill settled',
  'Deel betaald, nog EUR %(bedrag)s': 'Part paid, EUR %(bedrag)s still to pay',
  'Fooi toegevoegd': 'Tip added',
  'Bon ophalen mislukt.': 'Could not fetch the receipt.',
  'Bon gemaild': 'Receipt emailed',
  'Samenvoegen mislukt.': 'Merging failed.',
  '%(van)s samengevoegd met %(naar)s': '%(van)s merged with %(naar)s',
  '%(van)s (%(vanbedrag)s) samenvoegen met %(doel)s (%(doelbedrag)s): een rekening van %(som)s op %(doel)s.':
    'Merge %(van)s (%(vanbedrag)s) with %(doel)s (%(doelbedrag)s): one bill of %(som)s on %(doel)s.',
  'Verhuizen mislukt.': 'Moving failed.',
  'Verhuisd naar %(naam)s': 'Moved to %(naam)s',
  'Vul een bedrag in.': 'Enter an amount.',
  'Niet gelukt.': 'That did not work.',
};
const EN_CTX = { 'verhuis-stand': { vertrekt: 'leaving', samenvoegen: 'merge', hierheen: 'move here' } };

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
  await page.addScriptTag({ url: '/static/js/kassa/zaal_rekening.js' });
  return page.evaluate(async () => {
    const toasts = [];
    window.showToast = (soort, tekst) => toasts.push(tekst);
    let antwoord = { ok: false, data: null };
    const t1 = { id: 1, naam: 'Terras 1', bedrag: '10.00', bezet: true };
    const t2 = { id: 2, naam: 'Terras 2', bedrag: '5.50', bezet: true };
    const z = Object.assign(window.kassaZaalRekeningMixin(), {
      zaalActief: t1,
      zaalBezig: false,
      rekBezig: false,
      rekRegels: [{ aantal: 0, line_id: 4 }],
      rekBedrag: '2,50',
      rekEmail: 'a@b.nl',
      annuleerReden: 'fout',
      zaalVerhuis: { van: t1, doel: t2 },
      zaalTafels: [],
      zaalBedrag: (x) => '€' + x,
      rekTerug: () => {},
      annuleerSluit: () => {},
      laadZaal: () => Promise.resolve(),
      openTafel: () => {},
      _rekVerversActief: () => {},
      _errText: () => '',
      _uuid: () => 'u',
      _postZaal: () => Promise.resolve(antwoord),
    });
    const stil = () => new Promise((r) => setTimeout(r, 10));
    const stap = async (res, f) => { antwoord = res; await f(); await stil(); };
    const fout = { ok: false, data: null };
    const goed = { ok: true, data: {} };
    await stap(fout, () => z.annuleerTafel());
    await stap(goed, () => z.annuleerTafel());
    z.zaalActief = t1;
    z.rekBewaarRegels();
    await stap(goed, () => z.rekBewaarRegels.call(Object.assign(z, { rekRegels: [{ aantal: 1, line_id: 4 }] })));
    await stap(fout, () => z.rekSplits('contant'));
    await stap({ ok: true, data: { klaar: true } }, () => z.rekSplits('contant'));
    z.zaalActief = t1;
    await stap({ ok: true, data: { klaar: false, openstaand: '7.5' } }, () => z.rekSplits('contant'));
    z.rekBedrag = '2,50';
    await stap(goed, () => z.rekFooi());
    await stap(fout, () => z.rekLaadBon(''));
    await stap({ ok: true, data: { gemaild: true } }, () => z.rekLaadBon('a@b.nl'));
    z.zaalVerhuis = { van: t1, doel: t2 };
    const samen = z.samenvoegTekst();
    const labels = [t1, t2, { id: 3, bezet: false }].map((t) => z.verhuisLabel(t));
    await stap(fout, () => z.bevestigSamenvoegen());
    z.zaalVerhuis = { van: t1, doel: t2 };
    await stap(goed, () => z.bevestigSamenvoegen());
    z.zaalActief = t1;
    await stap(fout, () => z.rekVerhuis(t2));
    await stap(goed, () => z.rekVerhuis(t2));
    z.rekBedrag = '';
    z._rekBedrag();
    return { toasts, samen, labels };
  });
}

const NL_TOASTS = [
  'Annuleren mislukt.',
  'Terras 1 geannuleerd',
  'Een tafel zonder regels: reken hem af of geef hem vrij.',
  'Regels bijgewerkt',
  'Deelbetaling mislukt.',
  'Rekening voldaan',
  'Deel betaald, nog EUR 7,5',
  'Fooi toegevoegd',
  'Bon ophalen mislukt.',
  'Bon gemaild',
  'Samenvoegen mislukt.',
  'Terras 1 samengevoegd met Terras 2',
  'Verhuizen mislukt.',
  'Verhuisd naar Terras 2',
  'Vul een bedrag in.',
];

test('BO02T070 NL zonder catalogus: woordelijk gelijk', async ({ page }) => {
  const u = await uitkomst(page, null);
  expect(u.toasts).toEqual(NL_TOASTS);
  expect(u.samen).toBe('Terras 1 (€10.00) samenvoegen met Terras 2 (€5.50): een rekening van €15.50 op Terras 2.');
  expect(u.labels).toEqual(['vertrekt', 'samenvoegen', 'hierheen']);
});

test('BO02T070 EN uit de catalogus', async ({ page }) => {
  const u = await uitkomst(page, EN);
  expect(u.toasts).toEqual([
    'Cancelling failed.',
    'Terras 1 cancelled',
    'A table without lines: check it out or release it.',
    'Lines updated',
    'Part payment failed.',
    'Bill settled',
    'Part paid, EUR 7,5 still to pay',
    'Tip added',
    'Could not fetch the receipt.',
    'Receipt emailed',
    'Merging failed.',
    'Terras 1 merged with Terras 2',
    'Moving failed.',
    'Moved to Terras 2',
    'Enter an amount.',
  ]);
  expect(u.samen).toBe('Merge Terras 1 (€10.00) with Terras 2 (€5.50): one bill of €15.50 on Terras 2.');
  expect(u.labels).toEqual(['leaving', 'merge', 'move here']);
});
