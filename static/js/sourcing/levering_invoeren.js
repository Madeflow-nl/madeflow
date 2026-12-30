/**
 * Levering met de hand invoeren (Alpine).
 *
 * Drie stappen bij de deur: wie levert er, wat kwam er binnen, klaar. De server bezit
 * de waarheid; dit scherm stuurt alleen wat de bakker intikt en toont wat terugkomt.
 * Paden komen uit de opties-feed, nooit zelf samengesteld.
 */
function leveringInvoeren(optiesUrl, aanmaakUrl, autocompleteUrl, overzichtUrl) {
  // Letterlijke gettext-aanroepen voor de extractie; zonder catalogus blijft de tekst Nederlands.
  const gettext =
    window.django && typeof django.gettext === 'function' ? django.gettext : function (s) { return s; };
  // Datums volgen de taal van de pagina (de <html lang> uit de taalkeuze van de medewerker).
  const datumTaal = () =>
    ({ nl: 'nl-NL', en: 'en-GB', de: 'de-DE', fr: 'fr-FR' })[document.documentElement.lang] || 'nl-NL';
  // Eenheden waarin een bakker telt. Massa-eenheden zijn zelf al het gewicht; bij de
  // rest (zak, doos, krat, stuks) vraagt het scherm wat er in één zit, anders kan de
  // massabalans er niets mee.
  const MASSA_EENHEDEN = ['kg', 'g', 'l', 'ml'];

  return {
    stap: 'wie',
    leveranciers: [],
    supplier: null,
    nieuweNaam: '',
    nieuweNaamOpen: false,
    vandaag: '',
    datum: '',
    datumOpen: false,
    vorige: null,
    regels: [],
    pickerOpen: false,
    pickerQuery: '',
    pickerResults: [],
    bezig: false,
    fout: '',
    resultaat: null,

    async init() {
      try {
        const resp = await fetch(optiesUrl);
        if (!resp.ok) return this.fail(gettext('De leveranciers konden niet geladen worden.'));
        const data = await resp.json();
        this.leveranciers = data.leveranciers || [];
        this.vandaag = data.vandaag;
        this.datum = data.vandaag;
      } catch (e) {
        this.fail(gettext('Netwerkfout bij het laden.'));
      }
    },

    gisteren() {
      // Het scherm rekent dit al uit voordat de datum van de server binnen is.
      if (!this.vandaag) return null;
      const d = new Date(this.vandaag + 'T12:00:00');
      d.setDate(d.getDate() - 1);
      return d.toISOString().slice(0, 10);
    },

    datumLabel(iso) {
      if (!iso) return '';
      const d = new Date(iso + 'T12:00:00');
      return d.toLocaleDateString(datumTaal(), { weekday: 'short', day: 'numeric', month: 'short' });
    },

    async kiesLeverancier(lev) {
      this.supplier = lev;
      this.nieuweNaamOpen = false;
      this.nieuweNaam = '';
      this.vorige = null;
      try {
        const resp = await fetch(lev.vorige_url);
        if (resp.ok) {
          const data = await resp.json();
          if ((data.regels || []).length) this.vorige = data;
        }
      } catch (e) {
        // Geen voorstel is geen fout: invoeren kan gewoon zonder.
      }
    },

    kiesNieuw() {
      this.supplier = null;
      this.vorige = null;
      this.nieuweNaamOpen = true;
    },

    kanVerder() {
      return Boolean(this.supplier || this.nieuweNaam.trim()) && Boolean(this.datum);
    },

    verder() {
      if (!this.kanVerder()) return;
      this.fout = '';
      this.stap = 'wat';
    },

    herhaalVorige() {
      if (!this.vorige) return;
      this.regels = (this.vorige.regels || []).map((r) => ({
        ingredient_id: r.ingredient_id,
        naam: r.naam,
        hoeveelheid: r.hoeveelheid || '',
        eenheid: r.eenheid || 'stuks',
        inhoud_per_stuk: r.inhoud_per_stuk || '',
        inhoud_eenheid: r.inhoud_eenheid || 'kg',
      }));
    },

    vraagtInhoud(regel) {
      return !MASSA_EENHEDEN.includes((regel.eenheid || '').toLowerCase());
    },

    async zoek() {
      const q = this.pickerQuery.trim();
      if (q.length < 2) {
        this.pickerResults = [];
        return;
      }
      try {
        const resp = await fetch(autocompleteUrl + '?q=' + encodeURIComponent(q));
        if (!resp.ok) {
          this.pickerResults = [];
          return;
        }
        const data = await resp.json();
        this.pickerResults = (data || []).filter((r) => r.id !== null);
      } catch (e) {
        this.pickerResults = [];
      }
    },

    voegToe(res) {
      this.regels.push({
        ingredient_id: res.id,
        naam: res.name,
        hoeveelheid: '',
        eenheid: 'zak',
        inhoud_per_stuk: '',
        inhoud_eenheid: 'kg',
      });
      this.pickerOpen = false;
      this.pickerQuery = '';
      this.pickerResults = [];
    },

    verwijder(index) {
      this.regels.splice(index, 1);
    },

    payload() {
      const regels = this.regels.map((r) => {
        const regel = {
          ingredient_id: r.ingredient_id,
          hoeveelheid: String(r.hoeveelheid),
          eenheid: r.eenheid || '',
        };
        // Een inhoud per stuk alleen meesturen als die er echt is; een leeg veld mag
        // nooit als 0 landen (dan zou het netto stil verkeerd worden).
        if (this.vraagtInhoud(r) && String(r.inhoud_per_stuk).trim()) {
          regel.inhoud_per_stuk = String(r.inhoud_per_stuk);
          regel.inhoud_eenheid = r.inhoud_eenheid || 'kg';
        }
        return regel;
      });
      const body = { leveringsdatum: this.datum, regels: regels };
      if (this.supplier) body.supplier_id = this.supplier.id;
      else body.supplier_naam = this.nieuweNaam.trim();
      return body;
    },

    async opslaan() {
      if (this.bezig) return;
      if (!this.regels.length) return this.fail(gettext('Voeg minstens één regel toe.'));
      this.bezig = true;
      this.fout = '';
      try {
        const resp = await fetch(aanmaakUrl, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', 'X-CSRFToken': this.csrf() },
          body: JSON.stringify(this.payload()),
        });
        const data = await resp.json();
        if (!resp.ok) {
          this.bezig = false;
          return this.fail(data.error || gettext('Opslaan mislukt.'));
        }
        this.resultaat = data;
        this.stap = 'klaar';
      } catch (e) {
        this.fail(gettext('Netwerkfout bij opslaan.'));
      }
      this.bezig = false;
    },

    opnieuw() {
      this.stap = 'wie';
      this.supplier = null;
      this.nieuweNaam = '';
      this.nieuweNaamOpen = false;
      this.datum = this.vandaag;
      this.datumOpen = false;
      this.vorige = null;
      this.regels = [];
      this.resultaat = null;
      this.fout = '';
    },

    naarOverzicht() {
      window.location.href = overzichtUrl;
    },

    fail(msg) {
      this.fout = msg;
    },

    csrf() {
      const m = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
      return m ? decodeURIComponent(m[1]) : '';
    },
  };
}
