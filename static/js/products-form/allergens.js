// @ts-nocheck
/* allergens mixin (PLAN_FRONTEND_GODFILES COMMIT_17) */

// Een kort zoekwoord ("ei") telt alleen als heel woord; "eigen tekst" bevat geen eieren
// (bijvangst poort d21ce270d, 10 dec 2026). Langere woorden blijven ook binnen een samenstelling
// gelden ("tarwebloem").
function termKomtVoor(tekst, term) {
  if (term.length > 3) return tekst.indexOf(term) !== -1;
  var letter = '\\p{L}';
  var uit = new RegExp('(^|[^' + letter + '])' + term.replace(/[.*+?^${}()|[\]\\]/g, '\\$&') + '(?![' + letter + '])', 'u');
  return uit.test(tekst);
}

var AllergensMixin = {
      toggleAllergen: function (code) {
        var idx = this.product.allergens.indexOf(code);
        if (idx === -1) {
          this.product.allergens.push(code);
        } else {
          this.product.allergens.splice(idx, 1);
        }
        this.checkAllergenHints();
      },

      /** De namen bij `product.declaratie_mist` (codes van de server) in de taal van het scherm (1a). */
      declaratieMistNamen: function () {
        var self = this;
        return (this.product.declaratie_mist || []).map(function (code) {
          var a = (self.allergens || []).filter(function (x) { return x.code === code; })[0];
          return a ? a.label : code;
        });
      },

      isAllergenSelected: function (code) {
        return this.product.allergens.indexOf(code) !== -1;
      },

      checkAllergenHints: function () {
        var text = (this.product.ingredients_text || '').toLowerCase();
        if (!text) {
          this.allergenHints = [];
          return;
        }
        var hintsEl = document.getElementById('allergen-hints-data');
        if (!hintsEl) {
          this.allergenHints = [];
          return;
        }
        var hintsMap = JSON.parse(hintsEl.textContent);
        var self = this;
        var hints = [];
        Object.keys(hintsMap).forEach(function (code) {
          if (self.product.allergens.indexOf(code) !== -1) return;
          var terms = hintsMap[code];
          for (var i = 0; i < terms.length; i++) {
            if (termKomtVoor(text, terms[i].toLowerCase())) {
              var label = '';
              for (var j = 0; j < self.allergens.length; j++) {
                if (self.allergens[j].code === code) {
                  label = self.allergens[j].label;
                  break;
                }
              }
              if (label) hints.push(label);
              break;
            }
          }
        });
        this.allergenHints = hints;
      },
};

export { AllergensMixin, termKomtVoor };
