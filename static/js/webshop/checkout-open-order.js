/**
 * Terug uit Mollie: het mandje blijft en de klant kiest (docs/features/checkout-post.md, punt 5).
 *
 * Bij online betalen bewaart de checkout vlak voor de redirect `open_order`
 * {token, tijd} in localStorage en laat het mandje staan. Komt de klant terug
 * (laden of Safari-terugcache via `pageshow`), dan vraagt deze module bij
 * GET /api/open-order/<token>/ hoe het ervoor staat:
 *   - open: kaart "Je bestelling staat nog open" met "Verder met betalen" en
 *     "Iets aanpassen in je bestelling"; er komt nooit een tweede order of stil
 *     de oude met een nieuw mandje: de gewone betaalknop doet dan hetzelfde als
 *     "Verder met betalen" (besluit 12 okt);
 *   - betaald: mandje leeg en door naar de bevestiging;
 *     Is de afhaal- of bezorgdatum voorbij (`datum_voorbij`), dan alleen "Iets
 *     aanpassen": nooit een oude datum afrekenen, en nooit stil annuleren. Zolang
 *     de kaart staat, doen de knoppen van het mandje niets behalve de kaart tonen;
 *   - vervallen of niet gevonden (andere webshop, oud token): `open_order` weg,
 *     de gewone checkout, het mandje blijft.
 * "Iets aanpassen" = POST .../aanpassen/; daarna een nieuwe idempotency-key.
 * Het mandje wordt pas leeg op de bevestigingspagina (open-order-pagina.js). Verloopt
 * het mandje niet zolang `open_order` staat (cart-expiry.js): de server beslist.
 *
 * Mixin op de Alpine-component `checkout()` (checkout.js) via `extend()`.
 * Safari 14 / iOS 14 baseline: geen `?.` of `??`. Opslag geblokkeerd (privé-
 * venster): alles in try/catch, de checkout werkt dan zoals voorheen.
 */
window.CheckoutOpenOrder = (function () {
  'use strict';

  var SLEUTEL = 'open_order';
  var UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
  var NIET_GELUKT = 'Dat lukte nu niet. Probeer het zo nog eens.';

  /** Zin in de paginataal (51T014); zonder catalogus woordelijk NL. */
  function gettext(s) {
    return window.django && typeof django.gettext === 'function' ? django.gettext(s) : s;
  }

  /** Vul `%(naam)s` via een vervangfunctie, zodat "$&" in een waarde letterlijk blijft. */
  function zin(fmt, waarden) {
    return fmt.replace(/%\((\w+)\)s/g, function (_, k) { return String(waarden[k]); });
  }

  function lees() {
    try {
      var waarde = JSON.parse(localStorage.getItem(SLEUTEL) || 'null');
      return waarde && UUID.test(String(waarde.token)) ? waarde : null;
    } catch (e) {
      return null;
    }
  }

  /** Bewaar token, tijd en het mandje zoals het bij het bestellen was (`mandje`). */
  function bewaar(token) {
    try {
      localStorage.setItem(SLEUTEL, JSON.stringify({
        token: token, tijd: Date.now(), mandje: localStorage.getItem('cart') || ''
      }));
    } catch (e) { /* geblokkeerd */ }
  }

  /**
   * Is het mandje nog precies dat van de open order? Alleen dan mag "betaald" het
   * wissen; een klant die intussen iets toevoegde verliest dat nooit.
   */
  function mandjeOngewijzigd(opgeslagen) {
    try {
      return Boolean(opgeslagen && opgeslagen.mandje) && localStorage.getItem('cart') === opgeslagen.mandje;
    } catch (e) {
      return false;
    }
  }

  function vergeet() {
    try { localStorage.removeItem(SLEUTEL); } catch (e) { /* geblokkeerd */ }
  }

  /** Mandje, voorselectie en cadeau weg (zoals de checkout dat vroeger voor de redirect deed). */
  function wisMandje(comp) {
    try {
      localStorage.removeItem('cart');
      localStorage.removeItem('checkout_preselect');
    } catch (e) { /* geblokkeerd */ }
    if (comp && comp.$store && comp.$store.gift) comp.$store.gift.clear();
    window.dispatchEvent(new CustomEvent('cart-updated'));
  }

  /** Mandje min de regels van de betaalde order (cart-expiry.js); daarna herladen. */
  function haalBetaaldEraf(opgeslagen) {
    if (!opgeslagen || !opgeslagen.mandje || !window.CartExpiry) return;
    try {
      var rest = window.CartExpiry.zonderBetaald(localStorage.getItem('cart'), opgeslagen.mandje);
      if (rest) localStorage.setItem('cart', rest);
      else localStorage.removeItem('cart');
    } catch (e) { /* geblokkeerd */ }
    window.dispatchEvent(new CustomEvent('cart-updated'));
  }

  function nieuweSleutel() {
    if (window.crypto && crypto.randomUUID) return crypto.randomUUID();
    return '10000000-1000-4000-8000-100000000000'.replace(/[018]/g, function (c) {
      return (c ^ crypto.getRandomValues(new Uint8Array(1))[0] & 15 >> c / 4).toString(16);
    });
  }

  /**
   * Na een geslaagde POST /api/orders/. Online betalen met een Mollie-link: order
   * onthouden, mandje laten staan. Anders (rembours, op rekening, bitcoin): mandje
   * nu wissen, zoals altijd.
   */
  function naBestelling(comp, data) {
    if (data && data.checkout_url && data.tracking_token && comp.paymentMethod === 'mollie') {
      bewaar(String(data.tracking_token));
      return;
    }
    wisMandje(comp);
  }

  var mixin = {
    _openOrder: null,

    /**
     * De open order (of null). Elke wijziging gaat ook als `open-order-stand` naar de
     * mobiele lade (checkout-drawer.js), een eigen component met dezelfde mandjesknoppen.
     */
    get openOrder() {
      return this._openOrder;
    },
    set openOrder(waarde) {
      this._openOrder = waarde;
      window.dispatchEvent(new CustomEvent('open-order-stand', { detail: { open: Boolean(waarde) } }));
    },
    openOrderBezig: false,
    openOrderFout: '',
    _openOrderPageshow: false,

    /** Waarom de kaart er staat, als hele zin. */
    get openOrderWaarom() {
      if (this.openOrder && this.openOrder.datum_voorbij) {
        return gettext('Voor deze dag kun je niet meer bestellen. Pas je bestelling aan om hem opnieuw te plaatsen.');
      }
      return gettext('Je hebt nog niet betaald. We houden hem voor je klaar.');
    },

    /** Welke order het is, als hele zin: "Bestelling PP-1, totaal € 13,90". */
    get openOrderWelke() {
      if (!this.openOrder || !this.openOrder.bestelnummer) return '';
      return zin(gettext('Bestelling %(nummer)s, totaal %(bedrag)s'), {
        nummer: this.openOrder.bestelnummer,
        bedrag: this.formatPrice(parseFloat(this.openOrder.totaal) || 0)
      });
    },

    /** Bij laden: open order checken, en opnieuw bij een terugkeer uit de terugcache. */
    initOpenOrder: function () {
      if (!this._openOrderPageshow) {
        this._openOrderPageshow = true;
        // De mobiele lade (checkout-drawer.js) vraagt de kaart in beeld.
        window.addEventListener('open-order-toon', () => this.blokkeerOpOpenOrder());
        // De betaalknop van de lade of onderbalk (checkout-drawer.js) bij een open order.
        window.addEventListener('open-order-verder', () => this.verderOpOpenOrder());
        window.addEventListener('pageshow', (e) => {
          if (e.persisted) this.checkOpenOrder();
        });
      }
      return this.checkOpenOrder();
    },

    checkOpenOrder: function () {
      var opgeslagen = lees();
      if (!opgeslagen) {
        this.openOrder = null;
        return Promise.resolve();
      }
      // De vorige key is gebruikt (de order bestaat): nooit meer opnieuw sturen.
      this._idempotencyKey = nieuweSleutel();
      return fetch('/api/open-order/' + opgeslagen.token + '/').then(function (res) {
        if (res.status === 404) return { toestand: 'vervallen' };
        if (!res.ok) throw new Error('open-order ' + res.status);
        return res.json();
      }).then((data) => this._verwerkStand(data)).catch(() => {
        // Netwerk of server weg: geen kaart, gewone checkout met een verse key.
        this.openOrder = null;
      });
    },

    _verwerkStand: function (data) {
      var opgeslagen = lees();
      if (data && data.toestand === 'open') {
        this.openOrder = data;
        return;
      }
      vergeet();
      this.openOrder = null;
      if (!(data && data.toestand === 'betaald' && data.bevestiging_url)) return;
      if (mandjeOngewijzigd(opgeslagen)) {
        wisMandje(this);
        window.location.href = data.bevestiging_url;
        return;
      }
      // Betaald buiten deze browser en er kwam intussen iets bij: alleen het betaalde
      // eraf, de rest blijft; niet naar de oude bevestiging.
      haalBetaaldEraf(opgeslagen);
    },

    /** Bestellen dicht zolang er een open order is; true = geblokkeerd, kaart in beeld. */
    blokkeerOpOpenOrder: function () {
      if (!this.openOrder) return false;
      var kaart = document.getElementById('open-order-kaart');
      if (kaart) {
        kaart.scrollIntoView({ behavior: 'smooth', block: 'center' });
        kaart.focus({ preventScroll: true });
      }
      return true;
    },

    /**
     * Betaalknop bij een open order = "Verder met betalen" op de kaart (de Mollie-link of
     * de retry-route), nooit een nieuwe order. Datum voorbij: geen betaalknop op de kaart,
     * dus alleen de kaart in beeld. true = afgehandeld (open order), false = gewoon bestellen.
     */
    verderOpOpenOrder: function () {
      if (!this.openOrder) return false;
      var verder = this.openOrder.datum_voorbij ? null
        : document.querySelector('#open-order-kaart .open-order-verder');
      if (verder) verder.click();
      else this.blokkeerOpOpenOrder();
      return true;
    },

    /** "Iets aanpassen in je bestelling": de open order vervalt, het mandje blijft. */
    pasOpenOrderAan: function () {
      var opgeslagen = lees();
      if (this.openOrderBezig || !opgeslagen) return Promise.resolve();
      this.openOrderBezig = true;
      this.openOrderFout = '';
      return fetch('/api/open-order/' + opgeslagen.token + '/aanpassen/', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' }
      }).then(function (res) {
        if (res.status === 404) return { toestand: 'vervallen' };
        return res.json().then(function (data) {
          if (res.ok) return data;
          var fout = new Error(data && data.error ? data.error : gettext(NIET_GELUKT));
          fout.voorKlant = true;
          throw fout;
        });
      }).then((data) => {
        this._verwerkStand(data);
        this._idempotencyKey = nieuweSleutel();
      }).catch((e) => {
        this.openOrderFout = e && e.voorKlant ? e.message : gettext(NIET_GELUKT);
      }).then(() => {
        this.openOrderBezig = false;
      });
    }
  };

  /**
   * Mandjesknoppen dicht zolang de order open staat: wat betaald wordt blijft gelijk
   * aan wat de klant ziet. Een tik brengt de kaart in beeld. Wrapt de functies van de
   * component zelf, zodat checkout.js (krimp-lijst) niet groeit.
   */
  function vastZolangOpen(target, naam) {
    var origineel = target[naam];
    if (typeof origineel !== 'function') return;
    target[naam] = function () {
      if (this.blokkeerOpOpenOrder()) return undefined;
      return origineel.apply(this, arguments);
    };
  }

  /** Kopieer de mixin (met getters als getters) op een component-object. */
  function extend(target) {
    Object.defineProperties(target, Object.getOwnPropertyDescriptors(mixin));
    vastZolangOpen(target, 'updateQuantity');
    vastZolangOpen(target, 'removeItem');
    // Knoppen van de uitverkocht-kaart (checkout-uitverkocht.js, eerder gemengd).
    vastZolangOpen(target, 'maakErVan');
    vastZolangOpen(target, 'haalEruit');
    return target;
  }

  return { extend: extend, naBestelling: naBestelling, wisMandje: wisMandje, SLEUTEL: SLEUTEL };
})();
