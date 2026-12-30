/**
 * Variant-assen: "Gemalen filter 1 kg" wordt maling "Filter" + gewicht "1 kg".
 *
 * Voor producten als koffie (maling x gewicht) toont het productvenster twee
 * korte keuzes in plaats van een blok per variant (ontwerp A, akkoord
 * 28 sep 2026, docs/mockups/koffie_keuze_klikbaar.html in de main-worktree).
 * Lukt het opsplitsen niet voor elke variant (bv. "Heel" / "Punt"), dan geeft
 * splits() null en blijven de gewone knoppen staan.
 *
 * Safari 14 baseline: geen optional chaining, geen nullish coalescing.
 */
(function () {
  var GEWICHT = /^(.*\S)\s+(\d+(?:[.,]\d+)?\s?(?:g|gr|gram|kg))$/i;

  function malingLabel(tekst) {
    // "Gemalen filter" -> "Filter": "gemalen" zegt de klant niets extra naast
    // "Bonen"; de volledige naam blijft op de bestelling en de pakbon.
    var kaal = tekst.replace(/^gemalen\s+/i, '');
    return kaal.charAt(0).toUpperCase() + kaal.slice(1);
  }

  function splits(variants) {
    if (!variants || variants.length < 2) return null;
    var malingen = [];
    var gewichten = [];
    var per = {};
    for (var i = 0; i < variants.length; i++) {
      var v = variants[i];
      var m = GEWICHT.exec((v.variant_name || '').trim());
      if (!m) return null;
      var maling = malingLabel(m[1]);
      var gewicht = m[2].replace(/\s+/, ' ');
      if (malingen.indexOf(maling) === -1) malingen.push(maling);
      if (gewichten.indexOf(gewicht) === -1) gewichten.push(gewicht);
      per[maling + '|' + gewicht] = v;
    }
    if (malingen.length < 2 && gewichten.length < 2) return null;
    return {
      malingen: malingen,
      gewichten: gewichten,
      vind: function (maling, gewicht) { return per[maling + '|' + gewicht] || null; },
    };
  }

  window.VariantAssen = { splits: splits };
})();
