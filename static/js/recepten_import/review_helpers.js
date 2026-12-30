/* Recepten-import controlescherm - pure helper-methodes (weergave-calc + regel-selectie).
 *
 * Afgesplitst van review.js (ADR-0007 size-backstop). Geen netwerk-calls en geen closure-URLs:
 * alleen this.*-state + argumenten. Via spread ingemengd in de Alpine-component
 * (recipeImportReview), dus `this` bindt op de component bij aanroep. */
function recipeImportHelpers() {
  return {
    // Gram-modus = het recept draagt echte grammen; dan is de gewicht-cel bewerkbaar en
    // het % afgeleid. Pct-only: het % blijft de bron, het gewicht read-only.
    isGramMode(r) {
      return (r.ingredients || []).some((i) => i.amount_grams != null);
    },

    calcLine(r, ii) {
      return (r.calc && r.calc.lines && r.calc.lines[ii]) || null;
    },

    // Toon de CONSISTENTE waarden uit de server-engine (calc). In gram-modus is het % een
    // afgeleide; bij pct-only blijft het bron-% leidend.
    displayPct(r, ii) {
      if (this.isGramMode(r)) {
        const line = this.calcLine(r, ii);
        if (line && line.pct != null) return line.pct;
      }
      return r.ingredients[ii].percentage;
    },

    displayGram(r, ii) {
      const line = this.calcLine(r, ii);
      if (line && line.grams != null) return Math.round(line.grams);
      return r.ingredients[ii].amount_grams;
    },

    // --- Regels selecteren (COMMIT_4): eigen selectie-state per recept (_index) ---

    selectedIndices(r) {
      return this.selection[r._index] || [];
    },

    selectedCount(r) {
      return this.selectedIndices(r).length;
    },

    isSelected(r, ii) {
      return this.selectedIndices(r).includes(ii);
    },

    toggleSelect(r, ii) {
      const cur = this.selection[r._index] || [];
      const i = cur.indexOf(ii);
      if (i >= 0) cur.splice(i, 1);
      else cur.push(ii);
      this.selection[r._index] = cur;
    },

    clearSelection(r) {
      delete this.selection[r._index];
    },

    selectionLabel(r) {
      // Hele zin met placeholder (i18n-norm), geen fragmenten lijmen.
      const n = this.selectedCount(r);
      return n === 1 ? '1 regel geselecteerd' : `${n} regels geselecteerd`;
    },
  };
}
