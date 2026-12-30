"use strict";
(() => {
  // static/js/sheets/shared/constants.js
  var CARD_TYPES = {
    VOORBEREIDING: "voorbereiding",
    HOOFDDEEG: "hoofddeeg",
    AFWERKING: "afwerking",
    BASISDEEG: "basisdeeg"
  };
  var INPUT_MODES = {
    PERCENTAGE: "pct",
    GRAM: "gram"
  };
  var DEBOUNCE_MS = 300;

  // static/js/sheets/common/state.js
  var _volgnummer = 0;
  function nieuweSleutel(prefix) {
    _volgnummer += 1;
    return prefix + "-" + Date.now() + "-" + _volgnummer;
  }
  function createCard(overrides) {
    var card = {
      id: nieuweSleutel("card"),
      type: CARD_TYPES.VOORBEREIDING,
      name: "",
      display_order: 0,
      prep_time: null,
      ingredients: [],
      preparation_steps: [],
      is_linked: false,
      linked_recipe_id: null,
      collapsed: false
    };
    if (overrides) {
      var keys = Object.keys(overrides);
      for (var i = 0; i < keys.length; i++) {
        card[keys[i]] = overrides[keys[i]];
      }
    }
    return card;
  }
  function createIngredient(overrides) {
    var ing = {
      uid: nieuweSleutel("ing"),
      ingredient_id: null,
      name: "",
      percentage: null,
      amount_grams: null,
      is_flour: false,
      is_weekwater: false,
      // `inherited` is explicitly false by default so template bindings
      // like :disabled="ing.inherited" see a proper boolean from the
      // start. Without this, the property is undefined until a
      // load-flow sets it true, which in our Alpine setup caused
      // :disabled to end up on the DOM as disabled="disabled" anyway.
      // Load-flows (wrapper basis, basisdeeg-chain in common/load.js,
      // linkExistingRecipe in wizard/components.js) overrule by
      // setting inherited = true.
      inherited: false,
      display_order: 0,
      category: "overig",
      allergens: [],
      cost_per_kg: null,
      childRef: null,
      // Rauwe opgeslagen waarden (mapApiIngredient) en of de bakker deze regel
      // zelf heeft aangeraakt. Samen zorgen ze dat opslaan alleen wegschrijft
      // wat er echt getypt is; de rest gaat terug zoals hij stond. Een nieuwe
      // regel heeft geen _saved en valt dus terug op wat er op het scherm staat.
      _saved: null,
      _touched: false
    };
    if (overrides) {
      var keys = Object.keys(overrides);
      for (var i = 0; i < keys.length; i++) {
        ing[keys[i]] = overrides[keys[i]];
      }
    }
    return ing;
  }
  function initialState(defaults) {
    var d = defaults || {};
    return {
      // --- Identity ---
      recipeId: d.recipeId || null,
      recipeName: "",
      categoryId: null,
      // --- Input mode ---
      inputMode: d.defaultInputMode || INPUT_MODES.PERCENTAGE,
      // --- Cards (formula blocks) ---
      cards: [
        createCard({ type: CARD_TYPES.HOOFDDEEG, name: "Hoofddeeg", display_order: 100, ingredients: [createIngredient({ display_order: 0 })] })
      ],
      // --- Calculation settings ---
      // Geen stuksgewicht = leeg; nooit een invulwaarde (bakkersregel 7, 6 dec 2026).
      finalWeight: null,
      quantity: 1,
      // Batch-invoer (batch-opbrengst): de getypte grammen zijn 1 batch en
      // final_weight is afgeleid (server = enige schrijver); de UI toont een
      // read-only stuksgewicht dat live meerekent (calc.js-spiegel).
      batchInvoer: false,
      // Verlies-velden = alleen de RECEPT-OVERRIDE ('' = geen override, het
      // recept volgt de bakkerij-standaard via de cascade). De standaard
      // staat hieronder los, zodat calc/save de twee nooit verwarren en een
      // save geen onbedoelde override bevriest.
      productionLoss: "",
      bakeLoss: "",
      tenantProductionLoss: d.defaultProductionLoss || 0,
      tenantBakeLoss: d.defaultBakeLoss || 0,
      // --- Computed output (populated by calc in 3.3) ---
      calculationResult: null,
      isCalculating: false,
      // --- UI state ---
      toast: { visible: false, message: "", type: "success" },
      isSaving: false,
      isLoading: false,
      // Eerste keer laden klaar (ook na een laadfout, en meteen bij een nieuw
      // recept). Begint op onwaar, zodat het scherm voor en tijdens het laden
      // een laadregel toont en geen leeg recept. Wordt daarna nooit meer onwaar:
      // herladen na opslaan laat de inhoud staan.
      geladen: false
    };
  }

  // static/js/sheets/shared/fetch.js
  var DEFAULT_TIMEOUT_MS = 15e3;
  function getCsrfToken() {
    var el = document.querySelector("[name=csrfmiddlewaretoken]");
    if (el) return el.value;
    var match = document.cookie.match(/csrftoken=([^;]+)/);
    return match ? match[1] : "";
  }
  function fetchWithTimeout(url, options, timeoutMs) {
    var ms = timeoutMs || DEFAULT_TIMEOUT_MS;
    var controller = new AbortController();
    var timeoutId = setTimeout(function() {
      controller.abort();
    }, ms);
    var merged = Object.assign({}, options || {}, { signal: controller.signal });
    return fetch(url, merged).finally(function() {
      clearTimeout(timeoutId);
    });
  }
  async function apiGet(url, timeoutMs) {
    var resp = await fetchWithTimeout(url, {
      headers: { "X-CSRFToken": getCsrfToken() }
    }, timeoutMs);
    if (!resp.ok) return null;
    return resp.json();
  }
  async function apiPost(url, body, timeoutMs) {
    var resp = await fetchWithTimeout(url, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-CSRFToken": getCsrfToken()
      },
      body: JSON.stringify(body)
    }, timeoutMs);
    var data = null;
    try {
      data = await resp.json();
    } catch (_) {
    }
    return { ok: resp.ok, status: resp.status, data };
  }
  function isTimeoutError(err) {
    return err && err.name === "AbortError";
  }

  // static/js/sheets/shared/errors.js
  function SheetError(message, field) {
    this.name = "SheetError";
    this.message = message;
    this.field = field || null;
  }
  SheetError.prototype = Object.create(Error.prototype);
  SheetError.prototype.constructor = SheetError;
  function toast(type, message, durationMs) {
    if (typeof window.showToast === "function") {
      window.showToast(type, message, durationMs);
      return;
    }
    var method = type === "error" ? "error" : "info";
    console[method]("[sheet] " + type + ": " + message);
  }
  function confirm(opts) {
    if (typeof window.showConfirm === "function") {
      window.showConfirm(opts);
      return;
    }
    if (window.confirm(opts.desc || opts.title)) {
      opts.onConfirm();
    }
  }

  // static/js/sheets/shared/taal.js
  var gettext = window.django && typeof django.gettext === "function" ? django.gettext : function(s) {
    return s;
  };
  var ngettext = window.django && typeof django.ngettext === "function" ? django.ngettext : function(een, meer, n) {
    return n === 1 ? een : meer;
  };
  var pgettext = window.django && typeof django.pgettext === "function" ? django.pgettext : function(c, s) {
    return s;
  };
  var zin = (fmt, waarden) => fmt.replace(/%\((\w+)\)s/g, (_, k) => waarden[k]);

  // static/js/sheets/common/mappers.js
  function mapApiIngredient(ai, idx) {
    return createIngredient({
      // Sleutel van de regel in de database: hiermee zet het rekenblad van de server
      // het getal bij de juiste regel (ADR-0027). Een nieuwe regel heeft er geen.
      regel_id: ai.regel_id != null ? ai.regel_id : null,
      ingredient_id: ai.ingredient_id,
      name: ai.name,
      percentage: ai.percentage,
      amount_grams: ai.amount_grams,
      is_flour: ai.is_flour,
      is_weekwater: ai.is_weekwater || false,
      category: ai.category || "overig",
      allergens: ai.allergens || [],
      cost_per_kg: ai.cost_per_kg ? parseFloat(ai.cost_per_kg) : null,
      display_order: idx,
      _saved: {
        percentage: ai.percentage != null ? ai.percentage : null,
        amount_grams: ai.amount_grams != null ? ai.amount_grams : null
      }
    });
  }
  function mapPrepSteps(steps) {
    if (!steps || !steps.length) return [];
    var result = [];
    for (var i = 0; i < steps.length; i++) {
      var s = steps[i];
      result.push({
        _uid: nieuweSleutel("step"),
        instruction: s.instruction,
        duration_minutes: s.duration_minutes,
        display_order: s.display_order || i,
        temperature: s.temperature
      });
    }
    return result;
  }

  // static/js/sheets/common/load.js
  var DETAIL_URL = "/recipes/api/recipes/";
  function buildNestedCardsFromCompositions(rootCard, nestedCompositions, cards) {
    if (!nestedCompositions || !nestedCompositions.length) return;
    var recipeIdToCardId = {};
    if (rootCard && rootCard.linked_recipe_id) {
      recipeIdToCardId[rootCard.linked_recipe_id] = rootCard.id;
    }
    for (var p = 0; p < cards.length; p++) {
      if (cards[p].linked_recipe_id) {
        recipeIdToCardId[cards[p].linked_recipe_id] = cards[p].id;
      }
    }
    for (var q = 0; q < nestedCompositions.length; q++) {
      var nc = nestedCompositions[q];
      var parentCardId = recipeIdToCardId[nc.parent_recipe_id];
      var parentCard = null;
      if (parentCardId) {
        for (var s = 0; s < cards.length; s++) {
          if (cards[s].id === parentCardId) {
            parentCard = cards[s];
            break;
          }
        }
      }
      if (!parentCard) {
        if (typeof console !== "undefined" && console.warn) {
          console.warn(
            '[buildNestedCardsFromCompositions] nested "' + nc.recipe_name + '" heeft parent_recipe_id=' + nc.parent_recipe_id + " die niet in de kaarten-lijst zit \u2014 kaart overgeslagen."
          );
        }
        continue;
      }
      var ncInBasisChain = !!parentCard._basisChain;
      var ncIngs = [];
      var ncIngList = nc.ingredients || [];
      for (var r = 0; r < ncIngList.length; r++) {
        var nIng = mapApiIngredient(ncIngList[r], r);
        if (ncInBasisChain) nIng.inherited = true;
        ncIngs.push(nIng);
      }
      if (ncIngs.length === 0) {
        ncIngs.push(createIngredient({ display_order: 0 }));
      }
      var ncCardType = parentCard.type === CARD_TYPES.AFWERKING ? CARD_TYPES.AFWERKING : CARD_TYPES.VOORBEREIDING;
      var ncOrder = parentCard.display_order - 1;
      var ncCardOpts = {
        type: ncCardType,
        name: nc.recipe_name || "",
        display_order: ncOrder,
        linked_recipe_id: nc.recipe_id,
        // Het recept waar dit subrecept in zit: het rekenblad (ADR-0027) vindt hiermee de
        // juiste plek als hetzelfde subrecept op twee plaatsen in de boom staat.
        ouder_recept_id: nc.parent_recipe_id,
        is_linked: true,
        via: nc.via || null,
        depth: nc.depth || 0,
        isNested: true,
        prep_time: nc.prep_time_hours || null,
        ingredients: ncIngs
      };
      if (ncInBasisChain) ncCardOpts._basisChain = true;
      var ncCard = createCard(ncCardOpts);
      cards.push(ncCard);
      recipeIdToCardId[nc.recipe_id] = ncCard.id;
      var ncEffectivePct = nc.percentage != null ? parseFloat(nc.percentage) : null;
      var ncNameLower = (nc.recipe_name || "").toLowerCase();
      var foundIng = false;
      for (var v = 0; v < parentCard.ingredients.length; v++) {
        if (parentCard.ingredients[v].childRef) continue;
        if ((parentCard.ingredients[v].name || "").toLowerCase() === ncNameLower) {
          parentCard.ingredients[v].childRef = {
            type: "existing",
            recipeId: nc.recipe_id,
            cardId: ncCard.id
          };
          if (!parentCard.ingredients[v].percentage && ncEffectivePct) {
            parentCard.ingredients[v].percentage = ncEffectivePct;
          }
          foundIng = true;
          break;
        }
      }
      if (!foundIng) {
        var newChildRefIng = createIngredient({
          name: nc.recipe_name,
          percentage: ncEffectivePct,
          amount_grams: null,
          is_flour: false,
          childRef: {
            type: "existing",
            recipeId: nc.recipe_id,
            cardId: ncCard.id
          }
        });
        if (ncInBasisChain) newChildRefIng.inherited = true;
        parentCard.ingredients.push(newChildRefIng);
      }
    }
  }
  var loadMixin = {
    /**
     * Load an existing recipe into the sheet state.
     *
     * @param {number} recipeId
     */
    loadRecipe: async function(recipeId) {
      this.isLoading = true;
      var versie = this.openVersieId ? "?versie=" + encodeURIComponent(this.openVersieId) : "";
      var detail = null;
      try {
        detail = await apiGet(DETAIL_URL + recipeId + "/" + versie);
      } catch (e2) {
        detail = null;
      }
      if (!detail) {
        toast("error", gettext("Recept kon niet geladen worden"));
        this.isLoading = false;
        this.geladen = true;
        this.recipeId = null;
        return;
      }
      this.lastDetail = detail;
      this.recipeName = detail.name || "";
      this.categoryId = detail.category_id || null;
      this.finalWeight = detail.final_weight ? parseFloat(detail.final_weight) : null;
      this.productionLoss = detail.production_loss != null ? parseFloat(detail.production_loss) : "";
      this.bakeLoss = detail.bake_loss != null ? parseFloat(detail.bake_loss) : "";
      this.inputMode = detail.input_mode || "pct";
      if (typeof this._laadEenheden === "function") {
        this._laadEenheden(detail);
      } else if ("eenheden" in this) {
        var e = detail.eenheden || {};
        this.eenheden = { standaard: e.standaard || "", regels: Object.assign({}, e.regels || {}) };
      }
      if (detail.default_quantity != null) {
        this.quantity = parseInt(detail.default_quantity, 10) || this.quantity || 1;
      }
      if (detail.houd_voorraad != null) this.houdVoorraad = !!detail.houd_voorraad;
      if (detail.uitgang) this.uitgang = detail.uitgang;
      this.batchInvoer = !!detail.batch_invoer;
      var comps = detail.components || [];
      var basisComp = null;
      for (var bc = 0; bc < comps.length; bc++) {
        if (comps[bc].role === "basisdeeg") {
          basisComp = comps[bc];
          break;
        }
      }
      var mainCard;
      if (basisComp) {
        var basisIngs = [];
        var bIngList = basisComp.ingredients || [];
        for (var bi = 0; bi < bIngList.length; bi++) {
          var bIng = mapApiIngredient(bIngList[bi], bi);
          bIng.inherited = true;
          basisIngs.push(bIng);
        }
        mainCard = createCard({
          type: CARD_TYPES.HOOFDDEEG,
          name: "Hoofddeeg",
          display_order: 100,
          linked_recipe_id: basisComp.child_recipe_id || null,
          is_linked: true,
          prep_time: basisComp.prep_time_hours || null,
          ingredients: basisIngs,
          preparation_steps: mapPrepSteps(basisComp.preparation_steps),
          source: {
            recipeId: basisComp.child_recipe_id,
            recipeName: basisComp.child_recipe_name
          },
          // Tag this card as part of the basisdeeg chain so stap 6
          // can propagate inherited=true to nested descendants
          // (e.g. Zondag's internal voorbereidingen when editing
          // Cereal). Own components of this recipe (Cereal's
          // Soaker) stay editable.
          _basisChain: true
        });
      } else {
        mainCard = createCard({
          type: CARD_TYPES.HOOFDDEEG,
          name: "Hoofddeeg",
          display_order: 100,
          ingredients: []
        });
      }
      var cards = [mainCard];
      for (var j = 0; j < comps.length; j++) {
        var comp = comps[j];
        if (comp.role === "basisdeeg") continue;
        var compIngs = [];
        var cIngList = comp.ingredients || [];
        for (var k = 0; k < cIngList.length; k++) {
          compIngs.push(mapApiIngredient(cIngList[k], k));
        }
        if (compIngs.length === 0) {
          compIngs.push(createIngredient({ display_order: 0 }));
        }
        var prepSteps = mapPrepSteps(comp.preparation_steps);
        if (comp.is_main_dough_ingredient) {
          var prepCard = createCard({
            type: CARD_TYPES.VOORBEREIDING,
            name: comp.child_recipe_name || "",
            display_order: 50 + j,
            linked_recipe_id: comp.child_recipe_id || null,
            is_linked: !!comp.child_recipe_id,
            used_in_count: comp.used_in_count || 0,
            prep_time: comp.prep_time_hours || null,
            ingredients: compIngs,
            preparation_steps: prepSteps
          });
          cards.push(prepCard);
          var koppelGram = comp.amount_grams != null ? parseFloat(comp.amount_grams) : NaN;
          mainCard.ingredients.push(createIngredient({
            name: comp.child_recipe_name,
            percentage: comp.percentage != null ? parseFloat(comp.percentage) : null,
            // Alleen een percentage en geen gewicht in de database: een echt
            // %-koppel dat meeschaalt met de bloem. Heeft het koppel ook een
            // gewicht, dan leidde de server het % af en is het gewicht de
            // waarheid (koude blik 4: anders verdween amount_grams bij opslaan).
            koppelIsPct: comp.percentage != null && comp.amount_grams == null,
            // Het aandeel zoals het opgeslagen staat: een %-koppel dat de bakker niet
            // aanraakt gaat zo terug, niet teruggerekend uit afgeronde schermgrammen.
            koppelPctOpgeslagen: comp.percentage != null ? comp.percentage : null,
            koppelGramOpgeslagen: !isNaN(koppelGram) && koppelGram > 0 ? koppelGram : null,
            // Zoals het in de database stond: de save stuurt de vlag terug en laat
            // een koppeling zonder hoeveelheid leeg zolang de bakker hem niet typte.
            hoofddeegVlag: !!comp.is_main_dough_ingredient,
            // De sleutel van een getypt koppel (R9b2, getypt.js).
            koppel_id: comp.koppel_id != null ? comp.koppel_id : null,
            koppelLeeg: comp.percentage == null && comp.amount_grams == null,
            amount_grams: !isNaN(koppelGram) && koppelGram > 0 ? koppelGram : null,
            is_flour: false,
            childRef: {
              type: "existing",
              recipeId: comp.child_recipe_id,
              cardId: prepCard.id
            }
          }));
        } else {
          var afwCardType = comp.role || CARD_TYPES.AFWERKING;
          var afwCard = createCard({
            type: afwCardType,
            name: comp.child_recipe_name || "",
            display_order: 150 + j,
            linked_recipe_id: comp.child_recipe_id || null,
            is_linked: !!comp.child_recipe_id,
            used_in_count: comp.used_in_count || 0,
            prep_time: comp.prep_time_hours || null,
            ingredients: compIngs,
            preparation_steps: prepSteps
          });
          cards.push(afwCard);
          var afwKoppel = comp.amount_grams != null ? parseFloat(comp.amount_grams) : NaN;
          mainCard.ingredients.push(createIngredient({
            name: comp.child_recipe_name,
            percentage: comp.percentage != null ? parseFloat(comp.percentage) : null,
            // Alleen een percentage en geen gewicht in de database: een echt
            // %-koppel dat meeschaalt met de bloem. Heeft het koppel ook een
            // gewicht, dan leidde de server het % af en is het gewicht de
            // waarheid (koude blik 4: anders verdween amount_grams bij opslaan).
            koppelIsPct: comp.percentage != null && comp.amount_grams == null,
            // Het aandeel zoals het opgeslagen staat: een %-koppel dat de bakker niet
            // aanraakt gaat zo terug, niet teruggerekend uit afgeronde schermgrammen.
            koppelPctOpgeslagen: comp.percentage != null ? comp.percentage : null,
            koppelGramOpgeslagen: !isNaN(afwKoppel) && afwKoppel > 0 ? afwKoppel : null,
            // Zoals het in de database stond: de save stuurt de vlag terug en laat
            // een koppeling zonder hoeveelheid leeg zolang de bakker hem niet typte.
            hoofddeegVlag: !!comp.is_main_dough_ingredient,
            koppel_id: comp.koppel_id != null ? comp.koppel_id : null,
            koppelLeeg: comp.percentage == null && comp.amount_grams == null,
            amount_grams: !isNaN(afwKoppel) && afwKoppel > 0 ? afwKoppel : null,
            is_flour: false,
            isAfwerking: true,
            childRef: {
              type: "existing",
              recipeId: comp.child_recipe_id,
              cardId: afwCard.id
            }
          }));
        }
      }
      var apiIngs = detail.ingredients || [];
      for (var i = 0; i < apiIngs.length; i++) {
        mainCard.ingredients.push(mapApiIngredient(apiIngs[i], mainCard.ingredients.length + i));
      }
      if (mainCard.ingredients.length === 0) {
        mainCard.ingredients.push(createIngredient({ display_order: 0 }));
      }
      mainCard.preparation_steps = mapPrepSteps(detail.preparation_steps);
      buildNestedCardsFromCompositions(mainCard, detail.nested_compositions || [], cards);
      for (var sri = 0; sri < cards.length; sri++) {
        cards[sri].ingredients.sort(function(a, b) {
          var ai = a.inherited ? 0 : 1;
          var bi2 = b.inherited ? 0 : 1;
          if (ai !== bi2) return ai - bi2;
          var ac = a.childRef ? 1 : 0;
          var bc2 = b.childRef ? 1 : 0;
          if (ac !== bc2) return ac - bc2;
          var af = a.is_flour ? 0 : 1;
          var bf = b.is_flour ? 0 : 1;
          if (af !== bf) return af - bf;
          return (a.display_order || 0) - (b.display_order || 0);
        });
      }
      this.cards = cards;
      this.isLoading = false;
      this.geladen = true;
      this.triggerCalculate();
    }
  };

  // static/js/sheets/recipe-detail/schermgram.js
  var GRENS = 20;
  function schermGram(grams) {
    if (grams == null) return null;
    var n = parseFloat(grams);
    if (isNaN(n)) return null;
    if (n === 0) return 0;
    var teken = n < 0 ? -1 : 1;
    var a = Math.abs(n);
    var r = a < GRENS ? Math.floor(a * 10 + 0.5 + 1e-9) / 10 : Math.floor(a + 0.5 + 1e-9);
    return teken * r;
  }
  function gramTekst(grams) {
    var g = schermGram(grams);
    return g == null ? "" : String(g).replace(".", ",");
  }
  function leesGetal(waarde) {
    return String(waarde == null ? "" : waarde).trim().replace(",", ".");
  }
  function kommaVeld(waarde) {
    return waarde == null ? "" : String(waarde).replace(".", ",");
  }
  var KG_VANAF = 999.5;
  function inKg(grams) {
    var n = parseFloat(grams);
    return !isNaN(n) && Math.abs(n) >= KG_VANAF;
  }
  function gewichtGetal(grams) {
    if (grams == null || isNaN(parseFloat(grams))) return "";
    return inKg(grams) ? (parseFloat(grams) / 1e3).toFixed(3).replace(".", ",") : gramTekst(grams);
  }
  function gewichtEenheid(grams) {
    return inKg(grams) ? "kg" : "g";
  }
  function gewichtTekst(grams) {
    var getal2 = gewichtGetal(grams);
    return getal2 === "" ? "" : getal2 + " " + gewichtEenheid(grams);
  }
  function leesGewicht(invoer, huidig, eenheid, toonEenheid) {
    var tekst2 = String(invoer == null ? "" : invoer).toLowerCase();
    var kaal = tekst2.replace(/[^0-9,.\-]/g, "");
    if (tekst2.indexOf("kg") >= 0) return metGram(leesDecimaal(kaal, false), 1e3);
    if (/\d\s*g/.test(tekst2)) return metGram(leesDecimaal(kaal, true), 1);
    if (eenheid === "kg" || eenheid === "g") return metGram(leesDecimaal(kaal, eenheid === "g"), eenheid === "kg" ? 1e3 : 1);
    var nu = parseFloat(huidig);
    var staatInKg = toonEenheid === "kg" || toonEenheid === "g" ? toonEenheid === "kg" : inKg(nu);
    var getal2 = leesDecimaal(kaal, !staatInKg);
    if (isNaN(getal2) || getal2 < 0) return null;
    var getoond = staatInKg ? getal2 * 1e3 : getal2;
    var andere = staatInKg ? getal2 : getal2 * 1e3;
    var ver = function(g) {
      return !(g > 0) || !(nu > 0) ? 1 : Math.max(g / nu, nu / g);
    };
    if (nu > 0 && getal2 > 0 && ver(getoond) > 10 && ver(andere) <= 10) {
      return { gram: andere, gelezenAls: staatInKg ? "g" : "kg" };
    }
    return { gram: getoond, gelezenAls: null };
  }
  function leesDecimaal(tekst2, inGram) {
    var t = String(tekst2 == null ? "" : tekst2).replace(/\s/g, "");
    if (t.indexOf(".") >= 0 && t.indexOf(",") >= 0) t = t.replace(/\./g, "").replace(",", ".");
    else if (t.indexOf(",") >= 0) t = t.replace(",", ".");
    else if (inGram && /^\d{1,3}(\.\d{3})+$/.test(t)) t = t.replace(/\./g, "");
    return parseFloat(t);
  }
  function metGram(getal2, maal) {
    if (isNaN(getal2) || getal2 < 0) return null;
    return { gram: getal2 * maal, gelezenAls: null };
  }
  function kiloGetal(grams) {
    var g = schermGram(grams);
    var tiende = Math.abs(g) < GRENS && Math.round(Math.abs(g) * 10) % 10 !== 0;
    return (g / 1e3).toFixed(tiende ? 4 : 3).replace(".", ",");
  }
  function getalIn(grams, eenheid) {
    if (grams == null || isNaN(parseFloat(grams))) return "";
    if (eenheid === "kg") return kiloGetal(grams);
    if (eenheid === "g") return gramTekst(grams);
    return gewichtGetal(grams);
  }
  function eenheidIn(grams, eenheid) {
    return eenheid === "kg" || eenheid === "g" ? eenheid : gewichtEenheid(grams);
  }
  function gewichtTekstIn(grams, eenheid) {
    var getal2 = getalIn(grams, eenheid);
    return getal2 === "" ? "" : getal2 + " " + eenheidIn(grams, eenheid);
  }

  // static/js/sheets/recipe-detail/sections.js
  function blockRank(card) {
    if (card.type === CARD_TYPES.VOORBEREIDING) return 0;
    if (card.type === CARD_TYPES.AFWERKING) return 2;
    return 1;
  }
  function orderSections(cards) {
    return cards.slice().sort(function(a, b) {
      var ra = blockRank(a);
      var rb = blockRank(b);
      if (ra !== rb) return ra - rb;
      if (ra === 0) {
        var da = a.depth || 0;
        var db = b.depth || 0;
        if (da !== db) return db - da;
      }
      return (a.display_order || 0) - (b.display_order || 0);
    });
  }
  function isSubSection(card) {
    return !!card.linked_recipe_id;
  }
  function isDerivedSection(card) {
    return (card.depth || 0) > 0;
  }
  function openRecipeUrl(card) {
    return card.linked_recipe_id ? "/recipes/" + card.linked_recipe_id + "/" : null;
  }

  // static/js/sheets/recipe-detail/gewichtveld.js
  function leegSubrecept(card) {
    if (!card || !card.linked_recipe_id) return false;
    var rijen = card.ingredients || [];
    for (var i = 0; i < rijen.length; i++) {
      if (rijen[i].childRef || rijen[i].name && String(rijen[i].name).trim()) return false;
    }
    return true;
  }
  function variantExtraRij(card, ing) {
    return !!card && card.type === CARD_TYPES.HOOFDDEEG && !!card._basisChain && !!ing && !ing.inherited;
  }
  function variantLosseExtra(card, ing) {
    return variantExtraRij(card, ing) && !ing.childRef;
  }
  function aantalRegels(card) {
    var n = 0;
    var rijen = card && card.ingredients || [];
    for (var i = 0; i < rijen.length; i++) {
      if (variantExtraRij(card, rijen[i])) continue;
      if (rijen[i].childRef || rijen[i].name && String(rijen[i].name).trim()) n++;
    }
    return n;
  }
  function _standaard(s) {
    return s.eenheidStandaard ? s.eenheidStandaard() : "";
  }
  function _gelijk(s) {
    return !s._weergaveGelijk || s._weergaveGelijk();
  }
  function _keuze(s, ing) {
    return s.eenheidVanRij ? s.eenheidVanRij(ing) : "";
  }
  function _rij(s, ing) {
    var keuze = _keuze(s, ing);
    if (keuze || _gelijk(s) || !ing) return keuze;
    return gewichtEenheid(ing.amount_grams);
  }
  function _toon(s, ing) {
    return s.toonGram ? s.toonGram(ing) : ing ? ing.amount_grams : null;
  }
  var gewichtveldMixin = {
    aantalRegels,
    variantExtraRij,
    variantLosseExtra,
    // Het veld toont het getal, de eenheid staat ernaast. Bij N keer het recept komt elk getoond
    // gewicht van de server (weergave.js, toonGram/toonRij); het scherm rekent het niet zelf
    // (klikproef 9 dec 2026, hoog a en b; besluit 9 dec: Nx is N keer het recept).
    // De eenheid komt uit de keuze van de bakker (eenheid.js): per regel, anders die van het
    // recept, anders automatisch (vanaf 1000 g in kg).
    gramValue: function(ing) {
      return getalIn(_toon(this, ing), _rij(this, ing));
    },
    /** *gram* zoals het er al getoond staat (een totaal van toonBlokTotaal). */
    gewichtEenheidVan: function(gram) {
      return eenheidIn(gram, _standaard(this));
    },
    rowEenheid: function(card, ing) {
      return eenheidIn(this.toonRij(card, ing), _rij(this, ing));
    },
    /** Een regel zoals de tabel hem toont: het recept, of bij Nx de server. */
    toonRij: function(card, ing) {
      return _gelijk(this) ? this.rowGrams(card, ing) : _toon(this, ing);
    },
    /** Het totaal van een blok zoals de tabel het toont: de som van de getoonde regels. */
    toonBlokTotaal: function(card) {
      return this.blokTotaalGram(card, !_gelijk(this));
    },
    /** Het gewicht van de koppelregel van een subrecept-kaart, of het kaarttotaal. */
    koppelGram: function(card) {
      var rij = this._koppelRijVan ? this._koppelRijVan(card) : null;
      var gram = rij ? parseFloat(rij.amount_grams) : NaN;
      return isNaN(gram) ? this.blokTotaalGram(card) : gram;
    },
    sectieEenheid: function(card) {
      var rij = isSubSection(card) && this._koppelRijVan ? this._koppelRijVan(card) : null;
      var gram;
      if (!isSubSection(card)) gram = this.sectionTotalGram(card, !_gelijk(this));
      else if (rij && !isNaN(parseFloat(rij.amount_grams))) return eenheidIn(_toon(this, rij), _rij(this, rij));
      else gram = this.toonBlokTotaal(card);
      return eenheidIn(gram, _standaard(this));
    },
    rowGramsDisplay: function(card, ing) {
      var grams = this.toonRij(card, ing);
      return grams != null ? getalIn(grams, _rij(this, ing)) : "-";
    },
    sectionTotal: function(card) {
      var gram = this.toonBlokTotaal(card);
      return gram == null ? "" : getalIn(gram, _standaard(this));
    },
    /**
     * Het totaal zoals het blok het toont: zonder de eigen extra's van een variant in de kaart
     * van het basisdeeg (variantExtraRij). Rekenen (gevolg, kop) houdt sectionTotalGram, het hele
     * deeg. *getoond*: de regels zoals de tabel ze bij Nx toont (toonRij).
     */
    blokTotaalGram: function(card, getoond) {
      var gram = this.sectionTotalGram(card, getoond);
      if (gram == null || !card || !card._basisChain) return gram;
      for (var i = 0; i < card.ingredients.length; i++) {
        if (!variantExtraRij(card, card.ingredients[i])) continue;
        var extra = getoond ? _toon(this, card.ingredients[i]) : this.rowGrams(card, card.ingredients[i]);
        if (extra != null) gram -= extra;
      }
      return gram;
    },
    sectionTotalGram: function(card, getoond) {
      if (leegSubrecept(card) && this._koppelRijVan) {
        var rij = this._koppelRijVan(card);
        var koppel = rij ? parseFloat(getoond ? _toon(this, rij) : rij.amount_grams) : NaN;
        if (!isNaN(koppel) && koppel > 0) return koppel;
      }
      var total = 0;
      var seen = false;
      for (var i = 0; i < card.ingredients.length; i++) {
        var grams = getoond ? _toon(this, card.ingredients[i]) : this.rowGrams(card, card.ingredients[i]);
        if (grams != null) {
          total += grams;
          seen = true;
        }
      }
      return seen ? total : null;
    },
    /**
     * Wat de bakker in een gewichtsveld typte, als grammen (tekst voor de rekenlaag); null als
     * het geen gewicht is (dan blijft het oude staan, het vak zet de aanroeper terug).
     * *huidig*: het gewicht dat er stond; dat bepaalt de eenheid. Leest het scherm het getal
     * in de andere eenheid (1050 in een kiloveld = 1050 g), dan meldt het dat: "1050 gelezen als 1050 g".
     * Staat de weergave op 10x, dan typte de bakker het gewicht voor tien: het gaat zo naar de
     * server, die het door tien deelt (getypt.js, `keer`). Past het gewicht niet in de lijst
     * getypte wijzigingen (de terugval), dan kan het alleen bij 1x: melden, het oude blijft staan.
     * *card*: de kaart van de regel, of bij een koppel (zonder *ing*) de kaart van het subrecept.
     */
    gewichtInvoer: function(waarde, huidig, ing, card) {
      var plek = ing || (card && this._koppelRijVan ? this._koppelRijVan(card) : null);
      var getoond = plek ? _toon(this, plek) : huidig;
      if (!_gelijk(this) && this._lijstGewichtKan && !this._lijstGewichtKan(card, ing)) {
        if (window.showToast) window.showToast("error", gettext("Dit gewicht wijzig je bij 1x het recept."));
        return null;
      }
      var keuze = plek ? _keuze(this, plek) : _standaard(this);
      var gelezen = leesGewicht(waarde, getoond, keuze, keuze ? "" : plek ? _rij(this, plek) : "");
      if (!gelezen) {
        if (String(waarde == null ? "" : waarde).trim() === "") return waarde;
        if (window.showToast) {
          window.showToast("error", zin(gettext('"%(invoer)s" is geen gewicht; het gewicht blijft staan.'), {
            invoer: String(waarde).trim()
          }));
        }
        return null;
      }
      if (gelezen.gelezenAls && window.showToast) {
        window.showToast("info", zin(gettext("%(getal)s gelezen als %(gewicht)s"), {
          getal: String(waarde).trim(),
          gewicht: String(waarde).trim() + " " + gelezen.gelezenAls
        }));
      }
      return String(parseFloat(gelezen.gram.toFixed(4)));
    }
  };

  // static/js/sheets/common/search.js
  var COMBINED_SEARCH_URL = "/recipes/api/autocomplete/";
  var searchMixin = {
    /**
     * Start an autocomplete search. Sets the active row (for template
     * dropdown targeting) and debounces the fetch.
     */
    searchIngredients: function(cardId, uid, query) {
      this.activeIngredientCardId = cardId;
      this.activeIngredientUid = uid;
      this.ingredientSearchQuery = query;
      var q = (query || "").trim();
      if (q.length < 1) {
        this.ingredientSearchResults = [];
        return;
      }
      if (this._ingSearchTimeout) clearTimeout(this._ingSearchTimeout);
      var self = this;
      this._ingSearchTimeout = setTimeout(function() {
        self._doIngredientSearch(q);
      }, DEBOUNCE_MS);
    },
    /**
     * Race-guarded fetch that separates ingredients and recipes.
     * The combined endpoint returns both types in one response; we
     * split them so the dropdown can render two sections.
     */
    _doIngredientSearch: async function(query) {
      var counter = (this._ingSearchCounter || 0) + 1;
      this._ingSearchCounter = counter;
      var data = await apiGet(COMBINED_SEARCH_URL + "?q=" + encodeURIComponent(query));
      if (counter !== this._ingSearchCounter) return;
      var ingredients = [];
      var recipes = [];
      if (Array.isArray(data)) {
        for (var i = 0; i < data.length; i++) {
          var item = data[i];
          if (!item || item.is_new) continue;
          if (item.type === "recipe" && item.id) {
            recipes.push(item);
          } else if (item.type === "ingredient" && item.id) {
            ingredients.push(item);
          }
        }
      }
      this.ingredientSearchResults = ingredients;
      this.ingredientSearchRecipes = recipes;
    },
    /** Populate a row from an autocomplete selection and focus amount. */
    selectIngredient: function(cardId, uid, result) {
      if (!result || !result.id) return;
      var card = this.getCardById(cardId);
      if (!card) return;
      var idx = this._ingredientIdx(card, uid);
      if (idx < 0) return;
      var ing = card.ingredients[idx];
      ing.ingredient_id = result.id;
      ing.name = result.name || "";
      ing.category = result.category || "overig";
      ing.allergens = result.allergens || [];
      ing.cost_per_kg = result.cost_per_kg ? parseFloat(result.cost_per_kg) : null;
      ing.is_flour = result.category === "bloem";
      ing.childRef = null;
      this.closeIngredientAutocomplete();
      this.$nextTick(function() {
        var row = document.querySelector(
          '[data-card-id="' + cardId + '"][data-ing-uid="' + uid + '"]'
        );
        if (row) {
          var amountInput = row.querySelector(".ing-amount-input");
          if (amountInput) amountInput.focus();
        }
      });
    },
    /** Close dropdown and reset active-row pointers. */
    closeIngredientAutocomplete: function() {
      this.ingredientSearchResults = [];
      this.ingredientSearchRecipes = [];
      this.ingredientSearchQuery = "";
      this.activeIngredientCardId = null;
      this.activeIngredientUid = null;
    }
  };

  // static/js/sheets/recipe-detail/editing.js
  function _round2(value) {
    return Math.round(value * 100) / 100;
  }
  function flourGramsOfCard(card) {
    var total = 0;
    for (var i = 0; i < card.ingredients.length; i++) {
      var ing = card.ingredients[i];
      if (ing.is_flour && !ing.childRef && !ing.inherited) {
        total += parseFloat(ing.amount_grams) || 0;
      }
    }
    return total;
  }
  function canUsePct(card) {
    return flourGramsOfCard(card) > 0;
  }
  function meelOntbreekt(card) {
    if (canUsePct(card)) return false;
    return (card.ingredients || []).some(function(ing) {
      return !ing.is_flour && !ing.childRef && !ing.inherited && (parseFloat(ing.amount_grams) || 0) > 0;
    });
  }
  function meelCheck(card) {
    if (!canUsePct(card)) return null;
    var sum = 0;
    for (var i = 0; i < card.ingredients.length; i++) {
      var row = card.ingredients[i];
      if (row.is_flour && !row.childRef && !row.inherited) {
        sum += parseFloat(row.percentage) || 0;
      }
    }
    sum = _round2(sum);
    return { ok: Math.abs(sum - 100) < 0.5, sum };
  }
  function createStep() {
    return {
      _uid: nieuweSleutel("step"),
      instruction: "",
      duration_minutes: null,
      temperature: null
    };
  }
  function legeRegel(card) {
    var rijen = card && card.ingredients || [];
    for (var i = 0; i < rijen.length; i++) {
      var r = rijen[i];
      if (r.inherited || r.childRef || r.ingredient_id) continue;
      if (!String(r.name || "").trim()) return r;
    }
    return null;
  }
  var editingMixin = {
    // --- Bereidingsstappen (leven op de hoofddeeg-kaart; payload kan al) ---
    mainSteps: function() {
      var hoofddeeg = this._hoofddeegCard();
      return hoofddeeg ? hoofddeeg.preparation_steps || [] : [];
    },
    addStep: function() {
      var hoofddeeg = this._hoofddeegCard();
      if (!hoofddeeg) return;
      if (!hoofddeeg.preparation_steps) hoofddeeg.preparation_steps = [];
      hoofddeeg.preparation_steps.push(createStep());
      this.markDirty();
    },
    removeStep: function(index) {
      var steps = this.mainSteps();
      if (index < 0 || index >= steps.length) return;
      steps.splice(index, 1);
      this.markDirty();
    },
    setStepField: function(step, field, value) {
      var parsed = parseInt(value, 10);
      step[field] = isNaN(parsed) ? null : parsed;
      this.markDirty();
    },
    dragStartStep: function(index) {
      this._dragStepIndex = index;
    },
    dropOnStep: function(index) {
      var from = this._dragStepIndex;
      this._dragStepIndex = null;
      if (from == null || from === index) return;
      var steps = this.mainSteps();
      var moved = steps.splice(from, 1)[0];
      steps.splice(index, 0, moved);
      this.markDirty();
    },
    // Naam en bereiding rekenen niet: in de lijst gaan ze als kop mee bij opslaan (getypt.js, O2b).
    markDirty: function() {
      if (this._lijstKop && this._lijstKop()) return;
      this.isDirty = true;
    },
    onNameInput: function(card, ing) {
      this.naamGewijzigd(card, ing);
      this.searchIngredients(card.id, ing.uid, ing.name);
    },
    /** Zet de cursor in het naamveld van een regel (na "+ Ingrediënt" of Enter). */
    _focusNaam: function(card, ing) {
      this.$nextTick(function() {
        var rij = document.querySelector('[data-card-id="' + card.id + '"][data-ing-uid="' + ing.uid + '"]');
        var veld = rij && rij.querySelector(".rd-name__in");
        if (veld) veld.focus();
      });
    },
    /**
     * Vóór een nieuwe regel (L5, proef als Ruben 6 dec 2026): de keuzelijst van de vorige
     * regel sluit, en staat er al een lege regel, dan gaat de cursor daarheen (true).
     */
    _naarLegeRegel: function(card) {
      this.closeIngredientAutocomplete();
      var leeg = legeRegel(card);
      if (leeg) this._focusNaam(card, leeg);
      return !!leeg;
    },
    addRowAfter: function(card, ing) {
      var idx = card.ingredients.indexOf(ing);
      var row = createIngredient({});
      row.lastTyped = this.inputMode === "pct" ? "pct" : "gram";
      if (idx < 0) {
        card.ingredients.push(row);
      } else {
        card.ingredients.splice(idx + 1, 0, row);
      }
      this.isDirty = true;
      this._focusNaam(card, row);
    },
    // --- Sleep-volgorde (display_order = array-volgorde in de payload) ---
    dragStartRow: function(card, index) {
      this._dragCardId = card.id;
      this._dragIndex = index;
    },
    dropOnRow: function(card, index) {
      if (this._dragCardId !== card.id || this._dragIndex == null) return;
      var from = this._dragIndex;
      this._dragIndex = null;
      this._dragCardId = null;
      if (from === index) return;
      this._lijstVolgorde(card, from, index);
    }
  };

  // static/js/sheets/recipe-detail/children.js
  function sectionEditMode(card) {
    if (card.type === CARD_TYPES.HOOFDDEEG) return "own";
    if (card.isNested || (card.depth || 0) > 0) return "derived";
    if (card.type === CARD_TYPES.BASISDEEG) return "locked";
    if (!card.linked_recipe_id) return "own";
    if (card._nogNietGeladen) return "locked";
    if ((card.used_in_count || 0) >= 2 && !card._gedeeldBewerkbaar) return "locked";
    return "child";
  }
  var childrenMixin = {
    sectionMode: function(card) {
      return sectionEditMode(card);
    },
    canEditRows: function(card) {
      var mode = sectionEditMode(card);
      return mode === "own" || mode === "child";
    },
    isLocked: function(card) {
      return sectionEditMode(card) === "locked";
    },
    onCompositionInput: function(card, value) {
      var hoofddeeg = this._hoofddeegCard();
      if (!hoofddeeg) return;
      if (card === hoofddeeg && hoofddeeg.source) {
        var gram = parseFloat(leesGetal(String(value == null ? "" : value)));
        if (isNaN(gram) || gram <= 0) {
          this.cards = this.cards.slice();
          return;
        }
        this._lijstBasisdeeg(gram);
        return;
      }
      if (this.isLeegSub(card)) {
        toast("info", this.koppelDichtUitleg(card));
        this.cards = this.cards.slice();
        return;
      }
      this._lijstKoppel(card, value);
    },
    /**
     * Het gewichtveld van een subrecept staat dicht zolang het leeg is: het weegt wat zijn regels
     * wegen, een getypt getal zou verdwijnen (bakkersproef f87a5ff34, 10 dec 2026, oranje 2).
     */
    koppelDicht: function(card) {
      return this.isLeegSub(card);
    },
    /** De uitleg bij het dichte veld; '' als het open is. */
    koppelDichtUitleg: function(card) {
      if (!this.koppelDicht(card)) return "";
      return zin(gettext("%(naam)s weegt wat de regels erin wegen. Typ eerst een regel in %(naam)s."), { naam: card.name || "" });
    },
    /** Een subrecept-kaart zonder één regel met een ingrediënt of subrecept (net aangemaakt). */
    isLeegSub: function(card) {
      if (!card || !card.linked_recipe_id || card._nogNietGeladen) return false;
      if (card === this._hoofddeegCard()) return false;
      return !(card.ingredients || []).some(function(i) {
        return i.ingredient_id || i.childRef;
      });
    },
    /** De koppelregel in het hoofddeeg die naar deze subrecept-kaart wijst. */
    _koppelRijVan: function(card) {
      var hoofddeeg = this._hoofddeegCard();
      if (!hoofddeeg) return null;
      for (var r = 0; r < hoofddeeg.ingredients.length; r++) {
        var rij = hoofddeeg.ingredients[r];
        if (rij.childRef && rij.childRef.cardId === card.id) return rij;
      }
      return null;
    },
    onChildNameInput: function(card, ing) {
      this.onNameInput(card, ing);
    }
  };

  // static/js/sheets/recipe-detail/picker.js
  var SEARCH_URL = "/recipes/api/recipes/";
  var CREATE_URL = "/recipes/api/recipes/create/";
  var LOS_SLEUTEL = "rd-los-subrecept-";
  function _losBewaren(recipeId, waarde) {
    try {
      if (waarde) window.localStorage.setItem(LOS_SLEUTEL + recipeId, JSON.stringify(waarde));
      else window.localStorage.removeItem(LOS_SLEUTEL + recipeId);
    } catch (err) {
    }
  }
  function _losLezen(recipeId) {
    try {
      return JSON.parse(window.localStorage.getItem(LOS_SLEUTEL + recipeId) || "null");
    } catch (err) {
      return null;
    }
  }
  function overlapMetKaarten(detail, cards) {
    var hier = {};
    for (var i = 0; i < cards.length; i++) {
      if (cards[i].linked_recipe_id) hier[cards[i].linked_recipe_id] = cards[i].name || "";
    }
    var onder = [];
    var comps = detail && detail.components || [];
    for (var j = 0; j < comps.length; j++) onder.push(comps[j].child_recipe_id);
    var genest = detail && detail.nested_compositions || [];
    for (var k = 0; k < genest.length; k++) onder.push(genest[k].recipe_id);
    for (var n = 0; n < onder.length; n++) {
      if (onder[n] != null && Object.prototype.hasOwnProperty.call(hier, onder[n])) return hier[onder[n]];
    }
    return null;
  }
  function genesteVanDetail(detail, receptId, naam) {
    var lijst = [];
    (detail && detail.components || []).forEach(function(c) {
      if (!c.child_recipe_id) return;
      lijst.push({
        recipe_id: c.child_recipe_id,
        recipe_name: c.child_recipe_name || "",
        parent_recipe_id: receptId,
        depth: 1,
        via: naam || null,
        prep_time_hours: c.prep_time_hours || null,
        ingredients: c.ingredients || [],
        percentage: c.percentage != null ? c.percentage : null
      });
    });
    (detail && detail.nested_compositions || []).forEach(function(n) {
      lijst.push(Object.assign({}, n, { depth: (n.depth || 0) + 1 }));
    });
    return lijst;
  }
  function kaartenVanSubrecept(cards, card) {
    var weg = {};
    var recepten = {};
    var rij = [card];
    while (rij.length) {
      var k = rij.shift();
      if (!k || weg[k.id]) continue;
      weg[k.id] = true;
      if (k.linked_recipe_id) recepten[k.linked_recipe_id] = true;
      (k.ingredients || []).forEach(function(r) {
        if (r.childRef && r.childRef.cardId) rij.push(cards.filter(function(c) {
          return c.id === r.childRef.cardId;
        })[0]);
      });
      cards.forEach(function(c) {
        if (c.isNested && !weg[c.id] && recepten[c.ouder_recept_id]) rij.push(c);
      });
    }
    return weg;
  }
  var pickerMixin = {
    openSubrecipePicker: function() {
      this.pickerOpen = true;
      this.pickerQuery = "";
      this.pickerResults = [];
      this.pickerNewName = "";
    },
    closeSubrecipePicker: function() {
      this.pickerOpen = false;
    },
    searchSubrecipes: function(query) {
      this.pickerQuery = query;
      var q = (query || "").trim();
      if (this._pickerTimeout) clearTimeout(this._pickerTimeout);
      if (q.length < 1) {
        this.pickerResults = [];
        return;
      }
      var self = this;
      this._pickerTimeout = setTimeout(async function() {
        var data = await apiGet(SEARCH_URL + "?q=" + encodeURIComponent(q));
        var linkedIds = {};
        for (var i = 0; i < self.cards.length; i++) {
          if (self.cards[i].linked_recipe_id) linkedIds[self.cards[i].linked_recipe_id] = true;
        }
        var results = [];
        if (Array.isArray(data)) {
          for (var j = 0; j < data.length; j++) {
            var item = data[j];
            if (!item || !item.id) continue;
            if (item.id === self.recipeId) continue;
            if (linkedIds[item.id]) continue;
            results.push(item);
          }
        }
        self.pickerResults = results;
      }, DEBOUNCE_MS);
    },
    /** Koppel een bestaand recept als voorbereiding; het gewicht volgt, daarna opslaan. */
    chooseSubrecipe: async function(result) {
      if (!result || !result.id) return false;
      var hoofddeeg = this._hoofddeegCard();
      if (!hoofddeeg) return false;
      var detail = null;
      try {
        detail = await apiGet(SEARCH_URL + result.id + "/");
      } catch (err) {
        detail = null;
      }
      var dubbel = overlapMetKaarten(detail, this.cards);
      if (dubbel != null) {
        toast("error", zin(gettext("%(recept)s gebruikt zelf %(sub)s, dat al in dit recept zit. Koppel het niet twee keer."), {
          recept: result.name || "",
          sub: dubbel
        }));
        return false;
      }
      var leeg = !!result.leeg && !!detail && !(detail.ingredients || []).length && !(detail.components || []).length;
      var eigen = (!leeg && detail && detail.ingredients || []).map(function(r, i) {
        return mapApiIngredient(r, i);
      });
      var card = createCard({
        type: CARD_TYPES.VOORBEREIDING,
        name: result.name || "",
        display_order: 60,
        linked_recipe_id: result.id,
        is_linked: true,
        used_in_count: (result.used_in || 0) + 1,
        ingredients: leeg ? [createIngredient({ display_order: 0 })] : eigen,
        // Een bestaand subrecept is nog niet geladen: een regel erin zou bij opslaan zijn
        // inhoud vervangen, dus op slot tot opslaan. Een net aangemaakt, leeg subrecept heeft
        // niets te vervangen: meteen bewerkbaar, zodat de vulling in het subrecept zelf komt
        // en niet in het hoofddeeg (Ruben, 4 dec 2026).
        _nogNietGeladen: !leeg
      });
      this.cards.push(card);
      if (!leeg) buildNestedCardsFromCompositions(card, genesteVanDetail(detail, result.id, result.name), this.cards);
      hoofddeeg.ingredients.push(createIngredient({
        name: result.name || "",
        childRef: { type: "existing", recipeId: result.id, cardId: card.id },
        // Nog geen opgeslagen koppel: alleen een getypt gewicht gaat mee (`nieuw_koppel`, getypt.js).
        _nieuwKoppel: true
      }));
      this.closeSubrecipePicker();
      this.isDirty = true;
      if (leeg && this._lijstKoppel) {
        this._lijstKoppel(card, 0);
        return true;
      }
      toast("info", zin(gettext("Vul het gewicht van %(naam)s in en sla dan op."), { naam: result.name || "" }));
      return true;
    },
    /** Maak een minimaal nieuw recept aan en koppel het meteen. */
    createSubrecipe: async function() {
      var name = (this.pickerNewName || "").trim();
      if (!name) {
        toast("error", gettext("Geef het nieuwe subrecept eerst een naam"));
        return;
      }
      try {
        var result = await apiPost(CREATE_URL, { name, input_mode: this.inputMode, leeg_subrecept: true });
        if (!result.ok || !result.data || !result.data.id) {
          var msg = result.data && result.data.error || gettext("Aanmaken mislukt");
          toast("error", msg);
          return;
        }
        if (this.recipeId) _losBewaren(this.recipeId, { id: result.data.id, naam: name });
        await this.chooseSubrecipe({ id: result.data.id, name, used_in: 0, leeg: true });
      } catch (err) {
        toast("error", zin(gettext("Aanmaken mislukt: %(fout)s"), { fout: err.message }));
      }
    },
    /**
     * Na elk laden: is hier eerder een nieuw subrecept aangemaakt dat niet is opgeslagen, vraag
     * dan wat ermee moet (koppelen, archiveren of laten staan). Opgeslagen = het staat gekoppeld.
     */
    _losSubreceptNaLaden: async function() {
      if (!this.recipeId) return;
      var los = _losLezen(this.recipeId);
      if (!los) return;
      for (var i = 0; i < this.cards.length; i++) {
        if (this.cards[i].linked_recipe_id === los.id) {
          _losBewaren(this.recipeId, null);
          return;
        }
      }
      var detail = null;
      try {
        detail = await apiGet(SEARCH_URL + los.id + "/");
      } catch (err) {
        detail = null;
      }
      if (!detail || !detail.id) {
        _losBewaren(this.recipeId, null);
        return;
      }
      var leeg = !(detail.ingredients || []).length && !(detail.components || []).length && !(detail.used_in || []).length;
      this.losSubrecept = { id: los.id, naam: detail.name || los.naam, leeg };
    },
    losSubreceptKoppelen: async function() {
      var los = this.losSubrecept;
      this.losSubrecept = null;
      _losBewaren(this.recipeId, null);
      if (los) await this.chooseSubrecipe({ id: los.id, name: los.naam, used_in: 0, leeg: los.leeg });
    },
    /** Definitief weg; de server weigert (409) zodra het recept inhoud of gebruik heeft. */
    losSubreceptVerwijderen: async function() {
      var los = this.losSubrecept;
      this.losSubrecept = null;
      _losBewaren(this.recipeId, null);
      if (!los) return;
      var result = await apiPost("/recipes/api/recipes/" + los.id + "/verwijder-leeg/", {});
      if (!result.ok) {
        toast("error", result.data && result.data.error || gettext("Verwijderen mislukt"));
        return;
      }
      toast("success", zin(gettext("\u201C%(naam)s\u201D verwijderd"), { naam: los.naam }));
    },
    losSubreceptLaten: function() {
      this.losSubrecept = null;
      _losBewaren(this.recipeId, null);
    },
    /**
     * Het kruisje op een subrecept (productowner 8 dec 2026, "net zoals in de kassa bij het artikel in het
     * mandje"): alleen een direct subrecept van het hoofddeeg, niet in de bekijkstand, niet het
     * basisdeeg en geen genest subrecept (dat hoort bij zijn eigen recept).
     */
    kanSubreceptWeg: function(card) {
      if (!card || card.type === CARD_TYPES.HOOFDDEEG || card.isNested || card._basisChain) return false;
      if (this.inLeesStand && this.inLeesStand()) return false;
      var hoofddeeg = this._hoofddeegCard();
      return !!hoofddeeg && hoofddeeg.ingredients.some(function(r) {
        return r.childRef && r.childRef.cardId === card.id;
      });
    },
    /** Haal het subrecept uit dit recept: koppelregel, kaart en alles eronder; opslaan bevestigt. */
    subreceptWeg: function(card) {
      if (!this.kanSubreceptWeg(card)) return;
      var weg = kaartenVanSubrecept(this.cards, card);
      this._lijstSubreceptWeg(card, weg);
    }
  };

  // static/js/sheets/recipe-detail/getypt-nieuw.js
  function nieuwMetIngredient(cards, lijst) {
    var nu = {};
    (cards || []).forEach(function(card) {
      (card.ingredients || []).forEach(function(ing) {
        if (ing && ing._nieuwSleutel && !ing.childRef) nu[ing._nieuwSleutel] = ing;
      });
    });
    var zonder = [];
    var weg = {};
    var uit = [];
    (lijst || []).forEach(function(w) {
      var ing = nu[w.sleutel];
      if (!ing || w.veld !== "nieuwe_regel" && w.veld !== "nieuwe_kindregel") return;
      if (!ing.ingredient_id) {
        weg[w.sleutel] = true;
        var naam = String(ing.name || "").trim() || "?";
        if (zonder.indexOf(naam) < 0) zonder.push(naam);
      }
    });
    (lijst || []).forEach(function(w) {
      if (weg[w.sleutel]) return;
      var ing = nu[w.sleutel];
      if (ing && (w.veld === "nieuwe_regel" || w.veld === "nieuwe_kindregel") && w.ingredient !== ing.ingredient_id) {
        w = Object.assign({}, w, { ingredient: ing.ingredient_id });
      }
      uit.push(w);
    });
    return { lijst: uit, zonder };
  }
  function weekwaterNieuw(cards, lijst) {
    var uit = [];
    (cards || []).forEach(function(card) {
      (card.ingredients || []).forEach(function(ing) {
        if (!ing || !ing.is_weekwater || !ing._nieuwSleutel) return;
        var nieuw = (lijst || []).filter(function(w2) {
          return (w2.veld === "nieuwe_regel" || w2.veld === "nieuwe_kindregel") && w2.sleutel === ing._nieuwSleutel;
        })[0];
        if (!nieuw) return;
        var w = { veld: "weekwater", sleutel: ing._nieuwSleutel, waarde: 1, eenheid: "" };
        if (nieuw.kind != null) w.kind = nieuw.kind;
        uit.push(w);
      });
    });
    return uit;
  }
  function getalZonderIngredient(cards) {
    return (cards || []).some(function(card) {
      return (card.ingredients || []).some(function(ing) {
        return !!ing && !!ing._wacht && !ing.ingredient_id && !ing.childRef && !ing.inherited;
      });
    });
  }
  var PRODUCTIEVELDEN = ["per_batch", "batch", "aantal", "productieverlies", "bakverlies"];
  function alleenProductie(wijzigingen) {
    var lijst = wijzigingen || [];
    return lijst.length > 0 && lijst.every(function(w) {
      return PRODUCTIEVELDEN.indexOf(w.veld) >= 0;
    });
  }

  // static/js/sheets/recipe-detail/save.js
  var STRUCTURE_URL = "/recipes/api/recipes/";
  var saveMixin = {
    /**
     * Eén POST naar opslaan/ (R12b): de lijst getypte wijzigingen met de kop, één transactie.
     * true bij succes (toast bij falen).
     */
    _postOpslaan: async function() {
      if (this._meldKoppelZonderGewicht()) return false;
      var body = this._lijstVerzoek(true);
      if (!body) return false;
      if (this.lastDetail && this.lastDetail.updated_at) body.loaded_updated_at = this.lastDetail.updated_at;
      var result = await apiPost(STRUCTURE_URL + this.recipeId + "/opslaan/", body);
      if (!result.ok) {
        toast("error", result.data && result.data.error || gettext("Opslaan mislukt"));
        return false;
      }
      if (result.data && result.data.updated_at && this.lastDetail) {
        this.lastDetail.updated_at = result.data.updated_at;
      }
      return true;
    },
    /**
     * Herladen na opslaan. Een nieuwe regel met een eigen g/kg had nog geen regel-id: die keuze
     * gaat mee naar zijn nieuwe regel-id (eenheid.js), anders volgde hij na opslaan de standaard.
     */
    _herlaadNaOpslaan: async function() {
      var nieuw = this._nieuweEenheden ? this._nieuweEenheden() : null;
      await this.reloadAfterSave();
      if (nieuw) await this._zetNieuweEenheden(nieuw);
    },
    /** Opslaan (harnas en saveStructure). */
    _postStructure: function() {
      return this._postOpslaan();
    },
    /** Opslaan zonder productiewijziging (harnas); met een productiewijziging via saveAll. */
    saveStructure: async function() {
      if (this.isSaving || !this.recipeId) return;
      if (this.controleerNieuweNamen && !await this.controleerNieuweNamen()) return;
      if (this.prodDirty) {
        await this.saveAll();
        return;
      }
      this.isSaving = true;
      try {
        if (await this._postStructure()) {
          toast("success", gettext("Recept opgeslagen!"));
          this.isDirty = false;
          await this._herlaadNaOpslaan();
        }
      } catch (err) {
        if (isTimeoutError(err)) {
          toast("error", gettext("Opslaan timeout - probeer opnieuw"));
        } else {
          toast("error", zin(gettext("Opslaan mislukt: %(fout)s"), { fout: err.message }));
        }
      } finally {
        this.isSaving = false;
      }
    },
    /** Eerste opslag van een nieuw recept: create-endpoint + doorklik. */
    saveNew: async function() {
      if (this.isSaving) return;
      if (!this.recipeName || !this.recipeName.trim()) {
        toast("error", gettext("Geef het recept eerst een naam"));
        return;
      }
      if (this._meldKoppelZonderGewicht()) return;
      if (this.controleerNieuweNamen && !await this.controleerNieuweNamen()) return;
      this.isSaving = true;
      try {
        var payload = this._lijstVerzoek(true);
        if (!payload) return;
        if (!payload.wijzigingen.length || alleenProductie(payload.wijzigingen)) {
          toast("error", gettext("Voeg minstens \xE9\xE9n ingredi\xEBnt of subrecept toe."));
          return;
        }
        var result = await apiPost("/recipes/api/recipes/create/", payload);
        if (result.ok && result.data && result.data.id) {
          if (this._bewaarEenheden) await this._bewaarEenheden(result.data.id);
          toast("success", gettext("Recept aangemaakt!"));
          this.isDirty = false;
          this.prodDirty = false;
          window.location.href = "/recipes/" + result.data.id + "/?aangemaakt=1";
        } else {
          toast("error", result.data && result.data.error || gettext("Aanmaken mislukt"));
        }
      } catch (err) {
        toast("error", zin(gettext("Aanmaken mislukt: %(fout)s"), { fout: err.message }));
      } finally {
        this.isSaving = false;
      }
    },
    /**
     * Eén Opslaan-knop, één verzoek (R12b): alle getypte wijzigingen (recept en productie) en de
     * kop in één transactie; daarna één verse reload. Weigert de server, dan is niets bewaard en
     * blijven beide dirty-vlaggen staan.
     * Zonder recipeId is dit de eerste opslag van een nieuw recept.
     */
    saveAll: async function() {
      if (!this.recipeId) {
        await this.saveNew();
        return;
      }
      if (this.isSaving) return;
      if (!this.isDirty && !this.prodDirty) return;
      if (this._lijstFout) {
        toast("error", this._lijstFout);
        return;
      }
      if (this.controleerNieuweNamen && !await this.controleerNieuweNamen()) return;
      this.isSaving = true;
      try {
        if (!await this._postOpslaan()) return;
        this.isDirty = false;
        this.prodDirty = false;
        toast("success", gettext("Recept opgeslagen!"));
        await this._herlaadNaOpslaan();
      } catch (err) {
        if (isTimeoutError(err)) {
          toast("error", gettext("Opslaan timeout - probeer opnieuw"));
        } else {
          toast("error", zin(gettext("Opslaan mislukt: %(fout)s"), { fout: err.message }));
        }
      } finally {
        this.isSaving = false;
      }
    }
  };

  // static/js/sheets/recipe-detail/batchkop.js
  function _round22(n) {
    return Math.round(n * 100) / 100;
  }
  function leesBatch(invoer) {
    var tekst2 = String(invoer == null ? "" : invoer).toLowerCase();
    var getal2 = parseFloat(leesGetal(tekst2.replace(/[^0-9,.\-]/g, "")));
    if (!(getal2 > 0)) return null;
    var inGram = /\d\s*g/.test(tekst2) && tekst2.indexOf("kg") < 0;
    return _round22(inGram ? getal2 : getal2 * 1e3);
  }
  function kgTekst(gram) {
    var g = parseFloat(gram);
    if (!(g > 0)) return "";
    return (g / 1e3).toFixed(g < 1e4 ? 2 : 1).replace(".", ",");
  }
  var batchkopMixin = {
    /** Het vak batchgewicht per stuk (zijpaneel, R16e): getypt sinds het laden, anders de batch
     * van het rekenblad van de server. */
    batchVeld: function() {
      return this.batchG != null && this.batchG !== "" ? this.batchG : this.rekenbladBatch;
    },
    /** Het batchgewicht in grammen: de batch van het rekenblad van de server (R9a). */
    batchkopGram: function() {
      return this.rekenbladBatch > 0 ? this.rekenbladBatch : null;
    },
    batchKgTekst: function() {
      return kgTekst(this.batchkopGram());
    },
    /**
     * Op slot: een variant op een basisdeeg met eigen regels of een ander koppel. Daar bouwen
     * scherm en productie hun invoer voor de rekenmotor nog verschillend op. Tot de ene
     * rekenbron er is (plan "Recepten: één rekenbron", 5 dec 2026) blijft het hoofddeeg daar
     * op zijn percentages; alleen het basisdeeg mag wel.
     */
    batchOpSlot: function() {
      var hoofddeeg = this._hoofddeegCard ? this._hoofddeegCard() : null;
      if (!hoofddeeg || !hoofddeeg.source) return false;
      return (hoofddeeg.ingredients || []).some(function(rij) {
        return !rij.inherited;
      });
    },
    /**
     * Is het batchveld een invoerveld? Alleen in de wijzigstand: per batch zijn de getypte
     * grammen de batch, en die wijzigen is een receptwijziging.
     */
    batchVeldOpen: function() {
      return !this.batchOpSlot() && !this.inLeesStand();
    },
    /** Het veld is gewijzigd: verwerk de invoer en zet daarna de nette weergave terug. */
    batchVeldGewijzigd: function(veld) {
      var self = this;
      var zetTerug = function() {
        veld.value = self.batchKgTekst();
      };
      var uit = this.onBatchInput(veld.value);
      if (uit && typeof uit.then === "function") uit.then(zetTerug, zetTerug);
      else zetTerug();
    },
    onBatchInput: function(waarde) {
      var gram = leesBatch(waarde);
      if (gram == null || !this.batchInvoer || this.inLeesStand()) {
        this.cards = this.cards.slice();
        return false;
      }
      var hoofddeeg = this._hoofddeegCard();
      if (!hoofddeeg) return false;
      return this._lijstBatch(gram, waarde);
    }
  };

  // static/js/sheets/recipe-detail/versies.js
  var BASE = "/recipes/api/recipes/";
  function proefLijstBody(lijst, bijgewerkt, keuzes, producten) {
    var body = { wijzigingen: lijst.wijzigingen, geladen_bijgewerkt: bijgewerkt };
    if (lijst.kop) body.kop = lijst.kop;
    if (producten && producten.length) body.producten = producten;
    if (keuzes && Object.keys(keuzes).length) body.subrecept_keuzes = keuzes;
    return body;
  }
  function opslaanDoel(state) {
    if (!state.versiesAan || !state.recipeId || state.verseVariant) return "live";
    if (state.openVersie && state.openVersie.status === "proef") return "proef";
    return "nieuw";
  }
  var VELDNAMEN = {
    // De batch (R16g); het stuksgewicht van het recept staat niet meer in de versielijst.
    batch_g: function() {
      return gettext("batch");
    },
    production_loss: function() {
      return gettext("productieverlies");
    },
    bake_loss: function() {
      return gettext("bakverlies");
    },
    default_quantity: function() {
      return gettext("aantal");
    },
    batch_invoer: function() {
      return gettext("per batch");
    },
    name: function() {
      return gettext("naam");
    },
    notes: function() {
      return gettext("notities");
    },
    category_id: function() {
      return gettext("categorie");
    },
    prep_time_hours: function() {
      return gettext("bereidingstijd");
    },
    input_mode: function() {
      return gettext("invoer");
    },
    is_flour: function() {
      return gettext("meel");
    },
    is_weekwater: function() {
      return gettext("weekwater");
    },
    role: function() {
      return gettext("rol");
    },
    is_main_dough_ingredient: function() {
      return gettext("hoofddeeg");
    }
  };
  var EENHEDEN = { production_loss: "%", bake_loss: "%" };
  function _getal(t) {
    if (t === null || t === void 0 || t === "") return "";
    var n = parseFloat(t);
    if (isNaN(n)) return String(t);
    return String(Math.round(n * 100) / 100).replace(".", ",");
  }
  function wijzigingZin(w) {
    if (w.soort === "stappen") return gettext("bereiding gewijzigd");
    if (w.soort === "product") return productZin(w);
    if (w.veld === "aanwezig") {
      if (w.oud === null) return "+ " + w.naam + (w.nieuw ? " " + _getal(w.nieuw) + " " + w.eenheid : "");
      return "\u2212 " + w.naam;
    }
    if (w.veld === "maat") {
      if (w.gram_oud != null && w.gram_nieuw != null) {
        return w.naam + " " + gewichtTekst(w.gram_oud) + " \u2192 " + gewichtTekst(w.gram_nieuw);
      }
      return w.naam + " " + _getal(w.oud) + " \u2192 " + _getal(w.nieuw) + " " + w.eenheid;
    }
    var veld = VELDNAMEN[w.veld] ? VELDNAMEN[w.veld]() : w.veld;
    if (w.veld === "batch_g") return veld + " " + gewichtTekst(parseFloat(w.oud)) + " \u2192 " + gewichtTekst(parseFloat(w.nieuw));
    var wie = w.naam ? w.naam + ": " : "";
    if (typeof w.oud === "boolean" || typeof w.nieuw === "boolean") {
      return wie + veld + " " + (w.nieuw ? gettext("aan") : gettext("uit"));
    }
    if (w.veld === "name" || w.veld === "notes" || w.veld === "category_id") return wie + veld + " " + gettext("gewijzigd");
    var eenheid = EENHEDEN[w.veld] ? " " + EENHEDEN[w.veld] : "";
    function waarde(x) {
      return x === null || x === void 0 ? gettext("standaard") : _getal(x) + eenheid;
    }
    return wie + veld + " " + waarde(w.oud) + " \u2192 " + waarde(w.nieuw);
  }
  function productZin(w) {
    function waarde(x) {
      if (x === null || x === void 0) return gettext("standaard");
      return w.veld === "weight_grams" ? x + " g" : String(x);
    }
    var eind = w.veld === "weight_grams" ? gettext("per stuk") : gettext("per batch");
    return w.naam + " " + waarde(w.oud) + " \u2192 " + waarde(w.nieuw) + " " + eind;
  }
  function datumKort(iso, taal) {
    if (!iso) return "";
    var d = new Date(String(iso).length === 10 ? iso + "T12:00:00" : iso);
    if (isNaN(d.getTime())) return "";
    return d.toLocaleDateString(taal || document.documentElement.lang || "nl", { day: "numeric", month: "short" });
  }
  var VOLGORDE = { proef: 0, gepland: 1, in_gebruik: 2, eerder: 3 };
  function versieStappen(versies, openId) {
    return versies.filter(function(v) {
      return VOLGORDE[v.status] !== void 0;
    }).slice().sort(function(a, b) {
      return VOLGORDE[a.status] - VOLGORDE[b.status] || b.nummer - a.nummer;
    }).map(function(v) {
      var staat = v.status === "in_gebruik" ? "current" : v.status === "eerder" ? "done" : "upcoming";
      return Object.assign({}, v, {
        staat,
        isOpen: v.id === openId,
        datum: datumKort(v.status === "gepland" ? v.ingangsdatum : v.in_gebruik_tot || v.bijgewerkt),
        zinnen: (v.wijzigingen || []).map(wijzigingZin)
      });
    });
  }
  function versieLijstScherm(versies, opties) {
    var o = opties || {};
    var wissel = o.wissel || {};
    var stappen = versieStappen(versies || [], o.openId || null);
    var actiefId = null;
    if (!o.nieuweNaam) {
      for (var i = 0; i < stappen.length; i++) {
        if (stappen[i].isOpen) actiefId = stappen[i].id;
      }
      if (actiefId === null) {
        for (var j = 0; j < stappen.length; j++) {
          if (stappen[j].status === "in_gebruik") actiefId = stappen[j].id;
        }
      }
    }
    var lijst = stappen.map(function(v) {
      var standaardOpen = v.id === actiefId;
      return Object.assign(v, {
        nietOpgeslagen: !!(v.isOpen && v.status === "proef" && o.dirty),
        uitgeklapt: wissel[v.id] ? !standaardOpen : standaardOpen
      });
    });
    if (o.nieuweNaam) {
      lijst.unshift({
        id: "nieuw",
        nummer: null,
        status: "proef",
        naam: o.nieuweNaam,
        staat: "upcoming",
        isOpen: true,
        nieuw: true,
        nietOpgeslagen: true,
        datum: "",
        zinnen: [],
        basis_nummer: o.basisNummer || null,
        uitgeklapt: true
      });
    }
    return lijst;
  }
  var versiesMixin = {
    /** Na elk laden: schakelaar en open versie uit het detail-antwoord overnemen. */
    _versiesNaLaden: function() {
      var d = this.lastDetail || {};
      this.versiesAan = !!d.receptversies_aan;
      this.openVersie = d.versie || null;
      if (!this.isDirty && !this.prodDirty) this.maakGetypt = {};
      if (!this.openVersie) this.openVersieId = null;
      if (!this.versiesAan) return;
      for (var i = 0; i < this.cards.length; i++) {
        this.cards[i]._gedeeldBewerkbaar = true;
      }
      var self = this;
      return Promise.resolve(this.laadVersies()).catch(function() {
      }).then(function() {
        self._binnenkomstNaLaden();
      });
    },
    versieLijst: function() {
      var basis = this.openVersie ? this.openVersie.nummer : this.inGebruikNummer();
      return versieLijstScherm(this.versies || [], {
        openId: this.openVersie ? this.openVersie.id : null,
        nieuweNaam: this.nieuweProefNaam,
        basisNummer: basis,
        dirty: this.isDirty || this.prodDirty,
        wissel: this.versieWissel
      });
    },
    /** Wijzigingen van één versie open- of dichtklappen (één klik). */
    wisselVersie: function(id) {
      var w = Object.assign({}, this.versieWissel);
      if (w[id]) delete w[id];
      else w[id] = true;
      this.versieWissel = w;
    },
    /** Proefbanner: open proef weggooien (niets wordt hard verwijderd). */
    gooiOpenProefWeg: function() {
      var self = this;
      var proef = this.openVersie;
      if (!proef) return;
      confirm({
        title: gettext("Proef weggooien"),
        desc: zin(gettext("Proef \u201C%(naam)s\u201D weggooien? De versie in gebruik blijft zoals hij is."), { naam: proef.naam }),
        confirmText: gettext("Weggooien"),
        danger: true,
        onConfirm: async function() {
          var result = await apiPost(BASE + self.recipeId + "/proeven/" + proef.id + "/weggooien/", {});
          if (!result.ok) {
            toast("error", result.data && result.data.error || gettext("Weggooien mislukt"));
            return;
          }
          self.isDirty = false;
          self.prodDirty = false;
          await self.openVersieInScherm(null);
        }
      });
    },
    /** Proefbanner: in gebruik nemen, met datumkeuze en gevolgen (versie-paneel.js). */
    neemOpenProefInGebruik: function() {
      return this.openDatumVenster(this.openVersie);
    },
    laadVersies: async function() {
      if (!this.versiesAan || !this.recipeId) return;
      var data = await apiGet(BASE + this.recipeId + "/versies/");
      this.versies = data && data.versies || [];
    },
    /** Open een versie of proef in het scherm (null = terug naar de versie in gebruik). */
    openVersieInScherm: function(versieId) {
      var self = this;
      var open = async function() {
        self.openVersieId = versieId || null;
        self.nieuweProefNaam = "";
        self.isDirty = false;
        self.prodDirty = false;
        await self.reloadAfterSave();
      };
      if (!this.isDirty && !this.prodDirty) return open();
      confirm({
        title: gettext("Niet-opgeslagen wijzigingen"),
        desc: gettext("Niet-opgeslagen wijzigingen gaan verloren. Doorgaan?"),
        confirmText: gettext("Doorgaan"),
        danger: true,
        onConfirm: open
      });
      return void 0;
    },
    sluitProef: async function() {
      await this.openVersieInScherm(null);
    },
    saveStructure: async function() {
      if (opslaanDoel(this) === "live") {
        await saveMixin.saveStructure.call(this);
        if (this._naOpslaanVerseVariant) this._naOpslaanVerseVariant();
        return void 0;
      }
      return this.saveAll();
    },
    saveAll: async function() {
      var doel = opslaanDoel(this);
      if (doel === "live") {
        await saveMixin.saveAll.call(this);
        if (this._naOpslaanVerseVariant) this._naOpslaanVerseVariant();
        return void 0;
      }
      if (this.inLeesStand && this.inLeesStand()) return;
      if (this.isSaving || !this.isDirty && !this.prodDirty) return;
      if (this._meldKoppelZonderGewicht && this._meldKoppelZonderGewicht()) return;
      if (this.controleerNieuweNamen && !await this.controleerNieuweNamen()) return;
      if (doel === "nieuw" && this.nieuweProefNaam) {
        this.proefNaam = this.nieuweProefNaam;
        await this.maakProefEnBewaar();
        return;
      }
      if (doel === "nieuw") {
        this.proefNaam = "";
        this.proefNaamOpen = true;
        return;
      }
      await this._bewaarProef({});
    },
    /** Naamvenster bevestigd: maak de proef (op basis van de open versie) en sla de stand erin op. */
    maakProefEnBewaar: async function() {
      var naam = (this.proefNaam || "").trim();
      if (!naam) {
        toast("error", gettext("Geef de proef een naam."));
        return;
      }
      if (this._meldKoppelZonderGewicht && this._meldKoppelZonderGewicht()) return;
      if (this.controleerNieuweNamen && !await this.controleerNieuweNamen()) return;
      if (this._lijstFout) {
        toast("error", this._lijstFout);
        return;
      }
      this.isSaving = true;
      try {
        var body = { naam };
        if (this.openVersie) body.basis_id = this.openVersie.id;
        var result = await apiPost(BASE + this.recipeId + "/proeven/", body);
        if (!result.ok) {
          toast("error", result.data && result.data.error || gettext("Opslaan mislukt"));
          return;
        }
        this.proefNaamOpen = false;
        this.nieuweProefNaam = "";
        this.openVersieId = result.data.id;
        this.openVersie = { id: result.data.id, status: "proef", naam, nummer: result.data.nummer, bijgewerkt: result.data.bijgewerkt };
        if (this._bewaarEenheden) await this._bewaarEenheden();
      } finally {
        this.isSaving = false;
      }
      await this._bewaarProef({});
    },
    /** Keuzevenster bevestigd: opnieuw opslaan met een keuze per gedeeld subrecept. */
    bevestigSubreceptKeuzes: async function() {
      var keuzes = {};
      for (var i = 0; i < this.subreceptKeuzes.length; i++) {
        var k = this.subreceptKeuzes[i];
        if (!k.keuze) {
          toast("error", gettext("Kies per gedeeld subrecept: alleen dit recept of alle recepten."));
          return;
        }
        keuzes[String(k.id)] = k.keuze;
      }
      this.subreceptKeuzeOpen = false;
      await this._bewaarProef(keuzes);
    },
    _bewaarProef: async function(keuzes) {
      if (this._meldKoppelZonderGewicht()) return;
      var producten = this.maakProductenBody ? this.maakProductenBody() : [];
      var lijst = this._lijstVerzoek(true);
      if (!lijst) return;
      if (this._lijstFout) {
        toast("error", this._lijstFout);
        return;
      }
      this.isSaving = true;
      try {
        var body = proefLijstBody(lijst, this.openVersie.bijgewerkt, keuzes, producten);
        var result = await apiPost(BASE + this.recipeId + "/proeven/" + this.openVersie.id + "/opslaan/", body);
        if (!result.ok) {
          var data = result.data || {};
          if (data.code === "subrecept_keuze") {
            this.subreceptKeuzes = (data.subrecepten || []).map(function(s) {
              return { id: s.id, naam: s.naam, gebruikers: s.gebruikers || [], keuze: "" };
            });
            this.subreceptKeuzeOpen = true;
            return;
          }
          toast("error", data.error || gettext("Opslaan mislukt"));
          return;
        }
        this.openVersie.bijgewerkt = result.data.bijgewerkt;
        this.isDirty = false;
        this.prodDirty = false;
        toast("success", zin(gettext("Proef \u201C%(naam)s\u201D opgeslagen"), { naam: this.openVersie.naam }));
        await this.reloadAfterSave();
      } catch (err) {
        if (isTimeoutError(err)) {
          toast("error", gettext("Opslaan timeout - probeer opnieuw"));
        } else {
          toast("error", zin(gettext("Opslaan mislukt: %(fout)s"), { fout: err.message }));
        }
      } finally {
        this.isSaving = false;
      }
    }
  };
  function versieState(state) {
    state.versiesAan = false;
    state.versies = [];
    state.versieWissel = {};
    state.openVersieId = null;
    state.openVersie = null;
    state.proefNaam = "";
    state.proefNaamOpen = false;
    state.subreceptKeuzes = [];
    state.subreceptKeuzeOpen = false;
    return state;
  }

  // static/js/sheets/recipe-detail/maak.js
  var _STANDAARD = { productionLoss: "tenantProductionLoss", bakeLoss: "tenantBakeLoss" };
  function leesStuks(invoer) {
    var tekst2 = String(invoer == null ? "" : invoer).trim();
    if (tekst2 === "") return { leeg: true, stuks: null };
    if (!/^\d+$/.test(tekst2)) return null;
    var n = parseInt(tekst2, 10);
    return n >= 1 ? { leeg: false, stuks: n } : null;
  }
  function leesGram(invoer) {
    var tekst2 = String(invoer == null ? "" : invoer).trim();
    if (!/^\d+$/.test(tekst2)) return null;
    var n = parseInt(tekst2, 10);
    return n >= 1 && n <= 1e5 ? n : null;
  }
  function wasTekst(inGebruik, veld, nu) {
    if (!inGebruik || !(veld in inGebruik)) return "";
    var oud = inGebruik[veld];
    if ((oud == null ? null : oud) === (nu == null ? null : nu)) return "";
    var waarde = oud == null ? gettext("standaard") : veld === "weight_grams" ? oud + " g" : String(oud);
    return zin(gettext("was %(waarde)s in v%(nummer)s"), { waarde, nummer: inGebruik.nummer });
  }
  function gaatInOpTekst(datum, nummer, zinnen) {
    var kop = zin(gettext("Gaat in op %(datum)s (v%(nummer)s)"), { datum, nummer });
    return zinnen && zinnen.length ? kop + ": " + zinnen.join(", ") : kop;
  }
  function productenBody(getypt) {
    return Object.keys(getypt || {}).map(function(id) {
      return Object.assign({ product_id: parseInt(id, 10) }, getypt[id]);
    });
  }
  function kanGewicht(o) {
    return !!o.perBatch && !!o.inProef && !!o.perStuk && (o.stuks === "" || o.stuks == null);
  }
  var KLEIN_STUK = 5;
  function _gram(gram) {
    return gram == null ? "-" : gramTekst(gram) + " g";
  }
  function maakRegels(producten) {
    return (producten || []).map(function(p) {
      return {
        id: p.id,
        naam: p.naam,
        variant: p.variant_van != null,
        stuks: p.stuks,
        stuksEigen: p.stuks_eigen,
        // Per batch zonder eigen aantal naast andere producten: per stuk, zoals het werkvel.
        perStuk: !!p.per_stuk,
        // Per stuk, of zo'n product onder een batch: hoeveel er met dat gewicht uit één batch
        // gaan (van de server, R16b; het scherm rekent het niet).
        uitBatch: p.uit_batch == null ? null : p.uit_batch,
        gewicht: p.gewicht,
        afwegen: p.afwegen,
        gebakken: p.gebakken,
        // Verlies in % waarmee afwegen uit gebakken volgt (van de server, de productowner 9 dec 2026).
        verlies: p.verlies_pct == null ? null : p.verlies_pct,
        klein: p.gebakken != null && p.gebakken < KLEIN_STUK,
        inGebruik: p.in_gebruik || null,
        // De batch geeft een ander gewicht per stuk dan het product: de bakker kiest (10 dec 2026).
        keuze: p.gewicht_keuze || null
      };
    });
  }
  function maakUitleg(o) {
    var regels = (o.regels || []).filter(function(r) {
      return r.stuks > 0 && r.afwegen != null;
    });
    if (!o.perBatch || !o.kg || !regels.length) return null;
    var eerste = regels[0];
    return {
      kop: zin(gettext("E\xE9n batch is %(kg)s kg deeg"), { kg: o.kg }),
      regels: regels.map(function(r, i) {
        var tekst2 = zin(gettext("%(stuks)s x %(naam)s van %(gram)s"), { stuks: r.stuks, naam: r.naam, gram: _gram(r.afwegen) });
        return i === 0 ? tekst2 : gettext("\xF3f") + " " + tekst2;
      }),
      slot: zin(
        gettext("Meer besteld dan er in \xE9\xE9n batch gaan? Dan maakt de productie een batch extra: %(besteld)s x %(naam)s = 2 batches."),
        { besteld: eerste.stuks + 1, naam: eerste.naam }
      ),
      letop: regels.some(function(r) {
        return r.klein;
      }) ? gettext("Let op: een stuk weegt minder dan 5 g. Klopt het aantal stuks?") : ""
    };
  }
  function perStukUitleg() {
    return {
      kop: gettext("Geen vaste hoeveelheid deeg"),
      regels: [gettext("Je maakt zoveel als er besteld is."), gettext("Elk stuk blijft even zwaar.")],
      slot: "",
      letop: ""
    };
  }
  function gewichtenTekst(r) {
    if (r.gebakken == null || r.afwegen == null || r.verlies == null) return _gram(r.gebakken);
    return zin(gettext("verkoop %(verkoop)s \xB7 verlies %(verlies)s \xB7 afwegen %(afwegen)s"), {
      verkoop: _gram(r.gebakken),
      verlies: String(r.verlies).replace(".", ",") + " %",
      afwegen: _gram(r.afwegen)
    });
  }
  function maakStukLijst(regels) {
    return (regels || []).map(function(r) {
      return [r.naam, gewichtenTekst(r)];
    });
  }
  function maakOverzicht(o) {
    var regels = o.regels || [];
    if (!o.perBatch) return [];
    var batch = regels.filter(function(r) {
      return !r.perStuk && r.stuks > 0;
    });
    var los = regels.filter(function(r) {
      return r.perStuk || !(r.stuks > 0);
    });
    var uit = batch.map(function(r, i) {
      var tekst2 = r.verlies == null || r.gebakken == null ? zin(gettext("%(stuks)s x %(naam)s van %(gram)s"), { stuks: r.stuks, naam: r.naam, gram: _gram(r.afwegen) }) : zin(gettext("%(stuks)s x %(naam)s: %(gewichten)s"), { stuks: r.stuks, naam: r.naam, gewichten: gewichtenTekst(r) });
      return i === 0 ? tekst2 : gettext("\xF3f") + " " + tekst2;
    });
    if (uit.length && o.kg) uit[0] = zin(gettext("%(kg)s kg deeg: %(rest)s"), { kg: o.kg, rest: uit[0] });
    if (!o.kg) uit.unshift(gettext("Nog geen deeg per batch ingevuld"));
    los.forEach(function(r) {
      uit.push(zin(gettext("%(naam)s: per stuk, %(gram)s"), { naam: r.naam, gram: gewichtenTekst(r) }));
    });
    return uit;
  }
  var maakMixin = {
    /** De vraag, de kuip en de tabel: alleen bij wijzigen (een proef, of de schakelaar uit). */
    maakWizard: function() {
      return !this.inLeesStand();
    },
    maakOverzicht: function() {
      if (this.maakSoort() !== "producten") return [];
      return maakOverzicht({ perBatch: !!this.batchInvoer, kg: this.batchKgTekst(), regels: this.maakRegels() });
    },
    maakStukLijst: function() {
      if (this.maakSoort() !== "producten" || this.batchInvoer) return [];
      return maakStukLijst(this.maakRegels());
    },
    /**
     * Het blok staat op elk recept, met en zonder rekenblad (besluit 1b), ook op een nieuw, leeg
     * recept: dat begint met dezelfde wizard (productowner 6 dec 2026: "dat kan mooi met diezelfde wizard
     * als eerste en dan maak je recept toch?").
     */
    maakAan: function() {
      return !this.isVoordeegScherm();
    },
    /** Een nieuw recept dat nog niet is opgeslagen: nog geen product, geen versie. */
    maakNieuw: function() {
      return !this.recipeId;
    },
    /**
     * Zonder product: per batch "Eén batch geeft 42 stuks" (de batch van een opgeslagen recept).
     * Per stuk vraagt het blok geen aantal, nieuw of opgeslagen: dat volgt uit het product, deeg /
     * (productgewicht x verlies) (besluit productowner 9 dec, 1a; 5a vervalt). Een nieuw recept per batch
     * ook niet (de stuks per batch horen bij het product), en niet bij een verbruik-artikel.
     */
    maakAantalAan: function() {
      if (this.maakSoort() !== "geenproduct" || this.maakNieuw() || !this.batchInvoer) return false;
      return !(this.isVerbruikBatch && this.isVerbruikBatch());
    },
    _maakProducten: function() {
      return this.rekenbladProducten || [];
    },
    /** 'zitin' (voordeeg), 'producten' of 'geenproduct'. */
    maakSoort: function() {
      if (this.isVoordeegScherm()) return "zitin";
      return this._maakProducten().length ? "producten" : "geenproduct";
    },
    maakRegels: function() {
      return maakRegels(this._maakProducten());
    },
    /** Een open (of nieuwe) proef: de vakken gaan mee met de versie (Opslaan, in gebruik nemen). */
    maakInProef: function() {
      if (!this.versiesAan) return false;
      return !!this.nieuweProefNaam || !!this.openVersie && this.openVersie.status === "proef";
    },
    /** Stuks per product invullen: alleen in een proef (ze gaan mee met de versie). */
    maakStuksOpen: function() {
      return !!this.batchInvoer && this.maakInProef();
    },
    /** Zonder receptversies: de getallen staan op het product; het blok verwijst ernaar. */
    maakNaarProduct: function() {
      return !this.versiesAan && this.maakSoort() === "producten";
    },
    /** Wat er in het vak staat: het getypte getal, anders dat van de proef. */
    maakStuksWaarde: function(regel) {
      var g = (this.maakGetypt || {})[regel.id];
      var stuks = g && "stuks_per_batch" in g ? g.stuks_per_batch : regel.stuksEigen;
      return stuks == null ? "" : stuks;
    },
    maakGewichtWaarde: function(regel) {
      var g = (this.maakGetypt || {})[regel.id];
      var gram = g && "weight_grams" in g ? g.weight_grams : regel.gewicht;
      return gram == null ? "" : gram;
    },
    /** "was 42 in v1": alleen in een proef, naast een getal dat anders is dan in gebruik. */
    maakWas: function(regel, veld) {
      if (!this.maakInProef()) return "";
      var nu = veld === "weight_grams" ? this.maakGewichtWaarde(regel) : this.maakStuksWaarde(regel);
      return wasTekst(regel.inGebruik, veld, nu === "" ? null : nu);
    },
    /** In een proef: een getal onthouden voor Opslaan en het voorbeeld (geen eigen POST). */
    _maakInProef: function(regel, veld, waarde) {
      this._bewaarStap();
      var getypt = Object.assign({}, this.maakGetypt || {});
      getypt[regel.id] = Object.assign({}, getypt[regel.id] || {});
      getypt[regel.id][veld] = waarde;
      if (veld === "stuks_per_batch" && waarde != null) delete getypt[regel.id].weight_grams;
      if (veld !== "gewicht_keuze") delete getypt[regel.id].gewicht_keuze;
      this.maakGetypt = getypt;
      this.prodDirty = true;
      this.triggerCalculate();
      return true;
    },
    /** `producten` voor proef opslaan en het voorbeeld van een proef. */
    maakProductenBody: function() {
      return productenBody(this.maakGetypt);
    },
    /** Bij Bekijken: de geplande versie in één regel ("Gaat in op 9 dec (v3): ..."), of ''. */
    maakGaatInOp: function() {
      var gepland = (this.versies || []).filter(function(v) {
        return v.status === "gepland" && !v.hoort_bij;
      })[0];
      if (!gepland) return "";
      var producten = (gepland.wijzigingen || []).filter(function(w) {
        return w.soort === "product";
      });
      return gaatInOpTekst(datumKort(gepland.ingangsdatum), gepland.nummer, producten.map(wijzigingZin));
    },
    /**
     * Per batch: de bovenste regel zonder eigen stuks is het recept-aantal (default_quantity),
     * waar elk product zonder eigen getal op terugvalt. Die regel schrijft het recept (versie,
     * Opslaan), niet het product; de kaart Productie heeft geen Batchgrootte meer (stap 9).
     */
    maakIsRecept: function(index) {
      if (!this.batchInvoer) return false;
      var regels = this.maakRegels();
      for (var i = 0; i < regels.length; i++) {
        if (regels[i].stuksEigen == null && !regels[i].perStuk) return i === index;
      }
      return false;
    },
    maakReceptAantal: function(veld) {
      var gelezen = leesStuks(veld.value);
      if (!gelezen || gelezen.leeg) {
        veld.value = this.quantity;
        return false;
      }
      if (String(gelezen.stuks) === String(this.quantity)) return false;
      this.onProdInput("quantity", String(gelezen.stuks));
      return true;
    },
    /** Per stuk: het gewicht per product invullen, zelfde regel als de stuks (3a). */
    maakGewichtOpen: function() {
      return !this.batchInvoer && this.maakInProef();
    },
    /** Het verlies in het vak van de wizard: het eigen getal, anders de standaard van de bakkerij. */
    maakVerliesTekst: function(veld) {
      var eigen = this[veld];
      var waarde = eigen == null || String(eigen).trim() === "" ? this[_STANDAARD[veld]] : eigen;
      return String(waarde == null ? 0 : waarde).replace(".", ",");
    },
    /** Staan beide verliezen op de standaard van de bakkerij (geen eigen getal)? */
    maakVerliesStandaard: function() {
      var leeg = function(v) {
        return v == null || String(v).trim() === "";
      };
      return leeg(this.productionLoss) && leeg(this.bakeLoss);
    },
    /**
     * Verlies getypt in de wizard. Gelijk aan de standaard = geen eigen getal: het recept volgt dan
     * ook een latere wijziging van de standaard. De getypte grammen blijven staan (onProdInput).
     */
    maakVerliesGewijzigd: function(veld, invoer) {
      var getal2 = parseFloat(String(invoer.value).replace(",", "."));
      if (isNaN(getal2) || getal2 < 0 || getal2 >= 100) {
        invoer.value = this.maakVerliesTekst(veld);
        return false;
      }
      var standaard = parseFloat(this[_STANDAARD[veld]]) || 0;
      this.onProdInput(veld, getal2 === standaard ? "" : String(getal2));
      invoer.value = this.maakVerliesTekst(veld);
      return true;
    },
    /** Gewicht per stuk gewijzigd in een proef: gaat mee met Opslaan (geen eigen POST). */
    maakGewichtGewijzigd: async function(regel, veld) {
      var gram = leesGram(veld.value);
      var terug = function() {
        veld.value = regel.gewicht == null ? "" : regel.gewicht;
      };
      if (gram == null || !this.maakGewichtOpen()) {
        terug();
        return false;
      }
      if (String(gram) === String(this.maakGewichtWaarde(regel))) return false;
      return this._maakInProef(regel, "weight_grams", gram);
    },
    /** Stuks per batch gewijzigd in een proef: gaat mee met Opslaan (geen eigen POST). */
    maakStuksGewijzigd: async function(regel, veld) {
      var gelezen = leesStuks(veld.value);
      var terug = function() {
        veld.value = regel.stuksEigen == null ? "" : regel.stuksEigen;
      };
      if (!gelezen || !this.maakStuksOpen()) {
        terug();
        return false;
      }
      var nu = this.maakStuksWaarde(regel);
      if ((nu === "" ? null : nu) === gelezen.stuks) return false;
      return this._maakInProef(regel, "stuks_per_batch", gelezen.stuks);
    },
    /** De vraag bij een product waarvan het gewicht niet is wat de batch per stuk geeft. */
    maakKeuzeVraag: function(regel) {
      var k = regel.keuze;
      if (!k) return "";
      return zin(
        gettext("Je batch geeft %(batch)s g per stuk, %(naam)s is %(gewicht)s g. Wat klopt?"),
        { batch: gramTekst(k.batch_gewicht), naam: regel.naam, gewicht: gramTekst(k.gewicht) }
      );
    },
    maakKeuzeBatch: function(regel) {
      return zin(gettext("Het product wordt %(batch)s g"), { batch: gramTekst(regel.keuze.batch_gewicht) });
    },
    maakKeuzeStuk: function(regel) {
      var k = regel.keuze;
      return k.stuks_voorstel ? zin(gettext("Het product blijft %(gewicht)s g, een batch geeft dan %(stuks)s stuks"), { gewicht: gramTekst(k.gewicht), stuks: k.stuks_voorstel }) : zin(gettext("Het product blijft %(gewicht)s g"), { gewicht: gramTekst(k.gewicht) });
    },
    /** Kiezen kan alleen in een proef (het gaat mee met de versie); anders wijs ik de weg. */
    maakKeuzeOpen: function() {
      return this.maakInProef();
    },
    /** 'batch': het gewicht van het product volgt de batch; 'stuk': het product houdt zijn gewicht. */
    maakKiesGewicht: function(regel, keuze) {
      if (!this.maakKeuzeOpen() || !regel.keuze) return false;
      return this._maakInProef(regel, "gewicht_keuze", keuze);
    },
    maakGramTekst: function(gram) {
      return _gram(gram);
    },
    /** Per stuk: het gewicht zoals het in de tabel staat (het getypte getal, anders de proef). */
    maakGewichtTekst: function(regel) {
      var gram = this.maakGewichtWaarde(regel);
      return gram === "" ? _gram(regel.gebakken) : _gram(gram);
    },
    /** De kolom Stuks staat alleen per batch: per stuk is er geen batch (eindproef 9 dec, "4a"). */
    maakStuksKolom: function() {
      return !!this.batchInvoer;
    },
    /** De stuks zoals ze in de tabel staan (de kolom staat alleen per batch, R16i 1a). */
    maakStuksTekst: function(regel, index) {
      if (this.maakIsRecept(index)) return String(this.quantity);
      var stuks = this.maakStuksWaarde(regel);
      if (stuks !== "") return String(stuks);
      if (regel.stuks != null) return String(regel.stuks);
      if (!this.batchInvoer) return "-";
      return regel.uitBatch ? zin(gettext("%(aantal)s uit \xE9\xE9n batch"), { aantal: regel.uitBatch }) : "-";
    },
    /**
     * Onder "106 uit één batch": "per stuk", hetzelfde woord als het overzicht "Wat maak je per
     * keer" (klikproef 11 dec 2026, punt 8). Alleen bij een product dat per stuk rekent onder
     * een recept per batch, zonder getypt aantal; anders leeg.
     */
    maakPerStukTekst: function(regel, index) {
      if (!this.batchInvoer || !regel.perStuk || this.maakIsRecept(index)) return "";
      if (this.maakStuksWaarde(regel) !== "" || regel.stuks != null) return "";
      return gettext("per stuk");
    },
    /** De stuks zijn uitgerekend en niet ingevuld: licht, zoals afwegen en gebakken. */
    maakStuksVolgt: function(regel, index) {
      return !!this.batchInvoer && !this.maakIsRecept(index) && this.maakStuksWaarde(regel) === "" && regel.stuks == null && !!regel.uitBatch;
    },
    /** Zonder verlies is afwegen even zwaar als gebakken; dat zegt de tabel er dan bij. */
    maakGeenVerlies: function(regel) {
      return regel.afwegen != null && regel.gebakken != null && regel.afwegen === regel.gebakken;
    },
    /** Welk getal Wijzigen op deze regel opent. */
    _maakVeld: function(index) {
      if (!this.batchInvoer) return "weight_grams";
      return this.maakIsRecept(index) ? "quantity" : "stuks_per_batch";
    },
    /** De knop Wijzigen: het recept-aantal altijd bij wijzigen, een productgetal alleen in een proef. */
    maakKanWijzigen: function(index) {
      return this._maakVeld(index) === "quantity" || this.maakInProef();
    },
    /**
     * Per batch: een product dat per stuk rekent (geen eigen aantal naast andere producten, of
     * een variant zonder eigen aantal) heeft een eigen gewicht. Dat wijzig je ook in de proef,
     * in hetzelfde venster als de stuks (koude blik 6 dec 2026: het zat anders overal op slot;
     * De productowner 6 dec 2026: één knop Wijzigen, stuks en gewicht in het venster).
     * Niet zodra er in deze proef een eigen aantal voor getypt is: dan volgt het uit het deeg
     * (behalve na keuze b: dan houdt het product zijn gewicht en rekent het per stuk).
     */
    maakKanGewicht: function(regel) {
      var g = (this.maakGetypt || {})[regel.id] || {};
      var getypt = "stuks_per_batch" in g && g.gewicht_keuze !== "stuk" ? g.stuks_per_batch : null;
      return kanGewicht({
        perBatch: !!this.batchInvoer,
        inProef: this.maakInProef(),
        perStuk: regel.perStuk,
        stuks: getypt
      });
    },
    /** "was 20 g in v1" naast het gewicht van zo'n product. */
    maakWasGewicht: function(regel) {
      return this.batchInvoer && regel.perStuk ? this.maakWas(regel, "weight_grams") : "";
    },
    /** Per batch: het gebakken gewicht in de tabel; bij een product per stuk het getypte getal. */
    maakGebakkenTekst: function(regel) {
      return this.maakKanGewicht(regel) ? this.maakGewichtTekst(regel) : _gram(regel.gebakken);
    },
    maakVensterOpen: function(regel, index) {
      if (!this.maakKanWijzigen(index)) return false;
      var veld = this._maakVeld(index);
      var nu = veld === "quantity" ? this.quantity : veld === "weight_grams" ? this.maakGewichtWaarde(regel) : this.maakStuksWaarde(regel);
      var venster = { regel, veld, waarde: nu == null ? "" : String(nu), fout: "" };
      if (veld === "stuks_per_batch" && this.maakKanGewicht(regel)) {
        var gram = this.maakGewichtWaarde(regel);
        venster.veld = "beide";
        venster.gewicht = gram == null ? "" : String(gram);
      }
      this.maakVenster = venster;
      return true;
    },
    maakVensterTitel: function() {
      var v = this.maakVenster;
      if (!v) return "";
      if (v.veld === "beide") return zin(gettext("Let op: je wijzigt %(naam)s"), { naam: v.regel.naam });
      return zin(v.veld === "weight_grams" ? gettext("Let op: je wijzigt het gewicht van %(naam)s") : gettext("Let op: je wijzigt het aantal stuks per batch van %(naam)s"), { naam: v.regel.naam });
    },
    maakVensterIntro: function() {
      var v = this.maakVenster;
      if (!v) return "";
      return v.veld === "weight_grams" ? gettext("Het recept zelf blijft gelijk. Het gewicht van het product verandert in:") : gettext("Daarmee verandert het gewicht per stuk. Dat werkt door in:");
    },
    /** Waar het getal doorwerkt, als lijst. */
    maakVensterGevolgen: function() {
      var v = this.maakVenster;
      if (!v) return [];
      var productie = v.veld === "weight_grams" || v.veld === "beide" && !this.maakVensterGewichtVolgt() ? gettext("de productie: hoeveel deeg er per besteld stuk wordt gemaakt") : gettext("de productie: hoeveel batches er nodig zijn voor de bestellingen");
      return [gettext("de webshop"), gettext("het etiket en de voedingswaarde per stuk"), productie];
    },
    maakVensterLabel: function() {
      var v = this.maakVenster;
      if (!v) return "";
      return v.veld === "weight_grams" ? gettext("Gebakken gewicht in gram") : gettext("Stuks per batch");
    },
    /** Venster met stuks en gewicht: is er een aantal getypt, dan volgt het gewicht uit het deeg. */
    maakVensterGewichtVolgt: function() {
      var v = this.maakVenster;
      return !!v && v.veld === "beide" && String(v.waarde == null ? "" : v.waarde).trim() !== "";
    },
    maakVensterGewichtLabel: function() {
      return gettext("Gebakken gewicht in gram");
    },
    maakVensterStuksHint: function() {
      return this.maakVensterGewichtVolgt() ? gettext("Met een aantal volgt het gewicht uit het deeg.") : gettext("Leeg laten: het product rekent per stuk, met zijn eigen gewicht.");
    },
    /** Wanneer het ingaat: met de versie, of (zonder receptversies) bij opslaan. */
    maakVensterGaatIn: function() {
      return this.maakInProef() ? gettext("Gaat in wanneer deze versie in gebruik gaat, niet eerder.") : gettext("Gaat in wanneer je het recept opslaat.");
    },
    /** Bevestigen: het getal gaat mee met Opslaan, zoals het invulvak dat deed. */
    maakVensterBevestig: function() {
      var v = this.maakVenster;
      if (!v) return false;
      var fout = function(tekst2) {
        v.fout = tekst2;
        return false;
      };
      if (v.veld === "beide") {
        var beide = leesStuks(v.waarde);
        if (!beide) return fout(gettext("Typ een heel aantal stuks."));
        if (!beide.leeg) {
          this._maakInProef(v.regel, "stuks_per_batch", beide.stuks);
        } else {
          var gewicht = leesGram(v.gewicht);
          if (gewicht == null) return fout(gettext("Typ het gewicht in hele grammen."));
          if (String(gewicht) !== String(this.maakGewichtWaarde(v.regel))) this._maakInProef(v.regel, "weight_grams", gewicht);
        }
      } else if (v.veld === "weight_grams") {
        var gram = leesGram(v.waarde);
        if (gram == null) return fout(gettext("Typ het gewicht in hele grammen."));
        if (String(gram) !== String(this.maakGewichtWaarde(v.regel))) this._maakInProef(v.regel, "weight_grams", gram);
      } else {
        var gelezen = leesStuks(v.waarde);
        if (!gelezen || gelezen.leeg && v.veld === "quantity") return fout(gettext("Typ een heel aantal stuks."));
        if (v.veld === "quantity") {
          if (String(gelezen.stuks) !== String(this.quantity)) this.onProdInput("quantity", String(gelezen.stuks));
        } else {
          var nu = this.maakStuksWaarde(v.regel);
          if ((nu === "" ? null : nu) !== gelezen.stuks) this._maakInProef(v.regel, "stuks_per_batch", gelezen.stuks);
        }
      }
      this.maakVenster = null;
      return true;
    },
    maakPerStukUitleg: function() {
      return perStukUitleg();
    },
    /** De uitleg van per batch voor het blokje achter het info-teken, of null. */
    maakUitleg: function() {
      if (this.maakSoort() !== "producten") return null;
      return maakUitleg({ perBatch: !!this.batchInvoer, kg: this.batchKgTekst(), regels: this.maakRegels() });
    },
    /** Stap 1: de keuze. Alleen bij een andere stand dan nu (zelfde pad als de oude knoppen). */
    /** Per batch: het stuksgewicht pas tonen bij meer dan 1 stuk (bij 1 is het de batch). */
    batchStuksTonen: function() {
      return (parseInt(this.quantity, 10) || 0) > 1;
    },
    maakKies: function(perBatch) {
      if (!!this.batchInvoer === perBatch) return;
      this.onProdInput("batchInvoer", perBatch);
    }
  };

  // static/js/sheets/recipe-detail/weergave.js
  var KEUZES_STUK = [1, 10, 20, 50];
  var KEUZES_BATCH = [1, 2, 5, 10];
  var AANTAL_MAX = 9999;
  function leesAantal(invoer) {
    var tekst2 = String(invoer == null ? "" : invoer).trim();
    if (!/^\d+$/.test(tekst2)) return null;
    var n = parseInt(tekst2, 10);
    return n >= 1 && n <= AANTAL_MAX ? n : null;
  }
  function weergaveSom(o) {
    if (!(o.deeg > 0)) return "";
    return zin(gettext("%(gewicht)s deeg"), { gewicht: gewichtTekst(o.deeg) });
  }
  function kostLabel(o) {
    var n = o.aantal >= 1 ? o.aantal : 1;
    if (o.batch) return zin(ngettext("Grondstoffen voor %(n)s batch", "Grondstoffen voor %(n)s batches", n), { n });
    return n === 1 ? gettext("Grondstoffen voor het recept") : zin(gettext("Grondstoffen voor %(n)s keer het recept"), { n });
  }
  function _sleutel(recipeId) {
    return "rd-weergave-" + recipeId;
  }
  var _opgeruimd = {};
  function _ruimOp(recipeId) {
    if (_opgeruimd[recipeId]) return;
    _opgeruimd[recipeId] = true;
    try {
      window.localStorage.removeItem(_sleutel(recipeId));
    } catch (e) {
    }
  }
  var weergaveMixin = {
    /** De keuze staat boven de ingrediënten van elk opgeslagen recept. */
    weergaveAan: function() {
      return !!this.recipeId;
    },
    weergaveKeuzes: function() {
      return this.batchInvoer ? KEUZES_BATCH : KEUZES_STUK;
    },
    /** Het gekozen aantal keer het recept: wat de bakker deze keer koos, anders 1. */
    weergaveN: function() {
      if (!this.weergaveAan()) return 1;
      _ruimOp(this.recipeId);
      return this.weergaveAantal >= 1 ? this.weergaveAantal : 1;
    },
    /** Wat het scherm de server vraagt: {keer: N}; null bij 1x (dan is het scherm het recept). */
    weergaveVraag: function() {
      var n = this.weergaveN();
      return n > 1 ? { keer: n } : null;
    },
    /** Het aantal dat de tabel nu toont: dat van het antwoord van de server, anders 1. */
    weergaveGetoond: function() {
      var w = this.rekenbladWeergave;
      return w ? w.aantal : 1;
    },
    /** Toont de tabel het recept zelf (1x, of geen weergave van de server)? */
    _weergaveGelijk: function() {
      var w = this.rekenbladWeergave;
      return !w || !!w.gelijk;
    },
    /** Het gewicht van een regel zoals de tabel het toont: van de server bij Nx, anders het recept. */
    toonGram: function(ing) {
      if (!ing) return null;
      if (this._weergaveGelijk()) return ing.amount_grams;
      var toon = this._toonOp || {};
      return Object.prototype.hasOwnProperty.call(toon, ing.uid) ? toon[ing.uid] : null;
    },
    /** Een getypt gewicht bij Nx: het veld toont het meteen, en na het antwoord wat de server zegt. */
    toonGetypt: function(ing, gram) {
      if (!ing || this._weergaveGelijk()) return;
      var toon = Object.assign({}, this._toonOp || {});
      toon[ing.uid] = gram;
      this._toonOp = toon;
    },
    /** Het meel zoals het scherm het toont: dat van de server bij Nx. */
    weergaveMeel: function(meel) {
      return this._weergaveGelijk() ? meel : this.rekenbladWeergave.meel;
    },
    weergaveKies: function(aantal) {
      var n = leesAantal(aantal);
      if (n == null) return false;
      this.weergaveAantal = n;
      if (n === 1) {
        this.rekenbladWeergave = null;
        this._toonOp = {};
      } else if (this.calculateResult) {
        this.calculateResult();
      }
      return true;
    },
    /** Het eigen-vak: een ongeldig getal gaat terug naar wat er stond. */
    weergaveEigen: function(veld) {
      var tekst2 = String(veld.value).trim().replace(/x$/i, "").trim();
      if (tekst2 === "") {
        veld.value = this.weergaveEigenTekst();
        return false;
      }
      var gelukt = this.weergaveKies(tekst2);
      veld.value = this.weergaveEigenTekst();
      if (gelukt) return true;
      if (window.showToast) window.showToast("error", gettext("Typ een heel aantal van 1 tot 9999."));
      return false;
    },
    /** Welke knop aan staat: het aantal dat de tabel toont (hoog b), nooit alleen de keuze. */
    weergaveKnopAan: function(aantal) {
      return this.weergaveGetoond() === aantal;
    },
    weergaveIsEigen: function() {
      return this.weergaveKeuzes().indexOf(this.weergaveGetoond()) === -1;
    },
    weergaveEigenWaarde: function() {
      return this.weergaveIsEigen() ? this.weergaveGetoond() : "";
    },
    /** Wat er in het eigen-vakje staat: "35x" zoals de knoppen, of leeg (dan de plaatshouder "...x"). */
    weergaveEigenTekst: function() {
      var aantal = this.weergaveEigenWaarde();
      return aantal === "" ? "" : aantal + "x";
    },
    /** De keuze van deze keer vergeten: terug naar 1x. */
    weergaveLaad: function() {
      this.weergaveAantal = null;
      this.rekenbladWeergave = null;
      this._toonOp = {};
    },
    /** Waar het aantal in telt: "batch(es)" per batch, anders "keer het recept". */
    weergaveEenheid: function() {
      if (this.batchInvoer) return this.weergaveGetoond() === 1 ? gettext("batch") : gettext("batches");
      return gettext("keer het recept");
    },
    /** De kostprijs voor wat de tabel toont: van de server bij Nx, anders die van het recept. */
    weergaveKost: function(batchKost) {
      var w = this._weergaveGelijk() ? null : this.rekenbladWeergave;
      var bedrag = parseFloat(w && w.kostprijs != null ? w.kostprijs : batchKost);
      return isNaN(bedrag) ? null : bedrag;
    },
    weergaveKostLabel: function() {
      return kostLabel({ aantal: this.weergaveGetoond(), batch: !!this.batchInvoer });
    },
    weergaveSomTekst: function() {
      if (!this._weergaveGelijk()) return weergaveSom({ deeg: this.rekenbladWeergave.deeg });
      return weergaveSom({ deeg: this.rekenbladBatch });
    }
  };
  function weergaveState(state) {
    state.weergaveAantal = null;
    state.rekenbladWeergave = null;
    state._toonOp = {};
  }

  // static/js/sheets/recipe-detail/kop.js
  function isVoordeeg(detail) {
    var d = detail || {};
    var recepten = (d.used_in && d.used_in.recipes || []).filter(function(r) {
      return r.rol !== "basisdeeg";
    });
    return recepten.length > 0 && !(d.linked_products || []).length;
  }
  function verliesTekst(factor) {
    return String(Math.round((1 - 1 / factor) * 1e3) / 10).replace(".", ",") + "%";
  }
  function kopGetallen(s) {
    var k = s.rekenbladKop;
    var aantal = parseInt(s.quantity, 10) || 0;
    if (!k || !(k.deeg > 0) || aantal < 1) return null;
    if (s.batchInvoer) {
      return { batch: true, deeg: k.deeg, aantal, naBakken: k.stuk, factor: k.factor };
    }
    if (!s._stuksgewichtIngevuld) return null;
    return {
      batch: false,
      deeg: k.deeg,
      aantal: k.aantal,
      afwegen: k.afwegen,
      naBakken: k.stuk,
      factor: k.factor
    };
  }
  function proefKaderZin(s) {
    var gebakken = zin(gettext("er wordt nog met v%(nummer)s gebakken"), { nummer: s.inGebruik });
    if (s.nieuw) return gettext("nog niet opgeslagen") + " \xB7 " + gebakken;
    if (s.dirty) return gettext("niet opgeslagen wijzigingen") + " \xB7 " + gebakken;
    return gettext("nog niet in gebruik") + " \xB7 " + gebakken;
  }
  var kopMixin = {
    isVoordeegScherm: function() {
      var d = this.lastDetail || {};
      return !!this.versiesAan && !!this.recipeId && !d.batch_invoer && !d.houd_voorraad && isVoordeeg(d);
    },
    /** Geen product en geen aantal (1): het recept is alleen deeg, zonder stuk (typuitleg.js). */
    alleenDeeg: function() {
      if (!this.maakSoort || this.maakSoort() !== "geenproduct") return false;
      return (parseInt(this.quantity, 10) || 1) === 1;
    },
    /** Een gewicht in de eenheid van het recept, zoals het subtotaal (klikproef 9 dec). */
    _gewichtTekst: function(gram) {
      return gewichtTekstIn(gram, this.eenheidStandaard ? this.eenheidStandaard() : "");
    },
    /** Het deeg van één keer het recept, van het rekenblad van de server (R9a); 0 zonder. */
    receptDeeg: function() {
      var k = this.rekenbladKop;
      var deeg = k && k.deeg > 0 ? k.deeg : this.rekenbladBatch;
      return deeg > 0 ? deeg : 0;
    },
    /**
     * De kop onder de titel: alleen het deeg, voor elk recept (besluit productowner 9 dec 2026: "dit gaat
     * toch over recept niet over product"). Afwegen per stuk, na bakken en stuks per batch horen
     * bij het product en het werkvel. Zonder enig gewicht zegt het scherm dat (regel 7).
     */
    kopZin: function() {
      if (!this.recipeId) return "";
      var deeg = this.receptDeeg();
      if (deeg > 0) return zin(gettext("%(gewicht)s deeg"), { gewicht: this._gewichtTekst(deeg) });
      var inOuder = this.voordeegInOuder;
      if (inOuder) {
        return zin(gettext("%(gewicht)s in %(naam)s"), { gewicht: this._gewichtTekst(inOuder.gram), naam: inOuder.naam });
      }
      return this.rekenbladHeeftGewicht === false ? gettext("Nog geen gewicht") : "";
    },
    /**
     * Een voordeeg zonder eigen gewicht (alleen procenten): wat het weegt in het brood (klikproef
     * 9 dec 2026, de productowner "4a": Poolish 126 g in Pain de campagne, apart "Nog geen gewicht"). Het brood
     * waar de bakker vandaan kwam (?van=), anders het enige; het gewicht komt van het rekenblad van
     * dat brood (``koppels``), het scherm rekent niets.
     */
    _laadVoordeegInOuder: function() {
      this.voordeegInOuder = null;
      if (!this.recipeId || this.rekenbladHeeftGewicht !== false || !this.isVoordeegScherm()) return Promise.resolve(null);
      var d = this.lastDetail || {};
      var recepten = (d.used_in && d.used_in.recipes || []).filter(function(r) {
        return r.rol !== "basisdeeg";
      });
      var ouder = this.terugRecept && this.terugRecept() || (recepten.length === 1 ? recepten[0] : null);
      if (!ouder) return Promise.resolve(null);
      var self = this;
      var kind = String(this.recipeId);
      return apiGet("/recipes/api/recipes/" + ouder.id + "/rekenblad/").then(function(blad) {
        var gram = blad && blad.koppels ? parseFloat(blad.koppels[kind]) : NaN;
        if (gram > 0) self.voordeegInOuder = { gram, naam: ouder.name };
        return self.voordeegInOuder;
      }).catch(function() {
        return null;
      });
    },
    _inGebruikVersie: function() {
      return (this.versies || []).filter(function(v) {
        return v.status === "in_gebruik";
      })[0] || null;
    },
    /** Statuspil in bekijkstand: "in gebruik sinds 3 nov · 12 bakdagen". */
    statusSinds: function() {
      var v = this._inGebruikVersie();
      if (!v) return gettext("in gebruik");
      var delen = [];
      if (v.in_gebruik_van) delen.push(zin(gettext("in gebruik sinds %(datum)s"), { datum: datumKort(v.in_gebruik_van) }));
      else delen.push(gettext("in gebruik"));
      if (v.gebakken && v.gebakken.dagen) delen.push(zin(gettext("%(n)s bakdagen"), { n: v.gebakken.dagen }));
      return delen.join(" \xB7 ");
    },
    /** Naam van de proef waar je in werkt (open of nog niet opgeslagen), anders ''. */
    proefInScherm: function() {
      if (this.nieuweProefNaam) return this.nieuweProefNaam;
      return this.openVersie && this.openVersie.status === "proef" ? this.openVersie.naam : "";
    },
    /** Tweede regel in de titel van het proefkader (detail.html). */
    proefKaderStand: function() {
      return proefKaderZin({
        nieuw: !!this.nieuweProefNaam,
        dirty: this.isDirty || this.prodDirty,
        inGebruik: this.inGebruikNummer()
      });
    },
    /** "In gebruik nemen" kan pas als de proef opgeslagen is en er niets meer openstaat. */
    kanInGebruikNemen: function() {
      return !!(this.openVersie && this.openVersie.status === "proef") && !this.nieuweProefNaam && !this.isDirty && !this.prodDirty && !this.isSaving;
    }
  };

  // static/js/sheets/recipe-detail/gevolg.js
  function heleStuks(deeg, perStuk) {
    var d = parseFloat(deeg);
    var p = parseFloat(perStuk);
    if (!(p > 0) || !(d >= 0)) return null;
    return Math.floor(d / p + 0.02);
  }
  function eenDecimaal(n) {
    return String(Math.round(n * 10) / 10).replace(".", ",");
  }
  function meetKaarten(cards, gramVan, hoofddeegId, toonVan, keer) {
    var m = { meel: 0, water: 0, deeg: 0, allergenen: [], regels: {}, meelUit: [], keer: keer > 1 && toonVan ? keer : 1 };
    for (var c = 0; c < (cards || []).length; c++) {
      var card = cards[c];
      var eigen = card.id === hoofddeegId;
      var meelHier = 0;
      for (var r = 0; r < (card.ingredients || []).length; r++) {
        var ing = card.ingredients[r];
        var g = gramVan(card, ing);
        if (eigen && g != null) m.deeg += g;
        if (ing.childRef) {
          if (eigen) m.regels[ing.uid] = { naam: ing.name || "", gram: g, pct: ing.percentage, eigen: true, meel: false, koppel: true };
          continue;
        }
        m.regels[ing.uid] = { naam: ing.name || "", gram: g, pct: ing.percentage, eigen, meel: !!ing.is_flour };
        if (m.keer > 1) m.regels[ing.uid].toon = toonVan(ing);
        var a = ing.allergens || [];
        for (var i = 0; i < a.length; i++) if (m.allergenen.indexOf(a[i]) < 0) m.allergenen.push(a[i]);
        if (g == null) continue;
        if (ing.is_flour) {
          m.meel += g;
          meelHier += g;
        }
        if (ing.category === "vloeistof" && !ing.is_weekwater) m.water += g;
      }
      if (!eigen && meelHier > 0 && card.name) m.meelUit.push(card.name);
    }
    m.hydratatie = m.meel > 0 ? m.water / m.meel * 100 : null;
    return m;
  }
  function allergenenMetRegels(server, cards, namen) {
    var uit = (server || []).map(function(a) {
      return { code: a.code, label: a.label, sources: (a.sources || []).slice() };
    });
    var per = {};
    uit.forEach(function(a) {
      per[a.code] = a;
    });
    (cards || []).forEach(function(card) {
      (card.ingredients || []).forEach(function(ing) {
        if (ing.childRef) return;
        (ing.allergens || []).forEach(function(code) {
          var a = per[code];
          if (!a) {
            a = { code, label: (namen || {})[code] || code, sources: [] };
            per[code] = a;
            uit.push(a);
          }
          if (ing.name && a.sources.indexOf(ing.name) < 0) a.sources.push(ing.name);
        });
      });
    });
    return uit;
  }
  function opsomming(namen) {
    if (namen.length < 2) return namen.join("");
    return zin(gettext("%(begin)s en %(laatste)s"), { begin: namen.slice(0, -1).join(", "), laatste: namen[namen.length - 1] });
  }
  function tekst(regel, stand, f, deel) {
    var toon = stand.keer === f && f > 1 ? regel.toon : null;
    var gram = toon != null ? toon : (regel.gram || 0) * f;
    if (deel === "getal") return gewichtGetal(gram);
    if (deel === "eenheid") return gewichtEenheid(gram);
    return gewichtTekst(gram);
  }
  function regelZinnen(begin, nu, schaal) {
    var f = schaal > 0 ? schaal : 1;
    var zinnen = [];
    var uid;
    for (uid in nu.regels) {
      if (!Object.prototype.hasOwnProperty.call(nu.regels, uid)) continue;
      var n = nu.regels[uid];
      var b = begin.regels[uid];
      if (!b) {
        if (n.naam && n.gram > 0) zinnen.push(zin(gettext("%(naam)s erbij: %(gewicht)s"), { naam: n.naam, gewicht: tekst(n, nu, f) }));
      } else if (b.gram != null && n.gram != null && tekst(b, begin, f) !== tekst(n, nu, f)) {
        zinnen.push(zin(gettext("%(naam)s %(oud)s \u2192 %(nieuw)s"), { naam: n.naam, oud: tekst(b, begin, f), nieuw: tekst(n, nu, f) }));
      }
    }
    for (uid in begin.regels) {
      if (Object.prototype.hasOwnProperty.call(begin.regels, uid) && !nu.regels[uid] && begin.regels[uid].naam) {
        zinnen.push(zin(gettext("%(naam)s weg"), { naam: begin.regels[uid].naam }));
      }
    }
    return zinnen;
  }
  function voordeegMee(begin, nu, schaal) {
    var f = schaal > 0 ? schaal : 1;
    var uit = [];
    if (!begin || !nu) return uit;
    for (var uid in nu.regels) {
      if (!Object.prototype.hasOwnProperty.call(nu.regels, uid)) continue;
      var n = nu.regels[uid];
      var b = begin.regels[uid];
      if (!n.koppel || !b || b.gram == null || n.gram == null) continue;
      var nieuw = tekst(n, nu, f);
      if (tekst(b, begin, f) === nieuw) continue;
      var pct = parseFloat(b.pct);
      var zelfde = tekst(b, begin, f, "eenheid") === tekst(n, nu, f, "eenheid");
      uit.push({
        naam: n.naam,
        pct: pct > 0 ? eenDecimaal(pct) : null,
        // "60 → 59 g": de eenheid één keer als beide in dezelfde eenheid staan.
        oud: zelfde ? tekst(b, begin, f, "getal") : tekst(b, begin, f),
        nieuw
      });
    }
    return uit;
  }
  function bloemInGrammen(begin, nu, getypt) {
    for (var uid in nu.regels) {
      if (!Object.prototype.hasOwnProperty.call(nu.regels, uid)) continue;
      var n = nu.regels[uid];
      var b = begin.regels[uid];
      if (!n.eigen || !n.meel || !getypt || getypt[uid] !== "gram") continue;
      if (b && b.gram != null && n.gram != null && gewichtTekst(b.gram) !== gewichtTekst(n.gram)) return true;
    }
    return false;
  }
  function batchZinnen(b, n, schaal, schaalBegin) {
    var f = schaal > 0 ? schaal : 1;
    var fb = schaalBegin > 0 ? schaalBegin : f;
    var zinnen = [];
    if (!n.batch) {
      var deegOud = gewichtTekst(b.deeg * fb);
      var deegNieuw = gewichtTekst(n.deeg * f);
      if (deegOud === deegNieuw) {
        zinnen.push(zin(gettext("Deeg blijft %(gewicht)s"), { gewicht: deegNieuw }));
        return zinnen;
      }
      zinnen.push(zin(gettext("Deeg %(oud)s \u2192 %(nieuw)s"), { oud: deegOud, nieuw: deegNieuw }));
    } else {
      if (gewichtTekst(b.deeg) === gewichtTekst(n.deeg)) {
        zinnen.push(zin(gettext("Batch blijft %(kg)s kg"), { kg: kgTekst(n.deeg) }));
        return zinnen;
      }
      if (kgTekst(b.deeg) === kgTekst(n.deeg)) {
        zinnen.push(zin(gettext("Batch %(oud)s \u2192 %(nieuw)s"), { oud: gewichtTekst(b.deeg), nieuw: gewichtTekst(n.deeg) }));
      } else {
        zinnen.push(zin(gettext("Batch %(oud)s \u2192 %(nieuw)s kg"), { oud: kgTekst(b.deeg), nieuw: kgTekst(n.deeg) }));
      }
    }
    if (n.batch && n.producten && n.producten.length) {
      zinnen = zinnen.concat(productZinnen(b.producten || [], n.producten));
    } else if (n.batch && n.aantal > 1 && b.stuk != null && n.stuk != null && gramTekst(b.stuk) !== gramTekst(n.stuk)) {
      zinnen.push(zin(gettext("De batch blijft %(aantal)s stuks; een stuk wordt %(oud)s \u2192 %(nieuw)s g."), {
        aantal: n.aantal,
        oud: gramTekst(b.stuk),
        nieuw: gramTekst(n.stuk)
      }));
    } else if (!n.batch && b.stuk > 0 && n.stuk > 0 && gramTekst(b.stuk) !== gramTekst(n.stuk)) {
      zinnen.push(zin(gettext("Het stuk wordt %(oud)s \u2192 %(nieuw)s g."), {
        oud: gramTekst(b.stuk),
        nieuw: gramTekst(n.stuk)
      }));
    } else if (!n.batch && n.stuk > 0 && n.factor > 0) {
      var per = n.stuk * n.factor;
      var stuks = heleStuks(n.deeg, per);
      var was = heleStuks(b.deeg, per);
      if (stuks !== was) {
        zinnen.push(zin(gettext("Dat is %(stuks)s stuks van %(stuk)s g (was %(was)s)."), {
          stuks,
          stuk: gramTekst(n.stuk),
          was
        }));
      }
    }
    return zinnen;
  }
  function productZinnen(voor, nu) {
    var oud = {};
    voor.forEach(function(p) {
      oud[p.id] = p;
    });
    var zinnen = [];
    nu.forEach(function(p) {
      var o = oud[p.id];
      if (!o || !(p.stuks > 0) || !(p.afwegen > 0) || !(o.afwegen > 0)) return;
      var stuksAnders = o.stuks !== p.stuks;
      var afwegenAnders = gramTekst(o.afwegen) !== gramTekst(p.afwegen);
      if (!stuksAnders && !afwegenAnders) return;
      zinnen.push(zin(gettext("%(naam)s: %(stuks)s stuks per batch; afwegen per stuk %(oud)s \u2192 %(nieuw)s g."), {
        naam: p.naam,
        stuks: stuksAnders && o.stuks > 0 ? o.stuks + " \u2192 " + p.stuks : p.stuks,
        oud: gramTekst(o.afwegen),
        nieuw: gramTekst(p.afwegen)
      }));
    });
    return zinnen;
  }
  function lijstGram(w) {
    var g = parseFloat(String(w.waarde).replace(",", "."));
    return w.eenheid === "kg" ? g * 1e3 : g;
  }
  function batchVoorEersteRegel(lijst) {
    var batch = null;
    for (var i = 0; i < (lijst || []).length; i++) {
      var w = lijst[i];
      if (w.veld === "batch") batch = lijstGram(w);
      var regel = !w.kind && (w.veld === "nieuwe_regel" || w.veld === "regel") && (w.eenheid === "g" || w.eenheid === "kg");
      if (!regel || !(lijstGram(w) > 0)) continue;
      var getypt = lijstGram(w);
      if (!(batch > 0) || gramTekst(batch) === gramTekst(getypt)) return null;
      return { sleutel: w.sleutel, getypt, batch };
    }
    return null;
  }
  function batchSprongZin(sprong, naam) {
    var batch = gewichtTekst(sprong.batch);
    return zin(gettext("Je typte de batch (%(batch)s) v\xF3\xF3r de eerste regel. Daarom krijgt %(naam)s de hele batch: %(batch)s in plaats van %(getypt)s. Wat je daarna typt, houdt zijn gewicht en de batch groeit mee."), {
      batch,
      naam: naam || gettext("de eerste regel"),
      getypt: gramTekst(sprong.getypt) + " g"
    });
  }
  function getyptPct(rij) {
    var pct = parseFloat(String(rij.percentage).replace(",", "."));
    return isNaN(pct) ? "pct" : pct;
  }
  function deegZitIn(recepten) {
    var lijst = recepten || [];
    if (!lijst.length) return "";
    return zin(ngettext(
      "Dit deeg zit in %(aantal)s recept (%(namen)s). Daar schuiven de grammen mee; het werkvel ook.",
      "Dit deeg zit in %(aantal)s recepten (%(namen)s). Daar schuiven de grammen mee; het werkvel ook.",
      lijst.length
    ), { aantal: lijst.length, namen: lijst.map(function(r) {
      return r.name;
    }).join(", ") });
  }
  var gevolgMixin = {
    /** Regel boven de opslagknop bij wijzigen: waar dit deeg nog meer in zit (V-gevolg). */
    vGevolgTekst: function() {
      if (!this.recipeId || this.inLeesStand && this.inLeesStand()) return "";
      var d = this.lastDetail || {};
      return deegZitIn(d.used_in && d.used_in.recipes);
    },
    /** Was het recept leeg bij openen (nieuw, of opgeslagen zonder regels en subrecepten)? */
    _leegVel: function() {
      if (!this.recipeId) return true;
      var d = this.lastDetail || {};
      return !(d.ingredients || []).length && !(d.components || []).length;
    },
    /** De naam van de nieuwe regel met tijdelijke sleutel *sleutel*; '' als die er niet is. */
    _naamVanSleutel: function(sleutel) {
      for (var i = 0; i < (this.cards || []).length; i++) {
        var rijen = this.cards[i].ingredients || [];
        for (var j = 0; j < rijen.length; j++) {
          if (rijen[j]._nieuwSleutel === sleutel) return rijen[j].name || "";
        }
      }
      return "";
    },
    _meetStand: function() {
      var self = this;
      var hoofddeeg = this._hoofddeegCard();
      var keer = this.weergaveGetoond ? this.weergaveGetoond() : 1;
      var toonVan = keer > 1 && this.toonGram ? function(ing) {
        return self.toonGram(ing);
      } : null;
      var m = meetKaarten(this.cards, function(card, ing) {
        return self.rowGrams(card, ing);
      }, hoofddeeg ? hoofddeeg.id : null, toonVan, keer);
      var k = kopGetallen(this);
      m.naBakken = k && !k.batch && this._heeftStuksgewicht() ? k.naBakken : null;
      m.batch = !!(k && k.batch);
      var metProduct = !!(k && !k.batch && this.maakSoort && this.maakSoort() === "producten");
      m.stuk = k && !metProduct && (k.batch || this._heeftStuksgewicht()) ? k.naBakken : null;
      m.aantal = k ? k.aantal : null;
      m.producten = m.batch ? (this.rekenbladProducten || []).filter(function(p) {
        return !p.per_stuk && p.stuks > 0;
      }).map(function(p) {
        return { id: p.id, naam: p.naam, stuks: p.stuks, afwegen: parseFloat(p.afwegen) };
      }) : null;
      m.factor = k ? k.factor : null;
      return m;
    },
    /** "Meel totaal 29,762 kg · hydratatie 67%" onder de boom; null zonder meel. */
    meelRegel: function() {
      if (!this.recipeId) return null;
      var m = this._meetStand();
      if (!(m.meel > 0)) return null;
      return {
        // In de eenheid van het recept, zoals het subtotaal (klikproef 9 dec).
        // Bij N keer het recept het meel van de server (weergave.js).
        meel: gewichtTekstIn(this.weergaveMeel ? this.weergaveMeel(m.meel) : m.meel, this.eenheidStandaard ? this.eenheidStandaard() : ""),
        hydratatie: m.hydratatie != null ? eenDecimaal(m.hydratatie) : null,
        uit: opsomming(m.meelUit).toLowerCase()
      };
    },
    /**
     * Hydratatie voor het productieblok en "Over dit recept": zoals het scherm nu staat, gelijk
     * aan de meelregel (testbakkerij R7, B). Zonder meel op het scherm: wat de server rekende.
     */
    hydratatieTekst: function() {
      var m = this.recipeId && this.cards ? this._meetStand() : null;
      if (m && m.meel > 0 && m.hydratatie != null) return eenDecimaal(m.hydratatie);
      var h = this.sideHydration && this.sideHydration();
      var p = h ? parseFloat(h.percentage) : NaN;
      return isNaN(p) ? "" : eenDecimaal(p);
    },
    heeftGevolg: function() {
      return !!this._gevolgBegin && this._historie.length > 0;
    },
    gevolgZinnen: function() {
      if (!this.heeftGevolg()) return [];
      var b = this._gevolgBegin;
      var n = this._meetStand();
      var f = this.weergaveGetoond ? this.weergaveGetoond() : 1;
      var zinnen = regelZinnen(b, n, f);
      var sprong = this._leegVel() ? batchVoorEersteRegel(this._lijst) : null;
      if (sprong) zinnen.unshift(batchSprongZin(sprong, this._naamVanSleutel(sprong.sleutel)));
      zinnen = zinnen.concat(batchZinnen(b, n, f, f));
      if (b.hydratatie != null && n.hydratatie != null && eenDecimaal(b.hydratatie) !== eenDecimaal(n.hydratatie)) {
        zinnen.push(zin(gettext("Hydratatie %(oud)s \u2192 %(nieuw)s%"), { oud: eenDecimaal(b.hydratatie), nieuw: eenDecimaal(n.hydratatie) }));
      }
      return zinnen;
    },
    gevolgLetOp: function() {
      if (!this.heeftGevolg()) return [];
      var b = this._gevolgBegin;
      var n = this._meetStand();
      var letOp = [];
      var erbij = n.allergenen.filter(function(a) {
        return b.allergenen.indexOf(a) < 0;
      });
      if (erbij.length) {
        var namen = this.allergeenNamen || {};
        var naam = function(code) {
          return namen[code] || code;
        };
        var tekst2 = this.versiesAan ? gettext("Allergenen: %(was)s + %(erbij)s. Etiket en webshop krijgen dit pas als je de proef in gebruik neemt.") : gettext("Allergenen: %(was)s + %(erbij)s. Na opslaan gelden ze meteen voor etiket en webshop.");
        letOp.push(zin(tekst2, { was: opsomming(b.allergenen.map(naam)) || "-", erbij: opsomming(erbij.map(naam)) }));
      }
      if (bloemInGrammen(b, n, this._getypt)) {
        letOp.push(gettext("Je wijzigde de bloem in grammen. Daardoor verschuiven alle percentages; de gewichten van de andere regels blijven staan."));
      }
      return letOp;
    }
  };

  // static/js/sheets/recipe-detail/typuitleg.js
  var _veld = null;
  function typStand(o) {
    if (o.perBatch) return "batch";
    return o.metProduct ? "product" : "los";
  }
  function typUitleg(o) {
    var stand = typStand(o);
    if (o.leegVel) return leegVelUitleg(o.soort, stand);
    if (o.soort === "basisdeeg") {
      return {
        titel: gettext("Je wijzigt het basisdeeg"),
        // "Elk subrecept houdt zijn gewicht" alleen als er een subrecept is (poort d21ce270d,
        // oranje 10 dec 2026: een variant zonder subrecept las een regel over iets dat er niet is).
        regels: [
          gettext("Het basisdeeg wordt wat je typt. Je extra's voor dit brood houden hun gewicht."),
          o.metSubrecept ? gettext("Elk subrecept houdt zijn gewicht.") : null,
          gettext("De batch wordt daardoor zwaarder of lichter.")
        ].filter(Boolean)
      };
    }
    if (o.soort === "pct") {
      if (o.variantGroeit && stand !== "batch") {
        return {
          titel: gettext("Je wijzigt een percentage"),
          regels: [
            gettext("Je verandert de verhouding in het recept: dit ingredi\xEBnt krijgt het nieuwe percentage van de bloem."),
            gettext("Het basisdeeg blijft zoals het is; je extra komt erbij of gaat eraf."),
            gettext("Daardoor wordt het stuk zwaarder of lichter."),
            gettext("Voorbeeld: noten van 20 naar 25 procent. Er komen meer noten in, het basisdeeg blijft gelijk en het stuk wordt zwaarder.")
          ]
        };
      }
      var blijft;
      if (stand === "batch") {
        blijft = o.kg ? zin(gettext("De batch blijft %(kg)s kg."), { kg: o.kg }) : gettext("De batch blijft even zwaar.");
      } else if (stand === "product") {
        blijft = gettext("Het totaal deeg blijft gelijk.");
      } else if (o.zonderStuk) {
        blijft = gettext("Het totaal deeg blijft gelijk.");
      } else {
        blijft = o.gram > 0 ? zin(gettext("Het stuk blijft %(gram)s."), { gram: gramTekst(o.gram) + " g" }) : gettext("Het stuk blijft even zwaar.");
      }
      return {
        titel: gettext("Je wijzigt een percentage"),
        regels: [
          gettext("Je verandert de verhouding in het recept: dit ingredi\xEBnt krijgt het nieuwe percentage van de bloem."),
          blijft,
          gettext("Daarom schuiven de andere regels mee: bloem, zout en de rest worden iets lichter of zwaarder. Hun onderlinge verhouding blijft zoals hij was."),
          // Per deegvorm (besluit manager 10 dec, volgt productowner 9 dec VOOR_PO 5): in een
          // procentdeeg staat een subrecept als percentage van het meel en schuift het mee;
          // alleen in een gramdeeg blijft een subrecept in gram staan.
          o.gramdeeg ? gettext("Een subrecept in gram blijft staan, net als een gewicht dat je in deze proef zelf hebt getypt.") : null
        ].concat(o.gramdeeg ? [] : (
          // Na het antwoord van de server de echte getallen per voordeeg; tot dan de algemene zin.
          (o.voordeeg || []).length ? voordeegZinnen(o.voordeeg) : [gettext("Een voordeeg of subrecept schuift mee als percentage van het meel.")]
        )).filter(Boolean).concat([
          gettext("Voorbeeld: water van 70 naar 75 procent. Er komt meer water in, en bloem, zout en gist worden een beetje lichter.")
        ])
      };
    }
    var gevolg = stand === "batch" ? gettext("De batch wordt daardoor zwaarder of lichter.") : stand === "product" ? gettext("Het deeg wordt daardoor zwaarder of lichter; het gewicht van je producten blijft gelijk.") : o.zonderStuk ? gettext("Het deeg wordt daardoor zwaarder of lichter.") : gettext("Het stuk wordt daardoor zwaarder of lichter.");
    return {
      titel: gettext("Je wijzigt een gewicht"),
      regels: [
        // Per deegvorm: in een procentdeeg schuift een voordeeg mee als het meel in gram
        // verandert (bakkersproef 10 dec 2026, 2; besluit 1a); in een gramdeeg blijft alles.
        o.gramdeeg ? gettext("Alleen deze regel verandert; de andere gewichten blijven staan.") : gettext("Alleen deze regel verandert; de andere regels houden hun gewicht. Een voordeeg of subrecept schuift mee met het meel."),
        gevolg,
        gettext("De procenten rekent het scherm opnieuw uit.")
      ]
    };
  }
  function voordeegZinnen(lijst) {
    return (lijst || []).map(function(v) {
      return v.pct ? zin(gettext("%(naam)s schuift mee met de bloem: hij blijft %(pct)s procent van het meel, dus %(oud)s \u2192 %(nieuw)s."), v) : zin(gettext("%(naam)s schuift mee met de bloem: %(oud)s \u2192 %(nieuw)s."), v);
    });
  }
  function leegVelUitleg(soort, stand) {
    var gevolg = stand === "batch" ? gettext("De batch wordt daardoor zwaarder of lichter.") : gettext("Het deeg wordt daardoor zwaarder of lichter.");
    if (soort === "pct") {
      return {
        titel: gettext("Je wijzigt een percentage"),
        regels: [
          gettext("Dit ingredi\xEBnt krijgt het nieuwe percentage van de bloem."),
          stand === "batch" ? gettext("Het meel blijft staan; de batch wordt daardoor zwaarder of lichter.") : gettext("Het meel blijft staan; het deeg wordt daardoor zwaarder of lichter."),
          gettext("Gewichten die je zelf hebt getypt, ook van een voordeeg of subrecept, blijven staan."),
          gettext("Voorbeeld: bloem 1000 g en water van 65 naar 70 procent. Het water wordt 700 g, de bloem blijft 1000 g en het deeg wordt 50 g zwaarder.")
        ]
      };
    }
    return {
      titel: gettext("Je wijzigt een gewicht"),
      regels: [
        gettext("Alleen deze regel verandert; de andere gewichten blijven staan, ook van een voordeeg of subrecept."),
        gevolg,
        gettext("De procenten rekent het scherm opnieuw uit.")
      ]
    };
  }
  function alsGetal(waarde) {
    if (waarde == null || waarde === "") return NaN;
    if (typeof waarde === "number") return waarde;
    var tekst2 = String(waarde).trim().replace(/\s/g, "");
    if (tekst2.indexOf(",") >= 0) tekst2 = tekst2.replace(/\./g, "").replace(",", ".");
    return parseFloat(tekst2);
  }
  function echteWijziging(voor, na, naam) {
    var oud = alsGetal(voor);
    var nieuw = alsGetal(na);
    if (!naam || !(oud > 0) || isNaN(nieuw)) return false;
    return Math.abs(nieuw - oud) > 1e-9;
  }
  var typuitlegMixin = {
    /**
     * Na het wijzigen van een gewicht- of procentvak: de eerste echte wijziging van een bestaand
     * getal opent de melding. Het getal is dan al verwerkt; Begrepen sluit alleen.
     */
    typUitlegNaWijziging: function(soort, voor, na, naam) {
      if (this.typGezien[soort]) return false;
      if (!echteWijziging(voor, na, naam)) return false;
      this.typGezien[soort] = true;
      _veld = null;
      this.typVenster = { soort };
      return true;
    },
    typUitleg: function() {
      if (!this.typVenster) return null;
      return typUitleg({
        soort: this.typVenster.soort,
        perBatch: !!this.batchInvoer,
        metProduct: this.maakSoort ? this.maakSoort() === "producten" : false,
        kg: this.batchKgTekst ? this.batchKgTekst() : "",
        gram: parseFloat(this.finalWeight),
        // Nieuw recept of recept zonder product en aantal: er is geen stuk, alleen deeg.
        zonderStuk: !!(this.maakNieuw && this.maakNieuw() || this.alleenDeeg && this.alleenDeeg()),
        variantGroeit: this.variantGroeitBijPct(),
        // Nog niet opgeslagen: de regel leeg vel van de server (recept_leeg_vel.py).
        leegVel: !!(this.maakNieuw && this.maakNieuw()),
        // De rekenwijze van het laatste rekenblad van de server (rekenblad.js).
        gramdeeg: this.rekenbladRekenwijze === "gram",
        // Heeft de variant naast het basisdeeg een eigen subrecept (bv. rozijnenweek)?
        metSubrecept: this.heeftSubrecept(),
        // Welk voordeeg in gram meeschoof, zoals Gevolg het noemt (na het antwoord van de server).
        voordeeg: this.typVenster.soort === "pct" && this._gevolgBegin && this._meetStand ? voordeegMee(this._gevolgBegin, this._meetStand(), this.weergaveGetoond ? this.weergaveGetoond() : 1) : []
      });
    },
    /** Staat er naast het hoofddeeg een subrecept (een kaart met een gekoppeld recept)? */
    heeftSubrecept: function() {
      var hoofddeeg = this._hoofddeegCard ? this._hoofddeegCard() : null;
      return (this.cards || []).some(function(kaart) {
        return kaart !== hoofddeeg && !!kaart.linked_recipe_id;
      });
    },
    /**
     * Groeit bij een percentage het stuk (variant op slot, per stuk, met een stuksgewicht)? Zo
     * rekent de server het (variantgewicht.py); een nieuw recept rekent anders.
     */
    variantGroeitBijPct: function() {
      if (!this.recipeId || this.batchInvoer || !(parseFloat(this.finalWeight) > 0)) return false;
      var hoofddeeg = this._hoofddeegCard ? this._hoofddeegCard() : null;
      return !!(hoofddeeg && hoofddeeg.source && this.batchOpSlot && this.batchOpSlot());
    },
    /** De soort melding bij het gewichtveld van een kaart: het basisdeeg van een variant of een gewicht. */
    typSoortKoppel: function(card) {
      var hoofddeeg = this._hoofddeegCard ? this._hoofddeegCard() : null;
      return card && card === hoofddeeg && hoofddeeg.source ? "basisdeeg" : "gewicht";
    },
    typBegrepenTekst: function() {
      return gettext("Begrepen");
    },
    /** Sluiten; met *verder* terug in het vak dat de bakker aanklikte. */
    typVensterSluit: function(verder) {
      var veld = _veld;
      _veld = null;
      this.typVenster = null;
      if (verder && veld && this.$nextTick) {
        this.$nextTick(function() {
          veld.focus();
          if (veld.select) veld.select();
        });
      }
    }
  };
  function typuitlegState(state) {
    state.typVenster = null;
    state.typGezien = { gewicht: false, pct: false, basisdeeg: false };
  }

  // static/js/sheets/recipe-detail/aanvullen.js
  var VOORSTEL_URL = "/recipes/api/ingredients/voorstel/?name=";
  function isLosseNaam(ing) {
    if (!ing || !ing.name || !ing.name.trim() || ing.childRef || ing.inherited) return false;
    return !ing.ingredient_id || !!ing._getypt;
  }
  var aanvullenMixin = {
    /** Ingrediënten van dit recept waarvan de allergenen nog niemand bevestigde (hele boom). */
    sideAanvullen: function() {
      return this.lastDetail && this.lastDetail.ingredients_aanvullen || [];
    },
    aanvullenTekst: function() {
      var lijst = this.sideAanvullen();
      var namen = lijst.map(function(i) {
        return i.name;
      }).join(", ");
      if (lijst.length === 1) {
        return zin(gettext("1 ingredi\xEBnt nog aanvullen: %(namen)s"), { namen });
      }
      return zin(gettext("%(aantal)s ingredi\xEBnten nog aanvullen: %(namen)s"), { aantal: lijst.length, namen });
    }
  };
  var nieuwIngredientMixin = {
    /** true = de regel is in orde (bestaand, gekozen of aangemaakt); false = geannuleerd. */
    /**
     * De bakker verlaat het naamveld (Tab, klik elders): het keuzelijstje sluit. Open gelaten
     * ligt het over de knop eronder, en een klik daarop koos stil "Water 2" (bakkersproef 10 dec
     * 2026, punt 5). Een klik in het lijstje zelf telt niet als verlaten (mousedown.prevent). Dan
     * de gewone controle van de naam.
     */
    naamVerlaten: function(card, ing) {
      if (this.activeIngredientUid === ing.uid) this.closeIngredientAutocomplete();
      return this.controleerNieuweNaam(card, ing);
    },
    controleerNieuweNaam: async function(card, ing) {
      if (!isLosseNaam(ing)) return true;
      var naam = ing.name.trim();
      if (ing._naamOk === naam.toLowerCase()) return true;
      if (!window.NieuwIngredientModal) return true;
      var lopend = this._nimLopend;
      if (lopend) {
        var uitslag = await lopend.belofte;
        return lopend.ing === ing ? uitslag : this.controleerNieuweNaam(card, ing);
      }
      var belofte = this._controleerNaam(ing, naam);
      this._nimLopend = { ing, belofte };
      try {
        return await belofte;
      } finally {
        if (this._nimLopend && this._nimLopend.belofte === belofte) this._nimLopend = null;
      }
    },
    /** De eigenlijke controle van één naam (alleen via controleerNieuweNaam, één tegelijk). */
    _controleerNaam: async function(ing, naam) {
      var voorstel = null;
      try {
        voorstel = await apiGet(VOORSTEL_URL + encodeURIComponent(naam));
      } catch (err) {
        voorstel = null;
      }
      if (!voorstel) return true;
      if (voorstel.bestaat) {
        this._koppelRegel(ing, voorstel.bestaat);
        ing._naamOk = naam.toLowerCase();
        return true;
      }
      var gemaakt = await window.NieuwIngredientModal.open({ naam, voorstel });
      if (!gemaakt) return false;
      this._koppelRegel(ing, gemaakt);
      ing._naamOk = gemaakt.name.toLowerCase();
      if (this.naamGewijzigd) this.naamGewijzigd(null, ing);
      else this.markDirty();
      this._focusGram(ing);
      return true;
    },
    /** Zet de cursor in het gramveld van een regel (na het venster "Nieuw ingrediënt"). */
    _focusGram: function(ing) {
      var zet2 = function() {
        var rij = document.querySelector('[data-ing-uid="' + ing.uid + '"]');
        var veld = rij && rij.querySelector(".ing-amount-input");
        if (veld) veld.focus();
      };
      if (this.$nextTick) this.$nextTick(zet2);
      else zet2();
      this._naarGram = ing;
    },
    /**
     * Koppel een regel aan een ingrediënt (id, soort, allergenen, prijs, meel-vlag) zonder de focus
     * te verplaatsen: dit draait ook als de bakker de regel net verlaten heeft.
     */
    _koppelRegel: function(ing, r) {
      ing.ingredient_id = r.id;
      ing.name = r.name || ing.name;
      ing.category = r.category || "overig";
      ing.allergens = r.allergens || [];
      ing.cost_per_kg = r.cost_per_kg ? parseFloat(r.cost_per_kg) : null;
      ing.is_flour = r.category === "bloem";
      ing.childRef = null;
    },
    /** Enter in de naam: eerst de naam afronden, dan pas de volgende regel. */
    naamAfrondenEnVolgende: async function(card, ing) {
      this.closeIngredientAutocomplete();
      this._naarGram = null;
      if (!await this.controleerNieuweNaam(card, ing)) return;
      if (this._naarGram === ing) return;
      this.addRowAny(card, ing);
    },
    /** Vóór opslaan: elke losse naam in het scherm langs; geannuleerd = niet opslaan. */
    controleerNieuweNamen: async function() {
      for (var i = 0; i < this.cards.length; i++) {
        var card = this.cards[i];
        for (var j = 0; j < (card.ingredients || []).length; j++) {
          if (!await this.controleerNieuweNaam(card, card.ingredients[j])) return false;
        }
      }
      return true;
    }
  };

  // static/js/sheets/recipe-detail/eenheid.js
  function regelsleutel(ing) {
    if (!ing) return "";
    if (ing.regel_id != null && ing.regel_id !== "") return String(ing.regel_id);
    return ing.uid != null && ing.uid !== "" ? "nieuw-" + ing.uid : "";
  }
  function eenheidDoel(s, recipeId) {
    if (recipeId || !s.versiesAan) return {};
    var v = s.openVersie;
    if (!v) return null;
    return v.status === "proef" || v.status === "gepland" ? { versie: v.id } : {};
  }
  function proefRegels(regels) {
    var uit = {};
    Object.keys(regels || {}).forEach(function(k) {
      if (/^-?\d+$/.test(k) && k !== "0") uit[k] = regels[k];
    });
    return uit;
  }
  function eenhedenUit(detail) {
    var e = detail && detail.eenheden || null;
    if (!e) return { standaard: detail ? "" : "g", regels: {} };
    var regels = {};
    (detail && detail.components || []).forEach(function(c) {
      Object.assign(regels, c.eenheden && c.eenheden.regels || {});
    });
    return { standaard: e.standaard || "", regels: Object.assign(regels, e.regels || {}) };
  }
  function kindStandaarden(detail) {
    var uit = {};
    (detail && detail.components || []).forEach(function(c) {
      if (c.child_recipe_id != null) uit[c.child_recipe_id] = c.eenheden && c.eenheden.standaard || "";
    });
    return uit;
  }
  function regelsPerRecept(cards, regels, eigen) {
    var uit = {};
    (cards || []).forEach(function(kaart) {
      var recept = kaart.linked_recipe_id || eigen;
      (kaart.ingredients || []).forEach(function(rij) {
        var sleutel = rij.regel_id != null ? String(rij.regel_id) : "";
        if (!/^\d+$/.test(sleutel) || !regels || !regels[sleutel]) return;
        uit[recept] = uit[recept] || {};
        uit[recept][sleutel] = regels[sleutel];
      });
    });
    return uit;
  }
  function metRegel(eenheden, ing, eenheid) {
    var regels = Object.assign({}, eenheden.regels || {});
    var sleutel = regelsleutel(ing);
    if (!sleutel) return eenheden;
    if (eenheid === eenheden.standaard) delete regels[sleutel];
    else regels[sleutel] = eenheid;
    return { standaard: eenheden.standaard || "", regels };
  }
  function _herken(kaart, rij) {
    return { recept: kaart.linked_recipe_id || 0, ingredient: rij.ingredient_id, naam: String(rij.name || "").trim().toLowerCase() };
  }
  function _zelfde(keuze, kaart, rij) {
    if ((kaart.linked_recipe_id || 0) !== keuze.recept) return false;
    if (keuze.ingredient != null) return rij.ingredient_id === keuze.ingredient;
    return String(rij.name || "").trim().toLowerCase() === keuze.naam;
  }
  function nieuweKeuzes(cards, eenheden) {
    var regels = eenheden && eenheden.regels || {};
    var bekend = {};
    var keuzes = [];
    (cards || []).forEach(function(kaart) {
      (kaart.ingredients || []).forEach(function(rij) {
        if (rij.regel_id != null && rij.regel_id !== "") bekend[rij.regel_id] = true;
        else if (regels["nieuw-" + rij.uid]) keuzes.push(Object.assign(_herken(kaart, rij), { eenheid: regels["nieuw-" + rij.uid] }));
      });
    });
    return keuzes.length ? { bekend, keuzes } : null;
  }
  function keuzesOpRegelId(onthouden, cards) {
    var uit = {};
    if (!onthouden) return uit;
    onthouden.keuzes.forEach(function(keuze) {
      (cards || []).some(function(kaart) {
        return (kaart.ingredients || []).some(function(rij) {
          var id = rij.regel_id;
          if (id == null || onthouden.bekend[id] || uit[String(id)] || !_zelfde(keuze, kaart, rij)) return false;
          uit[String(id)] = keuze.eenheid;
          return true;
        });
      });
    });
    return uit;
  }
  var eenheidState = function() {
    return { eenheden: { standaard: "g", regels: {} } };
  };
  var eenheidMixin = {
    eenheidStandaard: function() {
      return this.eenheden && this.eenheden.standaard || "";
    },
    /** De eenheid van een regel: eigen keuze, anders de standaard, anders leeg (automatisch). */
    eenheidVanRij: function(ing) {
      var e = this.eenheden || {};
      var sleutel = regelsleutel(ing);
      return sleutel && (e.regels || {})[sleutel] || e.standaard || "";
    },
    /** Na het laden (common/load.js): de keuze van het recept en van zijn subrecepten. */
    _laadEenheden: function(detail) {
      this.eenheden = eenhedenUit(detail || {});
      this._kindStandaard = kindStandaarden(detail);
      var bekend = { eigen: (detail && detail.eenheden || {}).regels || {} };
      (detail && detail.components || []).forEach(function(c) {
        bekend[c.child_recipe_id] = c.eenheden && c.eenheden.regels || {};
      });
      this._eenheidBekend = bekend;
    },
    /** Het subrecept van de kaart waar *ing* op staat, of null voor een eigen regel. */
    _eenheidRecept: function(ing) {
      var sleutel = regelsleutel(ing);
      var kaart = (this.cards || []).find(function(c) {
        return (c.ingredients || []).some(function(rij) {
          return rij === ing || sleutel && regelsleutel(rij) === sleutel;
        });
      });
      return kaart && kaart.linked_recipe_id || null;
    },
    /** Het knopje naast een gewicht: de regel van g naar kg of terug, bij zijn eigen recept. */
    wisselRijEenheid: function(ing) {
      if (!regelsleutel(ing)) return false;
      var nu = this.eenheidVanRij(ing) || gewichtEenheid(this.toonGram ? this.toonGram(ing) : ing.amount_grams);
      this.eenheden = metRegel(this.eenheden || {}, ing, nu === "kg" ? "g" : "kg");
      var kind = this._eenheidRecept(ing);
      if (kind) this._bewaarKindEenheden(kind);
      else this._bewaarEenheden();
      return true;
    },
    /** De standaard van het recept (wizard, kolomkop); eigen regelkeuzes blijven staan. */
    zetStandaardEenheid: function(eenheid) {
      if (eenheid !== "g" && eenheid !== "kg") return false;
      var regels = {};
      var oud = this.eenheden && this.eenheden.regels || {};
      Object.keys(oud).forEach(function(k) {
        if (oud[k] !== eenheid) regels[k] = oud[k];
      });
      this.eenheden = { standaard: eenheid, regels };
      this._bewaarEenheden();
      return true;
    },
    eenheidKnopTitel: function() {
      return gettext("Wissel tussen gram en kilo");
    },
    /** Voor opslaan: de keuzes van nieuwe regels (zie _herlaadNaOpslaan in save.js). */
    _nieuweEenheden: function() {
      return nieuweKeuzes(this.cards, this.eenheden);
    },
    /** Na herladen: die keuzes op hun nieuwe regel-id, en naar de server. */
    _zetNieuweEenheden: function(onthouden) {
      var regels = keuzesOpRegelId(onthouden, this.cards);
      if (!Object.keys(regels).length) return Promise.resolve(null);
      this.eenheden = {
        standaard: this.eenheidStandaard(),
        regels: Object.assign({}, this.eenheden && this.eenheden.regels || {}, regels)
      };
      return this._bewaarEenheden();
    },
    /** Naar de server; een nieuw recept bewaart zijn keuze na de eerste opslag (save.js). Alleen
     * de eigen regels: die van een subrecept gaan naar dat subrecept (_bewaarKindEenheden). */
    _bewaarEenheden: function(recipeId) {
      var id = recipeId || this.recipeId;
      if (!id) return Promise.resolve(null);
      var doel = eenheidDoel(this, recipeId);
      if (doel === null) return Promise.resolve(null);
      if (doel.versie) {
        return this._postEenheden(id, this.eenheidStandaard(), proefRegels((this.eenheden || {}).regels), "eigen", doel.versie);
      }
      var self = this;
      var per = regelsPerRecept(this.cards, (this.eenheden || {}).regels, id);
      var eigen = this._postEenheden(id, this.eenheidStandaard(), per[id] || {}, "eigen");
      var kinden = recipeId ? [] : Object.keys(per).filter(function(r) {
        return String(r) !== String(id);
      });
      return Promise.all([eigen].concat(kinden.map(function(k) {
        return self._bewaarKindEenheden(k);
      }))).then(function(uit) {
        return uit[0];
      });
    },
    /** De keuze van de regels van subrecept *kind* naar zijn eigen /eenheden/, met zijn standaard. */
    _bewaarKindEenheden: function(kind) {
      var doel = eenheidDoel(this);
      if (doel === null) return Promise.resolve(null);
      if (doel.versie) return this._bewaarEenheden();
      var per = regelsPerRecept(this.cards, (this.eenheden || {}).regels, this.recipeId);
      return this._postEenheden(kind, (this._kindStandaard || {})[kind] || "", per[kind] || {}, kind);
    },
    /** POST /eenheden/ van *recept*. Bij 400 een melding en de keuze van dat recept terug op wat
     * de server kent (*bekend*: 'eigen' of het subrecept-id, uit het laden of het laatste antwoord). */
    _postEenheden: function(recept, standaard, regels, bekend, versie) {
      var self = this;
      var body = versie ? { versie, standaard, regels } : { standaard, regels };
      return apiPost("/recipes/api/recipes/" + recept + "/eenheden/", body).then(function(antwoord) {
        var kent = self._eenheidBekend || (self._eenheidBekend = {});
        if (antwoord && antwoord.ok) {
          kent[bekend] = (antwoord.data && antwoord.data.eenheden || {}).regels || {};
          return antwoord;
        }
        toast("error", antwoord && antwoord.data && antwoord.data.error || gettext("Opslaan mislukt"));
        var over = Object.assign({}, (self.eenheden || {}).regels || {});
        Object.keys(regels).forEach(function(k) {
          delete over[k];
        });
        self.eenheden = { standaard: self.eenheidStandaard(), regels: Object.assign(over, kent[bekend] || {}) };
        return antwoord;
      }).catch(function() {
        return null;
      });
    }
  };

  // static/js/sheets/recipe-detail/printen.js
  function printDatum(datum) {
    var taal = document.documentElement && document.documentElement.lang || "nl";
    try {
      return new Intl.DateTimeFormat(taal, { day: "numeric", month: "long", year: "numeric" }).format(datum);
    } catch (e) {
      return datum.toISOString().slice(0, 10);
    }
  }
  function cssTekst(tekst2) {
    return '"' + String(tekst2 == null ? "" : tekst2).replace(/\\/g, "\\\\").replace(/"/g, '\\"').replace(/\n/g, " ") + '"';
  }
  function paginaStijl(kop) {
    var links = [gettext("Recept"), kop.naam, kop.bakkerij, kop.datum].filter(Boolean).join(" \xB7 ");
    return "@page { @bottom-left { content: " + cssTekst(links) + "; } @bottom-right { content: " + cssTekst(gettext("vel") + " ") + " counter(page) " + cssTekst(" " + gettext("van") + " ") + " counter(pages); } }";
  }
  var KLEUREN = ["accent", "text_accent", "text", "text_light", "border", "border_light"];
  var printenMixin = {
    /** De kop boven het afgedrukte recept. */
    printKop: function(datum) {
      var n = this.weergaveGetoond ? this.weergaveGetoond() : 1;
      var afdruk = this.afdruk || {};
      return {
        naam: this.recipeName || "",
        aantal: n + " " + gettext("keer het recept"),
        datum: printDatum(datum || /* @__PURE__ */ new Date()),
        proef: this.proefInScherm ? this.proefInScherm() : "",
        bakkerij: afdruk.bakkerij || "",
        logo: afdruk.logo || ""
      };
    },
    /** Kleuren van de bakkerij (brandkit, zoals werkvel en pakbon) en de voet per vel. */
    _printStijlZetten: function(kop) {
      var kleuren = this.afdruk && this.afdruk.kleuren || {};
      var root = document.documentElement;
      KLEUREN.forEach(function(naam) {
        if (kleuren[naam]) root.style.setProperty("--rp-" + naam.replace("_", "-"), kleuren[naam]);
      });
      var el = document.getElementById("rp-pagina");
      if (!el) {
        el = document.createElement("style");
        el.id = "rp-pagina";
        document.head.appendChild(el);
      }
      el.textContent = paginaStijl(kop);
    },
    /**
     * Open de ingeklapte blokken, print, en zet ze daarna terug (afterprint). De printkop leest
     * `printen` en `printKopNu` (detail.html).
     */
    receptPrinten: function() {
      var self = this;
      var dicht = (this.cards || []).filter(function(c) {
        return c.collapsed;
      });
      dicht.forEach(function(c) {
        c.collapsed = false;
      });
      this.printKopNu = this.printKop();
      this._printStijlZetten(this.printKopNu);
      this.printen = true;
      this.cards = (this.cards || []).slice();
      var terug = function() {
        window.removeEventListener("afterprint", terug);
        dicht.forEach(function(c) {
          c.collapsed = true;
        });
        self.cards = (self.cards || []).slice();
        self.printen = false;
      };
      window.addEventListener("afterprint", terug);
      return new Promise(function(klaar) {
        setTimeout(function() {
          window.print();
          klaar();
        }, 50);
      });
    }
  };
  var printenState = function(state, config) {
    state.printen = false;
    state.printKopNu = null;
    state.afdruk = config && config.afdruk || null;
  };

  // static/js/sheets/recipe-detail/variantslot.js
  var variantslotMixin = {
    /** Is dit een eigen losse regel in het hoofddeeg van een variant op slot? */
    eigenRegelOpSlot: function(card, ing) {
      if (!ing || ing.inherited || ing.childRef) return false;
      return card === this._hoofddeegCard() && this.batchOpSlot();
    },
    /**
     * Het gramveld van een eigen regel is open: de server laat het basisdeeg staan en de batch
     * groeit met het verschil (calc/pas_toe/variant.py, zet_regel). Rozijnen 250 g in een variant
     * moet echt meetellen (productowner 11 dec 2026, "1 ok" = a); tot dan nam het gramvak niets aan.
     * Dicht alleen op een nieuwe regel zonder ingrediënt (productowner 10 dec 2026, "4a").
     */
    gramOpSlot: function(card, ing) {
      return this.wachtOpIngredient(card, ing);
    },
    /** Het hoofddeeg van een variant: het gedeelde basisdeeg met de eigen regels van dit brood. */
    isVariantDeeg: function(card) {
      return !!card && card.type === CARD_TYPES.HOOFDDEEG && !!card._basisChain;
    },
    /**
     * Het blok "Extra voor dit brood" (productowner 11 dec 2026, "1 ok" = a): de eigen losse regels van een
     * variant en de knoppen om er een toe te voegen, naast het gedeelde deeg. Een lijst met het
     * hoofddeeg (de regels staan in zijn kaart), of leeg voor een gewoon recept.
     */
    variantExtraBlok: function() {
      var hoofddeeg = this._hoofddeegCard ? this._hoofddeegCard() : null;
      return this.isVariantDeeg(hoofddeeg) ? [hoofddeeg] : [];
    },
    /**
     * Het procentveld van zo'n regel is open, behalve op een meelregel (die is het anker) en op een
     * nieuwe regel zonder ingrediënt (productowner 10 dec 2026, "4a").
     */
    pctOpSlot: function(card, ing) {
      return this.eigenRegelOpSlot(card, ing) && !ing.is_flour && !this.wachtOpIngredient(card, ing);
    },
    /**
     * Een nieuwe regel zonder gekozen ingrediënt in een variant op slot: gram en % zijn dicht tot er
     * een ingrediënt is, met de hint "Kies eerst een ingrediënt" (productowner 10 dec 2026, "4a"). Een
     * getypt % wachtte daar stil en het gramvak nam niets aan (recepten-oranje 10 dec, punt 4).
     */
    wachtOpIngredient: function(card, ing) {
      return this.eigenRegelOpSlot(card, ing) && !ing.ingredient_id && ing.regel_id == null;
    },
    /** De eerste regel van *card* die op een ingrediënt wacht, of null. */
    legeRegelOpSlot: function(card) {
      var self = this;
      return (card && card.ingredients || []).filter(function(ing) {
        return self.wachtOpIngredient(card, ing);
      })[0] || null;
    },
    /**
     * Vóór opslaan: een regel zonder ingrediënt in een variant op slot verdween stil (proef
     * opgeslagen, regel weg). Nu een melding en niet opslaan. true = gemeld.
     */
    _meldLegeRegelOpSlot: function() {
      var self = this;
      var leeg = (this.cards || []).some(function(card) {
        return !!self.legeRegelOpSlot(card);
      });
      if (!leeg) return false;
      toast("error", gettext("Kies eerst een ingredi\xEBnt voor de nieuwe regel, of haal de regel weg."));
      return true;
    },
    _ververs: function() {
      this.cards = this.cards.slice();
    },
    /**
     * Kan dit recept niet naar per batch? Dan weigeren met een melding en de keuze terugzetten,
     * vóór er iets wordt vastgelegd of opgeslagen (de server weigert pas na de structuuropslag).
     * - Een variant op een basisdeeg: het basisdeeg heeft geen gewicht.
     * - Een subrecept zonder hoeveelheid: de server eist bij per batch een gewicht op elk onderdeel.
     * Geeft true als er geweigerd is.
     */
    weigerPerBatch: function() {
      var hoofddeeg = this._hoofddeegCard();
      if (!hoofddeeg) return false;
      var getypt = this._getypt || {};
      var leeg = hoofddeeg.ingredients.some(function(rij) {
        return rij.childRef && rij.koppelLeeg && !getypt[rij.uid];
      });
      if (!hoofddeeg.source && !leeg) return false;
      this.batchInvoer = false;
      var tekst2 = hoofddeeg.source ? gettext("Een variant op een basisdeeg kan niet per batch.") : gettext("Geef eerst elk subrecept een gewicht; dan kan dit recept per batch.");
      if (window.showToast) window.showToast("info", tekst2);
      this._ververs();
      return true;
    }
  };

  // static/js/sheets/recipe-detail/actions.js
  var actionsMixin = {
    isDuplicating: false,
    duplicateRecipe: async function() {
      if (!this.recipeId || this.isDuplicating) return;
      this.isDuplicating = true;
      try {
        var result = await apiPost(
          "/recipes/api/recipes/" + this.recipeId + "/duplicate/",
          {}
        );
        if (result.ok && result.data && result.data.redirect_url) {
          toast("success", zin(gettext("\u201C%(naam)s\u201D aangemaakt"), { naam: result.data.name }));
          this._navigate(result.data.redirect_url);
        } else {
          var msg = result.data && result.data.error || gettext("Dupliceren mislukt");
          toast("error", msg);
        }
      } catch (err) {
        toast("error", zin(gettext("Dupliceren mislukt: %(fout)s"), { fout: err.message }));
      } finally {
        this.isDuplicating = false;
      }
    },
    confirmArchiveRecipe: function() {
      if (!this.recipeId) return;
      var self = this;
      confirm({
        title: gettext("Recept archiveren"),
        desc: zin(gettext("Weet je zeker dat je \u201C%(naam)s\u201D wilt archiveren?"), { naam: this.recipeName }),
        confirmText: gettext("Archiveren"),
        danger: true,
        onConfirm: function() {
          self._archiveRecipe();
        }
      });
    },
    _archiveRecipe: async function() {
      try {
        var result = await apiPost(
          "/recipes/api/recipes/" + this.recipeId + "/archive/",
          {}
        );
        if (result.ok) {
          this.isDirty = false;
          this.prodDirty = false;
          toast("success", zin(gettext("\u201C%(naam)s\u201D gearchiveerd"), { naam: this.recipeName }));
          this._navigate("/recipes/");
        } else {
          var msg = result.data && result.data.error || gettext("Archiveren mislukt");
          toast("error", msg);
        }
      } catch (err) {
        toast("error", zin(gettext("Archiveren mislukt: %(fout)s"), { fout: err.message }));
      }
    },
    /** Los uitgebroken zodat de browser-unit-tests navigatie kunnen stubben. */
    _navigate: function(url) {
      window.location.href = url;
    }
  };

  // static/js/sheets/recipe-detail/binnenkomst.js
  function isLeesStand(state) {
    if (!state.versiesAan || !state.recipeId) return false;
    if (state.verseVariant) return false;
    if (state.nieuweProefNaam) return false;
    return !(state.openVersie && state.openVersie.status === "proef");
  }
  function verseVariantInUrl() {
    try {
      return new URLSearchParams(window.location.search).get("variant") === "nieuw";
    } catch (e) {
      return false;
    }
  }
  function netAangemaaktInUrl() {
    try {
      return new URLSearchParams(window.location.search).get("aangemaakt") === "1";
    } catch (e) {
      return false;
    }
  }
  function _urlOpruimen() {
    try {
      window.history.replaceState(null, "", window.location.pathname);
    } catch (e) {
    }
  }
  function isOngebruikt(versies, detail) {
    var d = detail || {};
    if ((versies || []).length) return false;
    if ((d.linked_products || []).length) return false;
    return !(d.used_in && d.used_in.recipes || []).length;
  }
  function openProeven(versies) {
    return (versies || []).filter(function(v) {
      return v.status === "proef";
    }).slice().sort(function(a, b) {
      return b.nummer - a.nummer;
    });
  }
  var binnenkomstMixin = {
    inLeesStand: function() {
      return isLeesStand(this);
    },
    inGebruikNummer: function() {
      var v = (this.versies || []).filter(function(x) {
        return x.status === "in_gebruik";
      })[0];
      return v ? v.nummer : 1;
    },
    versieDatumKort: function(iso) {
      return datumKort(iso);
    },
    proevenOmVerderTeGaan: function() {
      return openProeven(this.versies);
    },
    /** Na het eerste laden: alleen de binnenkomst-parameters afhandelen; geen venster. */
    _binnenkomstNaLaden: function() {
      if (this._binnenkomstGedaan) return;
      this._binnenkomstGedaan = true;
      if (verseVariantInUrl() && isOngebruikt(this.versies, this.lastDetail)) {
        this._startVerseVariant();
        return;
      }
      if (netAangemaaktInUrl()) {
        _urlOpruimen();
        return;
      }
      if (verseVariantInUrl()) _urlOpruimen();
    },
    /**
     * Net gemaakt met "Variant maken" (besluit productowner 7 dec 2026): geen venster, de naam staat
     * geselecteerd en de bakker voert alleen zijn extra's in. Het eerste opslaan gaat op het recept
     * zelf (er gebruikt het nog niemand), daarna is het een gewoon recept met versies.
     */
    /**
     * Na het eerste geslaagde opslaan van een verse variant: de pagina opnieuw openen, zodat de kop
     * de nieuwe naam toont en het recept verder gewoon met versies werkt.
     */
    _naOpslaanVerseVariant: function() {
      if (!this.verseVariant || this.isDirty || this.prodDirty) return;
      this.verseVariant = false;
      window.location.replace(window.location.pathname);
    },
    _startVerseVariant: function() {
      this.verseVariant = true;
      _urlOpruimen();
      setTimeout(function() {
        var veld = document.querySelector("[data-receptnaam]");
        if (veld) {
          veld.focus();
          if (veld.select) veld.select();
        }
      }, 0);
    },
    /** Kop-knop Wijzigen: hetzelfde venster, opnieuw. */
    wijzigen: function() {
      this.binnenkomstNaam = "";
      this.binnenkomstOpen = true;
    },
    kiesBekijken: function() {
      this.binnenkomstOpen = false;
    },
    kiesNieuweProef: function() {
      var naam = (this.binnenkomstNaam || "").trim();
      if (!naam) {
        toast("error", gettext("Geef de proef een naam."));
        return;
      }
      this.nieuweProefNaam = naam;
      this.binnenkomstOpen = false;
    },
    kiesProef: async function(versieId) {
      this.binnenkomstOpen = false;
      await this.openVersieInScherm(versieId);
    },
    /** Kop-knop Stoppen: met niet-opgeslagen wijzigingen eerst vragen. */
    stoppen: async function() {
      if (this.isDirty || this.prodDirty) {
        this.stopVraagOpen = true;
        return;
      }
      await this._stopNu();
    },
    /** Terug naar de versie in gebruik, alleen-lezen; wijzigingen gaan weg. */
    _stopNu: async function() {
      this.stopVraagOpen = false;
      this.nieuweProefNaam = "";
      this.isDirty = false;
      this.prodDirty = false;
      await this.openVersieInScherm(null);
    },
    stopVerderWijzigen: function() {
      this.stopVraagOpen = false;
    },
    stopOpslaan: async function() {
      this.stopVraagOpen = false;
      await this.saveAll();
      if (!this.isDirty && !this.prodDirty) await this._stopNu();
    }
  };
  function binnenkomstState(state) {
    state.binnenkomstOpen = false;
    state.binnenkomstNaam = "";
    state.nieuweProefNaam = "";
    state.stopVraagOpen = false;
    state._binnenkomstGedaan = false;
    state.verseVariant = false;
    return state;
  }

  // static/js/sheets/recipe-detail/over.js
  var overMixin = {
    /**
     * Feiten als [label, waarde]-paren: het deeg en het verlies van het recept, hydratatie en
     * voorraad. Geen afwegen per stuk, na bakken of stuks per batch (besluit productowner 9 dec 2026: het
     * receptscherm gaat alleen over het recept); een voordeeg zonder verlies (dat hoort bij het brood).
     */
    overFeiten: function() {
      var feiten = [];
      var deeg = this.receptDeeg();
      if (deeg > 0) feiten.push([gettext("Deeg"), gramTekst(deeg) + " g"]);
      var k = this.rekenbladKop;
      if (deeg > 0 && k && k.factor && !this.isVoordeegScherm()) {
        var leeg = function(v) {
          return v == null || String(v).trim() === "";
        };
        var standaard = leeg(this.productionLoss) && leeg(this.bakeLoss);
        feiten.push([gettext("Verlies"), verliesTekst(k.factor) + (standaard ? " " + gettext("(bakkerij-standaard)") : "")]);
      }
      var h = this.sideHydration && this.sideHydration();
      if (h && h.percentage != null && this.hydratatieTekst()) feiten.push([gettext("Hydratatie"), this.hydratatieTekst() + "%"]);
      if (this.houdVoorraad) {
        feiten.push([gettext("Voorraad"), this.uitgang === "verbruik" ? gettext("bijgehouden, verbruik per gram") : gettext("bijgehouden, verkoop per stuk")]);
      }
      return feiten;
    }
  };

  // static/js/sheets/recipe-detail/categorie.js
  var categorieMixin = {
    /** De categorieën van de bakkerij, één keer per scherm (alleen een opgeslagen recept). */
    laadCategorieen: async function() {
      if (!this.recipeId || this.receptCategorieen) return;
      var lijst = await apiGet("/recipes/api/categories/");
      this.receptCategorieen = Array.isArray(lijst) ? lijst.map(function(c) {
        return { id: c.id, naam: c.name };
      }) : [];
    },
    /** De gekozen categorie als tekst voor de select ('' = geen). */
    categorieWaarde: function() {
      var d = this.lastDetail || {};
      return d.category_id ? String(d.category_id) : "";
    },
    /** Kies een categorie (*waarde*: id als tekst, '' = geen). */
    kiesCategorie: async function(waarde) {
      if (!this.recipeId || this.categorieBezig) return;
      var id = waarde ? parseInt(waarde, 10) : null;
      var d = this.lastDetail || {};
      if ((d.category_id || null) === id) return;
      this.categorieBezig = true;
      try {
        var r = await apiPost("/recipes/api/recipes/" + this.recipeId + "/category/", { category_id: id });
        if (r.ok && r.data) {
          d.category_id = id;
          d.category = r.data.category_name || null;
          if (r.data.updated_at) d.updated_at = r.data.updated_at;
          this.lastDetail = Object.assign({}, d);
          toast("success", gettext("Categorie gewijzigd"));
        } else {
          toast("error", r.data && r.data.error || gettext("Categorie wijzigen mislukt"));
        }
      } finally {
        this.categorieBezig = false;
      }
    }
  };
  function categorieState(state) {
    state.receptCategorieen = null;
    state.categorieBezig = false;
  }

  // static/js/sheets/recipe-detail/terug.js
  var MAX_STAPPEN = 50;
  var VELDEN = [
    "finalWeight",
    "batchG",
    "quantity",
    "productionLoss",
    "bakeLoss",
    "batchInvoer",
    "isDirty",
    "prodDirty",
    "_stuksgewichtIngevuld",
    "_grammenGewijzigd",
    "_getypt",
    "maakGetypt",
    "_lijst",
    "_lijstFout"
  ];
  function maakStap(state) {
    var velden = {};
    for (var i = 0; i < VELDEN.length; i++) {
      var v = state[VELDEN[i]];
      velden[VELDEN[i]] = v === void 0 ? null : v;
    }
    return JSON.stringify({ cards: state.cards, velden, voorraad: [state.houdVoorraad, state.uitgang] });
  }
  function stappenPerKaart(cards) {
    var uit = {};
    for (var i = 0; i < (cards || []).length; i++) uit[cards[i].id] = cards[i].preparation_steps;
    return uit;
  }
  function grammenVanStap(stap) {
    var uit = {};
    var cards = JSON.parse(stap).cards || [];
    for (var c = 0; c < cards.length; c++) {
      var rijen = cards[c].ingredients || [];
      for (var r = 0; r < rijen.length; r++) uit[rijen[r].uid] = rijen[r].amount_grams;
    }
    return uit;
  }
  function wasVan(begin, ing, schaal) {
    var f = schaal > 0 ? schaal : 1;
    if (!begin || !ing) return null;
    if (!Object.prototype.hasOwnProperty.call(begin, ing.uid)) return { nieuw: true };
    var oud = parseFloat(begin[ing.uid]);
    var nu = parseFloat(ing.amount_grams);
    if (isNaN(oud)) return null;
    if (!isNaN(nu) && schermGram(oud * f) === schermGram(nu * f)) return null;
    return { gram: schermGram(oud * f), tekst: gewichtTekst(oud * f), exact: oud };
  }
  var terugMixin = {
    /**
     * Na laden of opslaan: historie leeg. Wat de bakker typte (_getypt) blijft zolang dezelfde
     * proef open is, ook na Opslaan; een andere proef of versie begint opnieuw (koude blik R4-R6, 6).
     */
    _terugLeeg: function() {
      this.batchG = null;
      this._historie = [];
      this._beginHistorie = [];
      this._terugBegin = null;
      this._gevolgBegin = null;
      var sleutel = this.openVersie ? "proef:" + this.openVersie.naam : this.nieuweProefNaam ? "proef:" + this.nieuweProefNaam : "live:" + this.recipeId;
      if (sleutel !== this._getyptSleutel) this._getypt = {};
      this._getyptSleutel = sleutel;
    },
    /** Vóór een wijziging: de huidige stand bewaren (dubbele stand overslaan). */
    _bewaarStap: function() {
      if (!this.recipeId || !this.cards) return;
      var stap = maakStap(this);
      var h = this._historie;
      if (h.length && h[h.length - 1] === stap) return;
      if (!h.length) {
        this._terugBegin = grammenVanStap(stap);
        if (this._meetStand) this._gevolgBegin = this._meetStand();
      }
      h.push(stap);
      var bh = this._beginHistorie || (this._beginHistorie = []);
      bh.push(JSON.stringify({ terug: this._terugBegin, gevolg: this._gevolgBegin }));
      if (h.length > MAX_STAPPEN) {
        h.splice(1, 1);
        bh.splice(1, 1);
      }
    },
    _zetStand: function(stap) {
      var s = JSON.parse(stap);
      var stappen = stappenPerKaart(this.cards);
      var stappenToen = JSON.stringify(stappenPerKaart(s.cards));
      var stappenNu = JSON.stringify(stappen);
      var voorraadNu = [this.houdVoorraad, this.uitgang];
      for (var c = 0; c < s.cards.length; c++) {
        if (Object.prototype.hasOwnProperty.call(stappen, s.cards[c].id)) s.cards[c].preparation_steps = stappen[s.cards[c].id];
      }
      this.cards = s.cards;
      for (var k in s.velden) {
        if (Object.prototype.hasOwnProperty.call(s.velden, k)) this[k] = s.velden[k];
      }
      if (stappenToen !== stappenNu) this.isDirty = true;
      if (s.voorraad && JSON.stringify(s.voorraad) !== JSON.stringify(voorraadNu)) this.prodDirty = true;
      if (this._kop) this.isDirty = true;
      this.triggerCalculate();
    },
    kanTerug: function() {
      return this._historie.length > 0;
    },
    stapTerug: function() {
      var stap = this._historie.pop();
      if (!stap) return;
      var begin = this._beginHistorie ? this._beginHistorie.pop() : null;
      this._zetStand(stap);
      if (!this._historie.length) {
        this._terugBegin = null;
        this._gevolgBegin = null;
      } else if (begin) {
        var toen = JSON.parse(begin);
        this._terugBegin = toen.terug;
        this._gevolgBegin = toen.gevolg;
      }
    },
    allesTerug: function() {
      if (!this._historie.length) return;
      var begin = this._historie[0];
      this._terugLeeg();
      this._zetStand(begin);
    },
    /** "was 207 g" of "nieuw" onder een regel; null als hij niet veranderde. */
    wasRij: function(ing) {
      return this._historie.length ? wasVan(this._terugBegin, ing, this.weergaveGetoond ? this.weergaveGetoond() : 1) : null;
    },
    /**
     * "was 155 g" bij het gewicht van een subrecept-kaart (de koppelregel in het hoofddeeg);
     * null als het niet veranderde of het subrecept nieuw is (testbakkerij R7, A).
     */
    wasKoppel: function(card) {
      var rij = this._koppelRijVan ? this._koppelRijVan(card) : null;
      var was = rij ? this.wasRij(rij) : null;
      return was && !was.nieuw ? was : null;
    },
    terugKoppel: function(card) {
      var was = this.wasKoppel(card);
      if (was) this.onCompositionInput(card, String(was.exact));
    },
    /** ↺ op één regel: terug naar zijn begin-grammen, of een nieuwe regel weer weg. */
    terugRegel: function(card, ing) {
      var was = this.wasRij(ing);
      if (!was) return;
      if (was.nieuw) {
        this._bewaarStap();
        this.removeRowAny(card, ing);
        return;
      }
      this.onAnyGramInput(card, ing, String(was.exact));
    }
  };
  function terugState(state) {
    state.batchG = null;
    state._historie = [];
    state._beginHistorie = [];
    state._terugBegin = null;
    state._gevolgBegin = null;
    state._getypt = {};
    state._getyptSleutel = null;
    return state;
  }

  // static/js/sheets/recipe-detail/versie-datum.js
  var BASE2 = "/recipes/api/recipes/";
  var DAGEN_VOORUIT = 14;
  function isoDatum(d) {
    function twee(n) {
      return (n < 10 ? "0" : "") + n;
    }
    return d.getFullYear() + "-" + twee(d.getMonth() + 1) + "-" + twee(d.getDate());
  }
  function datumOpties(vandaag, taal) {
    var uit = [{ waarde: "", tekst: gettext("Vandaag") }];
    for (var i = 1; i <= DAGEN_VOORUIT; i++) {
      var d = new Date(vandaag.getFullYear(), vandaag.getMonth(), vandaag.getDate() + i, 12);
      uit.push({
        waarde: isoDatum(d),
        tekst: d.toLocaleDateString(taal || "nl", { weekday: "short", day: "numeric", month: "short" })
      });
    }
    return uit;
  }
  function dagErvoor(iso) {
    var d = /* @__PURE__ */ new Date(iso + "T12:00:00");
    d.setDate(d.getDate() - 1);
    return isoDatum(d);
  }
  var versieDatumMixin = {
    /** Open het venster voor *proef* (een versie uit de lijst of de open proef). */
    openDatumVenster: async function(proef) {
      if (!proef) return;
      if (this.openVersie && this.openVersie.id === proef.id && (this.isDirty || this.prodDirty)) {
        toast("error", gettext("Sla de proef eerst op."));
        return;
      }
      var g = await apiGet(BASE2 + this.recipeId + "/proeven/" + proef.id + "/gevolgen/");
      if (!g) return;
      var huidig = (this.versies || []).filter(function(x) {
        return x.status === "in_gebruik";
      })[0];
      this.qvId = null;
      this.datumVenster = {
        proef,
        gevolgen: g,
        huidigNummer: huidig ? huidig.nummer : null,
        opties: datumOpties(/* @__PURE__ */ new Date(), document.documentElement.lang),
        datum: ""
      };
    },
    sluitDatumVenster: function() {
      this.datumVenster = null;
    },
    /** "Tot en met ma 30 nov bak je nog v2; vanaf di 1 dec v3." */
    datumZin: function() {
      var dv = this.datumVenster;
      if (!dv) return "";
      if (dv.proef.status === "proef") {
        if (!dv.datum) {
          return zin(gettext("Vanaf vandaag bak je proef \u201C%(naam)s\u201D; die heet dan v%(nieuw)s."), {
            naam: dv.proef.naam,
            nieuw: dv.proef.nummer
          });
        }
        return zin(gettext("Tot en met %(tot)s bak je nog v%(oud)s; vanaf %(van)s proef \u201C%(naam)s\u201D, die dan v%(nieuw)s heet."), {
          tot: datumKort(dagErvoor(dv.datum)),
          oud: dv.huidigNummer || "?",
          van: datumKort(dv.datum),
          naam: dv.proef.naam,
          nieuw: dv.proef.nummer
        });
      }
      if (!dv.datum) {
        return zin(gettext("Vanaf vandaag bak je v%(nieuw)s."), { nieuw: dv.proef.nummer });
      }
      return zin(gettext("Tot en met %(tot)s bak je nog v%(oud)s; vanaf %(van)s v%(nieuw)s."), {
        tot: datumKort(dagErvoor(dv.datum)),
        oud: dv.huidigNummer || "?",
        van: datumKort(dv.datum),
        nieuw: dv.proef.nummer
      });
    },
    /** De gevolgen als losse zinnen (allergenen, batch, raakt ook, verouderde basis). */
    datumGevolgen: function() {
      var dv = this.datumVenster;
      if (!dv) return [];
      var g = dv.gevolgen || {};
      var uit = [];
      var namen = this.allergeenNamen || {};
      var naam = function(code) {
        return namen[code] || code;
      };
      if (g.basis_is_huidig === false) uit.push({ waarschuwing: true, tekst: gettext("Let op: sinds deze proef is er een andere stand in gebruik genomen; die wordt overschreven.") });
      (g.terug_naar_proef || []).forEach(function(v) {
        uit.push({ waarschuwing: true, tekst: zin(gettext("v%(nummer)s, gepland vanaf %(datum)s, gaat terug naar proef."), { nummer: v.nummer, datum: datumKort(v.ingangsdatum) }) });
      });
      if (g.allergenen_erbij && g.allergenen_erbij.length) uit.push({ waarschuwing: true, tekst: zin(gettext("Allergenen erbij: %(lijst)s"), { lijst: g.allergenen_erbij.map(naam).join(", ") }) });
      if (g.allergenen_eraf && g.allergenen_eraf.length) uit.push({ waarschuwing: false, tekst: zin(gettext("Allergenen eraf: %(lijst)s"), { lijst: g.allergenen_eraf.map(naam).join(", ") }) });
      (g.gebruikers || []).forEach(function(r) {
        if (r.allergenen_erbij && r.allergenen_erbij.length) uit.push({ waarschuwing: true, tekst: zin(gettext("Ook in %(recept)s: %(lijst)s erbij"), { recept: r.naam, lijst: r.allergenen_erbij.map(naam).join(", ") }) });
        if (r.declaratie_anders) uit.push({ waarschuwing: false, tekst: zin(gettext("Ook in %(recept)s: de ingredi\xEBntendeclaratie verandert."), { recept: r.naam }) });
      });
      if (g.declaratie_anders) uit.push({ waarschuwing: false, tekst: gettext("De ingredi\xEBntendeclaratie verandert.") });
      if (g.batch && g.batch.oud && g.batch.nieuw && g.batch.oud !== g.batch.nieuw) {
        uit.push({ waarschuwing: false, tekst: gettext("Batch") + " " + gewichtTekst(parseFloat(g.batch.oud)) + " \u2192 " + gewichtTekst(parseFloat(g.batch.nieuw)) });
      }
      (g.producten || []).forEach(function(w) {
        uit.push({ waarschuwing: false, tekst: productZin(w) });
      });
      if (g.raakt_ook && g.raakt_ook.length) uit.push({ waarschuwing: true, tekst: zin(gettext("Raakt ook: %(lijst)s"), { lijst: g.raakt_ook.join(", ") }) });
      if (g.fout) uit.push({ waarschuwing: true, tekst: g.fout });
      return uit;
    },
    bevestigDatum: async function() {
      var dv = this.datumVenster;
      if (!dv || this.isSaving) return;
      var body = { geladen_bijgewerkt: dv.gevolgen.bijgewerkt };
      if (dv.datum) body.ingangsdatum = dv.datum;
      this.isSaving = true;
      try {
        var result = await apiPost(BASE2 + this.recipeId + "/proeven/" + dv.proef.id + "/in-gebruik/", body);
        if (!result.ok) {
          toast("error", result.data && result.data.error || gettext("In gebruik nemen mislukt"));
          return;
        }
        this.datumVenster = null;
        if (dv.datum) {
          toast("success", zin(gettext("v%(nummer)s gaat in op %(datum)s"), { nummer: dv.proef.nummer, datum: datumKort(dv.datum) }));
        } else {
          toast("success", zin(gettext("v%(nummer)s is nu in gebruik"), { nummer: dv.proef.nummer }));
        }
        if (this.openVersie && this.openVersie.id === dv.proef.id) {
          await this.openVersieInScherm(null);
        } else {
          await this.laadVersies();
        }
      } finally {
        this.isSaving = false;
      }
    }
  };
  function versieDatumState(state) {
    state.datumVenster = null;
    return state;
  }

  // static/js/sheets/recipe-detail/versie-paneel.js
  var BASE3 = "/recipes/api/recipes/";
  function gebakkenVakjes(g) {
    if (!g.dagen) return [[gettext("Bakdagen"), gettext("nog niet gemeld")], [gettext("Laatst gebakken"), "-"]];
    var stuks = zin(gettext("%(n)s st."), { n: g.stuks });
    return [[gettext("Bakdagen"), g.dagen + " \xB7 " + stuks], [gettext("Laatst gebakken"), datumKort(g.laatste)]];
  }
  var versiePaneelMixin = {
    // ---- Quickview ----
    qvLijst: function() {
      return versieStappen(this.versies || [], this.openVersie ? this.openVersie.id : null);
    },
    qvVersie: function() {
      var lijst = this.qvLijst();
      for (var i = 0; i < lijst.length; i++) if (lijst[i].id === this.qvId) return lijst[i];
      return null;
    },
    qvPositie: function() {
      var lijst = this.qvLijst();
      for (var i = 0; i < lijst.length; i++) if (lijst[i].id === this.qvId) return i;
      return -1;
    },
    openQv: function(id) {
      this._qvTerug = document.activeElement;
      this.qvId = id;
    },
    sluitQv: function() {
      this.qvId = null;
      if (this._qvTerug && this._qvTerug.focus) this._qvTerug.focus();
    },
    qvStap: function(delta) {
      var lijst = this.qvLijst();
      var i = this.qvPositie() + delta;
      if (i >= 0 && i < lijst.length) this.qvId = lijst[i].id;
    },
    qvTitel: function(v) {
      if (!v) return "";
      return v.status === "proef" ? v.naam : "v" + v.nummer;
    },
    qvBadge: function(v) {
      if (!v) return { klasse: "", tekst: "" };
      if (v.status === "proef") return { klasse: "warning", tekst: v.isOpen ? gettext("Proef, open") : gettext("Proef") };
      if (v.status === "gepland") return { klasse: "neutral", tekst: gettext("Gepland") };
      if (v.status === "in_gebruik") return { klasse: "accent", tekst: gettext("In gebruik") };
      return { klasse: "success", tekst: gettext("Eerder") };
    },
    /** De vier vakjes van het paneel: [[label, waarde], ...]. */
    qvVakjes: function(v) {
      if (!v) return [];
      var basis = v.basis_nummer ? "v" + v.basis_nummer : "-";
      var door = v.door || "-";
      if (v.status === "proef") {
        return [
          [gettext("Opgeslagen"), datumKort(v.bijgewerkt)],
          [gettext("Op basis van"), basis],
          [gettext("Door"), door],
          [gettext("Status"), v.isOpen ? gettext("open in het scherm") : gettext("bewaard")]
        ];
      }
      if (v.status === "gepland") {
        return [
          [gettext("Gaat in op"), datumKort(v.ingangsdatum)],
          [gettext("Uit proef"), v.naam || "-"],
          [gettext("Door"), door],
          [gettext("Status"), gettext("gepland")]
        ];
      }
      var van = datumKort(v.in_gebruik_van || v.aangemaakt);
      var tot = v.status === "in_gebruik" ? gettext("nu") : datumKort(v.in_gebruik_tot);
      var vakjes = [
        [gettext("In gebruik"), van + " \u2013 " + tot],
        [gettext("Door"), door],
        [gettext("Uit proef"), v.naam || "-"],
        [gettext("Op basis van"), basis]
      ];
      return v.gebakken ? vakjes.concat(gebakkenVakjes(v.gebakken)) : vakjes;
    },
    qvZinnen: function(v) {
      return v ? (v.wijzigingen || []).map(wijzigingZin) : [];
    },
    /** Openen: de versie of proef in het scherm; in gebruik = de live stand. */
    qvOpenen: function(v) {
      this.qvId = null;
      return this.openVersieInScherm(v.status === "in_gebruik" ? null : v.id);
    },
    /** Zet terug: een nieuwe proef op basis van deze versie, en die openen. */
    qvZetTerug: async function(v) {
      var naam = zin(gettext("terug naar v%(nummer)s"), { nummer: v.nummer });
      var result = await apiPost(BASE3 + this.recipeId + "/proeven/", { naam, basis_id: v.id });
      if (!result.ok) {
        toast("error", result.data && result.data.error || gettext("Terugzetten mislukt"));
        return;
      }
      this.qvId = null;
      toast("success", zin(gettext("Proef \u201C%(naam)s\u201D gemaakt; neem hem in gebruik om terug te gaan."), { naam }));
      await this.openVersieInScherm(result.data.id);
    },
    /** Vergelijk: de grammen van deze versie in de grijze kolom. */
    qvVergelijk: async function(v) {
      this.qvId = null;
      await this.zetVergelijk(v);
    },
    qvWeggooien: function(v) {
      var self = this;
      confirm({
        title: gettext("Proef weggooien"),
        desc: zin(gettext("Proef \u201C%(naam)s\u201D weggooien? De versie in gebruik blijft zoals hij is."), { naam: v.naam }),
        confirmText: gettext("Weggooien"),
        danger: true,
        onConfirm: async function() {
          var result = await apiPost(BASE3 + self.recipeId + "/proeven/" + v.id + "/weggooien/", {});
          if (!result.ok) {
            toast("error", result.data && result.data.error || gettext("Weggooien mislukt"));
            return;
          }
          self.qvId = null;
          if (self.vergelijkId === v.id) self.stopVergelijk();
          if (self.openVersie && self.openVersie.id === v.id) {
            self.isDirty = false;
            self.prodDirty = false;
            await self.openVersieInScherm(null);
          } else {
            await self.laadVersies();
          }
        }
      });
    }
  };
  function versiePaneelState(state) {
    state.qvId = null;
    return state;
  }

  // static/js/sheets/recipe-detail/versie-vergelijk.js
  var BASE4 = "/recipes/api/recipes/";
  function schaalNaarScherm(meting, aantalScherm, doelScherm) {
    var totaal = parseFloat(meting.totaal_deeg);
    if (doelScherm > 0 && totaal > 0) return doelScherm / totaal;
    return (aantalScherm || 1) / (meting.aantal || 1);
  }
  function metingGram(meting, receptId, naam) {
    if (!meting || !meting.regels) return null;
    for (var i = 0; i < meting.regels.length; i++) {
      var r = meting.regels[i];
      if (r.recept_id === receptId && r.naam === naam) return parseFloat(r.gram);
    }
    return null;
  }
  function verschilTekst(nu, toen) {
    if (nu == null || toen == null || isNaN(nu) || isNaN(toen)) return "";
    var d = schermGram(nu) - schermGram(toen);
    if (Math.abs(d) < 0.05) return "";
    var getal2 = Math.abs(d) >= 999.5 ? gewichtTekst(Math.abs(d)) : String(Math.round(Math.abs(d) * 10) / 10).replace(".", ",");
    return (d > 0 ? "+" : "\u2212") + getal2;
  }
  function kiesSchaal(meting, rijen, aantalScherm, doelScherm) {
    var opAantal = schaalNaarScherm(meting, aantalScherm);
    var opDoel = schaalNaarScherm(meting, aantalScherm, doelScherm);
    if (!(doelScherm > 0) || Math.abs(opDoel - opAantal) < 1e-9) return opAantal;
    var gelijk = function(factor) {
      var aantal = 0;
      for (var i = 0; i < (rijen || []).length; i++) {
        var toen = metingGram(meting, rijen[i].receptId, rijen[i].naam);
        if (toen != null && rijen[i].gram != null && verschilTekst(rijen[i].gram, toen * factor) === "") aantal++;
      }
      return aantal;
    };
    return gelijk(opDoel) >= gelijk(opAantal) ? opDoel : opAantal;
  }
  function _gram2(x) {
    if (x == null || isNaN(x)) return "";
    return gewichtTekst(x);
  }
  var versieVergelijkMixin = {
    zetVergelijk: async function(v) {
      var meting = await apiGet(BASE4 + this.recipeId + "/versies/" + v.id + "/grammen/");
      if (!meting) return;
      this.vergelijkId = v.id;
      this.vergelijkLabel = v.status === "proef" ? v.naam : "v" + v.nummer;
      this.vergelijkGrammen = meting;
    },
    stopVergelijk: function() {
      this.vergelijkId = null;
      this.vergelijkLabel = "";
      this.vergelijkGrammen = null;
    },
    vergelijkActief: function() {
      return !!this.vergelijkGrammen;
    },
    _receptVanRij: function(section, ing) {
      if (ing && ing.inherited && section.source && section.source.recipeId) return section.source.recipeId;
      return section.linked_recipe_id || this.recipeId;
    },
    /** De schaal van de vergelijkversie naar dit scherm (kiesSchaal), over de eigen regels. */
    _vglFactor: function() {
      var meting = this.vergelijkGrammen;
      var hoofddeeg = this._hoofddeegCard ? this._hoofddeegCard() : null;
      var rijen = [];
      var regels = hoofddeeg ? hoofddeeg.ingredients : [];
      for (var i = 0; i < regels.length; i++) {
        if (regels[i].childRef) continue;
        rijen.push({ receptId: this._receptVanRij(hoofddeeg, regels[i]), naam: regels[i].name, gram: this.rowGrams(hoofddeeg, regels[i]) });
      }
      var doel = meting && this.batchInvoer && this.batchkopGram ? this.batchkopGram() : null;
      return kiesSchaal(meting, rijen, parseInt(this.quantity, 10) || 1, doel);
    },
    _vglRij: function(section, ing) {
      var meting = this.vergelijkGrammen;
      if (!meting) return null;
      var factor = this._vglFactor();
      if (ing.childRef && ing.childRef.recipeId) {
        var deel = meting.onderdelen ? meting.onderdelen[String(ing.childRef.recipeId)] : void 0;
        return deel === void 0 ? null : parseFloat(deel) * factor;
      }
      var gram = metingGram(meting, this._receptVanRij(section, ing), ing.name);
      return gram == null ? null : gram * factor;
    },
    /**
     * Een gewicht bij N keer het recept (weergave.js): de versie naast nu rekent in het scherm
     * (uitzondering in slot 3, VOOR_PO punt 9); N keer, net als de server de tabel toont.
     */
    _vglWg: function(gram) {
      if (gram == null) return gram;
      var g = parseFloat(gram);
      return isNaN(g) ? gram : g * (this.weergaveGetoond ? this.weergaveGetoond() : 1);
    },
    vglRijGram: function(section, ing) {
      return _gram2(this._vglWg(this._vglRij(section, ing)));
    },
    vglRijVerschil: function(section, ing) {
      return verschilTekst(this._vglWg(this.rowGrams(section, ing)), this._vglWg(this._vglRij(section, ing)));
    },
    /** "aangepast" als de bakker dit getal typte, anders "meegeschaald" (alleen bij verschil). */
    vglRijLabel: function(section, ing) {
      if (!this.isDirty || !this.vglRijVerschil(section, ing)) return "";
      return this._getypt && this._getypt[ing.uid] ? gettext("aangepast") : gettext("meegeschaald");
    },
    _vglSectie: function(section) {
      if (!this.vergelijkGrammen) return null;
      var rid = section.linked_recipe_id || this.recipeId;
      var deel = this.vergelijkGrammen.onderdelen ? this.vergelijkGrammen.onderdelen[String(rid)] : void 0;
      return deel === void 0 ? null : parseFloat(deel) * this._vglFactor();
    },
    vglSectieGram: function(section) {
      return _gram2(this._vglWg(this._vglSectie(section)));
    },
    vglSectieVerschil: function(section) {
      var totaal = 0;
      var gezien = false;
      for (var i = 0; i < section.ingredients.length; i++) {
        var g = this.rowGrams(section, section.ingredients[i]);
        if (g != null) {
          totaal += g;
          gezien = true;
        }
      }
      return gezien ? verschilTekst(this._vglWg(totaal), this._vglWg(this._vglSectie(section))) : "";
    }
  };
  function versieVergelijkState(state) {
    state.vergelijkId = null;
    state.vergelijkLabel = "";
    state.vergelijkGrammen = null;
    return state;
  }

  // static/js/sheets/common/basisdeeg_actions.js
  var AUTOCOMPLETE_URL = "/recipes/api/autocomplete/";
  var LINK_BASE = "/recipes/api/recipes/";
  var MIN_QUERY_LENGTH = 2;
  var RELOAD_DELAY_MS = 600;
  function _pct(waarde) {
    var n = parseFloat(waarde);
    if (!isFinite(n)) return "";
    return String(Math.round(n * 100) / 100).replace(".", ",");
  }
  function koppelMelding(plan, deeg) {
    var p = plan || {};
    var meel = p.weg_meel || [];
    var regels = (p.weg_dubbel || []).concat(p.weg_subrecepten || []);
    var zonder = p.weg_zonder_pct || [];
    var extras = (p.blijft || []).map(function(b) {
      return b.naam + " " + _pct(b.percentage) + " %";
    });
    if (!meel.length && !regels.length && !zonder.length && !extras.length) return "";
    var delen = [zin(gettext("%(deeg)s wordt het basisdeeg."), { deeg })];
    if (meel.length && regels.length) {
      delen.push(zin(gettext("Je eigen meel (%(meel)s) en de regels die het basisdeeg al heeft (%(regels)s) gaan weg."), {
        meel: meel.join(", "),
        regels: regels.join(", ")
      }));
    } else if (meel.length) {
      delen.push(zin(gettext("Je eigen meel (%(meel)s) gaat weg."), { meel: meel.join(", ") }));
    } else if (regels.length) {
      delen.push(zin(gettext("De regels die het basisdeeg al heeft (%(regels)s) gaan weg."), { regels: regels.join(", ") }));
    }
    if (zonder.length) {
      delen.push(zin(
        gettext("Vervallen: %(namen)s. Het basisdeeg levert dit al, of de regel had geen percentage. Voeg wat je mist opnieuw toe."),
        { namen: zonder.join(", ") }
      ));
    }
    if (extras.length) {
      delen.push(zin(gettext("Je extra's (%(extras)s) blijven, als % van het meel van het basisdeeg."), { extras: extras.join(", ") }));
    }
    return delen.join(" ");
  }
  var basisdeegActionsMixin = {
    // --- Reactive state voor de bron-zoeker-modal ---
    basisdeegModalOpen: false,
    basisdeegQuery: "",
    basisdeegResults: [],
    basisdeegSelected: null,
    basisdeegBusy: false,
    /**
     * Heeft dit recept een basisdeeg-koppeling? De hoofddeeg-kaart draagt
     * dan een `source` (gezet door load.js voor een wrapper); een gewoon
     * eigen hoofddeeg heeft dat niet.
     *
     * @returns {boolean}
     */
    hasBasisdeeg: function() {
      var hd = this.hoofddeegCard();
      return !!(hd && hd.source && hd.source.recipeName);
    },
    /** Naam van het gekoppelde bron-deeg (voor de bevestigingstekst). */
    basisdeegSourceName: function() {
      var hd = this.hoofddeegCard();
      return hd && hd.source ? hd.source.recipeName : "";
    },
    /**
     * "Variant maken" (besluit productowner 7 dec 2026): een nieuw recept met dit recept als basisdeeg.
     * De server maakt het ("<naam> variant") en het scherm opent het meteen om te wijzigen: de
     * naam en alleen de extra's (binnenkomst.js, ?variant=nieuw). Niet-opgeslagen wijzigingen
     * hier blijven buiten de variant; die eerst opslaan of stoppen.
     */
    maakVariant: async function() {
      if (!this.recipeId || this.basisdeegBusy) return;
      if (this.isDirty || this.prodDirty) {
        toast("info", gettext("Sla eerst je wijzigingen op of stop, dan maak je de variant."));
        return;
      }
      this.basisdeegBusy = true;
      try {
        var result = await apiPost(LINK_BASE + this.recipeId + "/variant-maken/", {});
        if (result.ok && result.data && result.data.redirect_url) {
          window.location.href = result.data.redirect_url;
          return;
        }
        toast("error", result.data && result.data.error || gettext("Variant maken mislukt"));
      } catch (err) {
        toast("error", gettext("Variant maken mislukt"));
      }
      this.basisdeegBusy = false;
    },
    /** Open de bron-zoeker-modal (alleen zinvol zonder bestaand basisdeeg). */
    openVariantDialog: function() {
      if (!this.recipeId || this.hasBasisdeeg()) return;
      this.basisdeegQuery = "";
      this.basisdeegResults = [];
      this.basisdeegSelected = null;
      this.basisdeegModalOpen = true;
    },
    /** Sluit de bron-zoeker-modal. */
    closeVariantDialog: function() {
      this.basisdeegModalOpen = false;
      this.basisdeegResults = [];
      this.basisdeegSelected = null;
    },
    /** Markeer een zoekresultaat als gekozen bron-deeg (nog niet koppelen). */
    pickBasisSource: function(recipe) {
      if (!recipe || !recipe.id) return;
      this.basisdeegSelected = recipe;
    },
    /**
     * Zoek bestaande recepten als bron-deeg. Filtert ingredient-hits en het
     * recept zelf eruit, zodat alleen koppelbare recepten overblijven.
     *
     * @param {string} query
     * @returns {Promise<void>}
     */
    searchBasisSource: async function(query) {
      var q = (query || "").trim();
      this.basisdeegSelected = null;
      if (q.length < MIN_QUERY_LENGTH) {
        this.basisdeegResults = [];
        return;
      }
      var self = this;
      var data = await apiGet(AUTOCOMPLETE_URL + "?q=" + encodeURIComponent(q));
      if (!Array.isArray(data)) {
        this.basisdeegResults = [];
        return;
      }
      this.basisdeegResults = data.filter(function(r) {
        return r && r.type === "recipe" && !r.is_new && r.id && r.id !== self.recipeId;
      });
    },
    /**
     * Koppel het gekozen bron-recept als basisdeeg. Eerst de melding vooraf van de server
     * (alleen_plan, R13a: dezelfde regel als de actie), dan bevestigen, dan koppelen.
     *
     * @param {{id: number, name: string}} recipe
     * @returns {Promise<void>}
     */
    selectBasisSource: async function(recipe) {
      if (!recipe || !recipe.id || this.basisdeegBusy) return;
      var self = this;
      var url = LINK_BASE + this.recipeId + "/link-basisdeeg/";
      this.basisdeegBusy = true;
      var plan = null;
      try {
        var res = await apiPost(url, { source_recipe_id: recipe.id, alleen_plan: true });
        if (!res.ok || !res.data || !res.data.plan) {
          toast("error", res.data && res.data.error || gettext("Koppelen mislukt"));
          return;
        }
        plan = res.data.plan;
      } catch (err) {
        toast("error", zin(gettext("Koppelen mislukt: %(fout)s"), { fout: err && err.message }));
        return;
      } finally {
        this.basisdeegBusy = false;
      }
      if (plan.fout) {
        toast("error", plan.fout);
        return;
      }
      var melding = koppelMelding(plan, plan.bron || recipe.name || gettext("het gekozen deeg"));
      if (!melding) {
        await this._koppelBasisSource(recipe);
        return;
      }
      confirm({
        title: gettext("Koppel aan bestaand deeg\u2026"),
        desc: melding,
        confirmText: gettext("Koppelen"),
        onConfirm: function() {
          return self._koppelBasisSource(recipe);
        }
      });
    },
    /** Koppel na de bevestiging en herlaad de sheet zodat de nieuwe structuur zichtbaar wordt. */
    _koppelBasisSource: async function(recipe) {
      if (this.basisdeegBusy) return;
      this.basisdeegBusy = true;
      try {
        var url = LINK_BASE + this.recipeId + "/link-basisdeeg/";
        var result = await apiPost(url, { source_recipe_id: recipe.id, mode: "rest_gewicht" });
        if (result.ok) {
          this.basisdeegModalOpen = false;
          toast("success", zin(gettext("Gekoppeld als variant van %(naam)s"), { naam: recipe.name || gettext("het gekozen deeg") }));
          setTimeout(function() {
            window.location.reload();
          }, RELOAD_DELAY_MS);
        } else {
          var msg = result.data && result.data.error || gettext("Koppelen mislukt");
          toast("error", msg);
        }
      } catch (err) {
        toast("error", zin(gettext("Koppelen mislukt: %(fout)s"), { fout: err && err.message }));
      } finally {
        this.basisdeegBusy = false;
      }
    },
    /**
     * Ontkoppel het basisdeeg na bevestiging: de bron-ingredienten worden
     * eigen rijen (onomkeerbaar). Herlaadt de sheet bij succes.
     */
    ontkoppelBasisdeeg: function() {
      if (!this.recipeId || !this.hasBasisdeeg()) return;
      var self = this;
      var bron = this.basisdeegSourceName();
      confirm({
        title: gettext("Basisdeeg ontkoppelen?"),
        desc: zin(gettext('De ingredienten van "%(bron)s" worden als eigen regels in dit recept overgenomen. Het recept rekent daarna identiek door, maar is niet meer gekoppeld.'), { bron }),
        confirmText: gettext("Ontkoppelen"),
        danger: true,
        onConfirm: async function() {
          if (self.basisdeegBusy) return;
          self.basisdeegBusy = true;
          try {
            var url = LINK_BASE + self.recipeId + "/ontkoppel-basisdeeg/";
            var result = await apiPost(url, {});
            if (result.ok) {
              toast("success", gettext("Basisdeeg ontkoppeld"));
              setTimeout(function() {
                window.location.reload();
              }, RELOAD_DELAY_MS);
            } else {
              var msg = result.data && result.data.error || gettext("Ontkoppelen mislukt");
              toast("error", msg);
            }
          } catch (err) {
            toast("error", zin(gettext("Ontkoppelen mislukt: %(fout)s"), { fout: err && err.message }));
          } finally {
            self.basisdeegBusy = false;
          }
        }
      });
    }
  };

  // static/js/sheets/recipe-detail/rekenblad.js
  function indexeer(blad) {
    var index = {};
    var opIngredient = {};
    var regels = blad && blad.regels || {};
    var toon = blad && blad.weergave && blad.weergave.regels || {};
    Object.keys(regels).forEach(function(sleutel) {
      var ouder = parseInt(sleutel.split("/")[0], 10) || 0;
      regels[sleutel].forEach(function(r, i) {
        var pct = r.procent !== void 0 ? r.procent : r.percentage;
        var plek = { ouder, gram: r.gram, percentage: pct, gebruikt: false, toon: (toon[sleutel] || [])[i] };
        if (r.regel_id != null) (index[r.regel_id] = index[r.regel_id] || []).push(plek);
        if (r.ingredient_id != null) {
          var k = ouder + "|" + r.ingredient_id;
          (opIngredient[k] = opIngredient[k] || []).push(plek);
        }
      });
    });
    return { opRegel: index, opIngredient };
  }
  function terugval(index, ouder, ing) {
    if (ing.ingredient_id == null) return null;
    var plekken = index.opIngredient[ouder + "|" + ing.ingredient_id] || [];
    for (var i = 0; i < plekken.length; i++) {
      if (!plekken[i].gebruikt) return plekken[i];
    }
    return null;
  }
  function kies(plekken, ouderId) {
    var i;
    for (i = 0; i < plekken.length; i++) {
      if (!plekken[i].gebruikt && ouderId != null && plekken[i].ouder === ouderId) return plekken[i];
    }
    for (i = 0; i < plekken.length; i++) {
      if (!plekken[i].gebruikt) return plekken[i];
    }
    return plekken[0] || null;
  }
  function verschilt(scherm, server) {
    var a = parseFloat(scherm);
    if (isNaN(a)) return true;
    return Math.abs(a - server) > 5e-3;
  }
  function koppelVan(blad, ouder, kindId) {
    var koppels = blad && blad.koppel_regels || {};
    var toon = blad && blad.weergave && blad.weergave.koppel_regels || {};
    var sleutel = ouder + "/" + kindId;
    if (!koppels[sleutel]) {
      var passend = Object.keys(koppels).filter(function(k) {
        return k.split("/")[1] === String(kindId);
      });
      if (passend.length !== 1) return null;
      sleutel = passend[0];
    }
    return Object.assign({ toon: toon[sleutel] }, koppels[sleutel]);
  }
  function zet(ing, plek, behoud, toon) {
    plek.gebruikt = true;
    if (toon && plek.toon != null) toon[ing.uid] = plek.toon;
    if (!behoud || verschilt(ing.amount_grams, plek.gram)) ing.amount_grams = plek.gram;
    if (plek.percentage != null && (!behoud || verschilt(ing.percentage, plek.percentage))) {
      ing.percentage = plek.percentage;
    }
  }
  function pasRekenbladToe(cards, blad, receptId, behoud, koppelPct, toon) {
    var index = indexeer(blad);
    var opId = {};
    var gezet = 0;
    var zonderPlek = [];
    cards.forEach(function(card) {
      opId[card.id] = card;
    });
    cards.forEach(function(card) {
      var ouder = card.ouder_recept_id != null ? card.ouder_recept_id : card.linked_recipe_id ? receptId : 0;
      card.ingredients.forEach(function(ing) {
        if (ing.childRef) return;
        var waar = ing.inherited ? receptId : ouder;
        var plekken = ing.regel_id != null ? index.opRegel[ing.regel_id] : null;
        var plek = plekken ? kies(plekken, waar) : null;
        if (!plek) {
          zonderPlek.push([ing, waar]);
          return;
        }
        zet(ing, plek, behoud, toon);
        gezet++;
      });
    });
    zonderPlek.forEach(function(paar) {
      var plek = terugval(index, paar[1], paar[0]);
      if (!plek) return;
      zet(paar[0], plek, behoud, toon);
      gezet++;
    });
    cards.forEach(function(card) {
      var ouder = card.linked_recipe_id || receptId;
      card.ingredients.forEach(function(ing) {
        if (!ing.childRef) return;
        var kind = opId[ing.childRef.cardId];
        if (!kind) return;
        var koppel = koppelVan(blad, ouder, ing.childRef.recipeId);
        if (!koppel) return;
        ing._pctVast = blad.rekenwijze === "pct" && String(ouder) === String(receptId);
        if (!behoud || verschilt(ing.amount_grams, koppel.gram)) ing.amount_grams = koppel.gram;
        if (toon && koppel.toon != null) toon[ing.uid] = koppel.toon;
        var leegPct = ing.percentage == null || ing.percentage === "";
        if (koppel.procent != null && (leegPct || koppelPct && verschilt(ing.percentage, koppel.procent))) {
          ing.percentage = koppel.procent;
        }
      });
    });
    return gezet;
  }
  function weergaveQuery(begin, vraag) {
    if (!vraag) return begin;
    return begin + (begin ? "&" : "?") + "keer=" + encodeURIComponent(vraag.keer);
  }
  var rekenbladMixin = {
    /** @type {number|null} */
    _calcTimeout: null,
    /** Vraag de server om de uitkomst, na een korte pauze (één verzoek per afgeronde invoer). */
    triggerCalculate: function() {
      var self = this;
      if (self._calcTimeout) clearTimeout(self._calcTimeout);
      self._calcTimeout = setTimeout(function() {
        self.calculateResult();
      }, DEBOUNCE_MS);
    },
    /** Welke stand het scherm toont: 'live' of de id van de open versie (voor de racecheck). */
    _rekenbladStand: function() {
      return this.openVersie ? "versie:" + this.openVersie.id : "live";
    },
    /**
     * De rekenronde van het scherm: bij een ongewijzigd recept het rekenblad van de opgeslagen
     * vorm, tijdens het wijzigen het voorbeeld. Beide van de server.
     */
    calculateResult: async function() {
      if (this.isDirty || this.prodDirty) return this._voorbeeldRonde();
      if (!this.recipeId) {
        this.calculationResult = null;
        return void 0;
      }
      var voor = this.recipeId;
      var stand = this._rekenbladStand();
      var beurt = this._rekenbladBeurt = (this._rekenbladBeurt || 0) + 1;
      var blad = null;
      var vraag = this.weergaveVraag ? this.weergaveVraag() : null;
      var query = weergaveQuery(this.openVersie ? "?versie=" + encodeURIComponent(this.openVersie.id) : "", vraag);
      try {
        blad = await apiGet("/recipes/api/recipes/" + voor + "/rekenblad/" + query);
      } catch (err) {
        blad = null;
      }
      if (beurt !== this._rekenbladBeurt) return void 0;
      if (this.recipeId !== voor || this._rekenbladStand() !== stand || this.isDirty || this.prodDirty) return void 0;
      if (!blad) {
        toast("error", gettext("Berekening mislukt"));
        this.calculationResult = null;
        if (this._lijstNaRust) this._lijstNaRust(null);
        return void 0;
      }
      this._zetRekenblad(blad, false, vraag);
      if (this._lijstNaRust) this._lijstNaRust(blad);
      return void 0;
    },
    /**
     * Zet een rekenblad van de server op de kaarten en in de uitkomst. *vraag*: de weergave-keuze
     * waarmee het gevraagd is; koos de bakker intussen een ander aantal, dan vraagt het scherm
     * het opnieuw (klikproef 9 dec, hoog b).
     */
    _zetRekenblad: function(blad, behoud, vraag) {
      var lijst = !!(behoud && this.lijstModus && this.lijstModus());
      var toon = {};
      pasRekenbladToe(this.cards, blad, this.recipeId || blad.recept_id, behoud, lijst, toon);
      this.rekenbladWeergave = blad.weergave || null;
      this._toonOp = toon;
      this.cards = this.cards.slice();
      this.rekenbladBatch = blad.batch;
      this.rekenbladRekenwijze = blad.rekenwijze || null;
      this.rekenbladKop = blad.kop || null;
      this.rekenbladHeeftGewicht = blad.heeft_gewicht !== false;
      if (!this.rekenbladHeeftGewicht && this._laadVoordeegInOuder && !this.voordeegInOuder) this._laadVoordeegInOuder();
      this.rekenbladProducten = blad.producten || [];
      this.rekenbladKost = blad.kostprijs === void 0 ? void 0 : blad.kostprijs;
      this.calculationResult = blad.uitkomst;
      var nu = this.weergaveVraag ? this.weergaveVraag() : null;
      if (JSON.stringify(nu) !== JSON.stringify(vraag || null)) this.calculateResult();
    },
    /** Wat er naar het voorbeeld gaat: de lijst getypte wijzigingen; null = niet te vragen. */
    _voorbeeldBody: function() {
      var lijst = this._lijstVerzoek();
      if (lijst && (this.openVersie || this.nieuweProefNaam)) {
        if (this.openVersie) lijst.versie = this.openVersie.id;
        var getypt = this.maakProductenBody ? this.maakProductenBody() : [];
        if (getypt.length) lijst.producten = getypt;
      }
      if (lijst && this.versiesAan && !this.openVersie && this.recipeId && !this.verseVariant) lijst.nieuwe_proef = true;
      return lijst;
    },
    /**
     * Tijdens het wijzigen: het voorbeeld van de server, de echte opslag die wordt teruggedraaid.
     * Een antwoord geldt alleen als het het laatste is en er sindsdien niets meer is gewijzigd.
     */
    _voorbeeldRonde: async function() {
      var voor = this.recipeId;
      var stand0 = this._rekenbladStand();
      var beurt = this._rekenbladBeurt = (this._rekenbladBeurt || 0) + 1;
      var body = this._voorbeeldBody();
      if (!body) return void 0;
      if (!voor && alleenProductie(body.wijzigingen)) {
        this._wachtKlaar();
        this._lijstFout = null;
        this.calculationResult = null;
        return void 0;
      }
      var stand = JSON.stringify(body);
      var vraag = voor && this.weergaveVraag ? this.weergaveVraag() : null;
      var antwoord = null;
      try {
        antwoord = voor ? await apiPost("/recipes/api/recipes/" + voor + "/rekenblad/voorbeeld/", vraag ? Object.assign({ weergave: vraag }, body) : body) : await apiPost("/recipes/api/recipes/rekenblad/voorbeeld/", body);
      } catch (err) {
        antwoord = null;
      }
      if (beurt !== this._rekenbladBeurt) return void 0;
      return this._lijstRonde(antwoord, voor, stand0, stand, vraag);
    },
    /**
     * Het antwoord op de lijst getypte wijzigingen: alleen als het nog geldt; een weigering of
     * geen antwoord meldt getypt.js, het getypte veld blijft staan.
     */
    _lijstRonde: function(antwoord, voor, stand0, stand, vraag) {
      if (this.recipeId !== voor || this._rekenbladStand() !== stand0 || !(this.isDirty || this.prodDirty)) return this._wachtKlaar();
      var nu = this._voorbeeldBody();
      if (!nu || JSON.stringify(nu) !== stand) return void 0;
      if (this._lijstAntwoord(antwoord)) this._zetRekenblad(antwoord.data, true, vraag);
      return void 0;
    }
  };

  // static/js/sheets/recipe-detail/getypt.js
  var GRIJS_MS = 400;
  function lijstKanVan(blad) {
    return !!blad && blad.eenduidig === true && (blad.rekenwijze === "pct" || blad.rekenwijze === "gram");
  }
  function getal(waarde, dec) {
    var n = parseFloat(leesGetal(String(waarde == null ? "" : waarde)));
    if (isNaN(n) || n < 0) return null;
    return parseFloat(n.toFixed(dec));
  }
  function metWijziging(lijst, w) {
    var uit = lijst.slice();
    var vorige = uit[uit.length - 1];
    if (vorige && vorige.veld === w.veld && vorige.sleutel === w.sleutel && vorige.eenheid === w.eenheid) uit.pop();
    uit.push(w);
    return uit;
  }
  function lijstBody(lijst) {
    return lijst.map(function(w) {
      var uit = { veld: w.veld, sleutel: w.sleutel, waarde: w.waarde, eenheid: w.eenheid };
      if (w.kind != null) uit.kind = w.kind;
      if (w.ingredient != null) uit.ingredient = w.ingredient;
      if (w.keer > 1) uit.keer = w.keer;
      return uit;
    });
  }
  function kindVan(card) {
    if (!card || card.isNested || (card.depth || 0) > 0 || !card.linked_recipe_id) return null;
    if ((card.used_in_count || 0) >= 2 && !card._gedeeldBewerkbaar) return null;
    if (sectionEditMode(card) !== "child") return null;
    return card.linked_recipe_id;
  }
  function nieuwKoppelVan(card, rij) {
    if (!card || !rij || rij.koppel_id != null || !rij.childRef || rij.childRef.type !== "existing") return null;
    if (card.type !== CARD_TYPES.VOORBEREIDING || !card.linked_recipe_id) return null;
    return card.linked_recipe_id;
  }
  function koppelZonderGewicht(cards, lijst) {
    var opId = {};
    cards.forEach(function(k) {
      opId[k.id] = k;
    });
    for (var c = 0; c < cards.length; c++) {
      if (cards[c].type !== CARD_TYPES.HOOFDDEEG) continue;
      var rijen = cards[c].ingredients || [];
      for (var r = 0; r < rijen.length; r++) {
        var rij = rijen[r];
        var kind = rij.childRef ? opId[rij.childRef.cardId] : null;
        if (!kind || !kind.linked_recipe_id || kind.type === CARD_TYPES.BASISDEEG) continue;
        if (!rij._nieuwKoppel && !kind._nogNietGeladen) continue;
        var inLijst = !!rij._nieuwSleutel && (lijst || []).some(function(w) {
          return w.veld === "nieuw_koppel" && w.sleutel === rij._nieuwSleutel;
        });
        if (!inLijst) return kind.name || rij.name || "?";
      }
    }
    return null;
  }
  function regelInLijst(card, ing) {
    var kind = kindVan(card);
    var eigen = !!card && card.type === CARD_TYPES.HOOFDDEEG && sectionEditMode(card) === "own";
    if (!eigen && !kind || !ing || ing.inherited || ing.childRef || ing.regel_id == null) return false;
    return ing.regel_id !== 0;
  }
  function nieuweRegelInLijst(card, ing) {
    var eigen = !!card && card.type === CARD_TYPES.HOOFDDEEG && sectionEditMode(card) === "own";
    return eigen && !!ing && !ing.inherited && !ing.childRef && ing.regel_id == null;
  }
  function nieuweKindregelInLijst(card, ing) {
    return !!kindVan(card) && !!ing && !ing.inherited && !ing.childRef && ing.regel_id == null;
  }
  function nieuwInLijst(card, ing) {
    return nieuweRegelInLijst(card, ing) || nieuweKindregelInLijst(card, ing);
  }
  function koppelInLijst(card, rij) {
    if (!card || !rij || rij.inherited) return false;
    if (card.type === CARD_TYPES.BASISDEEG) return rij.koppel_id != null;
    return rij.koppel_id != null || !!nieuwKoppelVan(card, rij);
  }
  var PRODUCTIE = { quantity: "aantal", productionLoss: "productieverlies", bakeLoss: "bakverlies", batchG: "batch", batchInvoer: "per_batch" };
  var PRODUCTIE_FOUT = {
    aantal: function() {
      return gettext("Vul een heel aantal van 1 of meer in.");
    },
    batch: function() {
      return gettext("Vul een batchgrootte groter dan 0 in.");
    },
    productieverlies: function() {
      return gettext("Vul een percentage in, of laat het leeg voor de standaard.");
    },
    bakverlies: function() {
      return gettext("Vul een percentage in, of laat het leeg voor de standaard.");
    }
  };
  function productieWijziging(veld, waarde) {
    var naam = PRODUCTIE[veld];
    if (!naam) return null;
    if (naam === "per_batch") return { veld: naam, sleutel: "", waarde: waarde ? 1 : 0, eenheid: "" };
    var leeg = String(waarde == null ? "" : waarde).trim() === "";
    if (naam === "aantal") {
      var n = getal(waarde, 4);
      return n != null && n >= 1 && n === Math.floor(n) ? { veld: naam, sleutel: "", waarde: n, eenheid: "" } : null;
    }
    if (naam === "batch") {
      var g = getal(waarde, 2);
      return g > 0 ? { veld: naam, sleutel: "", waarde: g, eenheid: "g" } : null;
    }
    var pct = leeg ? null : getal(waarde, 4);
    return leeg || pct != null ? { veld: naam, sleutel: "", waarde: pct, eenheid: "pct" } : null;
  }
  function wisselsVan(cards) {
    var uit = [];
    cards.forEach(function(card) {
      (card.ingredients || []).forEach(function(ing) {
        if (!regelInLijst(card, ing) || ing._ingGeladen == null || !ing.ingredient_id) return;
        if (ing.ingredient_id === ing._ingGeladen) return;
        var w = { veld: "wissel", sleutel: String(ing.regel_id), waarde: null, eenheid: "", ingredient: ing.ingredient_id };
        var kind = kindVan(card);
        if (kind) w.kind = kind;
        uit.push(w);
      });
    });
    return uit;
  }
  function ingredientBijNaam(ing) {
    if (ing.ingredient_id && ing.ingredient_id !== ing._idGezien) {
      ing._idGezien = ing.ingredient_id;
      ing._naamGezien = ing.name;
      return;
    }
    if (ing.ingredient_id && ing.name !== ing._naamGezien) {
      ing.ingredient_id = null;
      ing._idGezien = null;
    }
  }
  function kopVan(state, stappen) {
    var bereiding = (stappen || []).filter(function(s) {
      return s && String(s.instruction || "").trim();
    }).map(function(s) {
      return {
        instruction: String(s.instruction).trim(),
        duration_minutes: s.duration_minutes != null ? s.duration_minutes : null,
        temperature: s.temperature != null ? s.temperature : null
      };
    });
    return {
      naam: String(state.recipeName || "").trim(),
      categorie: state.categoryId || null,
      bereiding,
      houd_voorraad: !!state.houdVoorraad,
      uitgang: state.uitgang || "verkoop"
    };
  }
  function getyptState(state) {
    state._lijst = [];
    state._lijstKan = false;
    state._lijstBlad = null;
    state._lijstFout = null;
    state._nieuwTeller = 0;
    state._kop = false;
    state._wachtUid = null;
    state._grijs = false;
    state._grijsTimer = null;
    return state;
  }
  var getyptMixin = {
    /**
     * Gaat wat de bakker doet als wijziging naar de server? Altijd (O6, O4): bij elk bestaand
     * recept (live, een proef, een nieuwe proef op live, een oudere versie) en bij een nieuw recept
     * (de server rekent met de regel "leeg vel"). Alleen een weggegooide versie niet.
     */
    lijstModus: function() {
      var versie = this.openVersie;
      return !versie || versie.status !== "weggegooid";
    },
    /**
     * Kan de server nu met getallen rekenen? Zegt het rekenblad in rust (eenduidig en een
     * rekenwijze). Zo niet: een melding en niets getypt (O6, geen oude invoer die zelf rekent).
     * true: het getal mag de lijst in.
     */
    _rekenKan: function() {
      if (this._lijstKan || !this.recipeId) return true;
      if (this._lijstBlad === "niet_eenduidig") {
        toast("error", gettext("Dit deeg is niet eenduidig; zet eerst de rekenwijze vast."));
      } else if (this._lijstBlad === "mislukt") {
        toast("error", gettext("Berekening mislukt"));
      }
      this.cards = this.cards.slice();
      return false;
    },
    /** Na laden of opslaan: een lege lijst; of hij mag, zegt het volgende rekenblad in rust. */
    _lijstLeeg: function() {
      this._lijst = [];
      this._lijstKan = false;
      this._lijstBlad = null;
      this._lijstFout = null;
      this._kop = false;
      (this.cards || []).forEach(function(k) {
        (k.ingredients || []).forEach(function(r) {
          r._ingGeladen = r.ingredient_id == null ? null : r.ingredient_id;
        });
      });
      this._wachtKlaar();
    },
    /**
     * Naam, categorie, bereiding, voorraad of uitgang gewijzigd (O2b): de kop gaat mee bij opslaan,
     * de lijst blijft; ook bij een deeg dat niet eenduidig is (de kop rekent niet). false bij een
     * nieuw recept (tot O4).
     */
    _lijstKop: function() {
      if (!this.lijstModus()) return false;
      this._kop = true;
      this.isDirty = true;
      return true;
    },
    /** De kop zoals hij nu op het scherm staat (de server bewaart alleen wat anders is). */
    kopBody: function() {
      var hd = (this.cards || []).filter(function(k) {
        return k.type === CARD_TYPES.HOOFDDEEG;
      })[0];
      return kopVan(this, hd ? hd.preparation_steps : []);
    },
    /** Een getal dat op een nieuwe regel wachtte op het ingrediënt: nu in de lijst (O2b). */
    _wachtNaarLijst: function() {
      var self = this;
      (this.cards || []).forEach(function(card) {
        (card.ingredients || []).forEach(function(ing) {
          if (!ing._wacht || !ing.ingredient_id || !nieuwInLijst(card, ing)) return;
          var w = ing._wacht;
          delete ing._wacht;
          if (!ing._nieuwSleutel) ing._nieuwSleutel = "nieuw-" + ++self._nieuwTeller;
          var kind = nieuweKindregelInLijst(card, ing) ? kindVan(card) : null;
          var nieuw = { veld: kind ? "nieuwe_kindregel" : "nieuwe_regel", sleutel: ing._nieuwSleutel, waarde: w.waarde, eenheid: w.eenheid, ingredient: ing.ingredient_id };
          if (kind) nieuw.kind = kind;
          if (w.keer > 1) nieuw.keer = w.keer;
          self._lijst = metWijziging(self._lijst, nieuw);
        });
      });
    },
    /** Het rekenblad in rust (na laden of opslaan) zegt of de server de lijst neemt. */
    _lijstNaRust: function(blad) {
      this._lijstKan = lijstKanVan(blad);
      this._lijstBlad = this._lijstKan ? "ok" : blad ? "niet_eenduidig" : "mislukt";
      this._wachtKlaar();
    },
    /** Grijs: buiten het getypte veld, als het antwoord na 400 ms nog niet binnen is. */
    grijsRij: function(ing) {
      return !!this._grijs && !!ing && ing.uid !== this._wachtUid;
    },
    _wachtStart: function(uid) {
      var self = this;
      this._wachtKlaar();
      this._wachtUid = uid || null;
      this._grijsTimer = setTimeout(function() {
        self._grijs = true;
      }, GRIJS_MS);
    },
    _wachtKlaar: function() {
      if (this._grijsTimer) clearTimeout(this._grijsTimer);
      this._grijsTimer = null;
      this._grijs = false;
      this._wachtUid = null;
    },
    /**
     * Voeg één wijziging toe. *soort*: {productie: true} voor een productieveld (de eigen
     * vuil-vlag). *zet*: zet het getypte getal in zijn veld. Kan de server nu niet rekenen (een
     * deeg dat niet eenduidig is), dan een melding en niets (O6).
     */
    _lijstVoeg: function(w, doe, zet2, uid) {
      if (!this._rekenKan()) return true;
      this._bewaarStap();
      zet2();
      this._lijst = metWijziging(this._lijst, w);
      this._lijstFout = null;
      this._grammenGewijzigd = true;
      if (doe.productie) this.prodDirty = true;
      else this.isDirty = true;
      this._wachtStart(uid);
      this.cards = this.cards.slice();
      this.triggerCalculate();
      return true;
    },
    /**
     * Een gram of % op een regel. true: verwerkt (in de lijst, of een ongeldig getal genegeerd
     * zoals voorheen); false: buiten de lijst (een nieuw recept, tot O4).
     */
    _lijstTyp: function(soort, card, ing, value) {
      if (!this.lijstModus()) return false;
      if (!regelInLijst(card, ing)) {
        if (nieuwInLijst(card, ing) && ing.ingredient_id) return this._lijstNieuweRegel(soort, card, ing, value);
        if (nieuwInLijst(card, ing) && this.wachtOpIngredient && this.wachtOpIngredient(card, ing)) return true;
        if (nieuwInLijst(card, ing)) return this._lijstWacht(soort, card, ing, value);
        return true;
      }
      var kind = kindVan(card);
      var pct = soort === "pct";
      if (pct && ing.is_flour) return true;
      var n = getal(value, pct ? 4 : 2);
      if (n == null) return true;
      var self = this;
      var keer = pct ? 1 : this._keer();
      var w = { veld: "regel", sleutel: String(ing.regel_id), waarde: n, eenheid: pct ? "pct" : "g" };
      if (keer > 1) w.keer = keer;
      if (kind) {
        w.veld = "kindregel";
        w.kind = kind;
      }
      return this._lijstVoeg(
        w,
        { f: pct ? "onAnyPctInput" : "onAnyGramInput", kaart: card.id, uid: ing.uid, rest: [value] },
        function() {
          if (pct) ing.percentage = n;
          else if (keer > 1) self.toonGetypt(ing, n);
          else ing.amount_grams = n;
          self._getypt[ing.uid] = pct ? getyptPct(ing) : "gram";
        },
        ing.uid
      );
    },
    /**
     * Een gram of % op een nieuwe regel met een gekozen ingrediënt: `nieuwe_regel` (één keer per
     * regel), daarna `regel` op dezelfde tijdelijke sleutel (de server kent hem dan).
     */
    _lijstNieuweRegel: function(soort, card, ing, value) {
      var pct = soort === "pct";
      var n = getal(value, pct ? 4 : 2);
      if (n == null) return true;
      if (!ing._nieuwSleutel) ing._nieuwSleutel = "nieuw-" + ++this._nieuwTeller;
      var sleutel = ing._nieuwSleutel;
      var eenheid = pct ? "pct" : "g";
      var keer = pct ? 1 : this._keer();
      var kind = nieuweKindregelInLijst(card, ing) ? kindVan(card) : null;
      var nieuwVeld = kind ? "nieuwe_kindregel" : "nieuwe_regel";
      var laatste = this._lijst[this._lijst.length - 1];
      var vervangt = !!laatste && laatste.veld === nieuwVeld && laatste.sleutel === sleutel && laatste.eenheid === eenheid;
      var al = this._lijst.some(function(w2) {
        return w2.veld === nieuwVeld && w2.sleutel === sleutel;
      });
      var w = al && !vervangt ? { veld: kind ? "kindregel" : "regel", sleutel, waarde: n, eenheid } : { veld: nieuwVeld, sleutel, waarde: n, eenheid, ingredient: ing.ingredient_id };
      if (kind) w.kind = kind;
      if (keer > 1) w.keer = keer;
      var self = this;
      return this._lijstVoeg(
        w,
        { f: pct ? "onAnyPctInput" : "onAnyGramInput", kaart: card.id, uid: ing.uid, rest: [value] },
        function() {
          if (pct) ing.percentage = n;
          else if (keer > 1) self.toonGetypt(ing, n);
          else ing.amount_grams = n;
          self._getypt[ing.uid] = pct ? getyptPct(ing) : "gram";
        },
        ing.uid
      );
    },
    /**
     * Een getal op een nieuwe regel zonder gekozen ingrediënt (O2b): het staat in het veld en gaat
     * als `nieuwe_regel` mee zodra het ingrediënt er is (_wachtNaarLijst); niets wordt gerekend.
     */
    _lijstWacht: function(soort, card, ing, value) {
      var pct = soort === "pct";
      var n = getal(value, pct ? 4 : 2);
      if (n == null || !this._rekenKan()) return true;
      this._bewaarStap();
      var keer = pct ? 1 : this._keer();
      if (pct) ing.percentage = n;
      else if (keer > 1) this.toonGetypt(ing, n);
      else ing.amount_grams = n;
      this._getypt[ing.uid] = pct ? getyptPct(ing) : "gram";
      ing._wacht = { waarde: n, eenheid: pct ? "pct" : "g", keer };
      this.isDirty = true;
      this._grammenGewijzigd = true;
      this.cards = this.cards.slice();
      return true;
    },
    /**
     * Een naam getypt of een ingrediënt gekozen. Op een nieuwe regel van het hoofddeeg die nog
     * niets in de lijst heeft, blijft het scherm in de lijst (de regel telt pas met een getal);
     * anders de oude invoer, zoals voorheen.
     */
    naamGewijzigd: function(card, ing) {
      if (!card) card = (this.cards || []).filter(function(k) {
        return (k.ingredients || []).indexOf(ing) >= 0;
      })[0] || null;
      if (ing) ingredientBijNaam(ing);
      if (this.lijstModus()) {
        this.isDirty = true;
        if (card && ing && ing._ingGeladen != null && ing.ingredient_id !== ing._ingGeladen) this.triggerCalculate();
        else if (ing && ing._nieuwSleutel && ing.ingredient_id && this._nieuwIngredientAnders(ing)) this.triggerCalculate();
        return;
      }
      this.markDirty();
    },
    /** Draagt de `nieuwe_regel` van *ing* in de lijst een ander ingrediënt dan het scherm? */
    _nieuwIngredientAnders: function(ing) {
      return (this._lijst || []).some(function(w) {
        return (w.veld === "nieuwe_regel" || w.veld === "nieuwe_kindregel") && w.sleutel === ing._nieuwSleutel && w.ingredient !== ing.ingredient_id;
      });
    },
    /**
     * Het gewicht van een subrecept in het hoofddeeg (het koppel). Een subrecept dat de kiezer net
     * koppelde (nog geen koppel-id) wordt bij zijn eerste gewicht `nieuw_koppel` met een eigen
     * tijdelijke sleutel; nog eens typen vervangt dat gewicht (R9d).
     */
    _lijstKoppel: function(card, value) {
      if (!this.lijstModus()) return false;
      var rij = this._koppelRijVan ? this._koppelRijVan(card) : null;
      var nieuw = nieuwKoppelVan(card, rij);
      if (!koppelInLijst(card, rij)) return true;
      var n = getal(value, 2);
      if (n == null) return true;
      var self = this;
      var keer = this._keer();
      var w = { veld: "koppel", sleutel: String(rij.koppel_id), waarde: n, eenheid: "g" };
      if (nieuw) {
        if (!rij._nieuwSleutel) rij._nieuwSleutel = "nieuw-" + ++this._nieuwTeller;
        w = { veld: "nieuw_koppel", sleutel: rij._nieuwSleutel, waarde: n, eenheid: "g", kind: nieuw };
      }
      if (keer > 1) w.keer = keer;
      return this._lijstVoeg(
        w,
        {},
        function() {
          if (keer > 1) self.toonGetypt(rij, n);
          else rij.amount_grams = n;
          self._getypt[rij.uid] = "gram";
        },
        rij.uid
      );
    },
    /** Hoeveel keer het recept de tabel toont, waarbij de bakker een gewicht typt (weergave.js). */
    _keer: function() {
      var n = this.weergaveGetoond ? this.weergaveGetoond() : 1;
      return n > 1 ? n : 1;
    },
    /**
     * Kan een gewicht nu via de lijst (bij Nx de enige weg)? *ing*: de regel in *card*; zonder
     * *ing* het gewicht van subrecept-kaart *card* (het koppel).
     */
    _lijstGewichtKan: function(card, ing) {
      if (!this.lijstModus()) return false;
      if (ing) return regelInLijst(card, ing);
      return koppelInLijst(card, this._koppelRijVan ? this._koppelRijVan(card) : null);
    },
    /** Een eigen regel weghalen. */
    _lijstWeg: function(card, ing) {
      if (!this.lijstModus()) return false;
      if (ing && !ing.childRef && ing.regel_id == null && ing.ingredient_id == null && !String(ing.name || "").trim()) {
        this._bewaarStap();
        card.ingredients.splice(card.ingredients.indexOf(ing), 1);
        this.cards = this.cards.slice();
        return true;
      }
      if (nieuwInLijst(card, ing)) {
        var sleutel = ing._nieuwSleutel;
        this._bewaarStap();
        if (sleutel) this._lijst = this._lijst.filter(function(w) {
          return w.sleutel !== sleutel;
        });
        card.ingredients.splice(card.ingredients.indexOf(ing), 1);
        this.cards = this.cards.slice();
        this.triggerCalculate();
        return true;
      }
      if (!regelInLijst(card, ing)) return true;
      var kind = kindVan(card);
      var weg = { veld: kind ? "verwijder_kindregel" : "verwijder_regel", sleutel: String(ing.regel_id), waarde: null, eenheid: "" };
      if (kind) weg.kind = kind;
      return this._lijstVoeg(
        weg,
        {},
        function() {
          var i = card.ingredients.indexOf(ing);
          if (i >= 0) card.ingredients.splice(i, 1);
        },
        null
      );
    },
    /** De sleutel en het subrecept van een regel voor weekwater, volgorde of wissel; null als het niet kan. */
    _regelSleutel: function(card, ing) {
      if (!ing || ing.childRef || ing.inherited) return null;
      if (regelInLijst(card, ing)) return { sleutel: String(ing.regel_id), kind: kindVan(card) };
      if (nieuweRegelInLijst(card, ing) && ing._nieuwSleutel) return { sleutel: ing._nieuwSleutel, kind: null };
      return null;
    },
    /** Weekwater aan of uit (O2b): een wijziging, geen getal verandert. */
    _lijstWeekwater: function(card, ing) {
      if (!this.lijstModus()) return false;
      if (nieuwInLijst(card, ing)) {
        this._bewaarStap();
        ing.is_weekwater = !ing.is_weekwater;
        this.isDirty = true;
        if (ing._nieuwSleutel) this.triggerCalculate();
        return true;
      }
      var plek = this._regelSleutel(card, ing);
      if (!plek) return true;
      var aan = !ing.is_weekwater;
      var w = { veld: "weekwater", sleutel: plek.sleutel, waarde: aan ? 1 : 0, eenheid: "" };
      if (plek.kind) w.kind = plek.kind;
      return this._lijstVoeg(w, {}, function() {
        ing.is_weekwater = aan;
      }, null);
    },
    /** Een regel slepen naar plek *naar* in de kaart (O2b): een wijziging, geen getal verandert. */
    _lijstVolgorde: function(card, van, naar) {
      if (!this.lijstModus()) return false;
      var ing = card.ingredients[van];
      var plek = this._regelSleutel(card, ing);
      if (!plek) return true;
      var rijen = card.ingredients.slice();
      rijen.splice(van, 1);
      rijen.splice(naar, 0, ing);
      var positie = rijen.filter(function(r) {
        return !r.childRef && !r.inherited;
      }).indexOf(ing);
      var w = { veld: "volgorde", sleutel: plek.sleutel, waarde: positie, eenheid: "" };
      if (plek.kind) w.kind = plek.kind;
      var self = this;
      return this._lijstVoeg(w, {}, function() {
        self._zetVolgorde(card, ing, naar);
      }, null);
    },
    /** Zet regel *ing* op plek *naar* in *card* (alleen het scherm). */
    _zetVolgorde: function(card, ing, naar) {
      card.ingredients.splice(card.ingredients.indexOf(ing), 1);
      card.ingredients.splice(naar, 0, ing);
      this.isDirty = true;
    },
    /**
     * Het kruisje op een subrecept (O3b): een opgeslagen koppel wordt `verwijder_koppel`; een net
     * gekozen subrecept (nog niet opgeslagen) gaat met zijn wijzigingen uit de lijst.
     */
    _lijstSubreceptWeg: function(card, weg) {
      if (!this.lijstModus()) return false;
      var rij = this._koppelRijVan ? this._koppelRijVan(card) : null;
      var self = this;
      var haalWeg = function() {
        var kinderen = {};
        self.cards.forEach(function(c) {
          if (weg[c.id] && c.linked_recipe_id) kinderen[c.linked_recipe_id] = true;
        });
        self._lijst = self._lijst.filter(function(w) {
          return !(w.kind != null && kinderen[w.kind] && w.veld !== "nieuw_koppel");
        });
        var hoofddeeg = self._hoofddeegCard();
        hoofddeeg.ingredients = hoofddeeg.ingredients.filter(function(r) {
          return !(r.childRef && weg[r.childRef.cardId]);
        });
        self.cards = self.cards.filter(function(c) {
          return !weg[c.id];
        });
      };
      if (rij && rij.koppel_id != null) {
        return this._lijstVoeg(
          { veld: "verwijder_koppel", sleutel: String(rij.koppel_id), waarde: null, eenheid: "" },
          {},
          haalWeg,
          null
        );
      }
      this._bewaarStap();
      var sleutel = rij && rij._nieuwSleutel;
      if (sleutel) this._lijst = this._lijst.filter(function(w) {
        return w.sleutel !== sleutel;
      });
      haalWeg();
      this.isDirty = true;
      this.triggerCalculate();
      return true;
    },
    /** Het batchgewicht per batch (de kop). */
    _lijstBatch: function(gram, waarde) {
      if (!this.lijstModus()) return false;
      var self = this;
      return this._lijstVoeg(
        { veld: "batch", sleutel: "", waarde: parseFloat(gram.toFixed(2)), eenheid: "g" },
        {},
        function() {
          self.rekenbladBatch = gram;
        },
        null
      );
    },
    /** Het basisdeegveld van een variant (children.js): de batch komt van de server. */
    _lijstBasisdeeg: function(gram) {
      if (!this.lijstModus()) return false;
      return this._lijstVoeg(
        { veld: "basisdeeg", sleutel: "", waarde: parseFloat(gram.toFixed(2)), eenheid: "g" },
        {},
        function() {
        },
        null
      );
    },
    /** Aantal, verlies of het batchgewicht per stuk (zijpaneel). */
    _lijstProd: function(veld, value) {
      if (!this.lijstModus()) return false;
      var w = productieWijziging(veld, value);
      var self = this;
      if (!w) {
        if (PRODUCTIE_FOUT[PRODUCTIE[veld]]) toast("error", PRODUCTIE_FOUT[PRODUCTIE[veld]]());
        var oud = this[veld];
        this[veld] = oud === "" ? null : "";
        if (this.$nextTick) this.$nextTick(function() {
          self[veld] = oud;
        });
        else this[veld] = oud;
        return true;
      }
      return this._lijstVoeg(w, { productie: true }, function() {
        self[veld] = typeof value === "string" && veld !== "batchInvoer" ? leesGetal(value) : value;
      }, null);
    },
    /**
     * Staat er een net gekozen subrecept zonder gewicht in het scherm (of een lege regel in een
     * variant op slot): melden en true (niet opslaan); het subrecept blijft in beeld. Voor elke opslag, lijst of oude invoer.
     */
    _meldKoppelZonderGewicht: function() {
      if (this._meldLegeRegelOpSlot && this._meldLegeRegelOpSlot()) return true;
      var naam = koppelZonderGewicht(this.cards || [], this._lijst || []);
      if (naam == null) return false;
      toast("error", zin(gettext("Geef %(naam)s eerst een gewicht en sla dan op."), { naam }));
      return true;
    },
    /** De body voor het voorbeeld en opslaan, of null als de lijst nu niet geldt. */
    _lijstVerzoek: function(metKop) {
      if (!this.lijstModus()) return null;
      this._wachtNaarLijst();
      var nieuw = nieuwMetIngredient(this.cards, this._lijst);
      if (metKop && getalZonderIngredient(this.cards)) {
        toast("error", gettext("Er staat een gewicht op een regel zonder ingredi\xEBnt. Kies een ingredi\xEBnt of haal de regel weg."));
        return null;
      }
      if (metKop && nieuw.zonder.length) {
        toast("error", zin(gettext("Kies eerst een ingredi\xEBnt voor %(naam)s."), { naam: nieuw.zonder.join(", ") }));
        return null;
      }
      var lijst = nieuw.lijst.concat(weekwaterNieuw(this.cards, nieuw.lijst));
      var body = { wijzigingen: wisselsVan(this.cards || []).concat(lijstBody(lijst)) };
      if (metKop && (this._kop || !this.recipeId)) body.kop = this.kopBody();
      return body;
    },
    /** Het antwoord op een voorbeeld met de lijst: zet het op het scherm, of meld de weigering. */
    _lijstAntwoord: function(antwoord) {
      this._wachtKlaar();
      if (!antwoord) {
        toast("error", gettext("Berekening mislukt"));
        return false;
      }
      if (!antwoord.ok || !antwoord.data) {
        this._lijstFout = antwoord.data && antwoord.data.error || gettext("Berekening mislukt");
        toast("error", this._lijstFout);
        return false;
      }
      this._lijstFout = null;
      return true;
    }
  };

  // static/js/sheets/recipe-detail/index.js
  document.addEventListener("alpine:init", function() {
    Alpine.data("recipeDetail", function() {
      var configEl = document.getElementById("detail-config");
      var config = configEl ? JSON.parse(configEl.textContent) : {};
      var state = initialState({
        recipeId: config.recipe_id || null,
        defaultProductionLoss: config.default_production_loss || 0,
        defaultBakeLoss: config.default_bake_loss || 0,
        defaultInputMode: config.default_input_mode || "pct"
      });
      state.rekenbladProducten = [];
      state.rekenbladBatch = null;
      state.rekenbladRekenwijze = null;
      state.rekenbladKop = null;
      state.rekenbladKost = void 0;
      state.rekenbladHeeftGewicht = true;
      state.voordeegInOuder = null;
      state.maakGetypt = {};
      state.maakVenster = null;
      weergaveState(state);
      typuitlegState(state);
      Object.assign(state, eenheidState());
      printenState(state, config);
      state.allergeenNamen = config.allergeen_namen || {};
      state.isDirty = false;
      state.prodDirty = false;
      state.houdVoorraad = false;
      state.uitgang = "verkoop";
      state._grammenGewijzigd = false;
      state._stuksgewichtIngevuld = false;
      state.lastDetail = null;
      state.activeIngredientCardId = null;
      state.activeIngredientUid = null;
      state.ingredientSearchQuery = "";
      state.ingredientSearchResults = [];
      state.ingredientSearchRecipes = [];
      state.pickerOpen = false;
      state.pickerQuery = "";
      state.pickerResults = [];
      state.pickerNewName = "";
      versieState(state);
      binnenkomstState(state);
      terugState(state);
      state.losSubrecept = null;
      versiePaneelState(state);
      versieDatumState(state);
      versieVergelijkState(state);
      getyptState(state);
      categorieState(state);
      return Object.assign(state, loadMixin, searchMixin, editingMixin, childrenMixin, pickerMixin, saveMixin, batchkopMixin, maakMixin, weergaveMixin, typuitlegMixin, variantslotMixin, gewichtveldMixin, eenheidMixin, aanvullenMixin, nieuwIngredientMixin, actionsMixin, basisdeegActionsMixin, versiesMixin, binnenkomstMixin, kopMixin, overMixin, categorieMixin, terugMixin, gevolgMixin, versiePaneelMixin, versieDatumMixin, versieVergelijkMixin, rekenbladMixin, getyptMixin, printenMixin, {
        init: async function() {
          this._setupUnsavedGuards();
          if (!this.recipeId) {
            this.geladen = true;
            return;
          }
          await this.loadRecipe(this.recipeId);
          this._postLoadSetup();
          this.laadCategorieen();
        },
        /** Na (her)laden: collapse, bron-vlaggen, step-keys, batch-cascade, calc. */
        _postLoadSetup: function() {
          this._versiesNaLaden();
          this._losSubreceptNaLaden();
          this._terugLeeg();
          this._lijstLeeg();
          this._grammenGewijzigd = false;
          this._stuksgewichtIngevuld = !!(this.lastDetail && this.lastDetail.final_weight);
          for (var i = 0; i < this.cards.length; i++) {
            var card = this.cards[i];
            if (isSubSection(card) && card.type !== CARD_TYPES.HOOFDDEEG) card.collapsed = true;
            var steps = card.preparation_steps || [];
            for (var s = 0; s < steps.length; s++) {
              if (!steps[s]._uid) steps[s]._uid = "step-" + card.id + "-" + s;
            }
          }
          this.triggerCalculate();
        },
        /** Verse server-staat na opslaan (normalisaties, ids). */
        reloadAfterSave: async function() {
          await this.loadRecipe(this.recipeId);
          this._postLoadSetup();
        },
        _hoofddeegCard: function() {
          for (var i = 0; i < this.cards.length; i++) {
            if (this.cards[i].type === CARD_TYPES.HOOFDDEEG) return this.cards[i];
          }
          return null;
        },
        /** Alias voor basisdeegActionsMixin (sheet-contract: hoofddeegCard zonder underscore). */
        hoofddeegCard: function() {
          return this._hoofddeegCard();
        },
        // --- Helpers voor searchMixin (wizard-contract) ---
        getCardById: function(cardId) {
          for (var i = 0; i < this.cards.length; i++) {
            if (this.cards[i].id === cardId) return this.cards[i];
          }
          return null;
        },
        _ingredientIdx: function(card, uid) {
          for (var i = 0; i < card.ingredients.length; i++) {
            if (card.ingredients[i].uid === uid) return i;
          }
          return -1;
        },
        // --- Unsaved-guards ---
        _setupUnsavedGuards: function() {
          var self = this;
          window.addEventListener("beforeunload", function(e) {
            if (!self.isDirty && !self.prodDirty) return;
            e.preventDefault();
            e.returnValue = "";
          });
          document.addEventListener("click", function(e) {
            if (!self.isDirty && !self.prodDirty) return;
            var anchor = e.target.closest ? e.target.closest("a[href]") : null;
            if (!anchor) return;
            var href = anchor.getAttribute("href");
            if (!href || href.charAt(0) === "#" || anchor.target === "_blank") return;
            e.preventDefault();
            confirm({
              title: gettext("Niet-opgeslagen wijzigingen"),
              desc: gettext("Je hebt wijzigingen die nog niet zijn opgeslagen. Weet je zeker dat je weg wilt?"),
              confirmText: gettext("Weggaan zonder opslaan"),
              danger: true,
              onConfirm: function() {
                self.isDirty = false;
                self.prodDirty = false;
                window.location.href = href;
              }
            });
          }, true);
        },
        // --- Secties (platte lijst in productie-volgorde) ---
        sections: function() {
          return orderSections(this.cards);
        },
        isSub: isSubSection,
        isDerived: isDerivedSection,
        /** Link naar een subrecept; ?van= laat dat scherm een knop terug naar dit recept tonen. */
        openUrl: function(card) {
          var url = openRecipeUrl(card);
          return url && this.recipeId ? url + "?van=" + this.recipeId : url;
        },
        canUsePct,
        // --- Rij-handlers die own- en child-secties uniform bedienen ---
        // Elk getal gaat als wijziging naar de server (getypt.js, R9b2); het scherm rekent niet.
        onAnyGramInput: function(card, ing, value) {
          if (this.gramOpSlot(card, ing)) return this._ververs();
          this._lijstTyp("gram", card, ing, value);
        },
        onAnyPctInput: function(card, ing, value) {
          this._lijstTyp("pct", card, ing, value);
        },
        onAnyNameInput: function(card, ing) {
          if (sectionEditMode(card) === "child") this.onChildNameInput(card, ing);
          else this.onNameInput(card, ing);
        },
        addRowAny: function(card, ing) {
          if (this._naarLegeRegel(card)) return;
          this._bewaarStap();
          this.addRowAfter(card, ing);
        },
        removeRowAny: function(card, ing) {
          this._lijstWeg(card, ing);
        },
        // --- Zijpaneel-kaarten (read-only uit het detail-antwoord) ---
        sideAllergens: function() {
          var server = this.lastDetail && this.lastDetail.aggregated_allergens || [];
          return allergenenMetRegels(server, this.cards, this.allergeenNamen);
        },
        sideAllergensMissing: function() {
          return this.lastDetail && this.lastDetail.allergen_missing_ingredients || [];
        },
        /** Producten met een eigen declaratietekst die een nieuw allergeen mogelijk mist (1a). */
        sideDeclaratieMist: function() {
          return this.lastDetail && this.lastDetail.declaratie_mist || [];
        },
        sideUsedIn: function() {
          return this.lastDetail && this.lastDetail.used_in || { recipes: [], products: [] };
        },
        sideCost: function() {
          if (this.rekenbladKost !== void 0) return this.rekenbladKost;
          return this.lastDetail && this.lastDetail.cost_summary || null;
        },
        euro: function(value) {
          var amount = parseFloat(value);
          return isNaN(amount) ? "-" : window.BoBedrag.bedrag(amount);
        },
        sideHydration: function() {
          return this.lastDetail && this.lastDetail.hydration_summary || null;
        },
        /** Weekwater-toggle op vloeistof-rijen: bakker beslist, geen heuristiek. */
        toggleWeekwater: function(card, ing) {
          this._lijstWeekwater(card, ing);
        },
        /** Productie-input: een wijziging voor de server (getypt.js); het scherm rekent niet. */
        onProdInput: function(field, value) {
          if (field === "batchInvoer" && value && this.weigerPerBatch()) return;
          this._lijstProd(field, value);
        },
        // --- Batch-invoer (batch-opbrengst): weergave-helpers voor de kaart ---
        isVerbruikBatch: function() {
          return this.batchInvoer && this.uitgang === "verbruik";
        },
        /** De batch en het stuk na bakken van het rekenblad (R9a); het scherm telt niets op. */
        batchGrams: function() {
          return this.rekenbladBatch;
        },
        batchDerived: function() {
          return this.rekenbladKop ? this.rekenbladKop.stuk : null;
        },
        /** Productieveld met komma ("2,5"), zie schermgram.js kommaVeld. */
        kommaVeld: function(waarde) {
          return kommaVeld(waarde);
        },
        batchDerivedLabel: function() {
          var grams = this.batchGrams();
          if (!(grams > 0)) return gettext("batch vereist getypte grammen in de structuur");
          var qty = parseInt(this.quantity, 10) || 0;
          if (qty < 1) return gettext("vul een batchgrootte in");
          return zin(gettext("afgeleid uit jouw recept: %(gram)s g deeg / %(aantal)s stuks"), { gram: gramTekst(grams), aantal: qty });
        },
        batchGramsDisplay: function() {
          var grams = this.batchGrams();
          return grams > 0 ? gramTekst(grams) : "-";
        },
        batchGewichtLabel: function() {
          var grams = this.batchGrams();
          if (!(grams > 0)) return gettext("batch vereist getypte grammen in de structuur");
          return zin(gettext("1 batch = %(gram)s g (jouw getypte grammen)"), { gram: gramTekst(grams) });
        },
        /** Of dit recept een echt stuksgewicht heeft (opgeslagen of door de bakker getypt). */
        _heeftStuksgewicht: function() {
          return !!this._stuksgewichtIngevuld;
        },
        /** Voorraad-kaart: opt-in + uitgang. Raakt de calc niet, alleen opslaan. */
        onVoorraadInput: function(field, value) {
          this[field] = value;
          if (this._lijstKop()) return;
          this.prodDirty = true;
        },
        /** Koppel-gewicht van een directe subrecept-sectie (head-input). */
        compositionValue: function(card) {
          var hoofddeeg = this._hoofddeegCard();
          if (hoofddeeg) {
            for (var i = 0; i < hoofddeeg.ingredients.length; i++) {
              var row = hoofddeeg.ingredients[i];
              if (row.childRef && row.childRef.cardId === card.id) {
                return this.gramValue(row);
              }
            }
          }
          return this.sectionTotal(card);
        },
        meelStatus: function(card) {
          return meelCheck(card);
        },
        /**
         * Gewicht zonder meel: de uitleg waarom er geen % komt (oranje 10 dec, 6). Alleen op
         * het hoofddeeg van een nieuw recept: een rozijnenweek, een variant of een vulling
         * heeft geen eigen meel en hoeft die uitleg niet.
         */
        meelOntbreekt: function(card) {
          if (this.recipeId || card !== this._hoofddeegCard() || card.source) return false;
          return meelOntbreekt(card);
        },
        toggleSection: function(card) {
          if (!isSubSection(card)) return;
          card.collapsed = !card.collapsed;
        },
        roleLabel: function(card) {
          if (card.type === CARD_TYPES.VOORBEREIDING) return gettext("Voorbereiding");
          if (card.type === CARD_TYPES.AFWERKING) return gettext("Afwerking");
          if (card.type === CARD_TYPES.BASISDEEG) return gettext("Basisdeeg");
          if (!card.linked_recipe_id) {
            if (this.gebruiktInAantal() > 0) return "";
            return gettext("Hoofddeeg \xB7 dit recept");
          }
          return gettext("Subrecept");
        },
        /** Aantal recepten dat dit recept als desem/voordeeg gebruikt (0 = gewoon recept). */
        gebruiktInAantal: function() {
          var d = this.lastDetail || {};
          return (d.used_in && d.used_in.recipes || []).length;
        },
        /** Het recept waar de bakker vandaan kwam (?van=), als dat dit recept gebruikt; anders null. */
        terugRecept: function() {
          var van = null;
          try {
            van = parseInt(new URLSearchParams(window.location.search).get("van"), 10);
          } catch (e) {
            van = null;
          }
          if (!van) return null;
          var d = this.lastDetail || {};
          var recepten = d.used_in && d.used_in.recipes || [];
          for (var i = 0; i < recepten.length; i++) {
            if (recepten[i].id === van) return recepten[i];
          }
          return null;
        },
        /** Band bovenaan een desem-/voordeegscherm (Ruben, 3 dec 2026): waar je bent en voor wie het geldt. */
        desemBandTekst: function() {
          var n = this.gebruiktInAantal();
          if (n < 1 || this.vGevolgTekst()) return "";
          var naam = this.lastDetail && this.lastDetail.name || "";
          if (n === 1) {
            return zin(gettext("Je zit in %(naam)s, gebruikt in 1 ander recept. Wat je hier wijzigt, geldt ook daar."), { naam });
          }
          return zin(gettext("Je zit in %(naam)s, gebruikt in %(aantal)s recepten. Wat je hier wijzigt, geldt voor al die recepten."), { naam, aantal: n });
        },
        terugTekst: function() {
          var r = this.terugRecept();
          return r ? zin(gettext("Terug naar %(naam)s"), { naam: r.name }) : "";
        },
        /** Bloknaam: op een desem-/voordeegscherm heet het eigen blok naar het recept zelf. */
        blokNaam: function(card) {
          if (!card.linked_recipe_id && this.gebruiktInAantal() > 0 && this.lastDetail && this.lastDetail.name) {
            return this.lastDetail.name;
          }
          return card.name;
        },
        /** Linktekst naar het eigen scherm van een subrecept: zegt waar je heen gaat. */
        openLinkTekst: function(card) {
          var n = card.used_in_count || 0;
          if (n >= 2) {
            return zin(gettext("%(naam)s apart openen \xB7 geldt voor %(aantal)s recepten"), { naam: card.name, aantal: n });
          }
          return zin(gettext("%(naam)s apart openen"), { naam: card.name });
        },
        blockClass: function(card) {
          if (card.type === CARD_TYPES.AFWERKING) return "rd-block--finish";
          if (!card.linked_recipe_id) return "rd-block--main";
          if (card.type === CARD_TYPES.VOORBEREIDING) return "rd-block--prep";
          return "rd-block--main";
        },
        subtotalClass: function(card) {
          if (card.type === CARD_TYPES.AFWERKING) return "rd-sub--finish";
          if (!card.linked_recipe_id) return "rd-sub--main";
          if (card.type === CARD_TYPES.VOORBEREIDING) return "rd-sub--prep";
          return "rd-sub--main";
        },
        // --- Input-weergave (kale getallen; eenheid staat in de kolom) ---
        pctValue: function(ing) {
          var pct = parseFloat(ing.percentage);
          if (isNaN(pct)) return "";
          return (pct === Math.floor(pct) ? String(pct) : String(parseFloat(pct.toFixed(1)))).replace(".", ",");
        },
        /** Het gewicht van een regel: wat de kaart draagt, van het rekenblad of getypt (R9a). */
        rowGrams: function(card, ing) {
          var gram = parseFloat(ing.amount_grams);
          return isNaN(gram) ? null : gram;
        },
        rowPctDisplay: function(ing) {
          return this.pctValue(ing);
        }
      });
    });
  });
})();
