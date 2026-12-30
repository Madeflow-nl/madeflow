// Browser-unit-test voor de telstaat van het scherm Massabalans in de paginataal (BO16T017):
// static/js/sourcing/massabalans.js. NL blijft woordelijk gelijk (ook zonder catalogus); een andere taal
// krijgt hele zinnen uit de catalogus, met het meervoud van die taal.

const { test, expect } = require('@playwright/test');

const FR = {
  gettext: {
    'Geen regels ingevuld': 'Aucune ligne renseignée',
    'Tellingen opslaan': 'Enregistrer les comptages',
    'Vul minimaal één geteld gewicht in.': 'Saisissez au moins un poids compté.',
    'Opslaan mislukt - probeer opnieuw.': 'Échec de l’enregistrement - réessayez.',
    'Netwerkfout - probeer opnieuw.': 'Erreur réseau - réessayez.',
    'Archiveren mislukt - probeer opnieuw.': 'Échec de l’archivage - réessayez.',
  },
  plural: {
    '%(aantal)s regel ingevuld': ['%(aantal)s ligne renseignée', '%(aantal)s lignes renseignées'],
    '%(aantal)s telling opslaan': ['Enregistrer %(aantal)s comptage', 'Enregistrer %(aantal)s comptages'],
  },
};

async function boot(page, catalogus) {
  await page.goto('/');
  await page.evaluate((catalogus) => {
    delete window.django;
    localStorage.clear();
    if (catalogus) {
      window.django = {
        gettext: (s) => catalogus.gettext[s] || s,
        // Frans: 0 en 1 zijn enkelvoud.
        ngettext: (een, meer, n) => {
          const eigen = catalogus.plural[een];
          if (eigen) return n > 1 ? eigen[1] : eigen[0];
          return n === 1 ? een : meer;
        },
      };
    }
  }, catalogus);
  await page.addScriptTag({ url: '/static/js/sourcing/massabalans.js' });
}

function teksten(page) {
  return page.evaluate(async () => {
    const uit = {};
    const s = window.massabalansScherm('/v', '2026-05-01', '2026-05-31', '/a');
    s.teldatum = '2026-05-10';
    uit.nul = [s.draftCountLabel(), s.saveLabel()];
    s.updateDraft(1, '2,5');
    uit.een = [s.draftCountLabel(), s.saveLabel()];
    s.updateDraft(2, '1');
    s.updateDraft(3, '4');
    uit.drie = [s.draftCountLabel(), s.saveLabel()];

    const leeg = window.massabalansScherm('/v', '2026-05-01', '2026-05-31', '/a');
    await leeg.bulkOpslaan();
    uit.leeg = leeg.error;

    const stuk = () => Promise.reject(new Error('uit'));
    const antwoord = () => Promise.resolve({ ok: false, json: () => Promise.resolve({}) });
    s.csrf = () => 'x';
    window.fetch = antwoord;
    await s.bulkOpslaan();
    uit.opslaan = s.error;
    window.fetch = stuk;
    await s.bulkOpslaan();
    uit.netwerk = s.error;
    window.fetch = antwoord;
    await s.archiveerNu();
    uit.archiveer = s.archiveerError;
    window.fetch = stuk;
    await s.archiveerNu();
    uit.archiveerNetwerk = s.archiveerError;
    return uit;
  });
}

test('BO16T017 NL zonder catalogus: telstaat woordelijk gelijk', async ({ page }) => {
  await boot(page, null);
  expect(await teksten(page)).toEqual({
    nul: ['Geen regels ingevuld', 'Tellingen opslaan'],
    een: ['1 regel ingevuld', '1 telling opslaan'],
    drie: ['3 regels ingevuld', '3 tellingen opslaan'],
    leeg: 'Vul minimaal één geteld gewicht in.',
    opslaan: 'Opslaan mislukt - probeer opnieuw.',
    netwerk: 'Netwerkfout - probeer opnieuw.',
    archiveer: 'Archiveren mislukt - probeer opnieuw.',
    archiveerNetwerk: 'Netwerkfout - probeer opnieuw.',
  });
});

test('BO16T017 FR: hele zinnen met het meervoud uit de catalogus', async ({ page }) => {
  await boot(page, FR);
  expect(await teksten(page)).toEqual({
    nul: ['Aucune ligne renseignée', 'Enregistrer les comptages'],
    een: ['1 ligne renseignée', 'Enregistrer 1 comptage'],
    drie: ['3 lignes renseignées', 'Enregistrer 3 comptages'],
    leeg: 'Saisissez au moins un poids compté.',
    opslaan: 'Échec de l’enregistrement - réessayez.',
    netwerk: 'Erreur réseau - réessayez.',
    archiveer: 'Échec de l’archivage - réessayez.',
    archiveerNetwerk: 'Erreur réseau - réessayez.',
  });
});
