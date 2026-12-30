/**
 * Zoekbalk bovenin de backoffice (PLAN_BACKOFFICE_OPRUIMEN COMMIT_22).
 *
 * Gebruik: templates/components/zoekbalk.html (x-data="globaleZoekbalk").
 * Vraagt na 250 ms stilte /zoeken/?q= op en toont de groepen. Pijltjes kiezen, Enter
 * opent, Esc sluit, "/" zet de cursor in de zoekbalk (behalve als je al in een veld typt).
 * Leeg veld: recent gezocht (alleen in deze browser; storage kan ontbreken).
 * Teksten komen uit data-attributen (vertaald op de server). Resultaten gaan via
 * x-text naar de pagina, dus klantnamen worden nooit als HTML gelezen.
 */
document.addEventListener('alpine:init', function () {
  const SLEUTEL = 'madeflow-zoekbalk-recent';
  const leesRecent = () => {
    try { return JSON.parse(window.localStorage.getItem(SLEUTEL) || '[]'); } catch (e) { return []; }
  };
  const schrijfRecent = (lijst) => {
    try { window.localStorage.setItem(SLEUTEL, JSON.stringify(lijst.slice(0, 5))); } catch (e) { /* geen opslag */ }
  };

  Alpine.data('globaleZoekbalk', function () {
    return {
      q: '',
      open: false,
      groepen: [],
      leeg: false,
      gekozen: 0,
      timer: null,
      vraagNr: 0,
      tekstNiets: '',
      tekstRecent: '',
      url: '',
      init() {
        // Lees de data-attributen hier: in een event-handler wijst $el naar het invoerveld.
        this.url = this.$el.dataset.url || '';
        this.tekstNiets = this.$el.dataset.tekstNiets || '';
        this.tekstRecent = this.$el.dataset.tekstRecent || '';
      },
      plat() {
        return this.getoond().flatMap((g) => g.treffers);
      },
      getoond() {
        if (this.q.trim().length >= 2) return this.groepen;
        const recent = leesRecent();
        return recent.length ? [{ label: this.tekstRecent, treffers: recent }] : [];
      },
      heeftInhoud() {
        return this.getoond().length > 0 || this.leeg;
      },
      gekozenHref() {
        const t = this.plat()[this.gekozen];
        return t ? t.href : null;
      },
      typ() {
        this.open = true;
        this.gekozen = 0;
        clearTimeout(this.timer);
        if (this.q.trim().length < 2) { this.groepen = []; this.leeg = false; return; }
        this.timer = setTimeout(() => this.zoek(), 250);
      },
      zoek() {
        const nr = ++this.vraagNr;
        const url = this.url + '?q=' + encodeURIComponent(this.q.trim());
        fetch(url, { headers: { 'X-Requested-With': 'XMLHttpRequest' }, credentials: 'same-origin' })
          .then((r) => (r.ok ? r.json() : { groepen: [] }))
          .then((data) => {
            if (nr !== this.vraagNr) return; // een nieuwere zoekvraag is onderweg
            this.groepen = data.groepen || [];
            this.leeg = this.groepen.length === 0;
          })
          .catch(() => { if (nr === this.vraagNr) { this.groepen = []; this.leeg = true; } });
      },
      volgende(stap) {
        const n = this.plat().length;
        if (!n) return;
        this.open = true;
        this.gekozen = (this.gekozen + stap + n) % n;
      },
      bewaar(gekozenTreffer) {
        const t = gekozenTreffer || this.plat()[this.gekozen];
        if (!t) return;
        const recent = leesRecent().filter((r) => r.href !== t.href);
        schrijfRecent([{ titel: t.titel, sub: t.sub, href: t.href }, ...recent]);
      },
      kies() {
        const t = this.plat()[this.gekozen];
        if (!t) return;
        this.bewaar();
        window.location.href = t.href;
      },
      sluit(leegmaken) {
        if (leegmaken && this.q) { this.q = ''; this.groepen = []; this.leeg = false; return; }
        this.open = false;
      },
      sneltoets(e) {
        if (e.key !== '/' || e.metaKey || e.ctrlKey || e.altKey) return;
        const t = e.target;
        const tag = t && t.tagName;
        if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || (t && t.isContentEditable)) return;
        e.preventDefault();
        this.$refs.veld.focus();
      },
    };
  });
});
