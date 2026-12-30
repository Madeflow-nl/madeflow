/**
 * Adres bij post: eerst postcode en huisnummer (docs/features/checkout-post.md, punt 6).
 *
 * Verstuurt de webshop per post (`verzendtZonderDag`, checkout-verzenden.js), dan
 * vult de klant postcode, huisnummer en toevoeging in; straat en plaats komen van
 * GET /api/postcode/ (PDOK via onze eigen server, debounce 300 ms, een ouder
 * antwoord overschrijft nooit een nieuwer). Ze blijven aanpasbaar: past de klant ze
 * na een opzoeking zelf aan, dan blijft dat staan. Wat er vóór de eerste opzoeking
 * stond (browser-autofill, account) vervangt de opzoeking wel: anders hoort "Dorpsstraat
 * 12" bij een nieuw huisnummer. "Automatisch ingevuld" alleen als er iets is ingevuld.
 * Niet gevonden of dienst weg: de klant typt
 * zelf, het huisnummer blijft verplicht. `shippingAddress` is dan alleen de straat;
 * de server zet de adresregel samen.
 *
 * Eigen bezorging (klant kiest een dag) houdt het ene adresveld; deze module doet
 * dan niets. Mixin op `checkout()` via `extend()`. Safari 14: geen `?.` of `??`.
 */
window.CheckoutAdres = (function () {
  'use strict';

  // Vaste teksten in de paginataal (49T010); zonder catalogus woordelijk NL.
  function gettext(s) {
    return window.django && typeof django.gettext === 'function' ? django.gettext(s) : s;
  }

  var URL = '/api/postcode/';
  var POSTCODE = /^\s*[1-9]\d{3}\s*[a-zA-Z]{2}\s*$/;
  var HUISNUMMER = /^[1-9]\d{0,4}$/;

  function regexVeilig(tekst) {
    return tekst.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  }

  /**
   * Spiegel van ``_zonder_huisnummer`` (api/serializers/webshop_order.py): een
   * huisnummer dat ook achter de straat staat gaat daar af, een toevoeging erachter
   * wordt de toevoeging als dat veld leeg is. Geeft [straat, toevoeging].
   */
  function zonderHuisnummer(straat, nummer, toevoeging) {
    if (!HUISNUMMER.test(nummer)) return [straat, toevoeging];
    var staart = toevoeging
      ? '(?:\\s*-?\\s*' + regexVeilig(toevoeging) + ')?'
      : '(?:\\s*-?\\s*([A-Za-z][A-Za-z0-9]{0,3}))?';
    var gevonden = new RegExp('\\s+' + nummer + staart + '$', 'i').exec(straat);
    if (!gevonden || gevonden.index === 0) return [straat, toevoeging];
    return [straat.slice(0, gevonden.index), toevoeging || gevonden[1] || ''];
  }

  var mixin = {
    shippingHouseNumber: '',
    shippingHouseSuffix: '',
    adresZoek: '',
    _adresTimer: null,
    _adresNr: 0,
    _autoStraat: '',
    _autoPlaats: '',
    _adresGevonden: null,

    /** Voorinvulling bezorgadres uit het account (verhuisd uit checkout.js). */
    applyAdresInitial: function (data) {
      if (data.shipping_name) this.shippingName = data.shipping_name;
      if (data.shipping_company) this.shippingCompany = data.shipping_company;
      if (data.shipping_address_1) this.shippingAddress = data.shipping_address_1;
      if (data.shipping_postcode) this.shippingPostcode = data.shipping_postcode;
      if (data.shipping_city) this.shippingCity = data.shipping_city;
      if (data.shipping_house_number) this.shippingHouseNumber = data.shipping_house_number;
      if (data.shipping_house_number_suffix) this.shippingHouseSuffix = data.shipping_house_number_suffix;
    },

    /** Extra veldregel voor validateField (checkout.js): huisnummer bij post. */
    adresRegels: function () {
      return {
        shippingHouseNumber: () => {
          if (!this.verzendtZonderDag) return '';
          var nummer = String(this.shippingHouseNumber || '').trim();
          if (!nummer) return gettext('Vul je huisnummer in');
          return HUISNUMMER.test(nummer) ? '' : gettext('Vul alleen het huisnummer in, bijvoorbeeld 12');
        }
      };
    },

    /** Na elke tik in postcode of huisnummer: opzoeken zodra beide geldig zijn. */
    zoekAdres: function () {
      if (this._adresTimer) clearTimeout(this._adresTimer);
      var nummer = String(this.shippingHouseNumber || '').trim();
      if (!this.verzendtZonderDag || !POSTCODE.test(this.shippingPostcode || '') || !HUISNUMMER.test(nummer)) {
        this.adresZoek = '';
        return;
      }
      this._adresTimer = setTimeout(() => this._haalAdres(), 300);
    },

    _haalAdres: function () {
      var nr = ++this._adresNr;
      var query = '?postcode=' + encodeURIComponent(this.shippingPostcode.trim()) +
        '&huisnummer=' + encodeURIComponent(String(this.shippingHouseNumber).trim());
      this.adresZoek = 'zoeken';
      return fetch(URL + query).then(function (res) {
        if (!res.ok) throw new Error('postcode ' + res.status);
        return res.json();
      }).then((data) => {
        if (nr !== this._adresNr) return;  // ouder antwoord: negeren
        if (!data || !data.gevonden) {
          this.adresZoek = 'niet';
          return;
        }
        var straat = this._vulAan('shippingAddress', '_autoStraat', data.straat);
        var plaats = this._vulAan('shippingCity', '_autoPlaats', data.plaats);
        this._adresGevonden = { straat: data.straat, plaats: data.plaats };
        var afwijkend = String(this.shippingAddress || '').trim() !== data.straat ||
          String(this.shippingCity || '').trim() !== data.plaats;
        // Zelf aangepast en anders dan wat bij deze postcode hoort: laten zien, niet stil mengen.
        if (afwijkend) this.adresZoek = 'afwijkend';
        else this.adresZoek = straat || plaats ? 'gevonden' : '';
      }).catch(() => {
        if (nr === this._adresNr) this.adresZoek = 'niet';
      });
    },

    /**
     * Vul het veld, tenzij de klant het na de vorige opzoeking zelf aanpaste.
     * Nog geen opzoeking geweest (`this[auto]` leeg): altijd vullen. True = ingevuld.
     */
    _vulAan: function (veld, auto, waarde) {
      var huidig = String(this[veld] || '').trim();
      if (huidig && this[auto] && huidig !== this[auto]) return false;  // zelf aangepast
      this[veld] = waarde;
      this[auto] = waarde;
      this.touched[veld] = true;
      if (this.validateField) this.validateField(veld);
      return true;
    },

    /** Adresregel voor de samenvatting: bij post straat + huisnummer + toevoeging, zoals de server. */
    get adresRegel() {
      if (!this.verzendtZonderDag) return this.shippingAddress;
      var nummer = String(this.shippingHouseNumber || '').trim();
      var delen = zonderHuisnummer(
        String(this.shippingAddress || '').split(/\s+/).join(' ').trim(), nummer,
        String(this.shippingHouseSuffix || '').trim());
      return [delen[0], nummer, delen[1]].filter(Boolean).join(' ');
    },

    /** Tekst onder plaats: wat er gebeurde, als hele zin. */
    get adresZoekTekst() {
      if (this.adresZoek === 'gevonden') return gettext('Automatisch ingevuld. Klopt het niet? Tik erop om het aan te passen.');
      if (this.adresZoek === 'niet') return gettext('We vonden dit adres niet. Vul straat en plaats zelf in.');
      if (this.adresZoek === 'afwijkend' && this._adresGevonden) {
        var gevonden = { straat: this._adresGevonden.straat, plaats: this._adresGevonden.plaats };
        return gettext('Bij deze postcode vonden we %(straat)s in %(plaats)s. Wat je zelf aanpaste, lieten we staan. Klopt het adres?')
          .replace(/%\((\w+)\)s/g, function (_, k) { return gevonden[k]; });
      }
      return '';
    },

    /** Server-fout op het huisnummer (400) bij het veld tonen; true = afgehandeld. */
    handleAdresFout: function (data) {
      if (!data || !data.shipping_house_number) return false;
      this.touched.shippingHouseNumber = true;
      this.errors.shippingHouseNumber = [].concat(data.shipping_house_number).join(' ');
      return true;
    }
  };

  /** Kopieer de mixin (met getters als getters) op een component-object. */
  function extend(target) {
    Object.defineProperties(target, Object.getOwnPropertyDescriptors(mixin));
    return target;
  }

  return { extend: extend, zonderHuisnummer: zonderHuisnummer };
})();
