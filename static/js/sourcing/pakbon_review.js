/* Pakbon-controle - wekelijkse wachtrij (tenant-backoffice).
 *
 * Alpine-component (zelfde patroon als de recepten-import review.js, maar simpeler):
 * laadt de concept-leveringen, koppelt onbekende regels aan een ingredient via de
 * autocomplete, en bevestigt een levering ("klopt dit? ja"). De server bezit de
 * actie-URLs (koppel_url / bevestig_url komen mee in de wachtrij-JSON), dus deze
 * code bouwt zelf geen paden. Geen poll: de bakker kijkt op een rustig moment, de
 * extractie is dan al klaar - laden + herladen na elke actie volstaat. */
function pakbonWachtrij(wachtrijUrl, autocompleteUrl, uploadUrl) {
  // Letterlijke gettext-aanroepen voor de extractie; zonder catalogus blijft de tekst Nederlands.
  const gettext =
    window.django && typeof django.gettext === 'function' ? django.gettext : function (s) { return s; };
  const pgettext =
    window.django && typeof django.pgettext === 'function'
      ? django.pgettext
      : function (c, s) { return s; };
  return {
    state: 'laden', // laden | lijst | leeg | fout
    leveringen: [],
    errorMsg: '',
    busyId: null, // levering die nu bevestigd wordt (knop op slot)
    // Toch bevestigen (besluit 3a): de server weigert met 409 + redenen; de bakker kan met
    // een reden van minstens 10 tekens alsnog bevestigen. De server toetst de reden ook.
    toch: { open: false, lev: null, redenen: [], reden: '', fout: '', busy: false },
    pickerFor: null, // regel-id met de koppel-picker open
    pickerQuery: '',
    pickerResults: [],
    // Nieuw-ingredient-mini-form (vanuit de picker): per regel naam/bio/gewicht-per-stuk.
    nieuwFor: null, // regel-id met het nieuw-ingredient-form open
    nieuwNaam: '',
    nieuwBio: false,
    nieuwGewicht: '',
    nieuwFout: '',
    // Upload-voordeur (camera/foto -> bestaand upload-endpoint).
    selectedFile: null,
    selectedName: '',
    previewUrl: '', // data:-URL (alleen bij een beeld; PDF rendert niet in <img>)
    uploadBusy: false,
    uploadError: '',
    uploadDone: '', // "wordt gelezen..." na een geslaagde upload
    // Wordt-gelezen-poll: de leesworker draait async, dus ververs tot de regels er zijn.
    pollTimer: null,
    pollTries: 0,
    pollExhausted: false, // poll-venster op (worker te traag of mislukt)

    async init() {
      await this.load();
      this.ensurePolling();
    },

    async load() {
      try {
        const resp = await fetch(wachtrijUrl);
        if (!resp.ok) return this.fail(gettext('Kon de wachtrij niet laden.'));
        const data = await resp.json();
        // Gegeven antwoorden blijven staan; de poll laadt tijdens het lezen elke 3 seconden.
        const eerder = new Map(this.leveringen.map((lev) => [lev.id, lev.antwoorden]));
        this.leveringen = (data.leveringen || []).map((lev) => ({
          ...lev,
          antwoorden: eerder.get(lev.id) || {},
          // _busy/_fout/_open/_biobusy zijn client-only edit-state per regel (reken-rij + bio).
          regels: this.sortRegels(
            (lev.regels || []).map((r) => ({
              ...r,
              // Bij kilo's alleen als de bon een prijs heeft: zelf een prijs invullen op een bon
              // zonder prijzen maakt dat de bon niet meer rondrekent.
              _prijsrij: !r.eenheid_is_massa || !!r.inkoopprijs,
              _busy: false,
              _fout: '',
              _open: false,
              _biobusy: false,
            })),
          ),
        }));
        this.state = this.leveringen.length ? 'lijst' : 'leeg';
      } catch (e) {
        this.fail(gettext('Netwerkfout - ververs de pagina.'));
      }
    },

    sortRegels(regels) {
      // Ongekoppelde regels eerst - die vragen om aandacht.
      return [...regels].sort((a, b) => {
        if (a.gekoppeld === b.gekoppeld) return 0;
        return a.gekoppeld ? 1 : -1;
      });
    },

    // --- Slimme controle: vragen bij een onlogische prijs of gewicht ---
    // De sleutel bevat de waarde, dus na een wijziging hoort een oud antwoord nergens meer bij.

    vragenBij(lev, regel) {
      return (lev.vragen || []).filter((v) => v.regel_id === regel.id);
    },

    antwoordOp(lev, vraag) {
      // Zijn de knoppen intussen anders, dan is het oude antwoord er geen meer.
      const waarde = (lev.antwoorden || {})[vraag.sleutel] || '';
      return vraag.opties.some((optie) => optie.waarde === waarde) ? waarde : '';
    },

    antwoord(lev, vraag, waarde) {
      lev.antwoorden = { ...(lev.antwoorden || {}), [vraag.sleutel]: waarde };
    },

    openVragen(lev) {
      return (lev.vragen || []).filter((v) => !this.antwoordOp(lev, v)).length;
    },

    async verversVragen(regel, levering) {
      // Alleen de vragen: een volledige load() zou een open Wijzig-paneel dichtgooien.
      const lev =
        levering || this.leveringen.find((l) => l.regels.some((r) => r.id === regel.id));
      if (!lev) return;
      try {
        const resp = await fetch(wachtrijUrl);
        if (!resp.ok) return;
        const vers = (await resp.json()).leveringen.find((l) => l.id === lev.id);
        if (vers) lev.vragen = vers.vragen;
      } catch (e) {
        // De server toetst de vragen bij het bevestigen opnieuw en stuurt ze dan mee.
      }
    },

    openRegels(lev) {
      return lev.regels.filter((r) => !r.gekoppeld).length;
    },

    // --- Wordt-gelezen-poll (de worker leest async; ververs tot de regels er zijn) ---

    isReading(lev) {
      // Een concept-levering zonder regels: de leesworker is nog bezig (of mislukt).
      return (lev.regels || []).length === 0;
    },

    anyReading() {
      return this.leveringen.some((lev) => this.isReading(lev));
    },

    ensurePolling() {
      if (this.pollTimer || this.pollExhausted || !this.anyReading()) return;
      // ~3 min bij een 3s-interval; daarna geen eindeloze spinner. De lezing denkt na
      // (adaptive thinking) en deed op prod ruim een minuut over een bon van 13 regels,
      // waardoor het oude venster van 60s een geslaagde lezing als mislukt meldde.
      const MAX = 60;
      this.pollTimer = setInterval(async () => {
        await this.load();
        if (!this.anyReading()) {
          this.uploadDone = '';
          return this.stopPolling();
        }
        if (++this.pollTries >= MAX) {
          this.pollExhausted = true;
          this.stopPolling();
        }
      }, 3000);
    },

    stopPolling() {
      if (this.pollTimer) {
        clearInterval(this.pollTimer);
        this.pollTimer = null;
      }
    },

    fail(msg) {
      this.errorMsg = msg;
      this.state = 'fout';
    },

    fmtDate(iso) {
      if (!iso) return '';
      const parts = iso.split('-');
      if (parts.length !== 3) return iso;
      return parts[2] + '-' + parts[1] + '-' + parts[0];
    },

    // --- Koppel-picker ---

    togglePicker(regel) {
      this.pickerFor = this.pickerFor === regel.id ? null : regel.id;
      this.pickerQuery = '';
      this.pickerResults = [];
    },

    // Eén 'Wijzig' per regel: open de editor en scope de ingredient-zoeker op deze regel.
    wijzig(regel) {
      regel._open = true;
      regel._fout = '';
      this.pickerFor = regel.id;
      this.nieuwFor = null;
      this.pickerQuery = '';
      this.pickerResults = [];
    },

    sluitEdit(regel) {
      regel._open = false;
      if (this.pickerFor === regel.id) this.pickerFor = null;
      if (this.nieuwFor === regel.id) this.nieuwFor = null;
    },

    async searchIngredients() {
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
        // Alleen bestaande ingredienten (id !== null); 'nieuw aanmaken' valt buiten dit scherm.
        this.pickerResults = (data || []).filter((r) => r.id !== null);
      } catch (e) {
        this.pickerResults = [];
      }
    },

    async koppel(regel, ingredientId) {
      try {
        const resp = await fetch(regel.koppel_url, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', 'X-CSRFToken': this.csrf() },
          body: JSON.stringify({ ingredient_id: ingredientId }),
        });
        if (!resp.ok) return this.fail(gettext('Koppelen mislukt.'));
        this.pickerFor = null;
        this.pickerQuery = '';
        this.pickerResults = [];
        await this.load();
      } catch (e) {
        this.fail(gettext('Netwerkfout bij koppelen.'));
      }
    },

    // --- Zwakke suggestie overnemen (C4: naam-exact, niet automatisch gekoppeld) ---

    async accepteerSuggestie(regel) {
      if (!regel.suggestie_ingredient_id) return;
      await this.koppel(regel, regel.suggestie_ingredient_id);
    },

    // --- Nieuw ingredient maken vanuit de review (C5) ---

    toggleNieuw(regel) {
      if (this.nieuwFor === regel.id) {
        this.nieuwFor = null;
        return;
      }
      this.nieuwFor = regel.id;
      this.pickerFor = null;
      this.nieuwNaam = regel.ruwe_naam || '';
      this.nieuwBio = !!regel.is_organic;
      this.nieuwGewicht = '';
      this.nieuwFout = '';
    },

    async maakIngredient(regel) {
      if (regel._busy) return;
      regel._busy = true;
      this.nieuwFout = '';
      try {
        const resp = await fetch(regel.nieuw_ingredient_url, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', 'X-CSRFToken': this.csrf() },
          body: JSON.stringify({
            naam: this.nieuwNaam,
            is_organic: this.nieuwBio,
            gewicht_per_stuk_g: this.num(this.nieuwGewicht),
          }),
        });
        const data = await resp.json().catch(() => ({}));
        if (!resp.ok) {
          this.nieuwFout = data.error || gettext('Aanmaken mislukt.');
          regel._busy = false;
          return;
        }
        this.nieuwFor = null;
        this.neemRegelOver(regel, data);
        await this.verversVragen(regel);
      } catch (e) {
        this.nieuwFout = gettext('Netwerkfout bij aanmaken.');
      }
      regel._busy = false;
    },

    // --- Reken-rij: inhoud-per-stuk + prijs opslaan (C6 -> C4-endpoint) ---

    num(value) {
      // Leeg -> null; NL-komma -> punt (de serializer wil een punt-decimaal).
      if (value === '' || value == null) return null;
      return String(value).replace(',', '.');
    },

    nettoKg(regel) {
      // Bevestigd netto (grammen) leesbaar in kg; null -> geen totaal.
      if (regel.netto_gewicht_g == null) return null;
      const kg = parseFloat(regel.netto_gewicht_g) / 1000;
      if (!isFinite(kg)) return null;
      return (Math.round(kg * 1000) / 1000).toString().replace('.', ',') + ' kg';
    },

    chipLabel(regel) {
      // De rustige som-chip: toont de bevestigde som, of een prompt als er nog niets staat.
      const totaal = this.nettoKg(regel);
      if (totaal) {
        const inhoud = (regel.inhoud_per_stuk || '') + ' ' + (regel.inhoud_eenheid || '');
        return (regel.hoeveelheid || '?') + ' ' + (regel.eenheid || 'stuks') + ' × ' + inhoud.trim() + ' = ' + totaal;
      }
      return 'inhoud invullen';
    },

    liveNettoKg(regel) {
      // Live preview van het netto terwijl je typt (alleen kg/g); de server blijft de
      // bron bij opslaan. Niet-massa eenheid (stuks/l) -> nog geen netto.
      const aantal = parseFloat(this.num(regel.hoeveelheid));
      const per = parseFloat(this.num(regel.inhoud_per_stuk));
      const factor = regel.inhoud_eenheid === 'kg' ? 1000 : regel.inhoud_eenheid === 'g' ? 1 : null;
      if (!isFinite(aantal) || aantal <= 0 || !isFinite(per) || per <= 0 || factor === null) {
        return '-- kg';
      }
      const kg = (aantal * this.stuksPerColli(regel) * per * factor) / 1000;
      return (Math.round(kg * 1000) / 1000).toString().replace('.', ',') + ' kg';
    },

    stuksPerColli(regel) {
      // Het middelste niveau (de 6 in "6x1 ltr"). Leeg of ongeldig rekent als 1, nooit
      // als 0: dezelfde regel als bereken_netto op de server.
      const stuks = parseFloat(this.num(regel.stuks_per_colli));
      return isFinite(stuks) && stuks > 0 ? stuks : 1;
    },

    geleverdLabel(regel) {
      // Kolom "Geleverd": wat er fysiek kwam, zoals op de bon. Puur presentatie.
      const aantal = regel.hoeveelheid || '?';
      if (regel.eenheid_is_massa) return aantal + ' ' + (regel.eenheid || 'kg');
      if (regel.inhoud_per_stuk) {
        const inhoud = (regel.inhoud_per_stuk + ' ' + (regel.inhoud_eenheid || '')).trim();
        // "12 × 6 × 1 l": de bon zoals hij gedrukt staat, anders lijkt 72 liter 12 liter.
        const stuks = this.stuksPerColli(regel);
        return aantal + (stuks !== 1 ? ' × ' + String(stuks).replace('.', ',') : '') + ' × ' + inhoud;
      }
      return aantal + ' ' + (regel.eenheid || pgettext('eenheid', 'stuks'));
    },

    async toggleBio(regel) {
      // Bio aan/uit (bv. Demeter); 1 tik -> server zet 't + leert op de alias.
      if (regel._biobusy) return;
      regel._biobusy = true;
      try {
        const resp = await fetch(regel.bio_url, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', 'X-CSRFToken': this.csrf() },
          body: JSON.stringify({ is_organic: !regel.is_organic }),
        });
        const data = await resp.json().catch(() => ({}));
        if (resp.ok) regel.is_organic = data.is_organic; // anders: laat staan, opnieuw tikbaar
      } catch (e) {
        /* netwerkfout: status onveranderd, bakker kan opnieuw tikken */
      }
      regel._biobusy = false;
    },

    neemRegelOver(regel, data) {
      // Server is waarheid; behoud alleen de client-only edit-state.
      regel.ruwe_naam = data.ruwe_naam;
      regel.hoeveelheid = data.hoeveelheid;
      regel.eenheid = data.eenheid;
      regel.is_organic = data.is_organic;
      regel.ingredient_id = data.ingredient_id;
      regel.ingredient_naam = data.ingredient_naam;
      regel.gekoppeld = data.gekoppeld;
      regel.suggestie_ingredient_id = data.suggestie_ingredient_id;
      regel.suggestie_naam = data.suggestie_naam;
      regel.stuks_per_colli = data.stuks_per_colli;
      regel.inhoud_per_stuk = data.inhoud_per_stuk;
      regel.inhoud_eenheid = data.inhoud_eenheid;
      regel.eenheid_is_massa = data.eenheid_is_massa;
      regel.netto_gewicht_g = data.netto_gewicht_g;
      regel.inkoopprijs = data.inkoopprijs;
      regel.prijs_soort = data.prijs_soort;
      regel.prijs_incl_btw = data.prijs_incl_btw;
      regel.koppel_url = data.koppel_url;
      regel.nieuw_ingredient_url = data.nieuw_ingredient_url;
      regel.klopt_url = data.klopt_url;
      regel.inhoud_url = data.inhoud_url;
      regel.bio_url = data.bio_url;
      regel.correctie_url = data.correctie_url;
      regel.verwijder_url = data.verwijder_url;
    },

    inhoudPayload(regel) {
      return {
        // Altijd meesturen: de server schrijft alle inhoud-velden in één keer, dus een
        // ontbrekende waarde zette het middelste niveau stil op leeg (6x1 ltr werd 1 ltr).
        stuks_per_colli: this.num(regel.stuks_per_colli),
        inhoud_per_stuk: this.num(regel.inhoud_per_stuk),
        // Bij kilo's telt de verpakking niet; een eenheid zonder getal zou opslaan blokkeren.
        inhoud_eenheid:
          regel.eenheid_is_massa && !regel.inhoud_per_stuk ? '' : regel.inhoud_eenheid || '',
        inkoopprijs: this.num(regel.inkoopprijs),
        prijs_soort: regel.prijs_soort || '',
        // De keuzelijst geeft tekst terug, en !!'false' is waar.
        prijs_incl_btw: String(regel.prijs_incl_btw) === 'true',
      };
    },

    async postInhoud(regel, payload) {
      const resp = await fetch(regel.inhoud_url, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-CSRFToken': this.csrf() },
        body: JSON.stringify(payload || this.inhoudPayload(regel)),
      });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) throw new Error(data.error || gettext('Opslaan mislukt.'));
      this.neemRegelOver(regel, data);
    },

    async slaInhoudOp(regel) {
      if (regel._busy) return;
      regel._busy = true;
      regel._fout = '';
      try {
        await this.postInhoud(regel);
        regel._open = false;
        await this.verversVragen(regel);
      } catch (e) {
        regel._fout = e.message || gettext('Opslaan mislukt.');
      }
      regel._busy = false;
    },

    async slaCorrectieOp(regel) {
      if (regel._busy) return;
      regel._busy = true;
      regel._fout = '';
      const inhoudPayload = this.inhoudPayload(regel);
      try {
        const resp = await fetch(regel.correctie_url, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', 'X-CSRFToken': this.csrf() },
          body: JSON.stringify({
            ruwe_naam: regel.ruwe_naam,
            hoeveelheid: this.num(regel.hoeveelheid),
            eenheid: regel.eenheid || '',
          }),
        });
        const data = await resp.json().catch(() => ({}));
        if (!resp.ok) throw new Error(data.error || gettext('Opslaan mislukt.'));
        this.neemRegelOver(regel, data);
        // Ook bij kilo's: de prijs staat in dezelfde rij en bepaalt de kostprijs.
        if (regel._prijsrij || !regel.eenheid_is_massa) await this.postInhoud(regel, inhoudPayload);
        regel._open = false;
        await this.verversVragen(regel);
      } catch (e) {
        regel._fout = e.message || gettext('Opslaan mislukt.');
      }
      regel._busy = false;
    },

    async verwijderRegel(lev, regel) {
      if (regel._busy) return;
      if (!window.confirm(gettext('Deze regel verwijderen?'))) return;
      regel._busy = true;
      regel._fout = '';
      try {
        const resp = await fetch(regel.verwijder_url, {
          method: 'POST',
          headers: { 'X-CSRFToken': this.csrf() },
        });
        const data = await resp.json().catch(() => ({}));
        if (!resp.ok) {
          regel._fout = data.error || gettext('Verwijderen mislukt.');
          regel._busy = false;
          return;
        }
        lev.regels = lev.regels.filter((item) => item.id !== regel.id);
        lev.vragen = (lev.vragen || []).filter((v) => v.regel_id !== regel.id);
        await this.verversVragen(regel, lev);
      } catch (e) {
        regel._fout = gettext('Netwerkfout bij verwijderen.');
        regel._busy = false;
      }
    },

    async bevestig(lev) {
      if (this.busyId) return;
      this.busyId = lev.id;
      try {
        const body = new FormData();
        body.append('antwoorden', JSON.stringify(lev.antwoorden || {}));
        const resp = await fetch(lev.bevestig_url, {
          method: 'POST',
          headers: { 'X-CSRFToken': this.csrf() },
          body,
        });
        if (resp.status === 409) {
          const data = await resp.json();
          this.busyId = null;
          if ((data.vragen || []).length) {
            lev.vragen = data.vragen;
            return;
          }
          if (!data.toch_mogelijk) return this.fail((data.redenen || []).join(' '));
          return this.openToch(lev, data.redenen || []);
        }
        if (!resp.ok) {
          this.busyId = null;
          return this.fail(gettext('Bevestigen mislukt.'));
        }
        await this.load();
      } catch (e) {
        this.fail(gettext('Netwerkfout bij bevestigen.'));
      }
      this.busyId = null;
    },

    openToch(lev, redenen) {
      this.toch = { open: true, lev, redenen, reden: '', fout: '', busy: false };
    },

    sluitToch() {
      if (!this.toch.busy) this.toch.open = false;
    },

    tochKan() {
      return !this.toch.busy && this.toch.reden.trim().length >= 10;
    },

    async tochBevestig() {
      if (!this.tochKan()) return;
      this.toch.busy = true;
      this.toch.fout = '';
      const body = new FormData();
      body.append('toch', 'true');
      body.append('reden', this.toch.reden.trim());
      const gegeven = this.toch.lev.antwoorden || {};
      if (Object.keys(gegeven).length) body.append('antwoorden', JSON.stringify(gegeven));
      try {
        const resp = await fetch(this.toch.lev.bevestig_url, {
          method: 'POST',
          headers: { 'X-CSRFToken': this.csrf() },
          body,
        });
        if (!resp.ok) {
          const data = await resp.json().catch(() => ({}));
          if ((data.vragen || []).length) this.toch.lev.vragen = data.vragen;
          this.toch.fout = (data.redenen || []).join(' ') || data.error || 'Bevestigen mislukt.';
          this.toch.busy = false;
          return;
        }
        this.toch.busy = false;
        this.toch.open = false;
        await this.load();
      } catch (e) {
        this.toch.fout = 'Netwerkfout bij bevestigen.';
        this.toch.busy = false;
      }
    },

    // --- Upload-voordeur (camera/foto) ---

    async kies(event) {
      const file = event.target.files && event.target.files[0];
      // Reset de input zodat dezelfde foto desnoods opnieuw gekozen kan worden.
      event.target.value = '';
      this.uploadError = '';
      this.uploadDone = '';
      if (!file) return;
      this.selectedFile = file;
      this.selectedName = file.name;
      // data:-preview alleen voor een beeld; een <img> rendert geen PDF (dan de naam).
      this.previewUrl =
        file.type && file.type.indexOf('image/') === 0 ? await this.blobToDataUrl(file) : '';
    },

    annuleerUpload() {
      this.selectedFile = null;
      this.selectedName = '';
      this.previewUrl = '';
      this.uploadError = '';
    },

    async verstuur() {
      if (!this.selectedFile || this.uploadBusy) return;
      this.uploadBusy = true;
      this.uploadError = '';
      try {
        const body = new FormData();
        body.append('foto', this.selectedFile); // veld 'foto' = de serializer-buitendeur
        const resp = await fetch(uploadUrl, {
          method: 'POST',
          headers: { 'X-CSRFToken': this.csrf() },
          body,
        });
        if (!resp.ok) {
          this.uploadError = await this.uploadFout(resp);
          this.uploadBusy = false;
          return;
        }
        // Geslaagd: control leegmaken + wachtrij herladen (de concept-Levering verschijnt).
        this.annuleerUpload();
        this.uploadDone = gettext('Pakbon ontvangen - wordt gelezen...');
        // Verse upload: poll-venster resetten zodat de nieuwe kaart vol kan stromen.
        this.pollExhausted = false;
        this.pollTries = 0;
        await this.load();
        this.ensurePolling();
      } catch (e) {
        this.uploadError = gettext('Netwerkfout - probeer opnieuw.');
      }
      this.uploadBusy = false;
    },

    async uploadFout(resp) {
      // De serializer geeft een nette { error: ... } bij 400 (te groot / verkeerd type).
      try {
        const data = await resp.json();
        return data.error || gettext('Versturen mislukt.');
      } catch (e) {
        return gettext('Versturen mislukt.');
      }
    },

    blobToDataUrl(blob) {
      // Zelfde patroon als static/js/image-rotate.js: CSP-veilige data:-URL, nooit blob:.
      return new Promise((resolve) => {
        const reader = new FileReader();
        reader.onload = () => resolve(reader.result);
        reader.onerror = () => resolve('');
        try {
          reader.readAsDataURL(blob);
        } catch (e) {
          resolve('');
        }
      });
    },

    csrf() {
      const m = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
      return m ? decodeURIComponent(m[1]) : '';
    },
  };
}
