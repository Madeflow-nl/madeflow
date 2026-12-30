// Lege bakkerij: de hoofdschermen van de backoffice laden zonder scriptfouten.
//
// Waarom: een gevulde testbakkerij verbergt fouten. Op een bakkerij zonder
// producten gaf Productie zeven scriptfouten, omdat de template de
// matrixgegevens alleen bij has_data meegaf (nalooplijst punt 52).
//
// Zo maak je de lege bakkerij (lokaal, eigen database):
//   python manage.py create_tenant --help      (naam, slug en eigenaar kiezen)
//   python manage.py runserver 8000
// en log je in als de eigenaar van die bakkerij. Geen producten, klanten of
// bestellingen aanmaken: leeg is hier het punt.
//
// Draaien (inloggegevens komen uit de omgeving, nooit in dit bestand):
//   RENDER_LEGE_BAKKERIJ=1 RENDER_USER=<gebruiker> RENDER_PASS=<wachtwoord> \
//     npm run render -- lege-bakkerij-scriptfouten --project=render-desktop
//
// Zonder RENDER_LEGE_BAKKERIJ=1 slaat de spec zichzelf over, zodat een gewone
// render-check (render.spec.js, zelfde map) hem niet ongevraagd meedraait
// tegen een gevulde bakkerij.
const { test, expect } = require('@playwright/test');

// De hoofdschermen uit core/navigatie.py.
const SCHERMEN = [
  '/orders/',
  '/orders/create/',
  '/production/',
  '/production/winkelvoorraad/',
  '/products/',
  '/recipes/',
  '/recipes/ingredienten/',
  '/leveringen/wachtrij/',
  '/customers/',
  '/orders/facturen/',
  '/orders/rapportage/',
  '/settings/',
];

// De lokale devserver heeft de gegenereerde taalcatalogus niet (die staat op de
// server in /opt/madeflow-generated-static, zie docs/features/meertaligheid.md);
// het laden ervan geeft lokaal op elk scherm een 404 in de console. Dat is de
// omgeving, geen fout van het scherm: de scripts vallen terug op Nederlands.
const LOKAAL_AFWEZIG = /\/static\/i18n\/[a-z]{2}\.js(\?.*)?$/;

test.describe('lege bakkerij: geen scriptfouten', () => {
  test.skip(
    !process.env.RENDER_LEGE_BAKKERIJ,
    'Zet RENDER_LEGE_BAKKERIJ=1 en log in op een bakkerij zonder producten.'
  );

  for (const route of SCHERMEN) {
    test(`geen scriptfouten op ${route}`, async ({ page }) => {
      const fouten = [];
      page.on('pageerror', (fout) => fouten.push(`pageerror: ${fout.message}`));
      page.on('console', (bericht) => {
        if (bericht.type() !== 'error') return;
        const bron = bericht.location().url || '';
        if (LOKAAL_AFWEZIG.test(bron)) return;
        fouten.push(`console: ${bericht.text()} (${bron})`);
      });

      const antwoord = await page.goto(route);
      expect(antwoord.status(), `status van ${route}`).toBe(200);
      expect(new URL(page.url()).pathname, 'niet doorgestuurd naar inloggen').not.toMatch(/^\/login/);
      // Alpine en de naladende lijsten krijgen de tijd om te starten.
      await page.waitForLoadState('networkidle');

      expect(fouten, `scriptfouten op ${route}`).toEqual([]);
    });
  }
});
