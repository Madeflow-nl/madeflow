// Browser-unit-test voor de teksten van het kortingsvenster aan de kassa in de paginataal (BO15T005, BO15T006):
// static/js/kassa/korting.js en afhaal_korting.js. NL blijft woordelijk gelijk (ook zonder catalogus);
// een andere taal krijgt hele zinnen uit de catalogus, bedragen en codes komen er ongewijzigd in.

const { test, expect } = require('@playwright/test');

const FR = {
  'Er staat al een korting op deze verkoop.': 'Cette vente a déjà une réduction.',
  'Voeg eerst iets toe.': 'Ajoutez d’abord quelque chose.',
  'Een actiecode kan alleen als de kassa online is.': 'Un code promo ne fonctionne que si la caisse est en ligne.',
  'Vul een korting groter dan nul in.': 'Saisissez une réduction supérieure à zéro.',
  'Een korting is hooguit 100%.': 'Une réduction est de 100 % au maximum.',
  '= − %(korting)s van %(mand)s': '= − %(korting)s sur %(mand)s',
  '(korting is hooguit %(bedrag)s)': '(la réduction est de %(bedrag)s au maximum)',
  'Korting %(percentage)s': 'Réduction %(percentage)s',
  Korting: 'Réduction',
  'Cadeau %(code)s: %(product)s': 'Cadeau %(code)s : %(product)s',
  'Cadeau %(code)s': 'Cadeau %(code)s',
  'Actiekorting %(code)s': 'Réduction promo %(code)s',
  'Geldt alleen bij betalen met bitcoin.': 'Valable uniquement en cas de paiement en bitcoin.',
  'Korting kan alleen op een onbetaalde afhaal-order.': 'Une réduction n’est possible que sur une commande à retirer non payée.',
};

async function boot(page, catalogus) {
  await page.goto('/');
  await page.evaluate((catalogus) => {
    localStorage.clear();
    if (catalogus) window.django = { gettext: (s) => catalogus[s] || s };
  }, catalogus);
  for (const js of ['cart.js', 'verkoop_losse_bon.js', 'korting.js', 'pin_feedback.js', 'verkoop_betalen.js', 'verkoop.js', 'afhaal_korting.js']) {
    await page.addScriptTag({ url: `/static/js/kassa/${js}` });
  }
}

function verkoop(page) {
  return page.evaluate(() => {
    const k = window.kassaVerkoop();
    k.cartStorageKey = 'kassa_korting_talen';
    k.$watch = function () {};
    k.formatPrice = (b) => '€ ' + b.toFixed(2).replace('.', ',');
    k.addToCart({ productId: 1, qty: 1, product: { name: 'Brood' }, unitPrice: 20, unitPriceExcl: 18 });
    const uit = {};
    uit.uitleg = [k.codeTegelUitleg];
    k.openKorting('handmatig');
    k.kmKey('0');
    k.kmKey('0');
    k.kmKies('eur');
    ['5', '0'].forEach((c) => k.kmKey(c));
    uit.voorbeeld = k.kmVoorbeeld;
    k.kmKies('pct');
    ['1', '5', '0'].forEach((c) => k.kmKey(c));
    uit.fout = k.kmFout;
    k.kmKies('pct');
    k.kmKey('0');
    k.kmKey(',');
    k.kmKey('0');
    uit.nul = k.kmFout;
    k.kmSnel(10);
    k.kmToepassen();
    uit.label = k.korting.label;
    uit.uitleg.push(k.codeTegelUitleg);
    k.wisKorting();
    k.kmKies('eur');
    ['5'].forEach((c) => k.kmKey(c));
    k.kmToepassen();
    uit.labelEuro = k.korting.label;
    uit.codes = [
      k._codeKorting({ kind: 'product', code: 'AB12', product: 'Brood', discount: '0' }, '').label,
      k._codeKorting({ kind: 'product', code: 'AB12', discount: '0' }, '').label,
      k._codeKorting({ kind: 'euro', code: 'ZOMER', discount: '2' }, '').label,
      k._codeKorting({ kind: 'sats', code: 'BTC', discount: '2' }, '').melding,
    ];
    localStorage.removeItem('kassa_korting_talen_korting');
    localStorage.removeItem('kassa_korting_talen');
    return uit;
  });
}


test('BO15T005 NL zonder catalogus: woordelijk gelijk', async ({ page }) => {
  await boot(page, null);
  const u = await verkoop(page);
  expect(u.uitleg).toEqual(['', 'Er staat al een korting op deze verkoop.']);
  expect(u.voorbeeld).toBe('= − € 20,00 van € 20,00 (korting is hooguit € 20,00)');
  expect(u.fout).toBe('Een korting is hooguit 100%.');
  expect(u.nul).toBe('Vul een korting groter dan nul in.');
  expect(u.label).toBe('Korting 10%');
  expect(u.labelEuro).toBe('Korting');
  expect(u.codes).toEqual(['Cadeau AB12: Brood', 'Cadeau AB12', 'Actiekorting ZOMER', 'Geldt alleen bij betalen met bitcoin.']);
});

test('BO15T005 FR uit de catalogus: hele zinnen, bedragen en codes ongewijzigd', async ({ page }) => {
  await boot(page, FR);
  const u = await verkoop(page);
  expect(u.uitleg).toEqual(['', 'Cette vente a déjà une réduction.']);
  expect(u.voorbeeld).toBe('= − € 20,00 sur € 20,00 (la réduction est de € 20,00 au maximum)');
  expect(u.fout).toBe('Une réduction est de 100 % au maximum.');
  expect(u.nul).toBe('Saisissez une réduction supérieure à zéro.');
  expect(u.label).toBe('Réduction 10%');
  expect(u.labelEuro).toBe('Réduction');
  expect(u.codes).toEqual(['Cadeau AB12 : Brood', 'Cadeau AB12', 'Réduction promo ZOMER', 'Valable uniquement en cas de paiement en bitcoin.']);
});

test('BO15T006 Afhalen: uitleg bij een betaalde order in NL en FR', async ({ page }) => {
  await boot(page, null);
  expect(await page.evaluate(() => {
    const a = window.kassaAfhaalKortingMixin();
    a.openOrder = { total: 10, is_invoiced: true };
    return a.codeTegelUitleg;
  })).toBe('Korting kan alleen op een onbetaalde afhaal-order.');
  await boot(page, FR);
  expect(await page.evaluate(() => {
    const a = window.kassaAfhaalKortingMixin();
    a.openOrder = { total: 10, is_invoiced: true };
    return a.codeTegelUitleg;
  })).toBe('Une réduction n’est possible que sur une commande à retirer non payée.');
});
