/**
 * Zoekveld op het instellingen-overzicht (PLAN_BACKOFFICE_OPRUIMEN COMMIT_18).
 *
 * Gebruik: <div x-data="instellingenZoeken"> met de index als
 * <script id="instellingen-zoekindex" type="application/json"> (json_script).
 * Zoekt in de browser over titel en pad; pijltjes en Enter openen een treffer.
 */
document.addEventListener('alpine:init', function () {
  const normaal = (s) => (s || '').toString().toLocaleLowerCase().normalize('NFD').replace(/[̀-ͯ]/g, '');

  Alpine.data('instellingenZoeken', function () {
    return {
      q: '',
      gekozen: 0,
      index: [],
      init() {
        const bron = document.getElementById('instellingen-zoekindex');
        this.index = bron ? JSON.parse(bron.textContent) : [];
      },
      get treffers() {
        const woorden = normaal(this.q).split(/\s+/).filter(Boolean);
        if (!woorden.length) return [];
        return this.index
          .filter((r) => {
            const tekst = normaal(r.titel + ' ' + r.pad);
            return woorden.every((w) => tekst.includes(w));
          })
          .slice(0, 8);
      },
      volgende(stap) {
        const n = this.treffers.length;
        if (!n) return;
        this.gekozen = (this.gekozen + stap + n) % n;
      },
      open() {
        const r = this.treffers[this.gekozen];
        if (r) window.location.href = r.href;
      },
    };
  });
});
