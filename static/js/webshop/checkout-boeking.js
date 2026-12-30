/**
 * Boekmodus van de afrekenpagina (docs/features/boeking-product.md).
 *
 * Staat er alleen een boeking in het mandje (workshop, proeverij), dan meldt
 * checkout-config `cart_is_boeking: true` en oogt de pagina als een afspraak:
 * "Datum" en "Locatie" in plaats van "Afhalen", geen vooraf gekozen dag, geen
 * rode dagen, geen vaste bestelling en geen aantal-knoppen.
 *
 * Puur weergave: dag, capaciteit, locatie en prijs controleert de server bij het
 * plaatsen van de order zoals voor elk product. Zonder dit script, of met een
 * respons zonder het veld, blijft de gewone checkout staan (fail naar bestaand
 * gedrag).
 *
 * Mixin op de Alpine-component `checkout()` (checkout.js), via `extend()` zodat
 * de getters getters blijven. Safari 14 / iOS 14 baseline.
 */
window.CheckoutBoeking = (function () {
  'use strict';

  // Vaste labels in de paginataal (49T004); zonder catalogus woordelijk NL.
  function gettext(s) {
    return window.django && typeof django.gettext === 'function' ? django.gettext(s) : s;
  }

  var mixin = {
    isBoeking: false,
    boekingDagen: [],
    boekingKeuzes: [],
    locationsLoaded: false,

    /** Lees de boekmodus uit een checkout-config-respons (alleen expliciet true telt). */
    applyBoekingConfig: function (config) {
      this.isBoeking = !!(config && config.cart_is_boeking === true);
      if (!this.isBoeking) {
        this.boekingDagen = [];
        this.boekingKeuzes = [];
        return;
      }
      var products = (config && config.cart_products) || [];
      this.boekingDagen = products.length === 1 ? (products[0].available_days || []) : [];
      var keuzes = config.boeking_keuzes;
      this.boekingKeuzes = Array.isArray(keuzes) && keuzes.length === 2 ? keuzes : [];
      // Een boeking haal je niet af en laat je niet bezorgen: je komt langs.
      this.fulfilmentType = 'pickup';
      if (this.recurring) this.recurring.checked = false;
      this.updatePaymentMethods();
    },

    get stepOneLabel() {
      if (this.isBoeking) return this.heeftPersonenKeuze ? gettext('Wanneer en met hoeveel') : gettext('Datum');
      return this.fulfilmentType === 'delivery' ? gettext('Bezorgen') : gettext('Afhalen');
    },

    /**
     * Keuze "1 persoon" of "2 personen": alleen als de server twee mandje-items gaf
     * (`boeking_keuzes`, shop/services/boeklink.py) en het mandje die ene boeking is.
     */
    get heeftPersonenKeuze() {
      return this.isBoeking && this.boekingKeuzes.length === 2 && (this.items || []).length === 1;
    },

    /** 2 als het mandje-item de optie (tweede persoon) heeft, anders 1. */
    get gekozenPersonen() {
      var item = (this.items || [])[0];
      if (!item) return 1;
      var ids = item.selected_option_ids || [];
      var opties = Array.isArray(item.options_display) ? item.options_display : [];
      return ids.length > 0 || opties.length > 0 ? 2 : 1;
    },

    /** Prijs onder de tegel: "€ 495,00" voor 1 persoon, "+ € 250,00" voor 2. */
    personenPrijs: function (index) {
      var keuze = this.boekingKeuzes[index];
      if (!keuze) return '';
      if (index === 0) return this.formatPrice(parseFloat(keuze.price) || 0);
      return '+ ' + this.formatPrice(parseFloat(keuze.options_total) || 0);
    },

    /**
     * Vervang het mandje-item door het server-item van deze keuze. Alleen voor
     * hetzelfde product; de server rekent de prijs bij het plaatsen opnieuw.
     */
    kiesPersonen: function (index) {
      var keuze = this.boekingKeuzes[index];
      var item = (this.items || [])[0];
      if (!keuze || !item || this.items.length !== 1 || item.product_id !== keuze.product_id) return;
      this.items = [Object.assign({}, keuze)];
      this.saveCart();
    },

    get locationLabel() {
      return this.isBoeking ? gettext('Locatie') : gettext('Afhaallocatie');
    },

    get dateLabel() {
      return this.isBoeking ? gettext('Kies een datum') : gettext('Afhaaldatum');
    },

    get summaryTitle() {
      return this.isBoeking ? gettext('Je boeking') : gettext('Je bestelling');
    },

    get fulfilmentSummaryLabel() {
      return this.isBoeking ? gettext('Je afspraak') : gettext('Afhalen');
    },

    /**
     * Een boeking betaal je vooraf: alleen online (Mollie) of Bitcoin, geen
     * afrekenen bij afhalen of op rekening. De server weigert de rest ook.
     */
    boekingBetaalwijzen: function (methods) {
      if (!this.isBoeking) return methods;
      return methods.filter(function (m) { return m.value === 'mollie' || m.value === 'bitcoin'; });
    },

    /** Boeking die op geen enkele locatie kan: melding in plaats van een lege lijst. */
    get boekingNergens() {
      return this.isBoeking && this.locationsLoaded && this.pickupLocations.length === 0;
    },

    /**
     * "Kies een zondag." bij een boeking met vaste weekdagen. Zit er een
     * volgeboekte dag in de kalender, dan volgt de uitleg van het woordje "vol".
     */
    get boekingDagenHint() {
      if (!this.isBoeking) return '';
      var zinnen = [];
      var eenDag = this.boekingDagen.length === 1;
      // Hele zinnen in de paginataal (49T014); dagen via formatDaysTaal, NL woordelijk gelijk.
      var dagen = CartAvailability.formatDaysTaal(this.boekingDagen, 'of');
      if (this.boekingDagen.length > 0) {
        zinnen.push(gettext('Kies een %(dagen)s.').replace('%(dagen)s', dagen));
      }
      if (this.heeftVolleDag) {
        zinnen.push(eenDag
          ? gettext('Een %(dag)s met "vol" is al geboekt.').replace('%(dag)s', dagen)
          : gettext('Een dag met "vol" is al geboekt.'));
      }
      return zinnen.join(' ');
    },

    /** Staat er een volgeboekte dag (veld `vol` van checkout-config) in de kalender? */
    get heeftVolleDag() {
      return (this.closedDates || []).some(function (d) { return d && d.vol === true; });
    },

    /**
     * Prijsregels voor de samenvatting: het product zelf plus elke optie apart
     * (Workshop € 495, Tweede persoon € 250) in plaats van één "/stuk"-prijs.
     */
    boekingRegels: function (item) {
      var qty = item.quantity || 1;
      var regels = [{ name: item.name, amount: (parseFloat(item.price) || 0) * qty }];
      var opties = item.options_display;
      if (Array.isArray(opties)) {
        for (var i = 0; i < opties.length; i++) {
          regels.push({ name: opties[i].name, amount: (parseFloat(opties[i].price) || 0) * qty });
        }
      } else if (opties && parseFloat(item.options_total) > 0) {
        // Herbestelling (shop/services/reorder.py) geeft de opties als één tekst.
        regels.push({ name: String(opties), amount: parseFloat(item.options_total) * qty });
      }
      return regels;
    },

    /**
     * Kalender in boekmodus: dagen die niet kunnen blijven gewoon lichtgrijs
     * (disabled, reden in de title), zonder de rode "gesloten"-stijl. Een
     * volgeboekte dag houdt `isVol` (woordje "vol"); buiten boekmodus nooit.
     */
    boekingCalendar: function (days) {
      if (!this.isBoeking) {
        return days.map(function (cell) {
          return cell.isVol ? Object.assign({}, cell, { isVol: false }) : cell;
        });
      }
      return days.map(function (cell) {
        return Object.assign({}, cell, { isClosed: false });
      });
    }
  };

  /** Kopieer de mixin (met getters als getters) op een component-object. */
  function extend(target) {
    Object.defineProperties(target, Object.getOwnPropertyDescriptors(mixin));
    return target;
  }

  return { extend: extend };
})();
