// Dagvenster op de productpagina: vers brood met "Eerst de dag vragen"
// (static/js/webshop/winkel-dagvenster.js + winkel-product.js). Nep-pagina; alle API's onderschept.
//
// Draaien: npx playwright test --config=playwright.unit.config.js tests-browser/unit/winkel-dagvenster.spec.js

const { test, expect } = require('@playwright/test');

const BROOD = { id: 7, name: 'Desembrood', price: '6.00', vat_slug: 'laag', variants: [] };
const PLEKKEN = [
  { id: 1, name: 'Bakkerij', address: 'Dorpsstraat 1' },
  { id: 2, name: 'Boerderij', address: 'Weg 2' },
];
// Vast in 2030: los van de klok. Bakkerij: zes dagen over twee maanden; Boerderij: geen.
const DAGEN = { 1: ['2030-05-02', '2030-05-03', '2030-05-04', '2030-05-09', '2030-06-06', '2030-06-07'], 2: [] };

async function boot(page, opties) {
  const o = Object.assign({ opDag: [], eerder: null, dagen: DAGEN, vol: [] }, opties || {});
  page.deurKlikken = 0;
  await page.route(/\/bestellen\/deur\/ophalen\//, (route) => {
    page.deurKlikken += 1;
    route.fulfill({ status: 302, headers: { location: '/bestellen/start/?brood=1' } });
  });
  await page.route(/\/api\/pickup-locations\//, (route) => route.fulfill({ json: PLEKKEN }));
  await page.route(/\/api\/available-dates\//, (route) => {
    const plek = new URL(route.request().url()).searchParams.get('location');
    const dagen = o.dagen[plek] || [];
    // vol_voor_mandje zonder voorstel_dag: het mandje past nergens; die dagen toch weg.
    route.fulfill({ json: { available_dates: dagen.map((d) => ({ date: d })), closed_dates: [], vol_voor_mandje: o.vol, voorstel_dag: null } });
  });
  await page.route(/\/api\/products\//, (route) => {
    const dag = new URL(route.request().url()).searchParams.get('date');
    const op = dag && o.opDag.indexOf(dag) >= 0;
    route.fulfill({ json: [Object.assign({}, BROOD, op ? { availability: { sold_out: true } } : {})] });
  });
  await page.goto('/');
  await page.evaluate((o) => {
    // Paginataal zoals base.html hem zet (46T022); de nep-catalogus vóór de scripts.
    document.documentElement.setAttribute('lang', o.taal || 'nl');
    if (o.catalogus) {
      window.django = { gettext: (s) => o.catalogus[s] || s, pgettext: (c, s) => o.catalogus[s] || s };
    }
    localStorage.clear();
    localStorage.setItem('cart', '[]');
    if (o.eerder) localStorage.setItem('checkout_preselect', JSON.stringify(o.eerder));
    document.body.innerHTML =
      '<a href="#via-de-link" data-winkel-knop data-product="7" data-variant="7" data-dag-eerst="1" data-dagvenster="1" data-deur-ophalen="/bestellen/deur/ophalen/">In het mandje</a>' +
      '<p data-winkel-melding></p>';
  }, o);
  for (const f of ['cart-availability', 'calendar-utils', 'boeking-los', 'mandje-toevoegen', 'winkel-dagvenster', 'winkel-product']) {
    await page.addScriptTag({ url: '/static/js/webshop/' + f + '.js' });
  }
}

function stand(page) {
  return page.evaluate(() => ({
    cart: JSON.parse(localStorage.getItem('cart') || '[]').map((i) => [i.product_id, i.quantity]),
    dag: JSON.parse(localStorage.getItem('checkout_preselect') || 'null'),
    hash: window.location.hash,
    venster: !!document.querySelector('.wp-dv'),
    melding: document.querySelector('[data-winkel-melding]').textContent,
  }));
}

test('venster per afhaalpunt; een dag kiezen zet het brood erin en bewaart de dag', async ({ page }) => {
  await boot(page);
  await page.click('[data-winkel-knop]');
  await page.waitForSelector('.wp-dv__plek');
  await expect(page.locator('.wp-dv__plek').nth(0).locator('.wp-dv__dag')).toHaveCount(4);
  await expect(page.locator('.wp-dv__plek').nth(1)).toContainText('Hier is de komende tijd geen dag te kiezen.');
  await page.locator('.wp-dv__plek').nth(0).locator('.wp-dv__dag').nth(1).click();
  await page.waitForTimeout(200);
  const r = await stand(page);
  expect(r.venster).toBe(false);
  expect(r.hash).toBe('');
  expect(r.cart).toEqual([[7, 1]]);
  expect(r.dag).toEqual({ date: '2030-05-03', location: '1', fulfilment: 'pickup' });
  expect(r.melding).toContain('Desembrood zit in je mandje voor vrijdag 3 mei, ophalen bij Bakkerij.');
  // De deur gaat op ophalen, zodat de checkout niet op Bezorgen opent (koude blik 8 nov).
  expect(page.deurKlikken).toBe(1);
});

test('dag waarop het mandje niet past: niet te kiezen, ook als het nergens past', async ({ page }) => {
  await boot(page, { vol: ['2030-05-02', '2030-05-03'] });
  await page.click('[data-winkel-knop]');
  await page.waitForSelector('.wp-dv__plek');
  await expect(page.locator('.wp-dv__plek').nth(0).locator('.wp-dv__dag').nth(0)).toHaveText('za 4 mei');
});

test('andere dag kiezen: kalender, volgende maand, een dag ver weg', async ({ page }) => {
  await boot(page);
  await page.click('[data-winkel-knop]');
  await page.click('.wp-dv__plek >> nth=0 >> .wp-dv__ander');
  await expect(page.locator('.wp-dv__maand')).toHaveText('mei 2030');
  await page.click('.wp-dv__nav >> nth=1');
  await expect(page.locator('.wp-dv__maand')).toHaveText('juni 2030');
  await expect(page.locator('.wp-dv__nav').nth(1)).toBeDisabled();  // na de laatste dag niet verder
  await page.click('.wp-dv__kdag.is-open >> nth=1');
  await page.waitForTimeout(200);
  const r = await stand(page);
  expect(r.cart).toEqual([[7, 1]]);
  expect(r.dag.date).toBe('2030-06-07');
});

test('eerder gekozen dag die nog geldt: direct erin, geen venster', async ({ page }) => {
  await boot(page, { eerder: { date: '2030-05-04', location: '1', fulfilment: 'pickup' } });
  await page.click('[data-winkel-knop]');
  await page.waitForTimeout(300);
  const r = await stand(page);
  expect(r.venster).toBe(false);
  expect(r.cart).toEqual([[7, 1]]);
  expect(r.melding).toContain('voor zaterdag 4 mei');
});

test('eerder gekozen dag die niet meer kan: het venster', async ({ page }) => {
  await boot(page, { eerder: { date: '2030-05-05', location: '1', fulfilment: 'pickup' } });
  await page.click('[data-winkel-knop]');
  await page.waitForSelector('.wp-dv__plek');
  expect((await stand(page)).cart).toEqual([]);
});

test('op die dag op: niets erin, de melding zegt het en biedt een andere dag', async ({ page }) => {
  await boot(page, { opDag: ['2030-05-02'] });
  await page.click('[data-winkel-knop]');
  await page.click('.wp-dv__plek >> nth=0 >> .wp-dv__dag >> nth=0');
  await page.waitForTimeout(200);
  let r = await stand(page);
  expect(r.cart).toEqual([]);
  expect(r.melding).toContain('Op donderdag 2 mei is Desembrood niet te bestellen.');
  await page.click('[data-winkel-melding] .wp-link');
  await page.click('.wp-dv__plek >> nth=0 >> .wp-dv__dag >> nth=1');
  await page.waitForTimeout(200);
  r = await stand(page);
  expect(r.cart).toEqual([[7, 1]]);
});

test('sluiten met Escape: niets in het mandje, geen dag bewaard', async ({ page }) => {
  await boot(page);
  await page.click('[data-winkel-knop]');
  await page.waitForSelector('.wp-dv__plek');
  await page.keyboard.press('Escape');
  const r = await stand(page);
  expect(r.venster).toBe(false);
  expect(r.cart).toEqual([]);
  expect(r.dag).toBe(null);
});

test('geen enkele dag: uitleg en de link naar de webshop', async ({ page }) => {
  await boot(page, { dagen: { 1: [], 2: [] } });
  await page.click('[data-winkel-knop]');
  await page.waitForSelector('.wp-dv__geen');
  await expect(page.locator('.wp-dv__lijst')).toContainText('Er is nu geen afhaaldag waarop alles uit je mandje kan.');
  await expect(page.locator('.wp-dv__lijst a')).toHaveAttribute('href', '#via-de-link');
});

test('venster in de paginataal: koppen uit de catalogus, datums via Intl', async ({ page }) => {
  await boot(page, {
    taal: 'fr',
    catalogus: {
      'Waar en wanneer haal je op?': 'Où et quand retirez-vous votre commande ?',
      'Vers brood bakken we op bestelling. Kies een plek en een dag, dan gaat %(naam)s meteen in je mandje.':
        'Nous cuisons le pain frais sur commande. Choisissez un lieu et un jour, et %(naam)s ira directement dans votre panier.',
      'Hier is de komende tijd geen dag te kiezen.': 'Aucun jour n’est disponible ici pour le moment.',
      'Andere dag kiezen': 'Choisir un autre jour',
      'Volgende maand': 'Mois suivant',
    },
  });
  await page.click('[data-winkel-knop]');
  await page.waitForSelector('.wp-dv__plek');
  await expect(page.locator('#wp-dv-kop')).toHaveText('Où et quand retirez-vous votre commande ?');
  await expect(page.locator('.wp-dv__sub')).toContainText('et Desembrood ira directement dans votre panier.');
  await expect(page.locator('.wp-dv__plek').nth(1)).toContainText('Aucun jour n’est disponible ici pour le moment.');
  await expect(page.locator('.wp-dv__dag').nth(0)).toHaveText('jeu. 2 mai');
  await page.click('.wp-dv__plek >> nth=0 >> .wp-dv__ander');
  await expect(page.locator('.wp-dv__maand')).toHaveText('Mai 2030');
  await expect(page.locator('.wp-dv__wd').nth(0)).toHaveText('lun.');
  await expect(page.locator('.wp-dv__nav').nth(1)).toHaveAttribute('aria-label', 'Mois suivant');
});

test('melding onder de knop in de paginataal (46T023)', async ({ page }) => {
  await boot(page, {
    taal: 'de',
    catalogus: {
      '%(naam)s zit in je mandje voor %(dag)s, ophalen bij %(plek)s.':
        '%(naam)s liegt in deinem Warenkorb für %(dag)s, abholen bei %(plek)s.',
      'Andere dag': 'Anderer Tag',
    },
  });
  await page.click('[data-winkel-knop]');
  await page.locator('.wp-dv__plek').nth(0).locator('.wp-dv__dag').nth(1).click();
  await page.waitForTimeout(200);
  const r = await stand(page);
  expect(r.melding).toContain('Desembrood liegt in deinem Warenkorb für Freitag, 3. Mai, abholen bei Bakkerij.');
  expect(r.melding).toContain('Anderer Tag');
});
