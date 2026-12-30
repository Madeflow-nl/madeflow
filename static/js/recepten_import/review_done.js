/* Recepten-import klaar-scherm: product-koppeling + overgeslagen-tekst.
 *
 * Afgesplitst van review.js (ADR-0007 size-backstop). Via spread ingemengd in de
 * Alpine-component; de koppel-URL komt van this.linkProductUrl (state-veld op de component),
 * niet uit een closure, zodat dit een los bestand kan zijn. */
function recipeImportDone() {
  return {
    // De product-kandidaten (uit de confirm-respons), gefilterd op de zoekterm.
    filteredProducts() {
      const q = this.productQuery.trim().toLowerCase();
      const list = (this.result && this.result.products) || [];
      if (!q) return list;
      return list.filter((p) => p.name.toLowerCase().includes(q));
    },

    toggleProductPicker(recipeId) {
      this.productPickerFor = this.productPickerFor === recipeId ? null : recipeId;
      this.productQuery = '';
      this.linkProductError = '';
      if (this.productPickerFor !== recipeId) this.selectedProducts[recipeId] = [];
    },

    // De namen van de producten die deze sessie aan dit recept zijn gekoppeld.
    linkedFor(recipeId) {
      return this.linkedProducts[recipeId] || [];
    },

    // --- Multi-select: meerdere producten in 1 keer koppelen ---

    isProductSelected(recipeId, productId) {
      return (this.selectedProducts[recipeId] || []).includes(productId);
    },

    toggleProductSelect(recipeId, productId) {
      const cur = this.selectedProducts[recipeId] || [];
      const i = cur.indexOf(productId);
      if (i >= 0) cur.splice(i, 1);
      else cur.push(productId);
      this.selectedProducts[recipeId] = cur;
    },

    selectedProductCount(recipeId) {
      return (this.selectedProducts[recipeId] || []).length;
    },

    async linkSelected(recipe) {
      // Koppelt alle geselecteerde producten in 1 keer; this.takeOver bepaalt of de allergenen +
      // ingredienten van het recept worden overgenomen (sync_content). 400 toont inline.
      const ids = this.selectedProducts[recipe.id] || [];
      if (!ids.length) return;
      this.linkProductError = '';
      try {
        const resp = await fetch(this.linkProductUrl, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', 'X-CSRFToken': this.csrf() },
          body: JSON.stringify({
            recipe_id: recipe.id,
            product_ids: ids,
            sync_content: this.takeOver,
          }),
        });
        if (!resp.ok) {
          const data = await resp.json().catch(() => ({}));
          this.linkProductError = data.error || 'Koppelen kon niet.';
          return;
        }
        const data = await resp.json();
        this.linkedProducts[recipe.id] = [
          ...(this.linkedProducts[recipe.id] || []),
          ...data.linked,
        ];
        this.selectedProducts[recipe.id] = [];
        this.productPickerFor = null;
      } catch (e) {
        this.linkProductError = 'Netwerkfout bij koppelen.';
      }
    },

    // Eerlijke uitleg per overgeslagen-reden (geen blinde "bevestig opnieuw" meer).
    blockedText(b) {
      if (b.reason === 'skip') return 'overgeslagen op jouw keuze';
      if (b.reason === 'naam bestaat al') return 'er bestaat al een recept met deze naam';
      return b.reason;
    },
  };
}
