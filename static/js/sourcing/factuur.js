/**
 * Factuur uploaden (Alpine). Kiest een bestand, stuurt het naar de upload-API en
 * gaat door naar het afstemscherm zodra de factuur is aangemaakt. Het lezen zelf
 * gebeurt op de achtergrond, dus de bakker wacht niet.
 */
function factuurUpload(uploadUrl) {
  // Letterlijke gettext-aanroepen voor de extractie; zonder catalogus blijft de tekst Nederlands.
  const gettext =
    window.django && typeof django.gettext === 'function' ? django.gettext : function (s) { return s; };
  return {
    bestand: null,
    bestandsnaam: '',
    bezig: false,
    melding: '',
    fout: '',

    kies(event) {
      const bestand = event.target.files && event.target.files[0];
      if (!bestand) return;
      this.bestand = bestand;
      this.bestandsnaam = bestand.name;
      this.fout = '';
      this.melding = '';
    },

    async verstuur() {
      if (!this.bestand || this.bezig) return;
      this.bezig = true;
      this.fout = '';
      const body = new FormData();
      body.append('bestand', this.bestand);
      try {
        const resp = await fetch(uploadUrl, {
          method: 'POST',
          headers: { 'X-CSRFToken': this.csrf() },
          body: body,
        });
        const data = await resp.json();
        if (!resp.ok) {
          this.bezig = false;
          this.fout = data.error || gettext('Versturen mislukt.');
          return;
        }
        this.melding = gettext('De factuur wordt gelezen. Even geduld, dan verschijnt hij hieronder.');
        // De worker leest op de achtergrond; herladen toont de voortgang.
        window.setTimeout(() => window.location.reload(), 4000);
      } catch (e) {
        this.fout = gettext('Netwerkfout bij versturen.');
      }
      this.bezig = false;
    },

    csrf() {
      const m = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
      return m ? decodeURIComponent(m[1]) : '';
    },
  };
}
