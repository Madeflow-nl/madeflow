/* Winkelpagina (docs/features/winkelpaginas.md): de prijs volgt de gekozen zak zonder
 * herladen, en "In het mandje" neemt de gekozen zak mee (data-bestel, gebouwd door de server).
 * Zonder JavaScript werkt de pagina ook: dan stuurt de knop het formulier. */
(function () {
  var keuze = document.querySelector('[data-winkel-keuze]');
  if (!keuze) return;
  var prijs = document.querySelector('[data-winkel-prijs]');
  var perkg = document.querySelector('[data-winkel-perkg]');
  var knop = document.querySelector('[data-winkel-knop]');
  keuze.addEventListener('change', function (event) {
    var radio = event.target;
    if (!radio || radio.name !== 'gewicht') return;
    if (prijs && radio.dataset.prijs) prijs.textContent = radio.dataset.prijs;
    if (perkg) perkg.textContent = radio.dataset.perkg || '';
    if (knop && radio.dataset.bestel) knop.setAttribute('href', radio.dataset.bestel);
    if (window.history && window.history.replaceState) {
      window.history.replaceState(null, '', '?gewicht=' + encodeURIComponent(radio.value));
    }
  });
})();
