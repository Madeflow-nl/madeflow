// Browser-unit-test voor de kopieer-modal van de productiematrix in de paginataal (BO03T010):
// static/js/backoffice/kopieer-modal.js. NL blijft woordelijk gelijk (ook zonder catalogus).

const { test, expect } = require('@playwright/test');

const DE = {
  "Kopieer extra's naar %(dag)s": 'Extras kopieren nach %(dag)s',
  'Kopiëren mislukt.': 'Kopieren fehlgeschlagen.',
  '%(aantal)s overgeslagen: %(namen)s (gearchiveerd).': '%(aantal)s übersprungen: %(namen)s (archiviert).',
  "Dit vervangt de extra's van %(dag)s: %(nieuw)s nieuw, %(overschreven)s overschreven.":
    'Dies ersetzt die Extras vom %(dag)s: %(nieuw)s neu, %(overschreven)s überschrieben.',
  "Dit vervangt de extra's van %(dag)s: %(nieuw)s nieuw, %(overschreven)s overschreven, %(gelijk)s blijft gelijk.": [
    'Dies ersetzt die Extras vom %(dag)s: %(nieuw)s neu, %(overschreven)s überschrieben, %(gelijk)s bleibt gleich.',
    'Dies ersetzt die Extras vom %(dag)s: %(nieuw)s neu, %(overschreven)s überschrieben, %(gelijk)s bleiben gleich.',
  ],
};

async function boot(page, taal, catalogus) {
  await page.goto('/');
  await page.evaluate(({ taal, catalogus }) => {
    document.documentElement.setAttribute('lang', taal);
    if (catalogus) {
      window.django = {
        gettext: (s) => (typeof catalogus[s] === 'string' ? catalogus[s] : s),
        ngettext: (een, meer, n) => {
          const eigen = catalogus[een];
          if (eigen) return n === 1 ? eigen[0] : eigen[1];
          return n === 1 ? een : meer;
        },
      };
    }
    window.Alpine = { store(naam, winkel) { window.__k = winkel; } };
  }, { taal, catalogus });
  await page.addScriptTag({ url: '/static/js/backoffice/kopieer-modal.js' });
  await page.evaluate(() => document.dispatchEvent(new Event('alpine:init')));
}

function teksten(page) {
  return page.evaluate(async () => {
    const k = window.__k;
    k.doel = '2026-11-20';
    k.bron = '2026-11-18';
    const uit = [k.titel];
    k.voorbeeld = { nieuw: 2, overschreven: 1, gelijk: 0, regels: [{ status: 'overgeslagen', naam: 'Desem' }] };
    uit.push(k.samenvatting, k.overgeslagen, k.samenvattingWaarom);
    k.voorbeeld.gelijk = 1;
    uit.push(k.samenvatting);
    k.voorbeeld.gelijk = 3;
    uit.push(k.samenvatting);
    window.fetch = () => Promise.reject(new Error('uit'));
    k.copyUrl = '/x';
    k.voorbeeld = { success: true };
    await k.kopieer();
    uit.push(k.fout);
    return uit;
  });
}

test('BO03T010 NL zonder catalogus: teksten woordelijk gelijk', async ({ page }) => {
  await boot(page, 'nl', null);
  const t = await teksten(page);
  expect(t[0]).toBe("Kopieer extra's naar vr 20 nov");
  expect(t[1]).toBe("Dit vervangt de extra's van vr 20 nov: 2 nieuw, 1 overschreven.");
  expect(t[2]).toBe('1 overgeslagen: Desem (gearchiveerd).');
  expect(t[3]).toBe('Producten die op wo 18 nov geen extra hadden, laten we op vr 20 nov staan zoals ze zijn.');
  expect(t[4]).toBe("Dit vervangt de extra's van vr 20 nov: 2 nieuw, 1 overschreven, 1 blijft gelijk.");
  expect(t[5]).toBe("Dit vervangt de extra's van vr 20 nov: 2 nieuw, 1 overschreven, 3 blijven gelijk.");
  expect(t[6]).toBe('Kopiëren mislukt.');
});

test('BO03T010 DE: hele zinnen uit de catalogus, datum in de paginataal', async ({ page }) => {
  await boot(page, 'de', DE);
  const t = await teksten(page);
  expect(t[0]).toBe('Extras kopieren nach Fr., 20. Nov.');
  expect(t[1]).toBe('Dies ersetzt die Extras vom Fr., 20. Nov.: 2 neu, 1 überschrieben.');
  expect(t[2]).toBe('1 übersprungen: Desem (archiviert).');
  expect(t[4]).toContain('1 bleibt gleich.');
  expect(t[5]).toContain('3 bleiben gleich.');
  expect(t[6]).toBe('Kopieren fehlgeschlagen.');
});
