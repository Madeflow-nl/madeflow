/* Klant-tijdlijn (tab Tijdlijn op de klantpagina).
 *
 * De klantpagina rendert alle tabs bij het laden; de tijdlijn niet. Dit component
 * haalt de lijst pas op bij de eerste klik op de tab (customers:timeline geeft een
 * server-gerenderde, ge-escapete HTML-partial terug) en opnieuw bij een filterwijziging
 * of een klik op Nieuwer/Ouder. Template: customers/_partials/_tab_tijdlijn.html.
 *
 * De knop "Beoordeling verwijderen" in een beoordelingsrij POST naar
 * customers:beoordeling_verwijderen en laadt daarna dezelfde pagina opnieuw, zodat de rij
 * verdwijnt zonder de hele klantpagina te verversen. Eerst een bevestiging: weg is weg.
 */
document.addEventListener('alpine:init', () => {
  // Teksten in de paginataal via de statische catalogus; zonder catalogus blijft alles Nederlands.
  const gettext = window.django && typeof django.gettext === 'function' ? django.gettext : function (s) { return s; };
  const zin = (fmt, waarden) => fmt.replace(/%\((\w+)\)s/g, (_, k) => waarden[k]);
  Alpine.data('klantTijdlijn', (url, verwijderUrl) => ({
    geladen: false,
    bezig: 0,
    pagina: 1,

    laadEersteKeer() {
      if (this.geladen) return;
      this.geladen = true;
      this.laad(1);
    },

    laad(pagina) {
      this.pagina = pagina;
      const params = new URLSearchParams(new FormData(this.$refs.filter));
      params.set('pagina', String(pagina));
      // Alleen het antwoord op het laatste verzoek telt; een trager ouder antwoord
      // mag een nieuwer filterresultaat niet overschrijven.
      const verzoek = ++this.bezig;
      fetch(`${url}?${params.toString()}`, {
        credentials: 'same-origin',
        headers: { 'X-Requested-With': 'XMLHttpRequest' },
      })
        .then((resp) => {
          if (!resp.ok || resp.redirected) throw new Error(String(resp.status));
          return resp.text();
        })
        .then((html) => {
          if (verzoek !== this.bezig) return;
          this.$refs.lijst.innerHTML = html;
        })
        .catch(() => {
          if (verzoek !== this.bezig) return;
          this.$refs.lijst.innerHTML = '';
          const melding = document.createElement('p');
          melding.className = 'tl-melding';
          melding.textContent = gettext('De tijdlijn kon niet worden geladen. Ververs de pagina en probeer het opnieuw.');
          this.$refs.lijst.appendChild(melding);
        });
    },

    klikInLijst(event) {
      const verwijderKnop = event.target.closest('[data-beoordeling-verwijderen]');
      if (verwijderKnop) {
        this.vraagEnVerwijder(verwijderKnop);
        return;
      }
      const knop = event.target.closest('[data-tijdlijn-pagina]');
      if (!knop) return;
      this.laad(parseInt(knop.dataset.tijdlijnPagina, 10) || 1);
      this.$el.scrollIntoView({ block: 'start', behavior: 'smooth' });
    },

    vraagEnVerwijder(knop) {
      const id = knop.dataset.beoordelingVerwijderen;
      const naam = knop.dataset.beoordelingNaam || gettext('deze beoordeling');
      const vraag = zin(gettext('Weet je zeker dat je "%(naam)s" wilt verwijderen? Dit kan niet terug.'), { naam: naam });
      const doen = () => this.verwijder(id);
      if (typeof showConfirm === 'function') {
        showConfirm({
          title: gettext('Beoordeling verwijderen'),
          desc: vraag,
          confirmText: gettext('Verwijderen'),
          danger: true,
          onConfirm: doen,
        });
      } else if (window.confirm(vraag)) {
        doen();
      }
    },

    verwijder(id) {
      const veld = document.querySelector('[name=csrfmiddlewaretoken]');
      const uitCookie = document.cookie.match(/csrftoken=([^;]+)/);
      const token = veld ? veld.value : uitCookie ? uitCookie[1] : '';
      const body = new URLSearchParams({ beoordeling_id: id });
      fetch(verwijderUrl, {
        method: 'POST',
        credentials: 'same-origin',
        headers: {
          'X-CSRFToken': token,
          'X-Requested-With': 'XMLHttpRequest',
          'Content-Type': 'application/x-www-form-urlencoded',
        },
        body: body.toString(),
      })
        .then((resp) => resp.json().then((data) => ({ ok: resp.ok, data })))
        .then((r) => {
          if (!r.ok) throw new Error(r.data.melding || '');
          this.laad(this.pagina);
        })
        .catch((fout) => {
          window.alert(fout.message || gettext('De beoordeling kon niet worden verwijderd.'));
        });
    },
  }));
});
