/**
 * Post zonder klantdag op de afrekenpagina (docs/features/verzenden-per-post.md).
 *
 * Kiest de klant bij bezorgen geen dag (checkout-config `dag_kiezen: false`), dan
 * toont de checkout het vak "Versturen" met de dag die de server noemt in plaats
 * van de kalender, en stuurt geen datum mee. Twijfelt de server over het adres
 * (400 met `adres_voorstel`), dan verschijnt onder de adresregel een vraag met het
 * voorstel en de knoppen "Ja, klopt" en "Aanpassen".
 *
 * Bij post vraagt de module de verzending van de mand op bij POST /api/verzendquote/
 * (debounce 300 ms, een ouder antwoord overschrijft nooit een nieuwer) en toont soort,
 * prijs, reden en "nog X tot gratis" zoals de server ze geeft; de browser rekent zelf
 * geen verzendsoort of verzendprijs. Mislukt de quote, dan staat er "Verzendkosten
 * worden bij het afrekenen berekend" en rekent de server bij het bestellen.
 *
 * Puur weergave: de server zet de verzenddag en splitst het adres zelf. Zonder dit
 * script, of met een respons zonder de sleutels, blijft de checkout met kalender
 * staan (fail naar bestaand gedrag; de server weigert dan zelf).
 *
 * Mixin op de Alpine-component `checkout()` (checkout.js), via `extend()` zodat de
 * getters getters blijven. Safari 14 / iOS 14 baseline: geen Intl-locale, vaste
 * Nederlandse dag- en maandnamen.
 */
window.CheckoutVerzenden = (function () {
  'use strict';

  var DAGEN = ['zondag', 'maandag', 'dinsdag', 'woensdag', 'donderdag', 'vrijdag', 'zaterdag'];
  var MAANDEN = ['januari', 'februari', 'maart', 'april', 'mei', 'juni', 'juli',
    'augustus', 'september', 'oktober', 'november', 'december'];

  /** "2026-10-08" -> "donderdag 8 oktober"; leeg bij een onleesbare datum. */
  function datumTekst(iso) {
    var m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso || '');
    if (!m) return '';
    var d = new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
    return DAGEN[d.getDay()] + ' ' + d.getDate() + ' ' + MAANDEN[d.getMonth()];
  }

  /** Als datumTekst, maar in de paginataal ("Thursday 8 October"); NL en zonder Intl exact datumTekst. */
  function datumTekstTaal(iso) {
    var nl = datumTekst(iso);
    var taal = (document.documentElement.getAttribute('lang') || 'nl').toLowerCase();
    if (!nl || taal.indexOf('nl') === 0 || !window.Intl) return nl;
    var m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso);
    try {
      return new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3])).toLocaleDateString(
        taal === 'en' ? 'en-GB' : taal, { weekday: 'long', day: 'numeric', month: 'long' });
    } catch (e) {
      return nl;
    }
  }

  // Tegeltekst in de paginataal (49T012): hele zinnen, het bedrag als benoemde placeholder.
  // Zonder catalogus blijft alles woordelijk NL.
  var dj = window.django || {};
  var gettext = typeof dj.gettext === 'function' ? dj.gettext : function (s) { return s; };
  function zin(fmt, waarden) {
    return fmt.replace(/%\((\w+)\)s/g, function (_, k) { return waarden[k]; });
  }
  function html(tekst) {
    return String(tekst).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
  }

  var QUOTE_URL = '/api/verzendquote/';
  var SOORT_TEKST = { pakket: 'pakket', brievenbuspakje: 'brievenbuspakje' };

  var mixin = {
    verzendQuote: null,
    quoteFout: false,
    _quoteNr: 0,
    _quoteTimer: null,
    dagKiezen: true,
    shipDate: '',
    shipError: '',
    adresNavraag: '',
    adresBevestigd: false,
    _verzendWatch: false,
    postVanaf: null,
    verzendConfigGeladen: false,

    /** Lees `dag_kiezen`, `ship_date` en `ship_error` uit checkout-config. */
    applyVerzendConfig: function (config) {
      this.dagKiezen = !(config && config.dag_kiezen === false);
      this.shipDate = (config && config.ship_date) || '';
      this.shipError = (config && config.ship_error) || '';
      var vanaf = config ? parseFloat(config.post_vanaf) : NaN;
      this.postVanaf = isNaN(vanaf) ? null : vanaf;
      this.verzendConfigGeladen = true;
      if (!this._verzendWatch && typeof this.$watch === 'function') {
        this._verzendWatch = true;
        // Een ander adres vraagt een nieuwe bevestiging.
        this.$watch('shippingAddress', () => {
          this.adresBevestigd = false;
          this.adresNavraag = '';
        });
        this.$watch('items', () => this.vraagQuote());
        this.$watch('fulfilmentType', () => this.vraagQuote());
      }
      this.vraagQuote();
    },

    /** Vraag de verzending van de mand op (alleen bij post), met debounce. */
    vraagQuote: function () {
      if (this._quoteTimer) clearTimeout(this._quoteTimer);
      if (!this.verzendtZonderDag || !this.items || this.items.length === 0) {
        this.verzendQuote = null;
        this.quoteFout = false;
        return;
      }
      this._quoteTimer = setTimeout(() => this._haalQuote(), 300);
    },

    _haalQuote: function () {
      var nr = ++this._quoteNr;
      var lines = this.items.map(function (item) {
        return { product_id: item.product_id, quantity: item.quantity };
      });
      fetch(QUOTE_URL, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        // De cadeauzak van een actiecode telt mee voor de soort, nooit voor het bedrag.
        body: JSON.stringify({
          lines: lines,
          fulfilment_type: 'delivery',
          gratis_lines: this.promoGratisLines ? this.promoGratisLines() : []
        })
      }).then(function (res) {
        if (!res.ok) throw new Error('quote ' + res.status);
        return res.json();
      }).then((data) => {
        if (nr !== this._quoteNr) return;  // ouder antwoord: negeren
        this.verzendQuote = data;
        this.quoteFout = false;
      }).catch(() => {
        if (nr !== this._quoteNr) return;
        this.verzendQuote = null;
        this.quoteFout = true;
      });
    },

    /** Verzendkosten bij post uit de quote; 0 zolang er geen (geldige) quote is. */
    get postVerzendkosten() {
      var q = this.verzendQuote;
      if (!q || q.gratis || q.prijs === null) return 0;
      return parseFloat(q.prijs) || 0;
    },

    /** Gratis volgens de quote bij post; ``null`` = niet van toepassing (checkout.js rekent zelf). */
    get postGratis() {
      return this.verzendtZonderDag && this.verzendQuote ? !!this.verzendQuote.gratis : null;
    },

    /** Bij post zonder geldige quote is het bedrag (nog) niet bekend. */
    get verzendkostenOnbekend() {
      return this.verzendtZonderDag && !this.verzendQuote;
    },

    /** "Per post als brievenbuspakje: € 3,95" of leeg. */
    get verzendSoortZin() {
      var q = this.verzendQuote;
      if (!q || !q.soort) return '';
      var bedrag = this.formatPrice(this.postVerzendkosten);
      // Hele zinnen per verpakking, dezelfde teksten als de mand (49T002).
      if (q.soort === 'brievenbuspakje') {
        return q.gratis ? gettext('Per post als brievenbuspakje: gratis')
          : zin(gettext('Per post als brievenbuspakje: %(bedrag)s'), { bedrag: bedrag });
      }
      if (q.soort === 'pakket') {
        if (q.gratis) return gettext('Per post als pakket: gratis');
        // Meer pakketten op gewicht: aantal en bedragen komen van de server.
        if (q.pakketten > 1 && q.prijs_per_pakket !== null && q.prijs_per_pakket !== undefined) {
          return zin(gettext('Per post in %(aantal)s pakketten: %(aantal)s × %(per_pakket)s = %(bedrag)s'), {
            aantal: String(q.pakketten),
            per_pakket: this.formatPrice(parseFloat(q.prijs_per_pakket) || 0),
            bedrag: bedrag
          });
        }
        return zin(gettext('Per post als pakket: %(bedrag)s'), { bedrag: bedrag });
      }
      var soort = SOORT_TEKST[q.soort] || q.soort;
      if (q.gratis) return 'Per post als ' + soort + ': gratis';
      return 'Per post als ' + soort + ': ' + bedrag;
    },

    /**
     * Tekst onder de tegel Bezorgen (docs/features/checkout-post.md). Volgorde:
     * gratis-drempel, dan bij post de quote ("Per post, € 8,95") of het laagste
     * tarief ("Per post, vanaf € 4,25"), anders de vaste bezorgkosten. Leeg tot
     * checkout-config er is, zodat er nooit eerst een ander bedrag staat.
     * Alleen eigen getallen via formatPrice in de HTML, nooit server-tekst.
     */
    get bezorgTegelTekst() {
      if (!this.verzendConfigGeladen) return '';
      if (!this.allowsOnAccount && this.freeShippingThreshold !== null) {
        if (this.freeShipping) {
          return '<span class="tile-hint tile-hint-success">✓ ' + html(gettext('Gratis verzending!')) + '</span>';
        }
        return '<span class="tile-hint tile-hint-progress">' + html(zin(gettext('Nog %(bedrag)s tot gratis verzending'),
          { bedrag: this.formatPrice(this.freeShippingThreshold - this.subtotal) })) + '</span>';
      }
      if (!this.dagKiezen && this.verzendQuote) {
        if (this.verzendQuote.gratis) return html(gettext('Per post, gratis'));
        return html(zin(gettext('Per post, %(bedrag)s'), { bedrag: this.formatPrice(this.postVerzendkosten) }));
      }
      if (!this.dagKiezen && this.postVanaf !== null) {
        if (!(this.postVanaf > 0)) return html(gettext('Per post'));
        return html(zin(gettext('Per post, vanaf %(bedrag)s'), { bedrag: this.formatPrice(this.postVanaf) }));
      }
      if (this.shippingFeePrice > 0) {
        return html(zin(gettext('%(bedrag)s bezorgkosten'), { bedrag: this.formatPrice(this.shippingFeePrice) }));
      }
      return html(gettext('Gratis - wij bezorgen bij jou'));
    },

    /** Bezorgen zonder dagkeuze: de server kiest de verzenddag. */
    get verzendtZonderDag() {
      return this.fulfilmentType === 'delivery' && !this.dagKiezen;
    },

    /** Kan er (nog) niet besteld worden omdat de dag ontbreekt? */
    get bezorgdagOntbreekt() {
      if (this.verzendtZonderDag) return !!this.shipError || !this.shipDate;
      return !this.selectedDate;
    },

    /** "We versturen donderdag 8 oktober." of leeg; hele zin, dag in de paginataal (81T004). */
    get verzendZin() {
      var dag = datumTekstTaal(this.shipDate);
      return dag ? zin(gettext('We versturen %(dag)s.'), { dag: dag }) : '';
    },

    /** Bezorg-velden van de bestelling; geen datum als de server hem kiest. */
    vulBezorgPayload: function (payload) {
      if (!this.verzendtZonderDag && /^\d{4}-\d{2}-\d{2}$/.test(this.selectedDate || '')) {
        payload.delivery_date = this.selectedDate;
      }
      if (this.adresBevestigd) payload.shipping_address_bevestigd = true;
      payload.shipping_name = this.shippingName || this.customerName;
      payload.shipping_company = this.shippingCompany;
      payload.shipping_address_1 = this.shippingAddress;
      if (this.verzendtZonderDag && this.adresRegels) {
        // Post (checkout-adres.js): adres is alleen de straat, huisnummer en toevoeging los.
        payload.shipping_house_number = String(this.shippingHouseNumber || '').trim();
        payload.shipping_house_number_suffix = String(this.shippingHouseSuffix || '').trim();
      }
      payload.shipping_postcode = this.shippingPostcode;
      payload.shipping_city = this.shippingCity;
      payload.shipping_country = 'NL';
    },

    /** Herken de adres-navraag in een 400; true = afgehandeld (geen foutregel). */
    handleVerzendFout: function (data) {
      if (!data || !data.adres_voorstel || !data.shipping_address_1) return false;
      this.adresNavraag = [].concat(data.shipping_address_1).join(' ');
      return true;
    },

    /** "Ja, klopt": bevestig het voorstel van de server en bestel opnieuw. */
    bevestigAdres: function () {
      this.adresBevestigd = true;
      this.adresNavraag = '';
      this.submitOrder();
    },

    /** "Aanpassen": terug naar de adresregel. */
    pasAdresAan: function () {
      this.adresBevestigd = false;
      this.adresNavraag = '';
      var veld = document.getElementById('checkout-shipping-address');
      if (veld) veld.focus();
    }
  };

  /** Kopieer de mixin (met getters als getters) op een component-object. */
  function extend(target) {
    Object.defineProperties(target, Object.getOwnPropertyDescriptors(mixin));
    return target;
  }

  return { extend: extend, datumTekst: datumTekst };
})();
