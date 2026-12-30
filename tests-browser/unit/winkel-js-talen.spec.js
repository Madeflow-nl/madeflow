// Browser-unit-test voor batch 46T006: dagnamen, toasts en labels van de winkel in de
// paginataal (static/js/webshop/cart-availability.js, products-page.js, reorder.js).
//
// NL blijft woordelijk gelijk (ook zonder catalogus); een andere paginataal krijgt hele
// zinnen uit de catalogus met de dagnaam in die taal. De nep-catalogus staat er vóór de
// scripts, zoals language_catalog_url hem in base.html zet. Productnamen blijven letterlijk.

const { test, expect } = require('@playwright/test');

const FR = {
  'Alles': 'Tout',
  'Beschikbaar op %(dagen)s': 'Disponible le %(dagen)s',
  'Alleen op zondag': 'Uniquement le dimanche',
  'Nog %(aantal)s beschikbaar': 'Plus que %(aantal)s',
  'Alles in je mandje': 'Tout est dans votre panier',
  'Niet meer beschikbaar': 'Plus disponible',
  '%(aantal)s× %(naam)s in je mandje': '%(aantal)s× %(naam)s dans votre panier',
  '%(naam)s in je mandje': '%(naam)s dans votre panier',
  'Afhalen bij %(naam)s': 'Retrait chez %(naam)s',
};

async function boot(page, taal, catalogus) {
  await page.goto('/');
  await page.evaluate(([taal, catalogus]) => {
    document.documentElement.setAttribute('lang', taal);
    if (catalogus) {
      window.django = {
        gettext: (s) => catalogus[s] || s,
        pgettext: (c, s) => (c === 'dagen' && s === 'en' ? 'et' : s),
        ngettext: (a, b, n) => {
          const eigen = catalogus.__meervoud && catalogus.__meervoud[a];
          if (eigen) return n === 1 ? eigen[0] : eigen[1];
          return n > 1
            ? '%(aantal)s lignes ne sont plus disponibles'
            : '%(aantal)s ligne n’est plus disponible';
        },
      };
    }
    window.__factories = {};
    window.Alpine = { data: (name, fn) => { window.__factories[name] = fn; } };
  }, [taal, catalogus]);
  await page.addScriptTag({ url: '/static/js/webshop/cart-availability.js' });
  await page.addScriptTag({ url: '/static/js/webshop/reorder.js' });
  await page.addScriptTag({ url: '/static/js/webshop/products-page.js' });
  await page.evaluate(() => document.dispatchEvent(new Event('alpine:init')));
}

function lees(page) {
  return page.evaluate(() => {
    const w = window.__factories.webshop();
    w.categories = [];
    w.cartQuantities = {};
    const uit = {
      tab: w.tabItems()[0].name,
      lang: w.availDaysLabel({ available_days: [1, 3, 5] }, true),
      kort: w.availDaysLabel({ available_days: [6, 7] }),
      zondag: w.availDaysLabel({ available_days: [7] }),
      badge: w.availDaysBadgeDays({ available_days: [3, 5] }),
      overgeslagen: [window.reorderOvergeslagenTekst(1), window.reorderOvergeslagenTekst(3)],
    };
    w.remainingForCustomer = () => 2;
    uit.rest = w.availabilityLabel({ id: 1 });
    w.remainingForCustomer = () => 0;
    uit.op = w.availabilityLabel({ id: 1 });
    w.showToast(2, 'Pain aux céréales');
    uit.toastMeer = w.toastMessage;
    w.showToast(1, 'Pain aux céréales');
    uit.toastEen = w.toastMessage;
    clearTimeout(w.toastTimer);
    return uit;
  });
}

test('NL zonder catalogus: woordelijk gelijk aan vroeger', async ({ page }) => {
  await boot(page, 'nl', null);
  expect(await lees(page)).toEqual({
    tab: 'Alles',
    lang: 'Beschikbaar op maandag, woensdag en vrijdag',
    kort: 'za + zo',
    zondag: 'Alleen op zondag',
    badge: 'woensdag & vrijdag',
    overgeslagen: ['1 regel is niet meer beschikbaar', '3 regels zijn niet meer beschikbaar'],
    rest: 'Nog 2 beschikbaar',
    op: 'Niet meer beschikbaar',
    toastMeer: '2× Pain aux céréales in je mandje',
    toastEen: 'Pain aux céréales in je mandje',
  });
});

test('FR: hele zinnen uit de catalogus, dagnamen in het Frans, productnaam letterlijk', async ({ page }) => {
  await boot(page, 'fr', FR);
  expect(await lees(page)).toEqual({
    tab: 'Tout',
    lang: 'Disponible le lundi, mercredi et vendredi',
    kort: 'sam. + dim.',
    zondag: 'Uniquement le dimanche',
    badge: 'mercredi & vendredi',
    overgeslagen: ['1 ligne n’est plus disponible', '3 lignes ne sont plus disponibles'],
    rest: 'Plus que 2',
    op: 'Plus disponible',
    toastMeer: '2× Pain aux céréales dans votre panier',
    toastEen: 'Pain aux céréales dans votre panier',
  });
});

test('EN: dagnamen via Intl, ook in de gedeelde dagformatter', async ({ page }) => {
  await boot(page, 'en', null);
  const uit = await page.evaluate(() => [
    window.CartAvailability.formatDaysTaal([3, 5, 6]),
    window.CartAvailability.dagNaam(7),
    window.CartAvailability.formatDays([3, 5]),
  ]);
  // formatDays zelf blijft NL voor de zinnen die nog niet vertaald zijn.
  expect(uit).toEqual(['Wednesday, Friday & Saturday', 'Sunday', 'woensdag & vrijdag']);
});

test('herbestellen: het event draagt de hele zin, de pagina toont die', async ({ page }) => {
  await boot(page, 'fr', FR);
  const tekst = await page.evaluate(() => {
    document.body.insertAdjacentHTML('beforeend', '<script type="application/json" id="r">[]</script>');
    let gezien = null;
    window.addEventListener('reorder-skipped', (e) => { gezien = e.detail.tekst; });
    window.reorderFromOrder('r', 2);
    return gezien;
  });
  expect(tekst).toBe('2 lignes ne sont plus disponibles');
});

test('productpaneel: beoordelingen met meervoud en toeslag per stuk (46T009)', async ({ page }) => {
  await boot(page, 'nl', null);
  const nl = await page.evaluate(() => {
    const w = window.__factories.webshop();
    return [w.beoordelingenTekst(1), w.beoordelingenTekst(12), w.perStukTekst('1.50')];
  });
  expect(nl).toEqual(['1 beoordeling', '12 beoordelingen', '+€ 1,50 per stuk']);
  await boot(page, 'en', {
    '+%(prijs)s per stuk': '+%(prijs)s each',
    __meervoud: { '%(aantal)s beoordeling': ['%(aantal)s review', '%(aantal)s reviews'] },
  });
  const en = await page.evaluate(() => {
    const w = window.__factories.webshop();
    return [w.beoordelingenTekst(1), w.beoordelingenTekst(3), w.perStukTekst('1.50')];
  });
  expect(en).toEqual(['1 review', '3 reviews', '+€ 1,50 each']);
});
