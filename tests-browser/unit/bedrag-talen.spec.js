// Browser-unit-test voor bedragen in de paginataal (COMMIT_46C002): static/js/webshop/bedrag.js
// en de aanroepers in checkout, mandje en winkel. NL blijft woordelijk de bestaande opmaak;
// EN/DE/FR krijgen een vaste uitkomst, onafhankelijk van de ICU-versie van de browser.

const { test, expect } = require('@playwright/test');
const { loadCheckoutScripts } = require('../helpers/checkout-scripts');

async function boot(page, lang) {
  await page.goto('/');
  await page.evaluate((lang) => {
    document.documentElement.setAttribute('lang', lang);
    window.Alpine = { data(name, factory) { if (name === 'checkout') window.makeCheckout = factory; } };
  }, lang);
  await page.addScriptTag({ url: '/static/js/webshop/bedrag.js' });
  await page.addScriptTag({ url: '/static/js/webshop/calendar-utils.js' });
  await loadCheckoutScripts(page);
  await page.addScriptTag({ url: '/static/js/webshop/winkel-zoeksuggesties.js' });
}

function bedragen(page) {
  return page.evaluate(() => {
    document.dispatchEvent(new Event('alpine:init'));
    const checkout = window.makeCheckout('pickup', {}, false);
    const waarden = [0, 1.5, 1234.56, -4.5];
    return {
      checkout: waarden.map((v) => checkout.formatPrice(v)),
      suggestie: window.WinkelZoeksuggesties.euro('3.10'),
    };
  });
}

test('NL houdt de bestaande opmaak per aanroeper', async ({ page }) => {
  await boot(page, 'nl');
  expect(await bedragen(page)).toEqual({
    checkout: ['€ 0,00', '€ 1,50', '€ 1.234,56', '€ -4,50'],
    suggestie: '€ 3,10',
  });
});

test('EN, DE en FR volgen de gewone notatie van die taal', async ({ page }) => {
  const verwacht = {
    en: ['€0.00', '€1.50', '€1,234.56', '-€4.50'],
    de: ['0,00 €', '1,50 €', '1.234,56 €', '-4,50 €'],
    fr: ['0,00 €', '1,50 €', '1 234,56 €', '-4,50 €'],
  };
  const suggestie = { en: '€3.10', de: '3,10 €', fr: '3,10 €' };
  for (const lang of Object.keys(verwacht)) {
    await boot(page, lang);
    expect(await bedragen(page)).toEqual({ checkout: verwacht[lang], suggestie: suggestie[lang] });
  }
});

test('zonder bedrag.js blijft elke taal de NL-opmaak houden (geen fout)', async ({ page }) => {
  await page.goto('/');
  await page.evaluate(() => document.documentElement.setAttribute('lang', 'en'));
  await page.addScriptTag({ url: '/static/js/webshop/winkel-zoeksuggesties.js' });
  expect(await page.evaluate(() => window.WinkelZoeksuggesties.euro(2))).toBe('€ 2,00');
});
