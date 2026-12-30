/* Bloemkiezer-venster in de webshop (docs/features/winkelpaginas.md, "Bloemkiezer").
 * Haalt de adviezen bij de eerste klik op (server-HTML), wisselt panelen, sluit met Esc,
 * de sluitknop of een klik naast het venster. Zonder afhankelijkheden, Safari 14. */
(function () {
  "use strict";
  var knop = document.querySelector("[data-bk-knop]");
  var venster = document.querySelector("[data-bk-venster]");
  if (!knop || !venster) return;
  var inhoud = venster.querySelector("[data-bk-inhoud]");
  var geladen = false;
  // Bedieningstekst in de paginataal (46T024); zonder catalogus NL.
  function gettext(s) {
    return window.django && typeof django.gettext === "function" ? django.gettext(s) : s;
  }

  function kies(slug) {
    var keuzes = inhoud.querySelectorAll("[data-bk-keuze]");
    for (var i = 0; i < keuzes.length; i++) {
      keuzes[i].setAttribute("aria-pressed", keuzes[i].getAttribute("data-bk-keuze") === slug ? "true" : "false");
    }
    var panelen = inhoud.querySelectorAll("[data-bk-paneel]");
    var gekozen = null;
    for (var j = 0; j < panelen.length; j++) {
      panelen[j].hidden = panelen[j].getAttribute("data-bk-paneel") !== slug;
      if (!panelen[j].hidden) gekozen = panelen[j];
    }
    // Telefoon: de keuzes staan onder elkaar, dus schuif het advies in beeld.
    if (gekozen && window.matchMedia && window.matchMedia("(max-width: 719px)").matches) {
      var rustig = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
      gekozen.scrollIntoView({ block: "start", behavior: rustig ? "auto" : "smooth" });
    }
  }
  function sluit() {
    venster.hidden = true;
    document.body.style.overflow = "";
    knop.focus();
  }
  function open() {
    venster.hidden = false;
    document.body.style.overflow = "hidden";
    inhoud.focus();
    if (geladen) return;
    inhoud.textContent = gettext("Even laden...");
    fetch(knop.getAttribute("data-bk-url"), { credentials: "same-origin" })
      .then(function (r) { if (!r.ok) throw new Error(r.status); return r.text(); })
      .then(function (html) { inhoud.innerHTML = html; geladen = true; })
      .catch(function () { inhoud.textContent = gettext("Dit lukt nu even niet. Probeer het straks opnieuw."); });
  }
  knop.addEventListener("click", open);
  venster.addEventListener("click", function (e) {
    if (e.target === venster || e.target.closest("[data-bk-sluit]")) { sluit(); return; }
    var keuze = e.target.closest("[data-bk-keuze]");
    if (keuze) kies(keuze.getAttribute("data-bk-keuze"));
  });
  document.addEventListener("keydown", function (e) {
    if (e.key === "Escape" && !venster.hidden) sluit();
  });
  // Staat de cookiebalk open, dan schuift het knopje erboven (--bk-onder in bloemkiezer.css).
  var balk = document.querySelector(".cookie-banner");
  function boven() {
    // Vaste elementen hebben geen offsetParent: kijk naar display en de echte hoogte.
    var hoog = balk && window.getComputedStyle(balk).display !== "none" ? balk.getBoundingClientRect().height : 0;
    knop.style.setProperty("--bk-onder", Math.round(hoog) + "px");
  }
  if (balk && window.MutationObserver) {
    new MutationObserver(boven).observe(balk, { attributes: true, attributeFilter: ["style", "class"] });
  }
  window.addEventListener("resize", boven);
  boven();
  setTimeout(boven, 500);
})();
