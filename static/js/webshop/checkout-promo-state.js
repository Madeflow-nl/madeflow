/**
 * Actiecode in de checkout (docs/features/actiecodes.md).
 *
 * Eén gedeelde Alpine-store `promo` die de samenvatting (checkout(), checkout.js) en
 * de mobiele lade (mobileCartDrawer(), checkout-drawer.js) allebei lezen, zodat veld,
 * melding en cadeauregel overal hetzelfde zijn.
 *
 * - De server bepaalt alles: POST /api/promo/quote/ zegt toegepast, onder drempel,
 *   onbekend of op, met de meldtekst. De cadeauregel komt alleen uit
 *   dat antwoord; de order toetst bij het plaatsen alles opnieuw.
 * - checkout() geeft de mand door (setContext); de lade heeft
 *   zelf geen context nodig en roept alleen apply() aan.
 * - Geen verzoek per toetsaanslag: alleen bij Toepassen en, zolang er een code
 *   staat, bij een mandjewijziging (debounce 400 ms). Een late respons
 *   van een oudere quote wordt genegeerd (volgnummer).
 * - Een onbekende code valt weg (de invoer blijft staan om te verbeteren); bij
 *   "op" blijft de code staan maar gaat hij niet mee in de order. "Al gebruikt" meldt
 *   pas het plaatsen van de order: de quote krijgt bewust geen e-mailadres (privacy).
 * - Korting (euro, procent, sats): de quote geeft het bedrag (`discount`) en of het
 *   meetelt (`applies`); het totaal is mand min dat bedrag, alleen als de server het
 *   zegt. Sats geldt alleen bij bitcoin: de quote krijgt de gekozen betaalmethode mee
 *   en een wissel daarvan vraagt bij een sats-code precies één nieuwe quote. Bij een
 *   andere methode blijft de code staan als grijze regel en gaat hij niet mee.
 *
 * Safari 14 / iOS 14 baseline: ES5, geen optional chaining.
 */
window.CheckoutPromo = (function () {
  'use strict';

  var QUOTE_URL = '/api/promo/quote/';
  var KEEP = ['toegepast', 'onder_drempel'];
  var OTHER_METHOD = 'andere_betaalmethode';  // sats-code, maar niet met bitcoin
  // Meldingen in de paginataal (49T019); zonder catalogus woordelijk NL.
  function vertaald() { return window.django && typeof django.gettext === 'function'; }
  function msgEmpty() {
    return vertaald() ? django.gettext('Vul je actiecode in.') : 'Vul je actiecode in.';
  }
  function msgOffline() {
    var nl = 'We konden je actiecode nu niet controleren. Probeer het zo nog eens.';
    return vertaald() ? django.gettext('We konden je actiecode nu niet controleren. Probeer het zo nog eens.') : nl;
  }
  var NL_EURO = new Intl.NumberFormat('nl-NL', { style: 'currency', currency: 'EUR' });
  // Paginataal via bedrag.js (46C002); NL blijft de eigen opmaak.
  var EURO = { format: function (n) { return (window.WinkelBedrag && window.WinkelBedrag.vreemd(n)) || NL_EURO.format(n); } };

  function createStore(deps) {
    deps = deps || {};
    var doFetch = deps.fetch || function (url, opts) { return window.fetch(url, opts); };
    var debounceMs = deps.debounceMs !== undefined ? deps.debounceMs : 400;

    return {
      input: '',
      code: '',
      quote: null,
      pending: false,
      error: '',
      context: null,
      /** Gekozen betaalmethode uit checkout(); gaat mee in de quote (sats alleen bij bitcoin). */
      paymentMethod: '',
      /** Soort van de laatst gequote code (product, eur, pct, sats), ook bij een fout. */
      kind: '',
      /** Waar de klant toepaste of verwijderde (sidebar, drawer, pay): daar komt de focus terug. */
      focusScope: '',
      _seq: 0,
      _timer: null,
      _lastKey: '',

      get active() { return !!this.code; },
      /** Drempel gehaald volgens de laatste serverquote: de cadeauregel staat erin. */
      get applied() { return !!(this.code && this.quote && this.quote.status === 'toegepast'); },
      get below() { return !!(this.code && this.quote && this.quote.status === 'onder_drempel'); },
      get message() { return this.error || (this.quote ? this.quote.message : ''); },
      /** Kortingscode (geen cadeau) volgens de laatste quote. */
      get isDiscount() { return !!(this.quote && this.quote.kind && this.quote.kind !== 'product'); },
      /** Sats-code met een andere betaalmethode: grijze regel, telt niet mee. */
      get otherMethod() { return !!(this.code && this.quote && this.quote.status === OTHER_METHOD); },
      /** Code staat (ingeklapt veld): toegepast of wachtend op bitcoin. */
      get held() { return this.applied || this.otherMethod; },
      /** Korting in euro die het totaal verlaagt; 0 tenzij de server zegt dat hij geldt. */
      get discountAmount() {
        if (!this.applied || !this.isDiscount || this.pending || this.quote.applies !== true) return 0;
        return parseFloat(this.quote.discount) || 0;
      },
      get discountSats() { return this.quote && this.quote.kind === 'sats' ? this.quote.discount_sats : null; },
      get tone() {
        if (this.error) return 'fout';
        if (this.below) return 'bijna';
        return this.applied ? 'ok' : '';
      },
      /** Voortgang naar de drempel (0-100), alleen onder de drempel. */
      get progress() {
        if (!this.below) return 0;
        var drempel = parseFloat(this.quote.threshold) || 0;
        var tekort = parseFloat(this.quote.shortfall) || 0;
        return drempel > 0 ? Math.max(0, Math.min(100, ((drempel - tekort) / drempel) * 100)) : 0;
      },
      get productName() { return this.quote ? this.quote.product : ''; },
      get image() { return this.quote ? this.quote.image : ''; },
      get normalPrice() { return this.quote && this.quote.normal_price ? parseFloat(this.quote.normal_price) : null; },

      euro: function (amount) { return EURO.format(amount || 0); },

      /** Mand uit checkout(); herrekent alleen als er een code staat. */
      setContext: function (context) {
        this.context = context;
        this.schedule();
      },

      apply: function () {
        var code = (this.input || '').replace(/[\s-]+/g, '').toUpperCase();
        if (!code) {
          this.error = msgEmpty();
          return Promise.resolve();
        }
        this.input = code;
        this.code = code;
        return this.requote(true);
      },

      remove: function () {
        this._seq += 1;
        clearTimeout(this._timer);
        this.kind = '';
        this.code = '';
        this.input = '';
        this.quote = null;
        this.pending = false;
        this.error = '';
        this._lastKey = '';
      },

      /**
       * Na in- of uitklappen de focus terug in hetzelfde blok (root = de sectie van de
       * scope waar de klant drukte): toegepast -> Verwijderen, anders het veld. x-show
       * maakt het doel pas iets later zichtbaar, dus een paar korte pogingen. Alleen als
       * de focus nog in dit blok zat of weg is gevallen (body), nooit ergens anders vandaan.
       */
      focusAfterToggle: function (root, applied) {
        var sel = applied ? '.checkout-promo-applied .checkout-promo-remove' : '.checkout-promo-input';
        var tries = 0;
        (function tick() {
          var act = document.activeElement;
          if (act && act !== document.body && !root.contains(act)) return;
          var doel = root.querySelector(sel);
          if (doel && doel.offsetParent !== null) {
            doel.focus();
            return;
          }
          tries += 1;
          if (tries < 10) setTimeout(tick, 30);
        })();
      },

      /**
       * Alleen een code die de server kent en die nog kan, gaat mee in de order. Een sats-code
       * alleen bij bitcoin, ook onder de drempel: anders telt hij niet mee (koude blik 17 nov).
       */
      payloadFields: function () {
        if (!this.code || this.pending || !this.quote) return {};
        if (this.quote.kind === 'sats' && this.paymentMethod !== 'bitcoin') return {};
        return KEEP.indexOf(this.quote.status) !== -1 ? { promo_code: this.code } : {};
      },

      /** De cadeauzak voor de verzendquote: telt als gewicht, nooit als bedrag. */
      gratisLines: function () {
        if (!this.applied || this.isDiscount) return [];
        return [{ product_id: this.quote.product_id, quantity: this.quote.quantity || 1 }];
      },

      /** Betaalmethode uit checkout(); bij een sats-code één nieuwe quote. */
      setPaymentMethod: function (method) {
        method = method || '';
        if (method === this.paymentMethod) return Promise.resolve();
        this.paymentMethod = method;
        if (!this.code || this.kind !== 'sats') return Promise.resolve();
        return this.requote(false);
      },

      schedule: function () {
        if (!this.code) return;
        var self = this;
        clearTimeout(this._timer);
        this.pending = true;
        this._timer = setTimeout(function () { self.requote(false); }, debounceMs);
      },

      _body: function () {
        var ctx = this.context || {};
        var body = { code: this.code, lines: ctx.lines || [] };
        if (this.paymentMethod) body.payment_method = this.paymentMethod;
        return body;
      },

      requote: function (force) {
        if (!this.code) return Promise.resolve();
        var body = this._body();
        if (!body.lines.length) {
          this.pending = false;
          return Promise.resolve();
        }
        var key = JSON.stringify(body);
        if (!force && key === this._lastKey && (this.quote || this.error)) {
          this.pending = false;
          return Promise.resolve();
        }
        clearTimeout(this._timer);
        this._lastKey = key;
        this._seq += 1;
        var seq = this._seq;
        var self = this;
        this.pending = true;
        return Promise.resolve()
          .then(function () {
            return doFetch(QUOTE_URL, {
              method: 'POST',
              credentials: 'same-origin',
              headers: { 'Content-Type': 'application/json' },
              body: key
            });
          })
          .then(function (res) {
            return res.json().catch(function () { return {}; }).then(function (data) {
              return { ok: res.ok, data: data || {} };
            });
          }, function () { return { ok: false, data: {} }; })
          .then(function (result) { if (seq === self._seq) self._settle(result); });
      },

      _settle: function (result) {
        var data = result.data;
        this.pending = false;
        this.kind = typeof data.kind === 'string' ? data.kind : '';
        if (!result.ok || typeof data.status !== 'string') {
          this.quote = null;
          this.error = typeof data.error === 'string' ? data.error : msgOffline();
          this._lastKey = '';
          return;
        }
        if (KEEP.indexOf(data.status) !== -1 || data.status === OTHER_METHOD) {
          this.quote = data;
          this.error = '';
          return;
        }
        this.quote = null;
        this.error = data.message || msgOffline();
        if (data.status === 'onbekend') this.code = '';
      }
    };
  }

  function storeOf(component) {
    return (component && component.$store && component.$store.promo) || null;
  }

  /** Btw in de korting: per regel zijn aandeel (naar rato van het regelbedrag) x tarief. */
  function discountVat(component, discount) {
    var rates = component.vatRates || {};
    var lines = (component.items || []).map(function (item) {
      var unit = (parseFloat(item.price) || 0) + (parseFloat(item.options_total) || 0) +
        (parseFloat(item.custom_text_fee) || 0);
      var rate = rates[item.vat_slug || 'laag'];
      if (rate === undefined || rate === null) rate = rates.laag || 0;
      return { total: unit * item.quantity, rate: rate };
    });
    var subtotal = lines.reduce(function (sum, l) { return sum + l.total; }, 0);
    if (subtotal <= 0) return 0;
    var share = Math.min(discount, subtotal) / subtotal;
    return lines.reduce(function (sum, l) {
      return l.rate > 0 ? sum + l.total * share * l.rate / (100 + l.rate) : sum;
    }, 0);
  }

  /** Vervang een getter door een versie die de basiswaarde kan aanpassen. */
  function wrapGetter(target, name, fn) {
    var desc = Object.getOwnPropertyDescriptor(target, name);
    if (!desc || !desc.get) return;
    var base = desc.get;
    Object.defineProperty(target, name, {
      configurable: true,
      enumerable: true,
      get: function () { return fn.call(this, base.call(this), storeOf(this)); }
    });
  }

  /** Mixin op checkout(): context doorgeven, bestellen wachten tijdens een quote. */
  function extendCheckout(target) {
    // Zelfde knop-grendel als het cadeau: niet bestellen terwijl de code nog getoetst wordt.
    wrapGetter(target, 'giftBusy', function (base, p) { return base || !!(p && p.active && p.pending); });
    // Korting: alleen het bedrag dat de server gaf, en alleen als hij zegt dat het geldt.
    wrapGetter(target, 'totalAmount', function (base, p) { return p ? base - p.discountAmount : base; });
    // Btw-indicatie: de korting zit in de productregels (naar rato, zoals de server), dus
    // haal per regel het btw-deel van zijn kortingsaandeel eraf. Verzending krijgt geen korting.
    wrapGetter(target, 'vatAmount', function (base, p) {
      var discount = p ? p.discountAmount : 0;
      return discount > 0 ? base - discountVat(this, discount) : base;
    });
    target.promoContext = function () {
      return {
        lines: this.items.map(function (item) {
          // Opties en tekst-toeslag tellen mee zoals bij het plaatsen (procent en drempel).
          return {
            product_id: item.product_id,
            quantity: item.quantity,
            selected_option_ids: item.selected_option_ids || [],
            has_custom_text: !!(item.custom_text && String(item.custom_text).trim())
          };
        })
      };
    };
    target.promoGratisLines = function () {
      var p = storeOf(this);
      return p ? p.gratisLines() : [];
    };
    /** x-init op het actiecodeblok in de samenvatting (alleen als het veld er staat). */
    target.initPromo = function () {
      var p = storeOf(this);
      if (!p) return;
      var self = this;
      p.paymentMethod = this.paymentMethod || '';
      p.setContext(this.promoContext());
      this.$watch('items', function () { p.setContext(self.promoContext()); });
      this.$watch('paymentMethod', function (method) { p.setPaymentMethod(method); });
      // De cadeauzak maakt een brievenbuspakje een pakket (verzendquote, COMMIT_06).
      this.$watch('$store.promo.applied', function () { if (self.vraagQuote) self.vraagQuote(); });
    };
    return target;
  }

  /** Mixin op mobileCartDrawer(): de cadeauregel telt mee, de knop wacht op de quote. */
  function extendDrawer(target) {
    wrapGetter(target, 'itemCount', function (base, p) { return p && p.applied && !p.isDiscount ? base + 1 : base; });
    wrapGetter(target, 'displayTotal', function (base, p) { return p ? base - p.discountAmount : base; });
    wrapGetter(target, 'giftBusy', function (base, p) { return base || !!(p && p.active && p.pending); });
    return target;
  }

  return {
    createStore: createStore,
    extendCheckout: extendCheckout,
    extendDrawer: extendDrawer
  };
})();

document.addEventListener('alpine:init', function () {
  if (window.Alpine && typeof Alpine.store === 'function') Alpine.store('promo', window.CheckoutPromo.createStore());
});
