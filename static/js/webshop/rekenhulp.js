/* Rekenhulp watertemperatuur: rekent live mee, zelfde regel als shop/services/watertemperatuur.py.
 * Zonder dit script werkt de pagina als GET-formulier. */
(function () {
  "use strict";
  var form = document.querySelector("[data-rekenhulp]");
  if (!form) return;
  var uitkomst = form.querySelector("[data-rekenhulp-uitkomst]");
  var meldingen = form.querySelector("[data-rekenhulp-meldingen]");
  function getal(naam) {
    var veld = form.elements[naam];
    var tekst = veld && veld.value !== undefined ? String(veld.value).replace(",", ".") : "";
    return tekst === "" ? null : parseFloat(tekst);
  }
  function kneedwijze() {
    var gekozen = form.querySelector("input[name=kneden]:checked");
    return gekozen ? gekozen.value : "hand";
  }
  function melding(tekst) {
    var p = document.createElement("p");
    p.className = "rh__melding";
    p.textContent = tekst;
    meldingen.appendChild(p);
  }
  function toon(water, deeg) {
    uitkomst.textContent = "";
    uitkomst.classList.toggle("rh__tegel--leeg", water === null);
    var label = document.createElement("span");
    label.className = "rh__tegel-label";
    label.textContent = "Watertemperatuur";
    var groot = document.createElement("span");
    groot.className = "rh__getal";
    groot.textContent = (water === null ? "..." : water) + " °C";
    var zin = document.createElement("p");
    zin.className = "rh__tegel-sub";
    if (water === null) {
      zin.textContent = "Vul de temperatuur van je meel in.";
    } else {
      var b = document.createElement("strong");
      b.textContent = deeg + " °C";
      zin.append("Zo komt je deeg uit op ", b, ".");
    }
    uitkomst.append(label, groot, zin);
  }
  function reken() {
    meldingen.textContent = "";
    var meel = getal("meel");
    var ruimte = getal("ruimte");
    var deeg = getal("deeg");
    if (ruimte === null) ruimte = 20;
    if (deeg === null) deeg = 24;
    var wijze = kneedwijze();
    var wrijving = parseFloat(form.dataset["wrijving" + (wijze === "machine" ? "Machine" : "Hand")]);
    if (wijze === "eigen" && getal("wrijving") !== null) wrijving = getal("wrijving");
    if (meel === null || isNaN(meel)) { toon(null, deeg); return; }
    var water = 3 * deeg - meel - ruimte - wrijving;
    var desem = getal("desem");
    var aandeel = getal("aandeel") || 0;
    if (desem !== null && aandeel > 0) water += (deeg - desem) * (aandeel / 100);
    water = Math.round(water);
    if (meel < 10 || meel > 40) {
      melding("Meel van " + meel + " °C ligt buiten wat je met water goed opvangt (10 tot 40 °C). Laat de zak een paar uur op kamertemperatuur komen en meet opnieuw.");
    }
    if (water > 50) {
      melding("Water van " + water + " °C is te heet: boven 50 °C help je je desem om zeep. Laat het meel eerst warmer worden, of kies een lagere deegtemperatuur.");
    }
    if (water < 1) {
      melding("Zo koud kan water niet. Koel het meel een nacht in de koelkast, of vervang een deel van het water door ijsblokjes en kneed korter.");
      toon(null, deeg);
      return;
    }
    toon(water, deeg);
  }
  form.addEventListener("input", reken);
  form.addEventListener("change", reken);
})();
