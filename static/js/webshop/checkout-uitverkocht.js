/**
 * Kaart bij de dag als het mandje niet past (docs/features/uitverkocht-duidelijk.md, A).
 *
 * Zodra dag of mandje wijzigt, vraagt de module bij /api/available-dates/ met
 * `date` + `aantallen` op wat de muur op die dag zou melden (`capacity_problems`)
 * en welke dag wel past (`voorstel_dag`). Weigert de server alsnog bij het
 * indienen, dan vult dezelfde kaart zich uit die weigering. Eén vorm, één kaart.
 *
 * Fail-open: geen antwoord of een oude respons zonder `capacity_problems` = geen
 * kaart; de server weigert bij het indienen, dat blijft de muur. Bij een weigering
 * zonder `capacity_problems` blijft de bestaande foutregel staan.
 *
 * Een weigering van de muur blijft in de kaart staan tot dag of mandje wijzigt:
 * de voorspelling mag er alleen het voorstel bij zetten, nooit de kaart wissen.
 * Waar de kaart niet kan staan (boeking, post zonder dag), blijft de foutregel.
 *
 * Mixin op de Alpine-component `checkout()` (checkout.js), via `extend()` zodat
 * de getters getters blijven. Safari 14 / iOS 14 baseline: geen `?.`, `??`,
 * `Array.prototype.at`, `structuredClone`.
 *
 * Paginataal (49T028): zinnen en knoppen als hele zinnen uit de JS-catalogus, de dag via Intl.
 * Zonder catalogus of in NL woordelijk de vaste Nederlandse tekst.
 */
window.CheckoutUitverkocht = (function () {
  'use strict';

  var WACHT_MS = 400;  // mandje-klikken bundelen tot een vraag
  var DAGEN = ['zondag', 'maandag', 'dinsdag', 'woensdag', 'donderdag', 'vrijdag', 'zaterdag'];
  var MAANDEN = ['januari', 'februari', 'maart', 'april', 'mei', 'juni', 'juli',
    'augustus', 'september', 'oktober', 'november', 'december'];

  var dj = window.django || {};
  function gettext(t) { return typeof dj.gettext === 'function' ? dj.gettext(t) : t; }
  function pgettext(c, t) { return typeof dj.pgettext === 'function' ? dj.pgettext(c, t) : t; }
  function vul(fmt, waarden) {
    return fmt.replace(/%\((\w+)\)s/g, function (_, k) { return waarden[k]; });
  }

  /** Datum in de paginataal via Intl; '' in NL, zonder Intl of bij een fout (NL-terugval). */
  function inTaal(d) {
    var taal = (document.documentElement.getAttribute('lang') || 'nl').toLowerCase();
    if (taal.indexOf('nl') === 0 || !window.Intl) return '';
    try {
      return d.toLocaleDateString(taal === 'en' ? 'en-GB' : taal, { weekday: 'long', day: 'numeric', month: 'long' });
    } catch (e) { return ''; }
  }

  /** "2026-10-09" -> "vrijdag 9 oktober"; leeg bij een onleesbare datum. */
  function dagTekst(iso) {
    var m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso || '');
    if (!m) return '';
    var d = new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
    return inTaal(d) || DAGEN[d.getDay()] + ' ' + d.getDate() + ' ' + MAANDEN[d.getMonth()];
  }

  /** "A", "A en B", "A, B en C"; het koppelwoord uit de catalogus (context "dagen"). */
  function opsomming(namen) {
    if (namen.length < 2) return namen.join('');
    return namen.slice(0, -1).join(', ') + ' ' + pgettext('dagen', 'en') + ' ' + namen[namen.length - 1];
  }

  function namenVan(probleem) {
    var namen = [];
    for (var i = 0; i < probleem.producten.length; i++) namen.push(probleem.producten[i].naam);
    return namen;
  }

  /** De zin voor een probleem; hele zinnen, geen redenzin, geen pot of kilo's. */
  function zin(probleem, dag) {
    var namen = namenVan(probleem);
    if (probleem.soort === 'deels' && namen.length === 1) {
      return vul(gettext('Op %(dag)s is er nog %(aantal)s %(naam)s.'), { dag: dag, aantal: probleem.nog, naam: namen[0] });
    }
    if (probleem.soort === 'samen' && namen.length > 1) {
      return vul(gettext('%(namen)s zijn op %(dag)s uitverkocht bij deze aantallen, minder kan wel.'), { namen: opsomming(namen), dag: dag });
    }
    if (namen.length > 0) {
      return namen.length > 1
        ? vul(gettext('%(namen)s zijn op %(dag)s uitverkocht.'), { namen: opsomming(namen), dag: dag })
        : vul(gettext('%(naam)s is op %(dag)s uitverkocht.'), { naam: namen[0], dag: dag });
    }
    return vul(gettext('Je mandje past niet helemaal op %(dag)s.'), { dag: dag });
  }

  var mixin = {
    uitverkocht: null,
    _uitverkochtNr: 0,
    _weigering: null,
    _uitverkochtTimer: null,

    initUitverkocht: function () {
      var self = this;
      this.$watch('selectedDate', function () { self.controleerDag(); });
      this.$watch('fulfilmentType', function () { self.controleerDag(); });
      // Klikken in het mandje: pas vragen als het klikken stopt.
      this.$watch('items', function () {
        clearTimeout(self._uitverkochtTimer);
        self._uitverkochtTimer = setTimeout(function () { self.controleerDag(); }, WACHT_MS);
      });
      this.controleerDag();
    },

    /** Kan de kaart hier staan? Niet bij een boeking of post zonder dag (geen dag te kiezen). */
    _kaartKan: function () {
      return !!this.selectedDate && !this.isBoeking && !this.verzendtZonderDag;
    },

    /** `id:aantal`-paren van het mandje, per product opgeteld. */
    _aantallenParam: function () {
      var per = {};
      var volgorde = [];
      for (var i = 0; i < this.items.length; i++) {
        var item = this.items[i];
        if (!item.product_id || !(item.quantity > 0)) continue;
        if (!per[item.product_id]) { per[item.product_id] = 0; volgorde.push(item.product_id); }
        per[item.product_id] += item.quantity;
      }
      var paren = [];
      for (var j = 0; j < volgorde.length; j++) paren.push(volgorde[j] + ':' + per[volgorde[j]]);
      return paren.join(',');
    },

    /** Vraag de server wat er op de gekozen dag niet past. Een ouder antwoord wint nooit. */
    controleerDag: function () {
      var self = this;
      var nr = ++this._uitverkochtNr;
      var aantallen = this._aantallenParam();
      clearTimeout(this._uitverkochtTimer);
      var w = this._weigering;
      if (w && (w.dag !== this.selectedDate || w.aantallen !== aantallen)) this._weigering = w = null;
      if (!this._kaartKan() || !aantallen) {
        this._weigering = null;
        this.uitverkocht = null;
        return Promise.resolve();
      }
      var url = '/api/available-dates/?date=' + encodeURIComponent(this.selectedDate) +
        '&aantallen=' + encodeURIComponent(aantallen);
      if (this.selectedLocationId) url += '&location=' + encodeURIComponent(this.selectedLocationId);
      return fetch(url, { credentials: 'same-origin' })
        .then(function (resp) { return resp.ok ? resp.json() : null; })
        .catch(function () { return null; })
        .then(function (data) {
          if (nr !== self._uitverkochtNr) return;
          var voorstel = data ? data.voorstel_dag : null;
          if (w) self._zetKaart(w.problemen, voorstel);
          else self._zetKaart(data && data.capacity_problems, voorstel);
        });
    },

    _zetKaart: function (problemen, voorstel) {
      if (!problemen || problemen.length === 0) {
        this.uitverkocht = null;
        return;
      }
      this.uitverkocht = {
        dag: this.selectedDate,
        problemen: problemen,
        voorstel: voorstel && voorstel !== this.selectedDate ? voorstel : null
      };
    },

    /** Foutpad van submitOrder: true als de weigering in de kaart staat (geen foutregel). */
    toonWeigering: function (data) {
      if (!data || !data.capacity_problems || data.capacity_problems.length === 0) return false;
      if (!this._kaartKan()) return false;
      this._weigering = {
        dag: this.selectedDate,
        aantallen: this._aantallenParam(),
        problemen: data.capacity_problems
      };
      this._zetKaart(data.capacity_problems, null);
      this.controleerDag();  // haalt het voorstel erbij; de kaart staat al
      this.focusUitverkocht();
      return true;
    },

    focusUitverkocht: function () {
      this.$nextTick(function () {
        requestAnimationFrame(function () {
          var kaart = document.querySelector('.uitverkocht-kaart');
          if (!kaart || !kaart.offsetParent) return;
          kaart.scrollIntoView({ behavior: 'smooth', block: 'center' });
          kaart.focus({ preventScroll: true });
        });
      });
    },

    get dagPastNiet() {
      return !!(this.uitverkocht && this.uitverkocht.dag === this.selectedDate && this._kaartKan());
    },

    get uitverkochtZinnen() {
      if (!this.uitverkocht) return [];
      var dag = dagTekst(this.uitverkocht.dag);
      var zinnen = [];
      for (var i = 0; i < this.uitverkocht.problemen.length; i++) {
        zinnen.push(zin(this.uitverkocht.problemen[i], dag));
      }
      return zinnen;
    },

    get voorstelTekst() {
      return this.uitverkocht && this.uitverkocht.voorstel
        ? vul(gettext('Bestel alles voor %(dag)s'), { dag: dagTekst(this.uitverkocht.voorstel) }) : '';
    },

    /** Deels-problemen met een product: knop "Maak er <n> van". */
    get verlaagKnoppen() {
      var knoppen = [];
      var problemen = this.uitverkocht ? this.uitverkocht.problemen : [];
      for (var i = 0; i < problemen.length; i++) {
        var p = problemen[i];
        if (p.soort === 'deels' && p.producten.length === 1 && p.nog > 0) {
          knoppen.push({ id: p.producten[0].id, nog: p.nog, label: vul(gettext('Maak er %(aantal)s van'), { aantal: p.nog }) });
        }
      }
      return knoppen;
    },

    /** Producten die op zijn: "Haal <product> uit je mandje" of "Haal deze uit je mandje". */
    get eruitIds() {
      var ids = [];
      var problemen = this.uitverkocht ? this.uitverkocht.problemen : [];
      for (var i = 0; i < problemen.length; i++) {
        if (problemen[i].soort !== 'op') continue;
        for (var j = 0; j < problemen[i].producten.length; j++) ids.push(problemen[i].producten[j].id);
      }
      return ids;
    },

    get eruitTekst() {
      var ids = this.eruitIds;
      if (ids.length === 0) return '';
      if (ids.length > 1) return gettext('Haal deze uit je mandje');
      var naam = '';
      var problemen = this.uitverkocht.problemen;
      for (var i = 0; i < problemen.length; i++) {
        for (var j = 0; j < problemen[i].producten.length; j++) {
          if (problemen[i].producten[j].id === ids[0]) naam = problemen[i].producten[j].naam;
        }
      }
      return vul(gettext('Haal %(naam)s uit je mandje'), { naam: naam });
    },

    kiesVoorstel: function () {
      if (!this.uitverkocht || !this.uitverkocht.voorstel) return;
      this.selectCalendarDate(this.uitverkocht.voorstel);
    },

    /** Zet het aantal van dit product op *nog*; bij meerdere regels gaat de rest eraf. */
    maakErVan: function (knop) {
      var over = knop.nog;
      this.items = this.items.filter(function (item) {
        if (item.product_id !== knop.id) return true;
        var houd = Math.min(item.quantity, over);
        over -= houd;
        item.quantity = houd;
        return houd > 0;
      });
      this.saveCart();
    },

    haalEruit: function () {
      var ids = this.eruitIds;
      this.items = this.items.filter(function (item) { return ids.indexOf(item.product_id) < 0; });
      this.saveCart();
      if (this.items.length === 0 && !this.giftActive) window.location.href = '/';
    },

    andereDag: function () {
      this.preselected = false;
      this.dateLocked = false;
      this.$nextTick(function () {
        var kalender = document.querySelector('#date-section');
        if (kalender) kalender.scrollIntoView({ behavior: 'smooth', block: 'start' });
      });
    }
  };

  function extend(target) {
    Object.defineProperties(target, Object.getOwnPropertyDescriptors(mixin));
    return target;
  }

  return { extend: extend, zin: zin, dagTekst: dagTekst };
})();
