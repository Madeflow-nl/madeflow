/**
 * Vast mandje van de winkelweergave "rijen" (docs/features/winkelweergave.md).
 *
 * Vanaf 1000 px staat het mandje rechts vast; de mandjesknop in de kop opent dan
 * geen lade maar wijst het mandje aan (naar het midden scrollen en kort oplichten).
 *
 * Safari 14 baseline: geen optional chaining, geen nullish coalescing.
 */
(function () {
  var VAST_VANAF = 1000;

  function zichtbaar(el) {
    if (!el) return false;
    var r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0 && window.getComputedStyle(el).visibility !== 'hidden';
  }

  function mandje() {
    return document.querySelector('.cart-sidebar .sidebar-card');
  }

  // Kort oplichten; opnieuw starten als hij al oplichtte.
  function flits(el) {
    el.classList.remove('winkel-flits');
    void el.offsetWidth;
    el.classList.add('winkel-flits');
  }

  /** true als het vaste mandje er staat en is aangewezen; anders doet de knop het oude. */
  function toonZijbalk() {
    var el = mandje();
    if (window.innerWidth < VAST_VANAF || !zichtbaar(el)) return false;
    var rustig = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    el.scrollIntoView({ block: 'center', behavior: rustig ? 'auto' : 'smooth' });
    flits(el);
    return true;
  }

  // Staat de mandjesbalk onderin (telefoon)? Dan schuiven WhatsApp-knop en pagina op.
  function balkBijwerken() {
    var vol = false;
    try {
      vol = JSON.parse(window.localStorage.getItem('cart') || '[]').length > 0;
    } catch (e) {
      vol = false;
    }
    var gift = window.Alpine && window.Alpine.store ? window.Alpine.store('gift') : null;
    if (gift && gift.active) vol = true;
    var promoLink = window.Alpine && window.Alpine.store ? window.Alpine.store('promoLink') : null;
    if (promoLink && promoLink.inCart) vol = true;
    document.body.classList.toggle('winkel-balk', vol);
  }
  window.addEventListener('cart-updated', balkBijwerken);
  document.addEventListener('alpine:initialized', balkBijwerken);
  if (document.body) balkBijwerken();

  // Te koop en met foto: anders hoort hij niet in "Vaak gekozen".
  function kiesbaar(p) {
    if (!p || !p.image || p.is_available === false || p.badge_type === 'soldout') return false;
    return !(p.availability && p.availability.sold_out);
  }

  /**
   * "Vaak gekozen" in de lege lade: eerst de populairste (ids van de server, in
   * volgorde), aangevuld met andere producten met foto. Kiest uit de catalogus
   * die al op de pagina staat, dus alleen wat deze klant echt kan kopen.
   */
  function vaakGekozen(producten, ids, n) {
    var lijst = producten || [];
    var uit = [];
    (ids || []).forEach(function (id) {
      var p = lijst.filter(function (x) { return x.id === id; })[0];
      if (uit.length < n && kiesbaar(p)) uit.push(p);
    });
    lijst.forEach(function (p) {
      if (uit.length < n && kiesbaar(p) && uit.indexOf(p) === -1) uit.push(p);
    });
    return uit;
  }

  function populairIds() {
    var el = document.getElementById('winkel-populair');
    if (!el) return [];
    try {
      var data = JSON.parse(el.textContent);
      return Array.isArray(data) ? data : [];
    } catch (e) {
      return [];
    }
  }

  window.WinkelMandje = {
    vaakGekozen: vaakGekozen,
    populairIds: populairIds,
    toonZijbalk: toonZijbalk,
    flits: flits,
    mandje: mandje,
    balkBijwerken: balkBijwerken,
    VAST_VANAF: VAST_VANAF,
  };
})();
