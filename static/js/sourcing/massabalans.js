/* Massabalans-scherm: telstaat voor fysieke voorraadtelling.
 *
 * De pagina is server-rendered. Deze Alpine-component bewaart alleen de lokale telstaat-draft
 * (per periode) en POST ingevulde regels in één keer naar het bulk-endpoint. */
function massabalansScherm(voorraadUrl, periodeStart, periodeEnd, archiveerUrl) {
  // Letterlijke gettext-aanroepen voor de extractie; zonder catalogus blijft de tekst Nederlands.
  const gettext =
    window.django && typeof django.gettext === 'function' ? django.gettext : function (s) { return s; };
  const ngettext =
    window.django && typeof django.ngettext === 'function'
      ? django.ngettext
      : function (een, meer, n) { return n === 1 ? een : meer; };
  const zin = (fmt, waarden) => fmt.replace(/%\((\w+)\)s/g, (_, k) => waarden[k]);
  return {
    teldatum: '',
    drafts: {},
    periodeWaarschuwing: false,
    busy: false,
    error: '',
    archiveerBusy: false,
    archiveerError: '',

    init() {
      this.teldatum = this.defaultTeldatum();
      this.loadDraft();
    },

    storageKey() {
      return `massabalans-telstaat:${periodeStart}:${periodeEnd}`;
    },

    loadDraft() {
      try {
        const raw = window.localStorage.getItem(this.storageKey());
        if (!raw) return;
        const parsed = JSON.parse(raw);
        if (parsed && typeof parsed === 'object') {
          this.teldatum = parsed.teldatum || this.teldatum;
          this.drafts = parsed.drafts || {};
        }
      } catch (e) {
        this.drafts = {};
      }
    },

    saveDraft() {
      try {
        window.localStorage.setItem(
          this.storageKey(),
          JSON.stringify({ teldatum: this.teldatum, drafts: this.drafts })
        );
      } catch (e) {
        /* localStorage kan vol of uitgeschakeld zijn; de pagina blijft bruikbaar. */
      }
    },

    clearDraft() {
      try {
        window.localStorage.removeItem(this.storageKey());
      } catch (e) {
        /* ignore */
      }
    },

    defaultTeldatum() {
      const vandaag = this.vandaagIso();
      if (periodeEnd && periodeEnd < vandaag) return periodeEnd;
      return vandaag;
    },

    vandaagIso() {
      const vandaag = new Date();
      const jaar = vandaag.getFullYear();
      const maand = String(vandaag.getMonth() + 1).padStart(2, '0');
      const dag = String(vandaag.getDate()).padStart(2, '0');
      return `${jaar}-${maand}-${dag}`;
    },

    datumGewijzigd() {
      this.periodeWaarschuwing = false;
      this.error = '';
      this.saveDraft();
    },

    normalizeId(id) {
      return String(id);
    },

    draftValue(id) {
      const draft = this.drafts[this.normalizeId(id)];
      return draft ? draft.hoeveelheid : '';
    },

    hasDraft(id) {
      return this.parseKg(this.draftValue(id)) > 0;
    },

    updateDraft(id, value) {
      const key = this.normalizeId(id);
      const cleaned = (value || '').toString();
      if (!cleaned.trim()) {
        delete this.drafts[key];
      } else {
        this.drafts[key] = { ingredient_id: Number(id), hoeveelheid: cleaned };
      }
      this.periodeWaarschuwing = false;
      this.error = '';
      this.saveDraft();
    },

    parseKg(value) {
      const normalized = (value || '').toString().replace(',', '.').trim();
      if (!normalized) return 0;
      const parsed = Number.parseFloat(normalized);
      return Number.isFinite(parsed) ? parsed : 0;
    },

    regelsPayload() {
      return Object.values(this.drafts)
        .map((draft) => ({
          ingredient_id: draft.ingredient_id,
          hoeveelheid: this.parseKg(draft.hoeveelheid),
        }))
        .filter((regel) => regel.ingredient_id && regel.hoeveelheid > 0)
        .map((regel) => ({
          ingredient_id: regel.ingredient_id,
          hoeveelheid: String(regel.hoeveelheid),
          eenheid: 'kg',
          reden: '',
        }));
    },

    draftCount() {
      return this.regelsPayload().length;
    },

    draftCountLabel() {
      const count = this.draftCount();
      if (count === 0) return gettext('Geen regels ingevuld');
      return zin(ngettext('%(aantal)s regel ingevuld', '%(aantal)s regels ingevuld', count), {
        aantal: count,
      });
    },

    saveLabel() {
      const count = this.draftCount();
      if (count === 0) return gettext('Tellingen opslaan');
      return zin(ngettext('%(aantal)s telling opslaan', '%(aantal)s tellingen opslaan', count), {
        aantal: count,
      });
    },

    teldatumBuitenPeriode() {
      return Boolean(
        this.teldatum
        && periodeStart
        && periodeEnd
        && (this.teldatum < periodeStart || this.teldatum > periodeEnd)
      );
    },

    async bulkOpslaan() {
      if (this.busy) return;
      const regels = this.regelsPayload();
      if (regels.length === 0) {
        this.error = gettext('Vul minimaal één geteld gewicht in.');
        return;
      }
      if (this.teldatumBuitenPeriode() && !this.periodeWaarschuwing) {
        this.error = '';
        this.periodeWaarschuwing = true;
        return;
      }
      this.busy = true;
      this.error = '';
      try {
        const resp = await fetch(voorraadUrl, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', 'X-CSRFToken': this.csrf() },
          body: JSON.stringify({
            teldatum: this.teldatum,
            regels,
          }),
        });
        if (!resp.ok) {
          const data = await resp.json().catch(() => ({}));
          this.error = data.error || gettext('Opslaan mislukt - probeer opnieuw.');
          this.busy = false;
          return;
        }
        this.clearDraft();
        window.location.reload();
      } catch (e) {
        this.error = gettext('Netwerkfout - probeer opnieuw.');
        this.busy = false;
      }
    },

    // Bevries de huidige periode (append-only nieuwe versie); herlaad zodat de lijst groeit.
    async archiveerNu() {
      if (this.archiveerBusy) return;
      this.archiveerBusy = true;
      this.archiveerError = '';
      try {
        const resp = await fetch(archiveerUrl, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', 'X-CSRFToken': this.csrf() },
          body: JSON.stringify({ periode_start: periodeStart, periode_end: periodeEnd }),
        });
        if (!resp.ok) {
          const data = await resp.json().catch(() => ({}));
          this.archiveerError = data.error || gettext('Archiveren mislukt - probeer opnieuw.');
          this.archiveerBusy = false;
          return;
        }
        window.location.reload();
      } catch (e) {
        this.archiveerError = gettext('Netwerkfout - probeer opnieuw.');
        this.archiveerBusy = false;
      }
    },

    csrf() {
      const m = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
      return m ? decodeURIComponent(m[1]) : '';
    },
  };
}
