/* Beweging voor het websiteontwerp Atelier (PLAN_DEMO_MAKERS stap 1). Geen bibliotheek, geen CDN.
   Zonder dit script staat alles leesbaar onder elkaar; bij prefers-reduced-motion beweegt niets,
   alleen de aftelklok en de soortknoppen werken dan. */
(function () {
  "use strict";
  var body = document.body;
  var stil = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  // Aftelklok tot de bestelling sluit.
  var aftel = document.querySelector("[data-at-aftel]");
  if (aftel) {
    var sluit = Number(aftel.getAttribute("data-at-aftel")) * 1000;
    var tik = function () {
      var s = Math.max(0, Math.floor((sluit - Date.now()) / 1000));
      var d = Math.floor(s / 86400);
      s %= 86400;
      var t = [Math.floor(s / 3600), Math.floor((s % 3600) / 60), s % 60]
        .map(function (n) { return String(n).padStart(2, "0"); }).join(":");
      aftel.textContent = d > 0 ? d + "d " + t : t;
    };
    tik();
    setInterval(tik, 1000);
  }

  // Soortknoppen op de kaart.
  var knoppen = document.querySelectorAll("[data-at-tab]");
  knoppen.forEach(function (knop) {
    knop.addEventListener("click", function () {
      var soort = knop.getAttribute("data-at-tab");
      knoppen.forEach(function (k) { k.setAttribute("aria-pressed", String(k === knop)); });
      document.querySelectorAll("[data-at-cat]").forEach(function (regel) {
        regel.hidden = soort !== "" && regel.getAttribute("data-at-cat") !== soort;
      });
      if (!stil) schik();
    });
  });

  // Recensies: drie tegelijk; met meer schuift er elke acht seconden één door (niet bij stil).
  var recensies = Array.prototype.slice.call(document.querySelectorAll("[data-at-recensies] .at-recensie"));
  if (recensies.length > 3) {
    var begin = 0;
    var toon = function () {
      recensies.forEach(function (r, i) {
        var plek = (i - begin + recensies.length) % recensies.length;
        r.hidden = plek > 2;
        r.style.order = String(plek);
      });
    };
    toon();
    if (!stil) {
      setInterval(function () {
        recensies.forEach(function (r) { r.classList.add("is-weg"); });
        setTimeout(function () {
          begin = (begin + 1) % recensies.length;
          toon();
          recensies.forEach(function (r) { r.classList.remove("is-weg"); });
        }, 600);
      }, 8000);
    }
  }

  if (stil) return;
  body.classList.add("at-beweegt");

  var held = document.querySelector("[data-at-held]");
  var beeld = document.querySelector("[data-at-beeld]");
  var woorden = Array.prototype.slice.call(document.querySelectorAll("[data-at-stelling] .at-w"));
  var stelling = document.querySelector("[data-at-stelling]");
  var nacht = document.querySelector("[data-at-nacht]");
  var lijn = document.querySelector("[data-at-tijdlijn]");
  var schuif = 0;

  function schik() {
    // De tijdlijn krijgt zoveel scrollruimte als hij breed is.
    if (nacht && lijn) {
      schuif = Math.max(0, lijn.scrollWidth - window.innerWidth + 80);
      nacht.style.setProperty("--at-nacht-h", window.innerHeight + schuif + "px");
    }
    teken();
  }

  function klem(v) { return Math.min(1, Math.max(0, v)); }

  function teken() {
    var h = window.innerHeight;
    if (held) {
      var p = klem(-held.getBoundingClientRect().top / (held.offsetHeight * 0.9));
      if (beeld) {
        beeld.style.setProperty("--at-krimp-y", (11 * p).toFixed(2) + "%");
        beeld.style.setProperty("--at-krimp-x", (7 * p).toFixed(2) + "%");
        beeld.style.setProperty("--at-krimp-o", (17 * p).toFixed(2) + "%");
      }
      held.style.setProperty("--at-woord-y", (-18 * p).toFixed(1) + "%");
      held.style.setProperty("--at-woord-s", (1 - 0.22 * p).toFixed(3));
      held.style.setProperty("--at-woord-o", (1 - p).toFixed(3));
    }
    if (stelling && woorden.length) {
      var r = stelling.getBoundingClientRect();
      var q = klem((h * 0.8 - r.top) / (r.height + h * 0.35));
      var aan = Math.round(q * woorden.length);
      woorden.forEach(function (w, i) { w.classList.toggle("is-aan", i < aan); });
    }
    if (nacht && lijn && schuif > 0) {
      var n = klem(-nacht.getBoundingClientRect().top / schuif);
      lijn.style.setProperty("--at-tijd-x", (-schuif * n).toFixed(0) + "px");
    }
  }

  var wacht = false;
  window.addEventListener("scroll", function () {
    if (wacht) return;
    wacht = true;
    window.requestAnimationFrame(function () { wacht = false; teken(); });
  }, { passive: true });
  window.addEventListener("resize", schik);
  window.addEventListener("load", schik);
  schik();
})();
