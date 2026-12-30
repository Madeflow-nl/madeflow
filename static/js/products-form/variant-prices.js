// @ts-nocheck
/* variant-prices mixin (COMMIT_5)
 *
 * Prijsrij-logica voor de variant-editor (optie C): per categorie erven of
 * eigen prijs, incl/excl-conversie met de btw-rate van de variant, en het
 * bouwen van de prijs-payload (set of inherit) voor de product-mgmt API.
 *
 * variants.js is de orchestrator (laden/opslaan/herordenen); dit bestand
 * houdt alleen de rij-staat en conversies. Safari 14+ compatible.
 */

var VariantPricesMixin = {
      /** Bouw één rij per ACTIEVE prijscategorie (niet alleen die met een prijs),
       *  zodat de variant-editor dezelfde categorieën toont als product/opties.
       *  De variant-API-prijzen (eigen of geërfd) worden er per categorie ingevuld;
       *  categorieën zonder prijs verschijnen als lege "overgenomen"-rij. */
      _buildVariantPriceRows: function (apiPrices) {
        var byCat = {};
        (apiPrices || []).forEach(function (p) { byCat[p.category] = p; });
        return (this.priceCategories || []).map(function (pc) {
          var p = byCat[pc.id] || {};
          var isOwn = !!p.id;  // eigen ProductPrice = niet geerfd
          var inclVat = (p.display_incl_vat != null) ? p.display_incl_vat : pc.display_incl_vat;
          return {
            id: p.id || null,
            category: pc.id,
            category_name: p.category_name || pc.name,
            display_incl_vat: inclVat,
            source_category_name: p.source_category_name || null,
            discount_percentage: p.discount_percentage || null,
            price_incl: String(p.price_incl || '').replace('.', ','),
            price_excl: String(p.price_excl || '').replace('.', ','),
            is_available: p.is_available !== false,  // aan/uit per categorie (default aan)
            inherited: !isOwn,   // huidige staat: erft (grijs) of eigen (wit)
            _origOwn: isOwn      // had bij laden een eigen prijs (voor revert-detectie)
          };
        });
      },

      /** "Eigen prijs instellen": neem de geerfde waarde over als startpunt. */
      setVariantOwn: function (idx) {
        this.variantPriceRows[idx].inherited = false;
      },

      /** "Overnemen van product": terug naar erven (wordt bij opslaan gewist). */
      inheritVariantPrice: function (idx) {
        this.variantPriceRows[idx].inherited = true;
      },

      variantCalcFromIncl: function (idx) {
        var row = this.variantPriceRows[idx];
        var rate = this.editingVariantBtwRate;
        var incl = parseFloat(String(row.price_incl || '').replace(',', '.')) || 0;
        var excl = rate > 0 ? Math.round(incl / (1 + rate) * 100) / 100 : incl;
        row.price_excl = excl.toFixed(2).replace('.', ',');
      },

      variantCalcFromExcl: function (idx) {
        var row = this.variantPriceRows[idx];
        var rate = this.editingVariantBtwRate;
        var excl = parseFloat(String(row.price_excl || '').replace(',', '.')) || 0;
        row.price_incl = (Math.round(excl * (1 + rate) * 100) / 100).toFixed(2).replace('.', ',');
      },

      /** Bouw de prijs-payload-entries voor de PATCH. Net als bij opties: elke
       *  categorie toont/bewaart gewoon zijn eigen prijs (geen erf-model meer in
       *  de UI). Een rij telt mee als er een bedrag is OF de categorie uit staat;
       *  leeg + actief = niets opslaan. incl-categorieen sturen price_incl als bron. */
      _buildVariantPricePayload: function () {
        var entries = [];
        this.variantPriceRows.forEach(function (row) {
          var fieldName = row.display_incl_vat ? 'price_incl' : 'price';
          var raw = String((row.display_incl_vat ? row.price_incl : row.price_excl) || '').replace(',', '.');
          var hasValue = raw !== '' && !isNaN(parseFloat(raw));
          if (!hasValue && row.is_available) return;
          var entry = { category: row.category, is_available: row.is_available };
          entry[fieldName] = hasValue ? raw : '0';
          entries.push(entry);
        });
        return entries;
      },
};

export { VariantPricesMixin };
