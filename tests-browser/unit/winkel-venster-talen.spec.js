// Browser-unit-test voor batch 46T016: de knop in het productvenster (winkel-rijen.js,
// vensterKnop), de boekknop en de variantstatus (products-page.js) in de paginataal.
//
// NL blijft woordelijk gelijk (ook zonder catalogus), op één verbetering na: "1 dag" in
// plaats van "1 dagen". Een andere paginataal krijgt hele zinnen uit de catalogus, de
// boekdag in die taal. Een eigen "even op"-tekst van de bakker blijft letterlijk.

const { test, expect } = require('@playwright/test');

const FR = {
  'Niet beschikbaar': 'Indisponible',
  'Uitverkocht': 'Épuisé',
  'Kies een formaat': 'Choisissez un format',
  'In mandje': 'Ajouter au panier',
  'In mandje · %(bedrag)s': 'Ajouter au panier · %(bedrag)s',
  'Kies je datum': 'Choisissez votre date',
  'Kies je %(dag)s': 'Choisissez votre %(dag)s',
  'Niet op deze datum': 'Pas à cette date',
  'Op bestelling': 'Sur commande',
  'Nog %(aantal)s': 'Plus que %(aantal)s',
  'Op voorraad': 'En stock',
  __meervoud: {
    'Op bestelling, %(aantal)s dag': ['Sur commande, %(aantal)s jour', 'Sur commande, %(aantal)s jours'],
  },
};

async function boot(page, taal, catalogus) {
  await page.goto('/');
  await page.evaluate(([taal, catalogus]) => {
    document.documentElement.setAttribute('lang', taal);
    if (catalogus) {
      window.django = {
        gettext: (s) => catalogus[s] || s,
        pgettext: (c, s) => s,
        ngettext: (a, b, n) => {
          const eigen = catalogus.__meervoud[a];
          if (eigen) return n === 1 ? eigen[0] : eigen[1];
          return n === 1 ? a : b;
        },
      };
    }
    window.__factories = {};
    window.Alpine = { data: (name, fn) => { window.__factories[name] = fn; } };
  }, [taal, catalogus]);
  await page.addScriptTag({ url: '/static/js/webshop/cart-availability.js' });
  await page.addScriptTag({ url: '/static/js/webshop/winkel-rijen.js' });
  await page.addScriptTag({ url: '/static/js/webshop/products-page.js' });
  await page.evaluate(() => document.dispatchEvent(new Event('alpine:init')));
}

function lees(page) {
  return page.evaluate(() => {
    const r = window.WinkelRijen;
    const w = window.__factories.webshop();
    const brood = { name: 'Desembrood', price: '6.90' };
    const koffie = { name: 'Colombia', variants: [{ id: 1 }] };
    return {
      venster: [
        r.vensterKnop(brood, null, 6.9, ''),
        r.vensterKnop(brood, null, 0, ''),
        r.vensterKnop(koffie, null, 0, ''),
        r.vensterKnop({ name: 'Mik', is_available: false }, null, 0, ''),
        r.vensterKnop({ name: 'Mik', badge_type: 'soldout' }, null, 0, ''),
        r.vensterKnop({ name: 'Mik', badge_type: 'soldout' }, null, 0, 'Even op, morgen weer'),
      ],
      boek: [
        w.boekKnopTekst({ is_boeking: true, available_days: [7] }),
        w.boekKnopTekst({ is_boeking: true, available_days: [6, 7] }),
      ],
      status: [
        w.variantStatusTekst({ availability: { sold_out: true } }),
        w.variantStatusTekst({ is_available: false }),
        w.variantStatusTekst({ on_order: true, levertijd_dagen: 1 }),
        w.variantStatusTekst({ on_order: true, levertijd_dagen: 7 }),
        w.variantStatusTekst({ on_order: true }),
        w.variantStatusTekst({ availability: { low_stock: true, available: 2 } }),
        w.variantStatusTekst({ availability: { low_stock: false, available: 9 } }),
      ],
      prijsregel: [
        w.variantPrijsregel({ availability: { sold_out: true } }),
        w.variantPrijsregel({ is_available: false }),
      ],
    };
  });
}

test('NL zonder catalogus: woordelijk gelijk, alleen 1 dag in enkelvoud', async ({ page }) => {
  await boot(page, 'nl', null);
  expect(await lees(page)).toEqual({
    venster: ['In mandje · €\u00a06,90', 'In mandje', 'Kies een formaat', 'Niet beschikbaar', 'Uitverkocht', 'Even op, morgen weer'],
    boek: ['Kies je zondag', 'Kies je datum'],
    status: ['Uitverkocht', 'Niet op deze datum', 'Op bestelling, 1 dag', 'Op bestelling, 7 dagen', 'Op bestelling', 'Nog 2', 'Op voorraad'],
    prijsregel: ['Uitverkocht', 'Niet beschikbaar'],
  });
});

test('FR: hele zinnen uit de catalogus, boekdag in het Frans, eigen tekst letterlijk', async ({ page }) => {
  await boot(page, 'fr', FR);
  expect(await lees(page)).toEqual({
    venster: [
      'Ajouter au panier · €\u00a06,90', 'Ajouter au panier', 'Choisissez un format',
      'Indisponible', 'Épuisé', 'Even op, morgen weer',
    ],
    boek: ['Choisissez votre dimanche', 'Choisissez votre date'],
    status: [
      'Épuisé', 'Pas à cette date', 'Sur commande, 1 jour', 'Sur commande, 7 jours',
      'Sur commande', 'Plus que 2', 'En stock',
    ],
    prijsregel: ['Épuisé', 'Indisponible'],
  });
});

test('een bedrag met %(...)s erin breekt de zin niet', async ({ page }) => {
  await boot(page, 'fr', FR);
  const uit = await page.evaluate(() => window.WinkelRijen.vensterKnop({ name: '%(bedrag)s' }, null, 1, ''));
  expect(uit).toBe('Ajouter au panier · €\u00a01,00');
});
