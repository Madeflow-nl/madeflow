/**
 * Cadeaucode in de gewone checkout (docs/features/broodje-als-cadeautje.md).
 *
 * Eén gedeelde Alpine-store `gift` die zowel checkout() (checkout.js) als de
 * onderbalk mobileCartDrawer() (checkout-drawer.js) lezen, zodat formulier,
 * samenvatting en onderbalk altijd hetzelfde bedrag en dezelfde knop tonen.
 *
 * - De server bepaalt alles: POST /cadeau/prijs/ geeft het vaste cadeaubrood,
 *   de regelbedragen en het totaal. Een quote is alleen weergave; de order
 *   rekent en toetst opnieuw.
 * - Deeplink uit de cadeaumail: /bestellen/start/#cadeau=<token>. gift-link.js
 *   (bovenin elke webshoppagina) leest het fragment, haalt het uit de adresbalk
 *   en bewaart het per tabblad (ook voor oude /bestellen/#cadeau=-links;
 *   takeFragment hieronder is alleen het vangnet). De code of het token komt nooit in de querystring,
 *   localStorage, console of telemetrie; alleen sessionStorage van dit tabblad
 *   houdt hem vast, zodat het cadeau meereist door locatie, moment en winkel.
 * - Buiten de checkout (bestelstart, assortiment) toont gift-cart.js het cadeau
 *   als vaste mandregel; een vervallen cadeau wordt één melding (`notice`).
 * - Voorinvulling: alleen bij een token uit de persoonlijke mail geeft de quote
 *   `contact` (e-mailadres en voornaam) mee; een ingetikte code nooit. Eén keer
 *   per pagina, alleen in lege velden (applyGiftContact), nooit in opslag of quote.
 * - Geen verzoek per toetsaanslag: alleen bij Toepassen en bij een relevante
 *   mandje-, locatie- of afhaalwijziging (gedebounced). Een late respons van een
 *   oudere quote wordt genegeerd (volgnummer).
 *
 * Safari 14 / iOS 14 baseline: geen optional chaining in de store-logica.
 */
window.CheckoutGift = (function () {
  'use strict';

  var FREE_CTA = 'Bestel mijn cadeaubroodje';
  // Knoptekst in de paginataal (49T014); zonder catalogus woordelijk NL.
  function freeCta() {
    return window.django && typeof django.gettext === 'function' ? django.gettext('Bestel mijn cadeaubroodje') : FREE_CTA;
  }
  // Vervaldatum in de paginataal (49T016), want de zin eromheen is vertaald; NL ongewijzigd.
  function datumLocale() {
    var taal = (document.documentElement.getAttribute('lang') || 'nl').toLowerCase().slice(0, 2);
    return { en: 'en-GB', de: 'de-DE', fr: 'fr-FR' }[taal] || 'nl-NL';
  }
  var STORAGE_KEY = 'checkout_gift';
  var QUOTE_URL = '/cadeau/prijs/';
  var DROP_REASONS = ['invalid', 'used', 'unavailable'];
  // Meldingen in de paginataal (49T017); zonder catalogus woordelijk NL.
  function vertaald() { return window.django && typeof django.gettext === 'function'; }
  function msgEmpty() {
    return vertaald() ? django.gettext('Vul de cadeaucode uit je mail in.') : 'Vul de cadeaucode uit je mail in.';
  }
  function msgOffline() {
    var nl = 'We konden je cadeaucode nu niet controleren. Probeer het zo nog eens.';
    return vertaald() ? django.gettext('We konden je cadeaucode nu niet controleren. Probeer het zo nog eens.') : nl;
  }

  function sessionStore() {
    try { return window.sessionStorage; } catch (e) { return null; }
  }

  /** Lees `#cadeau=<token>` en haal het meteen uit de adresbalk. */
  function takeFragment(loc, hist) {
    var hash = (loc && loc.hash) || '';
    if (hash.indexOf('cadeau=') === -1) return '';
    var token = '';
    try { token = new URLSearchParams(hash.slice(1)).get('cadeau') || ''; } catch (e) { token = ''; }
    try { hist.replaceState(hist.state, '', loc.pathname + loc.search); } catch (e) { /* oude browser */ }
    return token.trim();
  }

  function readStored(storage) {
    if (!storage) return null;
    try {
      var raw = JSON.parse(storage.getItem(STORAGE_KEY) || 'null');
      if (raw && typeof raw.gift_token === 'string' && raw.gift_token) return { gift_token: raw.gift_token };
      if (raw && typeof raw.gift_code === 'string' && raw.gift_code) return { gift_code: raw.gift_code };
    } catch (e) { /* kapotte of geblokkeerde opslag */ }
    return null;
  }

  function writeStored(storage, credential) {
    if (!storage) return;
    try {
      if (credential) storage.setItem(STORAGE_KEY, JSON.stringify(credential));
      else storage.removeItem(STORAGE_KEY);
    } catch (e) { /* opslag geblokkeerd: dan alleen in dit scherm */ }
  }

  /** Menselijke melding en vaste reden uit een foutrespons, zonder invoer te echoën. */
  function describeError(status, data) {
    data = data || {};
    if (typeof data.detail === 'string' && data.reason) return { message: data.detail, reason: data.reason };
    var keys = ['gift_code', 'gift_token', 'fulfilment_type', 'lines', 'pickup_location_id'];
    for (var i = 0; i < keys.length; i++) {
      var value = data[keys[i]];
      if (value) {
        var text = Array.isArray(value) ? String(value[0]) : String(value);
        var reason = keys[i] === 'fulfilment_type' ? 'pickup' : (keys[i].indexOf('gift_') === 0 ? 'invalid' : 'product');
        return { message: text, reason: reason };
      }
    }
    if (status === 403 && typeof data.detail === 'string') return { message: data.detail, reason: 'unavailable' };
    return { message: msgOffline(), reason: 'network' };
  }

  // Direct bij het laden. Meestal heeft gift-link.js het fragment al opgepakt.
  var bootToken = takeFragment(window.location, window.history) ||
    (window.GiftLink ? window.GiftLink.initialToken() : '');

  function createStore(deps) {
    deps = deps || {};
    var doFetch = deps.fetch || function (url, opts) { return window.fetch(url, opts); };
    var storage = deps.storage !== undefined ? deps.storage : sessionStore();
    var debounceMs = deps.debounceMs !== undefined ? deps.debounceMs : 300;

    return {
      input: '',
      open: false,
      credential: null,
      quote: null,
      pending: false,
      error: '',
      reason: '',
      contact: null,
      _contactOffered: false,
      _seq: 0,
      _lastKey: '',
      _timer: null,

      /** Er is een cadeau in het spel (toegepast, bezig of met fout). */
      get active() { return !!this.credential; },
      /** Het cadeau staat geldig in de bestelling volgens de laatste serverquote. */
      get applied() { return !!(this.credential && this.quote && !this.error); },
      /** Alleen het cadeau: totaal exact EUR 0, dus geen betaalkeuze. */
      get free() { return this.applied && !this.pending && parseFloat(this.quote.total) === 0; },
      /** Bestellen wacht: quote loopt nog, of het cadeau is (nog) niet geldig. */
      get blocksOrder() { return !!this.credential && (this.pending || !this.applied); },
      get fromMail() { return !!(this.credential && this.credential.gift_token); },
      /** Vervallen cadeau (ongeldig, gebruikt, niet hier): één melding, geen regel meer. */
      get notice() {
        return !this.credential && this.error && DROP_REASONS.indexOf(this.reason) !== -1 ? this.error : '';
      },
      get productName() { return this.quote ? this.quote.product : 'Broodje als cadeautje'; },
      get total() { return this.quote ? parseFloat(this.quote.total) || 0 : 0; },
      get validUntilLabel() {
        if (!this.quote || !this.quote.valid_until) return '';
        var d = new Date(this.quote.valid_until + 'T00:00:00');
        return d.toLocaleDateString(datumLocale(), { day: 'numeric', month: 'long', year: 'numeric' });
      },
      get freeCta() { return freeCta(); },

      /** Deeplink of eerder in dit tabblad toegepaste code terugzetten. */
      boot: function (token) {
        var fresh = token !== undefined ? token : bootToken;
        bootToken = '';
        var credential = fresh ? { gift_token: fresh } : readStored(storage);
        if (!credential) return false;
        this.credential = credential;
        if (credential.gift_code) this.input = credential.gift_code;
        writeStored(storage, credential);
        return true;
      },

      apply: function (context) {
        var code = (this.input || '').trim();
        if (!code) {
          this.error = msgEmpty();
          this.reason = 'empty';
          return Promise.resolve();
        }
        this.credential = { gift_code: code };
        return this.requote(context, true);
      },

      remove: function () {
        this._seq += 1;
        clearTimeout(this._timer);
        this.credential = null;
        this.contact = null;
        this.quote = null;
        this.pending = false;
        this.error = '';
        this.reason = '';
        this._lastKey = '';
        writeStored(storage, null);
      },

      /** Melding over een vervallen cadeau wegklikken. */
      dismiss: function () {
        if (this.credential) return;
        this.error = '';
        this.reason = '';
      },

      /** Na een geplaatste bestelling: niets meer bewaren, invoer leeg. */
      clear: function () {
        this.remove();
        this.input = '';
      },

      /** Voorinvulling uit de maillink ophalen; daarna is hij weg uit de store. */
      takeContact: function () {
        var contact = this.contact;
        this.contact = null;
        return contact;
      },

      payloadFields: function () {
        return this.applied && !this.pending ? Object.assign({}, this.credential) : {};
      },

      /** Mandje of afhaalkeuze gewijzigd: rustig opnieuw laten rekenen. */
      schedule: function (context) {
        if (!this.credential) return;
        var self = this;
        clearTimeout(this._timer);
        this.pending = true;
        this._timer = setTimeout(function () { self.requote(context, false); }, debounceMs);
      },

      requote: function (context, force) {
        if (!this.credential) return Promise.resolve();
        var key = JSON.stringify(context || {});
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
        var body = Object.assign({}, context || {}, this.credential);
        var status = 0;
        return Promise.resolve()
          .then(function () {
            return doFetch(QUOTE_URL, {
              method: 'POST',
              credentials: 'same-origin',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify(body)
            });
          })
          .then(function (res) {
            status = res.status;
            return res.json().catch(function () { return {}; }).then(function (data) {
              return { ok: res.ok, data: data };
            });
          }, function () { return { ok: false, data: null }; })
          .then(function (result) {
            if (seq !== self._seq) return;  // oudere quote, inmiddels achterhaald
            self.pending = false;
            if (result.ok) {
              var data = result.data || {};
              var contact = data.contact;
              delete data.contact;
              self.quote = data;
              if (contact && !self._contactOffered && self.credential && self.credential.gift_token) {
                self._contactOffered = true;
                self.contact = {
                  email: typeof contact.email === 'string' ? contact.email : '',
                  first_name: typeof contact.first_name === 'string' ? contact.first_name : ''
                };
              }
              self.error = '';
              self.reason = '';
              writeStored(storage, self.credential);
              return;
            }
            var err = describeError(status, result.data);
            self.quote = null;
            self.error = err.message;
            self.reason = err.reason;
            if (err.reason === 'network') self._lastKey = '';
            if (DROP_REASONS.indexOf(err.reason) !== -1) {
              self.credential = null;
              writeStored(storage, null);
            }
          });
      }
    };
  }

  function storeOf(component) {
    return (component && component.$store && component.$store.gift) || null;
  }

  /** Vervang een getter door een versie die de basiswaarde kan aanpassen. */
  function wrapGetter(target, name, fn) {
    var base = Object.getOwnPropertyDescriptor(target, name).get;
    Object.defineProperty(target, name, {
      configurable: true,
      enumerable: true,
      get: function () { return fn.call(this, base.call(this), storeOf(this)); }
    });
  }

  function common(target) {
    Object.defineProperty(target, 'giftFree', {
      configurable: true, enumerable: true,
      get: function () { var g = storeOf(this); return !!(g && g.free); }
    });
    Object.defineProperty(target, 'giftActive', {
      configurable: true, enumerable: true,
      get: function () { var g = storeOf(this); return !!(g && g.active); }
    });
    Object.defineProperty(target, 'giftBusy', {
      configurable: true, enumerable: true,
      get: function () { var g = storeOf(this); return !!(g && g.blocksOrder); }
    });
    // Cadeauorders met afhalen zijn vrijgesteld van het minimumbedrag (server idem).
    wrapGetter(target, 'belowMinimum', function (base, g) { return g && g.applied ? false : base; });
    wrapGetter(target, 'noPaymentMethods', function (base, g) { return g && g.free ? false : base; });
    return target;
  }

  /** Mixin op checkout(): totaal en knop uit de quote, cadeau in de payload. */
  function extendCheckout(target) {
    common(target);
    wrapGetter(target, 'totalAmount', function (base, g) {
      return g && g.applied && !g.pending ? g.total : base;
    });
    wrapGetter(target, 'payButtonLabel', function (base, g) { return g && g.free ? freeCta() : base; });
    target.giftContext = function () {
      return {
        lines: this.items.map(function (item) {
          return {
            product_id: item.product_id,
            quantity: item.quantity,
            selected_option_ids: item.selected_option_ids || [],
            custom_text: item.custom_text || null
          };
        }),
        fulfilment_type: this.fulfilmentType,
        pickup_location_id: this.selectedLocationId || null
      };
    };
    target.applyGift = function () {
      var g = storeOf(this);
      if (!g) return Promise.resolve();
      if (this.fulfilmentType === 'delivery' && fulfilmentAllowsPickup(this)) this.fulfilmentType = 'pickup';
      if (this.recurring) this.recurring.checked = false;
      return g.apply(this.giftContext());
    };
    target.removeGift = function () {
      var g = storeOf(this);
      if (g) g.remove();
      if (this.items.length === 0) window.location.href = '/';
    };
    /** Maillink-voorinvulling: alleen lege velden, nooit over invoer of accountgegevens. */
    target.applyGiftContact = function () {
      var g = storeOf(this);
      var contact = g ? g.takeContact() : null;
      if (!contact) return;
      var filled = [];
      if (contact.email && !String(this.customerEmail || '').trim()) {
        this.customerEmail = contact.email;
        filled.push('customerEmail');
      }
      if (contact.first_name && !String(this.customerName || '').trim()) {
        this.customerName = contact.first_name;
        filled.push('customerName');
      }
      // Zelfde als de accountvoorinvulling: ingevulde velden tonen meteen hun vinkje.
      for (var i = 0; i < filled.length; i++) {
        if (this.touched) this.touched[filled[i]] = true;
        if (typeof this.validateField === 'function') this.validateField(filled[i]);
      }
    };
    target.requoteGift = function () {
      var g = storeOf(this);
      if (g && g.active) g.schedule(this.giftContext());
    };
    /** Init-haak: deeplink of bewaarde code terugzetten en watchers koppelen. */
    target.initGift = function () {
      var g = storeOf(this);
      if (!g) return false;
      var self = this;
      var had = g.boot();
      if (had && this.fulfilmentType === 'delivery' && fulfilmentAllowsPickup(this)) this.fulfilmentType = 'pickup';
      this.$watch('items', function () { self.requoteGift(); });
      this.$watch('selectedLocationId', function () { self.requoteGift(); });
      this.$watch('fulfilmentType', function () { self.requoteGift(); });
      this.$watch('$store.gift.contact', function () { self.applyGiftContact(); });
      return had;
    };
    return target;
  }

  function fulfilmentAllowsPickup(component) {
    return component._fulfilmentMode !== 'delivery_only';
  }

  /** Mixin op mobileCartDrawer(): zelfde bedrag, telling en knop als het formulier. */
  function extendDrawer(target) {
    common(target);
    wrapGetter(target, 'displayTotal', function (base, g) {
      return g && g.applied && !g.pending ? g.total : base;
    });
    wrapGetter(target, 'itemCount', function (base, g) { return g && g.applied ? base + 1 : base; });
    wrapGetter(target, 'ctaLabel', function (base, g) { return g && g.free ? freeCta() : base; });
    wrapGetter(target, 'hasMultiplePaymentMethods', function (base, g) { return g && g.free ? false : base; });
    return target;
  }

  return {
    createStore: createStore,
    takeFragment: takeFragment,
    extendCheckout: extendCheckout,
    extendDrawer: extendDrawer,
    FREE_CTA: FREE_CTA
  };
})();

document.addEventListener('alpine:init', function () {
  if (window.Alpine && typeof Alpine.store === 'function') Alpine.store('gift', window.CheckoutGift.createStore());
});
