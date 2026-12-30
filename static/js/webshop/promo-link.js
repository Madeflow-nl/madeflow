/**
 * Deeplink ?code=X: het actiecode-cadeau ligt klaar (docs/features/actiecodes.md, Deeplink).
 *
 * Eén Alpine-store `promoLink` voor de banner (_promo_link_notice.html) en de
 * mandregel (_promo_cart_line.html), op het assortiment en in de checkout.
 *
 * - De server geeft de code één keer via json_script (`promo-link-code`); daarna
 *   houdt sessionStorage van dit tabblad hem vast, met "eruit" en "gesloten".
 *   `?code=` gaat meteen uit de adresbalk.
 * - Eén quote per pagina (POST /api/promo/quote/, lege mand): de server zegt of de
 *   code geldt. Alleen "toegepast" legt het cadeau in het mandje.
 * - Cadeau eruit (besluit 3a): de code blijft bewaard, de banner biedt "Zet het
 *   cadeau terug", en de code gaat niet mee met de bestelling.
 * - Voorbij, onbekend of op: één melding met "Sluiten"; sluiten wist de code.
 * - Kortingscode (euro, procent, sats; `kind` in de quote): geen cadeau en geen mandregel.
 *   De banner zegt alleen dat de code is ingevuld (met de drempel- of bitcoinzin van de
 *   server); de checkout zet hem in het codeveld en quote daar met de echte mand en
 *   betaalmethode (checkout-promo-cadeau.js, handOff).
 *
 * Safari 14 / iOS 14 baseline: ES5, geen optional chaining.
 */
window.PromoLink = (function () {
  'use strict';

  var KEY = 'promo_link';
  var QUOTE_URL = '/api/promo/quote/';

  function sessionStore() {
    try { return window.sessionStorage; } catch (e) { return null; }
  }

  function readState(storage) {
    if (!storage) return null;
    try {
      var raw = JSON.parse(storage.getItem(KEY) || 'null');
      if (raw && typeof raw.code === 'string' && raw.code) {
        return { code: raw.code, removed: !!raw.removed, dismissed: !!raw.dismissed };
      }
    } catch (e) { /* kapotte of geblokkeerde opslag */ }
    return null;
  }

  function writeState(storage, state) {
    if (!storage) return;
    try {
      if (state) storage.setItem(KEY, JSON.stringify(state));
      else storage.removeItem(KEY);
    } catch (e) { /* opslag geblokkeerd: dan alleen in dit scherm */ }
  }

  /** De code die de server deze pagina meegaf (json_script), of leeg. */
  function codeFromPage(doc) {
    var el = doc && doc.getElementById ? doc.getElementById('promo-link-code') : null;
    if (!el) return '';
    try {
      var code = JSON.parse(el.textContent || '""');
      return typeof code === 'string' ? code : '';
    } catch (e) { return ''; }
  }

  /** Haal `code` uit de adresbalk; de rest van de querystring blijft staan. */
  function stripCode(loc, hist) {
    if (!loc || (loc.search || '').indexOf('code=') === -1) return;
    try {
      var params = new URLSearchParams(loc.search);
      params.delete('code');
      var rest = params.toString();
      hist.replaceState(hist.state, '', loc.pathname + (rest ? '?' + rest : '') + (loc.hash || ''));
    } catch (e) { /* oude browser: dan blijft hij staan */ }
  }

  function createStore(deps) {
    deps = deps || {};
    var doFetch = deps.fetch || function (url, opts) { return window.fetch(url, opts); };
    var storage = deps.storage !== undefined ? deps.storage : sessionStore();

    return {
      code: '',
      quote: null,
      removed: false,
      dismissed: false,

      /** Kortingscode (geen cadeau) volgens de server: hoort in het codeveld, niet in het mandje. */
      get isDiscount() {
        return !!(this.quote && this.quote.kind && this.quote.kind !== 'product');
      },
      /** Het cadeau ligt in het mandje: geldig volgens de server en niet verwijderd. */
      get inCart() {
        return !!(this.code && this.quote && this.quote.status === 'toegepast' && !this.removed && !this.isDiscount);
      },
      /** Banner: '', geldig, eruit, drempel, klaar (kortingscode), op of voorbij. */
      get state() {
        if (!this.code || this.dismissed || !this.quote) return '';
        var status = this.quote.status;
        if (this.isDiscount && status !== 'op' && status !== 'onbekend') return 'klaar';
        if (status === 'toegepast') return this.removed ? 'eruit' : 'geldig';
        if (status === 'onder_drempel') return 'drempel';
        if (status === 'op') return 'op';
        return 'voorbij';
      },
      /** De klant wil het cadeau (nog niet verwijderd of gesloten); de quote kan nog lopen. */
      get wantsCart() { return !!(this.code && !this.removed && !this.dismissed && !this.isDiscount); },
      /** Kortingscode die klaarstaat voor het codeveld bij afrekenen. */
      get pendingDiscount() { return this.state === 'klaar'; },
      /** Tweede bannerregel bij een kortingscode: alleen de drempel- of bitcoinzin van de server. */
      get discountNote() {
        if (!this.pendingDiscount) return '';
        var status = this.quote.status;
        return status === 'onder_drempel' || status === 'andere_betaalmethode' ? (this.quote.message || '') : '';
      },
      get productName() { return this.quote ? this.quote.product : ''; },
      get image() { return this.quote ? this.quote.image : ''; },
      /** Ook per post? `null` zolang de server niets zei. */
      get allowsPost() { return this.quote ? this.quote.allows_post : null; },

      _save: function () {
        writeState(storage, this.code
          ? { code: this.code, removed: this.removed, dismissed: this.dismissed }
          : null);
      },

      /** Code uit de pagina (vers: eruit en gesloten vervallen) of uit dit tabblad. */
      start: function (fresh) {
        var saved = readState(storage);
        if (fresh) saved = { code: fresh, removed: false, dismissed: false };
        if (!saved) return Promise.resolve(false);
        this.code = saved.code;
        this.removed = saved.removed;
        this.dismissed = saved.dismissed;
        this._save();
        return this.requote().then(function () { return true; });
      },

      requote: function () {
        var self = this;
        return Promise.resolve()
          .then(function () {
            return doFetch(QUOTE_URL, {
              method: 'POST',
              credentials: 'same-origin',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ code: self.code, lines: [] })
            });
          })
          .then(function (res) {
            return res.json().catch(function () { return {}; }).then(function (data) {
              return res.ok && data && typeof data.status === 'string' ? data : null;
            });
          }, function () { return null; })
          .then(function (data) {
            // Geen antwoord (netwerk, ratelimit): niets tonen, de code blijft bewaard.
            self.quote = data;
            if (data && self.code) window.dispatchEvent(new CustomEvent('cart-updated'));
          });
      },

      remove: function () {
        this.removed = true;
        this._save();
        window.dispatchEvent(new CustomEvent('cart-updated'));
      },

      restore: function () {
        this.removed = false;
        this._save();
        window.dispatchEvent(new CustomEvent('cart-updated'));
      },

      /** Sluiten bij voorbij/op: de code is niets meer waard, dus weg. */
      dismiss: function () {
        this.dismissed = true;
        this.code = '';
        this.quote = null;
        this._save();
      },

      /** Na een geplaatste bestelling: alles weg uit dit tabblad. */
      clear: function () {
        this.code = '';
        this.quote = null;
        this.removed = false;
        this.dismissed = false;
        this._save();
      },

      /** Alleen met het cadeau in het mandje gaat de code mee (besluit 3a). */
      payloadFields: function () {
        return this.inCart ? { promo_code: this.code } : {};
      }
    };
  }

  document.addEventListener('alpine:init', function () {
    if (!window.Alpine || typeof Alpine.store !== 'function') return;
    Alpine.store('promoLink', createStore());
    var fresh = codeFromPage(document);
    stripCode(window.location, window.history);
    Alpine.store('promoLink').start(fresh);
  });

  return {
    createStore: createStore,
    codeFromPage: codeFromPage,
    stripCode: stripCode,
    KEY: KEY
  };
})();
