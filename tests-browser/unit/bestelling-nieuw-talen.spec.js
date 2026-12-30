// Browser-unit-test voor order-create.js in de paginataal (BO04T069): toasts bij toevoegen en zoeken.

const { test, expect } = require('@playwright/test');

const DE = {
  '%(product)s toegevoegd': '%(product)s hinzugefügt',
  'Losse verkoop': 'Freier Verkauf',
  'Klant zoeken mislukt': 'Kundensuche fehlgeschlagen',
};

async function boot(page, catalogus) {
  await page.goto('/');
  await page.evaluate((catalogus) => {
    if (catalogus) {
      window.django = { gettext: (s) => catalogus[s] || s };
    }
    window.__toasts = [];
    window.showToast = (soort, tekst) => window.__toasts.push(tekst);
    window.fetch = () => Promise.resolve({ ok: false, status: 500 });
    window.Alpine = { data(naam, fabriek) { window.__oc = fabriek(); } };
  }, catalogus);
  await page.addScriptTag({ url: '/static/js/backoffice/bedrag.js' });
  await page.addScriptTag({ url: '/static/js/order-create.js' });
  await page.evaluate(() => document.dispatchEvent(new Event('alpine:init')));
}

function teksten(page) {
  return page.evaluate(async () => {
    const o = window.__oc;
    o._addFreeToCart({ freeAmount: '5', qty: 1 });
    o.customerQuery = 'ab';
    o.searchCustomers();
    await new Promise((r) => setTimeout(r, 50));
    return window.__toasts;
  });
}

test('BO04T069 NL zonder catalogus: teksten woordelijk gelijk', async ({ page }) => {
  await boot(page, null);
  expect(await teksten(page)).toEqual(['Losse verkoop toegevoegd', 'Klant zoeken mislukt']);
});

test('BO04T069 DE: hele zinnen uit de catalogus', async ({ page }) => {
  await boot(page, DE);
  expect(await teksten(page)).toEqual(['Freier Verkauf hinzugefügt', 'Kundensuche fehlgeschlagen']);
});

test('BO04T070 betaalverzoekzin: e-mailadres geescaped in een span', async ({ page }) => {
  await boot(page, null);
  const html = await page.evaluate(() => {
    const o = window.__oc;
    o.customerType = 'new';
    o.newCustomer.email = '<b>x@y.nl';
    return o.betaalverzoekHtml('Mail naar %(email)s.', 'het adres');
  });
  expect(html).toBe('Mail naar <span class="to">&lt;b&gt;x@y.nl</span>.');
  const leeg = await page.evaluate(() => {
    const o = window.__oc;
    o.newCustomer.email = '';
    return o.betaalverzoekHtml('Mail naar %(email)s.', 'het adres');
  });
  expect(leeg).toBe('Mail naar <span class="to">het adres</span>.');
});

// NL-23g: het overzicht van een nieuwe bestelling toont bedragen via de gedeelde hulp, gelijk aan
// de productkiezer ernaast; het bedrag dat naar de server gaat blijft een kale tekst met punt.
function bedragen(page, lang) {
  return page.evaluate((lang) => {
    document.documentElement.setAttribute('lang', lang);
    const o = window.__oc;
    o.orderLines = [];
    o._addFreeToCart({ freeAmount: '1128.55', qty: 2 });
    return {
      regel: window.formatPrice(o.orderLines[0].lineTotal),
      totaal: window.formatPrice(o.orderTotal),
      negatief: window.formatPrice(-1128.55),
      rekenwaarde: [o.orderLines[0].lineTotal, o.orderTotal, o.orderLines[0].freeAmount],
    };
  }, lang);
}

test('NL-23g NL: regel en totaal met duizendpunt, rekenwaarden ongemoeid', async ({ page }) => {
  await boot(page, null);
  expect(await bedragen(page, 'nl')).toEqual({
    regel: '€ 2.257,10', totaal: '€ 2.257,10', negatief: '-€ 1.128,55', rekenwaarde: [2257.1, 2257.1, '1128.55'],
  });
});

test('NL-23g DE: regel en totaal volgen de paginataal', async ({ page }) => {
  await boot(page, DE);
  const t = await bedragen(page, 'de');
  expect([t.regel, t.negatief]).toEqual(['2.257,10\u00a0€', '-1.128,55\u00a0€']);
  expect(t.rekenwaarde).toEqual([2257.1, 2257.1, '1128.55']);
});
