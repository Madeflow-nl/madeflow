// Browser-unit-test voor de meldingenbel in de paginataal (BO01T017): static/js/alert-bell.js.
// "Tijd geleden" met hele zinnen per eenheid, knopteksten van het synchroniseren en de datum.
// NL blijft woordelijk gelijk (ook zonder catalogus).

const { test, expect } = require('@playwright/test');

const EN = {
  'zojuist': 'just now',
  'Bezig…': 'Working…',
  'Fout': 'Error',
  '%(aantal)s min geleden': ['%(aantal)s min ago', '%(aantal)s min ago'],
  '%(aantal)s uur geleden': ['%(aantal)s hour ago', '%(aantal)s hours ago'],
  '%(aantal)s dag(en) geleden': ['%(aantal)s day ago', '%(aantal)s days ago'],
  '%(aantal)s product(en) gesynchroniseerd': ['%(aantal)s product synced', '%(aantal)s products synced'],
};
const FR = {
  'zojuist': 'à l’instant',
  '%(aantal)s uur geleden': ['il y a %(aantal)s heure', 'il y a %(aantal)s heures'],
  '%(aantal)s dag(en) geleden': ['il y a %(aantal)s jour', 'il y a %(aantal)s jours'],
};

async function boot(page, catalogus, taal) {
  await page.goto('/');
  await page.evaluate(({ catalogus, taal }) => {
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
    window.Alpine = { data(naam, fabriek) { window.__bel = fabriek(); } };
  }, { catalogus, taal });
  await page.addScriptTag({ url: '/static/js/alert-bell.js' });
  await page.evaluate(() => document.dispatchEvent(new Event('alpine:init')));
}

function geleden(page, seconden) {
  return page.evaluate((seconden) => window.__bel.timeAgo(new Date(Date.now() - seconden * 1000).toISOString()), seconden);
}

function synchroniseer(page, aantal) {
  return page.evaluate(async (aantal) => {
    window.fetch = () => Promise.resolve({ json: () => Promise.resolve({ synced_count: aantal }) });
    const knop = document.createElement('button');
    document.body.appendChild(knop);
    knop.addEventListener('click', () => window.__bel.syncAll({ id: 1, related_object_id: 7 }));
    knop.click();
    const tussen = knop.textContent;
    await new Promise((r) => setTimeout(r, 50));
    return [tussen, knop.textContent];
  }, aantal);
}

test('BO01T017 NL zonder catalogus: tijd geleden woordelijk gelijk', async ({ page }) => {
  await boot(page, null, 'nl');
  expect(await geleden(page, 10)).toBe('zojuist');
  expect(await geleden(page, 5 * 60)).toBe('5 min geleden');
  expect(await geleden(page, 3 * 3600)).toBe('3 uur geleden');
  expect(await geleden(page, 2 * 86400)).toBe('2 dag(en) geleden');
  expect(await geleden(page, 10 * 86400)).toMatch(/^\d{1,2}-\d{1,2}-\d{4}$/);
});

test('BO01T017 NL zonder catalogus: synchroniseerknop woordelijk gelijk', async ({ page }) => {
  await boot(page, null, 'nl');
  expect(await synchroniseer(page, 3)).toEqual(['Bezig…', '3 product(en) gesynchroniseerd']);
});

test('BO01T017 EN: enkelvoud en meervoud per eenheid, datum als dd/mm/jjjj', async ({ page }) => {
  await boot(page, EN, 'en');
  expect(await geleden(page, 10)).toBe('just now');
  expect(await geleden(page, 5 * 60)).toBe('5 min ago');
  expect(await geleden(page, 3600 + 5)).toBe('1 hour ago');
  expect(await geleden(page, 3 * 3600)).toBe('3 hours ago');
  expect(await geleden(page, 86400 + 5)).toBe('1 day ago');
  expect(await geleden(page, 2 * 86400)).toBe('2 days ago');
  expect(await geleden(page, 10 * 86400)).toMatch(/^\d{2}\/\d{2}\/\d{4}$/);
  expect(await synchroniseer(page, 1)).toEqual(['Working…', '1 product synced']);
  expect(await synchroniseer(page, 4)).toEqual(['Working…', '4 products synced']);
});

test('BO01T017 FR: hele zinnen uit de catalogus, ontbrekende tekst valt terug op NL', async ({ page }) => {
  await boot(page, FR, 'fr');
  expect(await geleden(page, 10)).toBe('à l’instant');
  expect(await geleden(page, 3600 + 5)).toBe('il y a 1 heure');
  expect(await geleden(page, 2 * 86400)).toBe('il y a 2 jours');
  expect(await geleden(page, 5 * 60)).toBe('5 min geleden');
  expect(await geleden(page, 10 * 86400)).toMatch(/^\d{2}\/\d{2}\/\d{4}$/);
});
