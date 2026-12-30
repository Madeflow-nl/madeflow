// Checkout met het actiecode-cadeau uit de deeplink (static/js/webshop/checkout-promo-cadeau.js).
// Borgt: alleen het cadeau bij afhalen = "Bestel gratis" zonder betaalkeuze; met eigen producten
// de gewone checkout; post alleen met Ook per post; cadeau eruit = geen gratis-tak.

const { test, expect } = require('@playwright/test');

async function loadModule(page) {
  await page.goto('/');
  await page.addScriptTag({ url: '/static/js/webshop/checkout-promo-cadeau.js' });
}

test('getters volgen mand, afhalen en Ook per post', async ({ page }) => {
  await loadModule(page);
  const r = await page.evaluate(() => {
    const link = { code: 'BROODJECADEAU', wantsCart: true, inCart: true, allowsPost: false, quote: { status: 'toegepast' } };
    function make(items, fulfilmentType) {
      const base = {
        items, fulfilmentType, $store: { promoLink: link, gift: { active: false } },
        get giftActive() { return false; }, get giftBusy() { return false; },
        get noPaymentMethods() { return true; }, get belowMinimum() { return true; },
        get payButtonLabel() { return 'Online betalen'; }
      };
      return CheckoutPromoCadeau.extendCheckout(base);
    }
    const out = {};
    const only = make([], 'pickup');
    out.only = [only.giftActive, only.promoGiftFree, only.payButtonLabel, only.noPaymentMethods, only.belowMinimum, only.promoLinkPost];
    const post = make([], 'delivery');
    out.post = [post.promoGiftFree, post.payButtonLabel, post.noPaymentMethods];
    link.allowsPost = true;
    out.postAllowed = make([], 'delivery').promoLinkPost;
    const mixed = make([{ product_id: 10, quantity: 1 }], 'pickup');
    out.mixed = [mixed.giftActive, mixed.promoGiftFree, mixed.payButtonLabel, mixed.belowMinimum];
    link.inCart = false; link.wantsCart = false;
    const eruit = make([], 'pickup');
    out.eruit = [eruit.giftActive, eruit.promoGiftFree, eruit.payButtonLabel];
    link.wantsCart = true; link.quote = null;
    out.busy = make([], 'pickup').giftBusy;
    return out;
  });
  expect(r.only).toEqual([true, true, 'Bestel gratis', false, false, false]);
  expect(r.post).toEqual([false, 'Online betalen', true]);
  expect(r.postAllowed).toBe(true);
  expect(r.mixed).toEqual([false, false, 'Online betalen', true]);
  expect(r.eruit).toEqual([false, false, 'Online betalen']);
  expect(r.busy).toBe(true);
});

test('lade: zelfde knop zonder betaalkeuze', async ({ page }) => {
  await loadModule(page);
  const r = await page.evaluate(() => {
    const link = { code: 'X1Y', wantsCart: true, inCart: true, allowsPost: false, quote: {} };
    const d = CheckoutPromoCadeau.extendDrawer({
      items: [], fulfilmentType: 'pickup', $store: { promoLink: link },
      get giftActive() { return false; }, get giftBusy() { return false; },
      get ctaLabel() { return 'Online betalen'; }, get hasMultiplePaymentMethods() { return true; }
    });
    return [d.ctaLabel, d.hasMultiplePaymentMethods, d.giftActive];
  });
  expect(r).toEqual(['Bestel gratis', false, true]);
});

test('afhalen-alleen geldt ook met eigen producten zolang het cadeau erin ligt', async ({ page }) => {
  await loadModule(page);
  const r = await page.evaluate(() => {
    const link = { code: 'X1Y', wantsCart: true, inCart: true, allowsPost: false, quote: { status: 'toegepast' } };
    const c = CheckoutPromoCadeau.extendCheckout({ items: [{ product_id: 10, quantity: 1 }], fulfilmentType: 'pickup',
      $store: { promoLink: link, gift: { active: false } }, get giftActive() { return false; } });
    const out = [c.promoPickupOnly];
    link.allowsPost = true; out.push(c.promoPickupOnly);
    link.allowsPost = false; link.inCart = false; out.push(c.promoPickupOnly);  // cadeau eruit: vrije keuze
    return out;
  });
  expect(r).toEqual([true, false, false]);
});

test('overdracht: cadeau met quote, drempelcode zonder quote, eruit niets', async ({ page }) => {
  await loadModule(page);
  const r = await page.evaluate(() => {
    function run(link, items) {
      const promo = { code: '', input: '', quote: null, error: 'oud', scheduled: 0, schedule() { this.scheduled += 1; } };
      CheckoutPromoCadeau.handOff({ items, $store: { promoLink: link, promo } });
      return [promo.code, promo.quote ? promo.quote.status : null, promo.scheduled];
    }
    const quote = { status: 'toegepast' };
    return {
      cadeau: run({ code: 'X1Y', inCart: true, quote }, []),
      drempel: run({ code: 'WELKOM', inCart: false, dismissed: false, quote: { status: 'onder_drempel' } }, [{ product_id: 10 }]),
      eruit: run({ code: 'X1Y', inCart: false, quote }, []),
    };
  });
  expect(r.cadeau).toEqual(['X1Y', 'toegepast', 0]);
  expect(r.drempel).toEqual(['WELKOM', null, 1]);
  expect(r.eruit).toEqual(['', null, 0]);
});

test('kortingscode uit de link: in het codeveld zonder link-quote, geen gratis-tak (koude blik 17 nov, 2e ronde)', async ({ page }) => {
  await loadModule(page);
  const r = await page.evaluate(() => {
    const link = { code: 'NODERUNNERS', wantsCart: false, inCart: false, pendingDiscount: true, dismissed: false,
      allowsPost: true, quote: { status: 'andere_betaalmethode', kind: 'sats' } };
    const promo = { code: '', input: '', quote: null, error: '', scheduled: 0, schedule() { this.scheduled += 1; } };
    const base = {
      items: [{ product_id: 10, quantity: 2 }], fulfilmentType: 'pickup', $store: { promoLink: link, promo, gift: { active: false } },
      get giftActive() { return false; }, get giftBusy() { return false; },
      get noPaymentMethods() { return false; }, get belowMinimum() { return false; },
      get payButtonLabel() { return 'Online betalen'; }
    };
    const c = CheckoutPromoCadeau.extendCheckout(base);
    CheckoutPromoCadeau.handOff(c);
    const leeg = CheckoutPromoCadeau.extendCheckout({ ...base, items: [],
      get giftActive() { return false; }, get payButtonLabel() { return 'Online betalen'; } });
    return { field: [promo.code, promo.input, promo.quote, promo.scheduled],
      free: [c.promoGiftFree, c.payButtonLabel, leeg.giftActive, leeg.promoGiftFree, leeg.payButtonLabel] };
  });
  expect(r.field).toEqual(['NODERUNNERS', 'NODERUNNERS', null, 1]);
  expect(r.free).toEqual([false, 'Online betalen', false, false, 'Online betalen']);
});
