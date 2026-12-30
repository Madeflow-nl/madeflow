/**
 * De lade van één levering uit de vaste bestelling op Mijn bestellingen, gepland of al
 * klaarstaand (PLAN_HERHAALBESTELLING_BEGRIJPELIJK COMMIT_22, mockup 2-5 en 8b). Alleen deze levering of ook alle volgende: POST /api/order-schedules/<id>/levering/.
 * De server toetst alles (datum, scope, deadline, capaciteit); deze file toont en stuurt.
 *
 * Safari 14 baseline (static/js/webshop/): fetch + Promise.then, geen Array.at, structuredClone
 * of Object.hasOwn. Gebruikt `window.recurringApiCall` / `recurringFormatError` uit recurring.js.
 * Andere dag (PLAN_LEVERING_ANDERE_DAG COMMIT_5): modus 'datum', alleen deze keer via levering/
 * (actie datum) of voortaan via wijzig/ (pickup_date). Datums in de zinnen via Intl in de
 * paginataal; de zinnen zelf komen vertaald van de server (`datum_teksten`).
 * De melding na opslaan overleeft de herlaadbeurt via sessionStorage (in try/catch: kan
 * geblokkeerd zijn; dan geen melding, de pagina toont de nieuwe stand toch).
 */

var LADE_MELDING_SLEUTEL = 'levering-lade-melding';

// Meldingen in de paginataal (61T017) via de statische catalogus; zonder catalogus woordelijk NL.
var _lade = {
  gettext: function (s) {
    return window.django && typeof django.gettext === 'function' ? django.gettext(s) : s;
  },
};

window.leveringLade = function () {
  // De productkiezer (`_add_product_mixin.js`) werkt op `this.lines` met
  // {product_id, name, quantity}; de lade houdt zijn regels in dezelfde vorm.
  return Object.assign(window.addProductMixin(), {
    open: false,
    data: null,
    lines: [],
    scope: 'alleen_deze',
    bezig: false,
    fout: '',
    melding: '',
    modus: 'regels',
    nieuweDatum: '',
    datumScope: 'alleen',
    // 409 van levering/ (COMMIT_8): op de nieuwe dag staat een losse bestelling.
    samenVraag: null,

    init: function () {
      try {
        var tekst = window.sessionStorage.getItem(LADE_MELDING_SLEUTEL);
        if (tekst) {
          this.melding = tekst;
          window.sessionStorage.removeItem(LADE_MELDING_SLEUTEL);
        }
      } catch (e) {
        this.melding = '';
      }
    },

    openLade: function (ladeId) {
      var el = document.getElementById(ladeId);
      if (!el) return;
      this.data = JSON.parse(el.textContent);
      this.lines = this.data.regels.map(function (r) {
        return Object.assign({}, r);
      });
      this.scope = 'alleen_deze';
      this.modus = this.data.alleen_datum ? 'datum' : 'regels';
      this.nieuweDatum = '';
      this.datumScope = 'alleen';
      this.samenVraag = null;
      this.fout = '';
      this.open = true;
      var self = this;
      this.$nextTick(function () {
        var titel = document.getElementById('lade-titel');
        if (titel && self.open) titel.focus();
      });
    },

    sluit: function () {
      // Escape in de productkiezer sluit alleen de kiezer (die luistert zelf ook).
      if (this.bezig || this.showAddModal) return;
      this.open = false;
    },

    stap: function (i, delta) {
      var regel = this.lines[i];
      if (!regel) return;
      if (delta > 0 && this.isVol(regel)) return;
      regel.quantity = Math.max(0, Math.min(999, regel.quantity + delta));
    },

    // Paste dit product niet meer op deze dag (niet ingepland), dan kan er niets bij.
    isVol: function (regel) {
      return !!(this.data && this.data.vol_ids && this.data.vol_ids.indexOf(regel.product_id) !== -1);
    },

    // De productkiezer telt op via deze methode (mixin); een vol product kan er niet bij.
    addProductToLines: function (productId) {
      var pid = parseInt(productId, 10);
      if (this.data && this.data.vol_ids && this.data.vol_ids.indexOf(pid) !== -1) return;
      window.addProductMixin().addProductToLines.call(this, productId);
    },

    kiesProduct: function () {
      this.loadCatalog();
      this.openAddModal();
    },

    kiesAndereDag: function () {
      this.modus = 'datum';
      this.fout = '';
    },

    terugNaarRegels: function () {
      this.modus = 'regels';
      this.fout = '';
    },

    // Een dag in het venster en niet de huidige; de server toetst de rest (dicht, vol, bezet).
    datumGeldig: function () {
      var d = this.nieuweDatum;
      return !!(this.data && d && d !== this.data.run_date && d >= this.data.datum_min && d <= this.data.datum_max);
    },

    // "do 24 dec" / "donderdag" in de paginataal; de datum als lokale middag (geen tijdzoneschuif).
    _dag: function (iso, opties) {
      var delen = iso.split('-');
      var datum = new Date(+delen[0], +delen[1] - 1, +delen[2], 12);
      return datum.toLocaleDateString(document.documentElement.lang || 'nl', opties);
    },

    _vul: function (zin, iso, oud) {
      var self = this;
      var waarden = {
        dag: iso ? self._dag(iso, { weekday: 'short', day: 'numeric', month: 'short' }) : '',
        weekdag: iso ? self._dag(iso, { weekday: 'long' }) : '',
        oud: oud ? self._dag(oud, { weekday: 'short', day: 'numeric', month: 'short' }) : '',
      };
      return String(zin || '').replace(/%\((dag|weekdag|oud)\)s/g, function (_, k) {
        return waarden[k];
      });
    },

    datumTekst: function (sleutel) {
      if (!this.data || !this.data.datum_teksten || !this.datumGeldig()) return '';
      return this._vul(this.data.datum_teksten[sleutel], this.nieuweDatum, this.data.run_date);
    },

    _datumOpslaan: function () {
      if (!this.datumGeldig()) return;
      var teksten = this.data.datum_teksten;
      if (this.data.toon_voortaan && this.datumScope === 'voortaan') {
        this._stuur(
          { pickup_date: this.nieuweDatum },
          this._vul(teksten.melding_voortaan, this.nieuweDatum, this.data.run_date),
          'wijzig'
        );
        return;
      }
      this._stuur(
        { scope: 'alleen_deze', actie: 'datum', nieuwe_datum: this.nieuweDatum },
        this._vul(teksten.melding_alleen, this.nieuweDatum, this.data.run_date)
      );
    },

    // Antwoord op de vraag bij een losse bestelling: erbij (true) of toch apart (false).
    samenvoegen: function (ja) {
      var teksten = this.data.datum_teksten;
      this._stuur(
        { scope: 'alleen_deze', actie: 'datum', nieuwe_datum: this.nieuweDatum, samenvoegen: ja },
        this._vul(ja ? teksten.melding_samen : teksten.melding_alleen, this.nieuweDatum, this.data.run_date)
      );
    },

    opslaan: function () {
      if (this.modus === 'datum') {
        this._datumOpslaan();
        return;
      }
      var lines = this.lines
        .filter(function (r) {
          return r.quantity > 0;
        })
        .map(function (r) {
          var regel = { product_id: r.product_id, quantity: r.quantity };
          if (r.option_ids && r.option_ids.length) regel.selected_option_ids = r.option_ids;
          if (r.custom_text) regel.custom_text = r.custom_text;
          return regel;
        });
      if (!lines.length) {
        this.fout = _lade.gettext('Kies minstens één product. Wil je deze levering niet, kies dan Sla deze over.');
        return;
      }
      var scope = this.data.toon_scope ? this.scope : 'alleen_deze';
      var melding = scope === 'deze_en_volgende' ? this.data.melding_volgende : this.data.melding_alleen;
      this._stuur({ scope: scope, actie: 'regels', lines: lines }, melding);
    },

    slaOver: function () {
      this._stuur({ scope: 'alleen_deze', actie: 'overslaan' }, this.data.melding_overslaan);
    },

    gewoon: function () {
      this._stuur({ scope: 'alleen_deze', actie: 'gewoon' }, this.data.melding_gewoon);
    },

    _toonFout: function (response) {
      var self = this;
      return window.recurringFormatError(response).then(function (tekst) {
        self.fout = tekst;
        self.bezig = false;
      });
    },

    // Een 409 met `vraag: 'samenvoegen'` is geen fout: de lade toont de keuze.
    _vraagOfFout: function (response) {
      var self = this;
      return response
        .clone()
        .json()
        .then(
          function (antwoord) {
            if (antwoord && antwoord.vraag === 'samenvoegen') {
              self.samenVraag = antwoord;
              self.bezig = false;
              return null;
            }
            return self._toonFout(response);
          },
          function () {
            return self._toonFout(response);
          }
        );
    },

    // `actie` 'levering' (standaard) of 'wijzig' (de vaste bestelling zelf, zonder run_date).
    _stuur: function (body, melding, actie) {
      var self = this;
      if (self.bezig || !self.data) return;
      self.bezig = true;
      self.fout = '';
      if (actie !== 'wijzig') body.run_date = self.data.run_date;
      var pad = '/api/order-schedules/' + self.data.schedule_id + '/' + (actie || 'levering') + '/';
      window
        .recurringApiCall('POST', pad, body)
        .then(function (response) {
          if (!response.ok) {
            if (response.status === 409 && body.actie === 'datum') {
              return self._vraagOfFout(response);
            }
            return self._toonFout(response);
          }
          try {
            window.sessionStorage.setItem(LADE_MELDING_SLEUTEL, melding);
          } catch (e) {
            // Geen opslag: de herladen pagina toont de nieuwe stand ook zonder melding.
          }
          window.location.reload();
          return null;
        })
        .catch(function () {
          self.fout = _lade.gettext('Er ging iets mis. Probeer het opnieuw.');
          self.bezig = false;
        });
    },
  });
};
