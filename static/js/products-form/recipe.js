// @ts-nocheck
/* recipe mixin (PLAN_FRONTEND_GODFILES COMMIT_17) */

import { gettext, zin } from './taal.js';

var RecipeMixin = {
      searchRecipe: function () {
        var self = this;
        clearTimeout(this._recipeTimeout);
        var delay = this.recipeQuery.length === 0 ? 0 : 300;
        this._recipeTimeout = setTimeout(function () {
          // Alleen het antwoord op de laatste zoekvraag telt: de lijst zonder filter (bij focus)
          // kwam soms na de gefilterde binnen en sprong terug, zodat een klik het verkeerde
          // recept koppelde (klikproef 10 dec 2026).
          var volg = ++self._recipeZoekVolg;
          self.recipeSearching = true;
          fetch('/recipes/api/recipes/?q=' + encodeURIComponent(self.recipeQuery), {
            credentials: 'same-origin'
          })
            .then(function (resp) { return resp.json(); })
            .then(function (data) {
              if (volg === self._recipeZoekVolg) self.recipeResults = data;
            })
            .catch(function () {
              if (volg === self._recipeZoekVolg) self.recipeResults = [];
            })
            .finally(function () {
              if (volg === self._recipeZoekVolg) self.recipeSearching = false;
            });
        }, delay);
      },

      // "Product koppelen" vanaf een recept (?recept=<id>, klikproef 9 dec): de server gaf id en
      // naam (alleen eigen bakkerij); kies het zoals in "Recept zoeken", met de gegevens van de zoek-API.
      kiesReceptVooraf: function (vooraf) {
        var self = this;
        return fetch('/recipes/api/recipes/?q=' + encodeURIComponent(vooraf.name), { credentials: 'same-origin' })
          .then(function (resp) { return resp.ok ? resp.json() : []; })
          .catch(function () { return []; })
          .then(function (data) {
            var gevonden = (data || []).filter(function (r) { return r.id === vooraf.id; })[0];
            self.selectRecipe(gevonden || vooraf);
          });
      },

      closeRecipeDropdown: function () {
        ++this._recipeZoekVolg;  // een zoekvraag die nog loopt, opent de lijst niet opnieuw
        this.recipeResults = [];
      },

      selectRecipe: function (recipe) {
        var self = this;
        this.product.recipe = recipe.id;
        // Weer gekoppeld: volgen zoals de server het product kent (tot opslaan geldt die stand).
        this.product.volgt_recept = !!this.volgtReceptGeladen;
        this.product.recipe_name = recipe.name;
        this.recipeQuery = '';
        ++this._recipeZoekVolg;
        this.recipeResults = [];

        // Recept per stuk zonder productgewicht: het blok vraagt het gewicht, want het aantal
        // stuks volgt uit het product (besluit productowner 9 dec, 1a). De vraag blijft staan tot
        // ontkoppelen, ook als het getypte gewicht er al staat.
        var zonderGewicht = !this.product.weight_grams && !(this.variants && this.variants.length);
        this.gewichtBijKoppelen = !recipe.batch_invoer && zonderGewicht;
        // Recept per batch zonder productgewicht: het blok vraagt hoeveel stuks er uit één batch
        // komen; het gewicht volgt daaruit (besluit productowner 9 dec, "1a"; de server weigert zonder).
        this.stuksBijKoppelen = !!recipe.batch_invoer && zonderGewicht;
        this.syncRecipeId = recipe.id;
        this.syncData = {
          recipe_name: recipe.name,
          ingredients_text: recipe.ingredients_text || '',
          allergens: recipe.allergens || [],
          allergen_labels: recipe.allergen_labels || [],
          nutrition_per_100g: null,
          voorstel_gewicht: recipe.voorstel_gewicht || null,
          voorstel_afwegen: recipe.voorstel_afwegen || null
        };
        this.syncGewicht = this.gewichtVoorstelAan();
        this.syncIngredients = true;
        this.syncAllergens = true;
        this.syncNutrition = true;

        // Fetch nutrition from calculate endpoint
        fetch('/recipes/api/calculate/' + recipe.id + '/', { credentials: 'same-origin' })
          .then(function (resp) { return resp.ok ? resp.json() : null; })
          .then(function (data) {
            if (data && data.nutrition_per_100g) {
              self.syncData.nutrition_per_100g = data.nutrition_per_100g;
            }
          })
          .catch(function () { /* nutrition optional */ });

        this.showSyncDialog = true;
      },

      // Grondstof voor de massabalans: alleen zonder recept. Zoekt actieve ingrediënten via de
      // bestaande autocomplete en laat de suggestie "nieuw ingrediënt" (id null) weg.
      searchGrondstof: function () {
        var self = this;
        clearTimeout(this._grondstofTimeout);
        if (this.grondstofQuery.trim().length < 2) { this.grondstofResults = []; return; }
        this._grondstofTimeout = setTimeout(function () {
          fetch('/recipes/api/ingredients/?q=' + encodeURIComponent(self.grondstofQuery), {
            credentials: 'same-origin'
          })
            .then(function (resp) { return resp.ok ? resp.json() : []; })
            .then(function (data) {
              self.grondstofResults = (data || []).filter(function (i) { return i.id; });
            })
            .catch(function () { self.grondstofResults = []; });
        }, 300);
      },

      selectGrondstof: function (ingredient) {
        this.product.massabalans_ingredient = ingredient.id;
        this.product.massabalans_ingredient_naam = ingredient.name;
        this.grondstofQuery = '';
        this.grondstofResults = [];
      },

      wisGrondstof: function () {
        this.product.massabalans_ingredient = null;
        this.product.massabalans_ingredient_naam = null;
      },

      /** De vraag naar het gewicht in het receptblok: na koppelen zonder gewicht, of bij een fout. */
      gewichtBijKoppelenTonen: function () {
        return !!this.product.recipe && (!!this.gewichtBijKoppelen || !!(this.errors && this.errors.weight_grams));
      },

      /** De vraag naar de stuks uit één batch: na koppelen per batch zonder gewicht, of bij een fout. */
      stuksBijKoppelenTonen: function () {
        return !!this.product.recipe && (!!this.stuksBijKoppelen || !!(this.errors && this.errors.stuks_per_batch));
      },

      /**
       * Vraag de server of gewicht en batch nu een keuze vragen. Het formulier toont de vraag zodra
       * recept, gewicht of stuks veranderen, niet pas na een geweigerde opslag (klikproef 10 dec
       * 2026). Alleen het antwoord op de laatste vraag telt.
       */
      vraagGewichtKeuze: function () {
        var self = this;
        var volg = ++this._gewichtKeuzeVolg;
        if (!this.product.recipe) {
          this.gewichtKeuzeLive = null;
          return Promise.resolve(null);
        }
        var q = new URLSearchParams();
        if (!this.isNew && this.product.id) q.set('product', this.product.id);
        if (this.product.weight_grams) q.set('gewicht', this.product.weight_grams);
        if (this.product.stuks_per_batch) q.set('stuks', this.product.stuks_per_batch);
        return fetch('/recipes/api/recipes/' + this.product.recipe + '/gewicht-keuze/?' + q.toString(), {
          credentials: 'same-origin'
        })
          .then(function (resp) { return resp.ok ? resp.json() : null; })
          .catch(function () { return null; })
          .then(function (data) {
            if (volg !== self._gewichtKeuzeVolg) return null;
            self.gewichtKeuzeLive = data ? data.gewicht_keuze : null;
            return self.gewichtKeuzeLive;
          });
      },

      /**
       * Recept, gewicht of stuks veranderd: een eerdere keuze geldt niet meer (behalve de
       * verandering die de keuze zelf maakte) en de vraag wordt opnieuw gesteld.
       */
      gewichtKeuzeVeranderd: function () {
        var self = this;
        var bij = this._gewichtKeuzeBij;
        var nu = [this.product.recipe, this.product.weight_grams, this.product.stuks_per_batch];
        if (bij && String(bij) === String(nu)) return;
        this._gewichtKeuzeBij = null;
        this.gewichtKeuzeAntwoord = '';
        this.gewichtKeuzeGekozen = '';
        if (this.errors && this.errors.gewicht_keuze) {
          var rest = Object.assign({}, this.errors);
          delete rest.gewicht_keuze;
          this.errors = rest;
        }
        clearTimeout(this._gewichtKeuzeTimeout);
        this._gewichtKeuzeTimeout = setTimeout(function () { self.vraagGewichtKeuze(); }, 300);
      },

      /**
       * De vraag als gewicht en batch niet bij elkaar passen: van de server zodra het verschil
       * ontstaat, of uit een geweigerde opslag (400, `gewicht_keuze`). De bakker kiest, er
       * verandert niets stil (productowner 10 dec 2026). Geeft {gewicht, batch_gewicht, stuks_voorstel}
       * als getallen, of null (ook als er al gekozen is).
       */
      gewichtKeuze: function () {
        if (this.gewichtKeuzeGekozen) return null;
        var k = (this.errors && this.errors.gewicht_keuze) || this.gewichtKeuzeLive;
        if (!k || typeof k !== 'object') return null;
        var getal = function (v) { var n = parseInt(Array.isArray(v) ? v[0] : v, 10); return isNaN(n) ? null : n; };
        return { gewicht: getal(k.gewicht), batch_gewicht: getal(k.batch_gewicht), stuks_voorstel: getal(k.stuks_voorstel) };
      },
      gewichtKeuzeVraag: function () {
        var k = this.gewichtKeuze();
        if (!k) return '';
        return zin(gettext('Je batch geeft %(batch)s g per stuk, %(naam)s is %(gewicht)s g. Wat klopt?'),
          { batch: k.batch_gewicht, naam: this.product.name, gewicht: k.gewicht });
      },
      gewichtKeuzeBatch: function () {
        var k = this.gewichtKeuze();
        return k ? zin(gettext('Het product wordt %(batch)s g'), { batch: k.batch_gewicht }) : '';
      },
      gewichtKeuzeStuk: function () {
        var k = this.gewichtKeuze();
        if (!k) return '';
        return k.stuks_voorstel
          ? zin(gettext('Het product blijft %(gewicht)s g, een batch geeft dan %(stuks)s stuks'), { gewicht: k.gewicht, stuks: k.stuks_voorstel })
          : zin(gettext('Het product blijft %(gewicht)s g'), { gewicht: k.gewicht });
      },
      /**
       * "batch": het gewicht wordt wat de batch geeft; "stuk": het product houdt zijn gewicht en
       * het getypte aantal, en rekent per stuk. Kiezen vult het formulier, Opslaan bewaart het,
       * zoals elk ander veld (klikproef 10 dec 2026: de keuze sloeg meteen op).
       */
      kiesGewicht: function (keuze) {
        var k = this.gewichtKeuze();
        if (!k) return false;
        if (this.errors && this.errors.gewicht_keuze) {
          var rest = Object.assign({}, this.errors);
          delete rest.gewicht_keuze;
          this.errors = rest;
        }
        if (keuze === 'batch') {
          this.product.weight_grams = k.batch_gewicht;
          this.gewichtKeuzeGekozen = zin(gettext('Gekozen: het product wordt %(batch)s g. Sla op om het te bewaren.'), { batch: k.batch_gewicht });
        } else {
          this.gewichtKeuzeAntwoord = 'stuk';
          this.gewichtKeuzeGekozen = zin(gettext('Gekozen: het product blijft %(gewicht)s g en wordt per stuk afgewogen. Sla op om het te bewaren.'), { gewicht: k.gewicht });
        }
        this._gewichtKeuzeBij = [this.product.recipe, this.product.weight_grams, this.product.stuks_per_batch];
        return true;
      },

      /** Na opslaan geldt de keuze; een volgende verandering vraagt opnieuw. */
      gewichtKeuzeOpgeslagen: function () {
        this.gewichtKeuzeAntwoord = '';
        this.gewichtKeuzeGekozen = '';
        this.gewichtKeuzeLive = null;
        this._gewichtKeuzeBij = [this.product.recipe, this.product.weight_grams, this.product.stuks_per_batch];
      },

      unlinkRecipe: function () {
        this.gewichtBijKoppelen = false;
        this.stuksBijKoppelen = false;
        this.product.recipe = null;
        this.product.recipe_name = null;
        // Zonder recept volgt het gewicht niets meer: meteen te typen, niet pas na opslaan en
        // opnieuw openen (klikproef 11 dec 2026, punt 11).
        this.product.volgt_recept = false;
        this.product.recipe_synced_at = null;
        this.isRecipeStale = false;
      },
};

export { RecipeMixin };
