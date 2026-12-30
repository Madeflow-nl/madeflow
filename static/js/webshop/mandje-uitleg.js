/**
 * Uitleg bij het eerste product in het vaste mandje (winkelweergave "rijen",
 * docs/features/winkelweergave.md, proef 5 okt 2026).
 *
 * Eén keer per bezoek, alleen bij de overgang van een leeg naar een gevuld
 * mandje (niet bij herladen met inhoud): na 250 ms een wolk links van het
 * mandje. Daarna licht het mandje bij elk volgend product kort op. Alleen als
 * het vaste mandje er staat (vanaf 1000 px); op de telefoon doet de lade dit.
 *
 * Safari 14 baseline: geen optional chaining, geen nullish coalescing.
 */
(function () {
  var SLEUTEL = 'winkelMandjeUitleg';
  var WACHT_MS = 250;
  var DICHT_MS = 7000;

  function telMand() {
    try {
      return JSON.parse(window.localStorage.getItem('cart') || '[]').reduce(function (som, i) {
        return som + (i.quantity || 0);
      }, 0);
    } catch (e) {
      return 0;
    }
  }

  function alGezien() {
    try { return window.sessionStorage.getItem(SLEUTEL) === '1'; } catch (e) { return false; }
  }

  function onthoud() {
    try { window.sessionStorage.setItem(SLEUTEL, '1'); } catch (e) { /* privémodus: dan maar vaker */ }
  }

  /** Wat er moet gebeuren bij een mandwijziging: 'uitleg', 'flits' of ''. Puur. */
  function besluit(vorige, nu, gezien) {
    if (nu <= vorige) return '';
    if (vorige === 0 && !gezien) return 'uitleg';
    return 'flits';
  }

  function gettext(s) {
    return window.django && typeof django.gettext === 'function' ? django.gettext(s) : s;
  }

  /** Paginataal (49T033): kop, uitleg en knop uit de JS-catalogus; zonder catalogus NL. */
  function maakWolk() {
    var wolk = document.createElement('div');
    wolk.className = 'winkel-uitleg';
    wolk.setAttribute('role', 'status');
    var kop = document.createElement('b');
    kop.textContent = gettext('Hier staat je mandje');
    var tekst = document.createElement('span');
    tekst.textContent = gettext('Alles wat je kiest, zie je hier meteen terug. Klaar? Dan reken je hier af.');
    var knop = document.createElement('button');
    knop.type = 'button';
    knop.textContent = gettext('Begrepen');
    wolk.appendChild(kop);
    wolk.appendChild(tekst);
    wolk.appendChild(knop);
    return wolk;
  }

  // Wolk links van het mandje; volgt scroll en resize, verplaatst het mandje niet.
  function toonUitleg(mandje) {
    var wolk = maakWolk();
    document.body.appendChild(wolk);
    function plaats() {
      var r = mandje.getBoundingClientRect();
      wolk.style.left = Math.max(12, r.left - wolk.offsetWidth - 22) + 'px';
      wolk.style.top = Math.max(12, r.top + 6) + 'px';
    }
    plaats();
    window.addEventListener('scroll', plaats, { passive: true });
    window.addEventListener('resize', plaats);
    var klaar = false;
    function weg() {
      if (klaar) return;
      klaar = true;
      document.removeEventListener('pointerdown', weg, true);
      document.removeEventListener('keydown', weg, true);
      window.removeEventListener('scroll', plaats);
      window.removeEventListener('resize', plaats);
      if (wolk.parentNode) wolk.parentNode.removeChild(wolk);
    }
    // Pas na een tik luisteren, anders sluit de klik op "In mandje" hem meteen.
    setTimeout(function () {
      document.addEventListener('pointerdown', weg, true);
      document.addEventListener('keydown', weg, true);
    }, 50);
    wolk.querySelector('button').addEventListener('click', weg);
    setTimeout(weg, DICHT_MS);
    return weg;
  }

  var vorige = telMand();

  function opMandWijziging() {
    var nu = telMand();
    var wat = besluit(vorige, nu, alGezien());
    vorige = nu;
    if (!wat || !window.WinkelMandje) return;
    setTimeout(function () {
      var mandje = window.WinkelMandje.mandje();
      if (window.innerWidth < window.WinkelMandje.VAST_VANAF || !mandje || !mandje.getBoundingClientRect().width) return;
      window.WinkelMandje.flits(mandje);
      if (wat === 'uitleg') {
        onthoud();
        toonUitleg(mandje);
      }
    }, WACHT_MS);
  }

  window.addEventListener('cart-updated', opMandWijziging);
  window.MandjeUitleg = { besluit: besluit, toonUitleg: toonUitleg, SLEUTEL: SLEUTEL };
})();
