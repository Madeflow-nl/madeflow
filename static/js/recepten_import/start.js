/* Recepten-import - voordeur (kies bakker + upload een of meerdere bestanden).
 *
 * Alpine-component (zelfde patroon als review.js): post elk bestand + de
 * doel-tenant multipart naar het upload-endpoint. De motor is per bestand: elke
 * call maakt een eigen RecipeImport + kickt de parse. Daarom is multi-file een
 * fan-out aan de voordeur - we roepen hetzelfde endpoint N keer aan, geen
 * backend-wijziging. Een enkel bestand stuurt direct door naar het
 * controlescherm (ongewijzigd gedrag); bij meerdere tonen we een resultaatlijst
 * met per bestand een link of de foutreden, zodat een mislukt bestand de rest
 * niet blokkeert. */
function recipeImportStart(uploadUrl, schermUrlTemplate) {
  const MAX_FILES = 20;
  return {
    busy: false,
    error: '',
    progress: '',
    results: [],

    // schermUrlTemplate is de scherm-URL met import_id=0 als placeholder.
    schermUrl(importId) {
      return schermUrlTemplate.replace('/0/scherm', '/' + importId + '/scherm');
    },

    async submit() {
      if (this.busy) return;
      const tenantId = this.$refs.tenant.value;
      const files = Array.from(this.$refs.file.files || []);
      if (!tenantId || files.length === 0) {
        this.error = 'Kies een bakker en minstens een bestand.';
        return;
      }
      if (files.length > MAX_FILES) {
        this.error = 'Maximaal ' + MAX_FILES + ' bestanden per keer.';
        return;
      }
      this.busy = true;
      this.error = '';
      this.results = [];

      // Enkel bestand: direct door naar het controlescherm (ongewijzigd gedrag).
      if (files.length === 1) {
        const res = await this.uploadOne(tenantId, files[0]);
        if (res.ok) {
          window.location = this.schermUrl(res.importId);
          return;
        }
        this.busy = false;
        this.error = res.error || 'Uploaden mislukt.';
        return;
      }

      // Meerdere bestanden: fan-out, elk een eigen import; daarna de resultaatlijst.
      const collected = [];
      for (let i = 0; i < files.length; i++) {
        this.progress = 'Bestand ' + (i + 1) + ' van ' + files.length + ' uploaden...';
        const res = await this.uploadOne(tenantId, files[i]);
        collected.push({ name: files[i].name, ok: res.ok, importId: res.importId, error: res.error });
      }
      this.progress = '';
      this.busy = false;
      this.results = collected;
    },

    async uploadOne(tenantId, file) {
      const data = new FormData();
      data.append('tenant_id', tenantId);
      data.append('source_file', file);
      try {
        const resp = await fetch(uploadUrl, {
          method: 'POST',
          headers: { 'X-CSRFToken': this.csrf() },
          body: data,
        });
        const body = await resp.json();
        if (!resp.ok) {
          return { ok: false, error: body.error || 'Uploaden mislukt.' };
        }
        return { ok: true, importId: body.import_id };
      } catch (e) {
        return { ok: false, error: 'Netwerkfout - probeer opnieuw.' };
      }
    },

    csrf() {
      const m = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
      return m ? decodeURIComponent(m[1]) : '';
    },
  };
}
